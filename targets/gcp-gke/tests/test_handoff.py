"""Exercise both operator commands with real kubectl parsing and synthetic API reads."""

import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
CONTEXT = "gke_example-oce-project_us-central1-a_oce-preview"
ADDRESS = "172.16.1.2"
CA = base64.b64encode(b"synthetic public CA").decode()
DRIVER = "pd.csi.storage.gke.io"
CLASS = "oce-gke-rwo"
VERSION = "v1.36.2-gke.1234567"
PRIVATE = "synthetic-private-value"

CLI = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
cmd = Path(sys.argv[0]).name
fixture = json.loads(Path("responses").read_text())
if cmd == "terraform":
    assert args[:-1] == [f"-chdir={Path.cwd()}", "output", "-json"]
    response = args[-1]
elif cmd == "gcloud":
    assert args[:-1] == ["container", "clusters", "describe", "oce-preview",
                        "--project", "example-oce-project", "--zone", "us-central1-a"]
    assert args[-1].startswith("--format=json(")
    response = "live"
elif "config" in args:
    os.execv(os.environ["REAL_KUBECTL"], ["kubectl", *args])
else:
    with Path("authenticated").open("a") as log:
        print(args[-3], file=log)
    assert cmd == "kubectl" and args[0] == "--kubeconfig"
    config = json.loads(Path(args[1]).read_text())
    assert config["current-context"] == args[args.index("--context") + 1]
    assert args[-2:] == ["-o", "json"]
    response = args[-3]
print("synthetic-private-value", file=sys.stderr)
print(json.dumps(fixture[response]))
"""


def node(role):
    return {
        "metadata": {"name": role, "labels": {
            "oce-role": role, "cloud.google.com/gke-nodepool": role, "topology.kubernetes.io/zone": "us-central1-a",
            "kubernetes.io/os": "linux", "kubernetes.io/arch": "amd64", "site": "west",
        }},
        "status": {"conditions": [{"type": "Ready", "status": "True"}], "nodeInfo": {"kubeletVersion": VERSION}},
    }


class HandoffTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.output = self.root / "profile"
        self.config = {
            "apiVersion": "v1", "kind": "Config", "current-context": CONTEXT,
            "contexts": [{"name": CONTEXT, "context": {"cluster": CONTEXT, "user": CONTEXT}}],
            "clusters": [{"name": CONTEXT, "cluster": {
                "server": f"https://{ADDRESS}", "certificate-authority-data": CA,
            }}],
            "users": [{"name": CONTEXT, "user": {"exec": {
                "command": "gke-gcloud-auth-plugin", "apiVersion": "client.authentication.k8s.io/v1beta1",
                "provideClusterInfo": True,
            }}}],
        }
        self.site = {"controlPlane": {"databaseCidrs": ["10.0.1.5/32"]},
                     "runtime": {"gatewayNodeSelector": {"site": "west"}}, "private": PRIVATE}
        self.responses = {
            "oce_cluster": {
                "project_id": "example-oce-project", "location": "us-central1-a", "name": "oce-preview",
                "private_endpoint": ADDRESS, "certificate_authority_data": CA,
            },
            "oce_placement": {
                "controlPlane": {"nodeSelector": {"oce-role": "control"}},
                "runtime": {"nodeSelector": {"oce-role": "agents"}, "gatewayNodeSelector": {"oce-role": "control"},
                            "gatewayStorageClassName": CLASS},
            },
            "live": {
                "name": "oce-preview", "location": "us-central1-a", "status": "RUNNING",
                "controlPlaneEndpointsConfig": {"ipEndpointsConfig": {"enabled": True, "privateEndpoint": ADDRESS}},
                "masterAuth": {"clusterCaCertificate": CA},
                "networkConfig": {"datapathProvider": "ADVANCED_DATAPATH"},
                "addonsConfig": {"gcePersistentDiskCsiDriverConfig": {"enabled": True}},
            },
            "version": {"serverVersion": {"gitVersion": VERSION}},
            "nodes": {"items": [node("control"), node("agents")]},
            "csinodes": {"items": [
                {"metadata": {"name": role}, "spec": {"drivers": [{"name": DRIVER}]}} for role in ("control", "agents")
            ]},
            "storageclasses": {"items": [{
                "metadata": {"name": CLASS, "annotations": {"storageclass.kubernetes.io/is-default-class": "true"}},
                "provisioner": DRIVER, "parameters": {"type": "pd-balanced"},
                "volumeBindingMode": "WaitForFirstConsumer", "reclaimPolicy": "Retain",
            }]},
        }
        cli = self.root / "cli"
        cli.write_text(CLI)
        cli.chmod(0o700)
        for name in ("terraform", "kubectl", "gcloud"):
            (self.root / name).symlink_to(cli)
        kubectl = shutil.which("kubectl")
        self.assertIsNotNone(kubectl, "Install kubectl for the GKE handoff tests")
        self.env = {
            "PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}", "REAL_KUBECTL": kubectl,
            "KUBECTL_KUBERC": "false", "PYTHONSAFEPATH": "1", "HOME": str(self.root),
        }

    def invoke(self, *, initial=False, refusal=None):
        for name, value in (("responses", self.responses), ("config", self.config), ("site", self.site)):
            (self.root / name).write_text(json.dumps(value))
        command = (
            [SCRIPTS / "check_gke.py", "config"] if initial else
            [SCRIPTS / "prepare-profile", "--target-dir", ".", "--gke-kubeconfig", "config",
             "--input", "site", "--output", self.output]
        )
        result = subprocess.run(
            command, cwd=self.root, env=self.env, input=json.dumps(self.responses["oce_cluster"]),
            text=True, capture_output=True, timeout=10,
        )
        self.assertNotIn(PRIVATE, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        if refusal:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(refusal, result.stderr)
            self.assertFalse(self.output.exists())
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, CONTEXT + "\n" if initial else "")
        return result

    def test_selects_cluster_before_storage_setup_then_imports_only_the_private_endpoint(self):
        classes = self.responses.pop("storageclasses")
        self.invoke(initial=True)
        self.responses["storageclasses"] = classes
        self.responses["nodes"]["items"][1]["spec"] = {"taints": [{"effect": "PreferNoSchedule"}]}
        self.responses["csinodes"]["items"].append({"metadata": {"name": "new"}, "spec": {"drivers": None}})
        self.invoke()
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.output.read_text()), {
            "controlPlane": {"databaseCidrs": ["10.0.1.5/32"], "clusterCidrs": [ADDRESS + "/32"],
                             "nodeSelector": {"oce-role": "control"}},
            "runtime": {"gatewayNodeSelector": {"site": "west", "oce-role": "control"},
                        "nodeSelector": {"oce-role": "agents"}, "gatewayStorageClassName": CLASS},
            "private": PRIVATE,
        })

    def test_rejects_replaced_public_or_misconfigured_cluster_before_authenticated_kubernetes_reads(self):
        live = self.responses["live"]
        for field, value, refusal in [
            ("masterAuth", {"clusterCaCertificate": "other"}, "running private GKE"),
            ("controlPlaneEndpointsConfig", {"ipEndpointsConfig": {"enabled": True, "privateEndpoint": ADDRESS, "enablePublicEndpoint": True}}, "running private GKE"),
            ("controlPlaneEndpointsConfig", {
                **live["controlPlaneEndpointsConfig"], "dnsEndpointConfig": {"allowExternalTraffic": True},
            }, "running private GKE"),
            ("networkConfig", {}, "Dataplane V2"), ("addonsConfig", {}, "Dataplane V2"),
        ]:
            with self.subTest(field=field):
                self.responses["live"] = {**live, field: value}
                self.invoke(refusal=refusal)
        self.assertFalse((self.root / "authenticated").exists())

    def test_rejects_redirected_or_unsafe_kubeconfig_before_using_credentials(self):
        original = self.config
        for section, changes in [
            ("cluster", {"server": "https://10.0.0.1"}), ("cluster", {"certificate-authority-data": "b3RoZXI="}),
            ("cluster", {"proxy-url": "https://example.invalid"}), ("cluster", {"insecure-skip-tls-verify": True}),
            ("context", {"user": "other"}), ("user", {"token": PRIVATE}),
            ("user", {"exec": {"apiVersion": "client.authentication.k8s.io/v1beta1", "command": "other"}}),
        ]:
            with self.subTest(section=section, keys=list(changes)):
                self.config = deepcopy(original)
                self.config[section + "s"][0][section].update(changes)
                self.invoke(initial=True, refusal="fresh gcloud")
        self.assertFalse((self.root / "authenticated").exists())

    def test_rejects_conflicting_site_network_and_placement(self):
        for key, value in (("clusterCidrs", ["10.22.0.1/32"]), ("clusterPort", 6443)):
            self.site["controlPlane"] = {key: value}
            self.invoke(refusal="conflicts")
        self.site["controlPlane"] = {}
        self.site["runtime"]["gatewayNodeSelector"]["site"] = "east"
        self.invoke(refusal="runtime.gatewayNodeSelector")

    def test_requires_supported_server_and_eligible_agent_with_pd_driver(self):
        self.responses["version"]["serverVersion"]["gitVersion"] = "v1.34.8-gke.1"
        self.invoke(initial=True, refusal="1.35")
        self.responses["version"]["serverVersion"]["gitVersion"] = VERSION
        for patch in [
            {"spec": {"unschedulable": True}}, {"spec": {"taints": [{"effect": "NoSchedule"}]}},
            {"spec": {"taints": [{"effect": "NoExecute"}]}},
            {"status": {"conditions": [], "nodeInfo": {"kubeletVersion": VERSION}}},
            {"status": {**node("agents")["status"], "nodeInfo": {"kubeletVersion": "v1.34.8-gke.1"}}},
        ]:
            self.responses["nodes"]["items"][1] = {**node("agents"), **patch}
            self.invoke(refusal="runtime.nodeSelector")
        self.responses["nodes"]["items"][1] = node("agents")
        self.responses["csinodes"]["items"][1]["spec"]["drivers"] = None
        self.invoke(refusal="runtime.nodeSelector")

    def test_rejects_a_mixed_upgrade_until_placement_excludes_the_old_node(self):
        old = node("agents")
        old["metadata"]["name"] = "old"
        old["metadata"]["labels"]["site"] = "old"
        old["status"]["nodeInfo"]["kubeletVersion"] = "v1.34.9-gke.1"
        self.responses["nodes"]["items"].append(old)
        self.responses["csinodes"]["items"].append({
            "metadata": {"name": "old"}, "spec": {"drivers": [{"name": DRIVER}]},
        })
        self.invoke(refusal="runtime.nodeSelector")
        self.site["runtime"]["nodeSelector"] = {"site": "west"}
        self.invoke()

    def test_gateway_topology_must_match_one_node_selected_for_the_gateway(self):
        east = node("control")
        east["metadata"]["name"] = "east"
        east["metadata"]["labels"]["site"] = "east"
        self.responses["nodes"]["items"].append(east)
        self.responses["csinodes"]["items"].append({
            "metadata": {"name": "east"}, "spec": {"drivers": [{"name": DRIVER}]},
        })
        self.responses["storageclasses"]["items"][0]["allowedTopologies"] = [
            {"matchLabelExpressions": [{"key": "oce-role", "values": ["agents"]}]},
            {"matchLabelExpressions": [
                {"key": "topology.kubernetes.io/zone", "values": ["us-central1-b", "us-central1-a"]},
                {"key": "site", "values": ["east"]},
            ]},
        ]
        self.invoke(refusal="allowedTopologies exclude all eligible nodes for runtime.gatewayNodeSelector")
        self.site["runtime"].pop("gatewayNodeSelector")
        self.invoke()

    def test_warns_only_when_the_gateway_class_excludes_every_eligible_agent(self):
        classes = self.responses["storageclasses"]["items"]
        default = classes[0]
        default["metadata"]["name"] = "standard-rwo"
        gateway = {**default, "metadata": {"name": CLASS}}
        classes.append(gateway)
        default["allowedTopologies"] = [{"matchLabelExpressions": [{"key": "oce-role", "values": ["agents"]}]}]
        gateway["allowedTopologies"] = [
            {"matchLabelExpressions": [{"key": "oce-role", "values": ["control"]}]},
            {"matchLabelExpressions": [{"key": "site", "values": ["east"]}]},
        ]

        east = node("agents")
        east["metadata"]["name"] = "east"
        east["metadata"]["labels"]["site"] = "east"
        east["spec"] = {"unschedulable": True}
        self.responses["nodes"]["items"].append(east)
        self.responses["csinodes"]["items"].append({
            "metadata": {"name": "east"}, "spec": {"drivers": [{"name": DRIVER}]},
        })
        warning = self.invoke().stderr
        self.assertIn("embedded OpenClaw Gateway", warning)
        self.assertIn("runtime.gatewayStorageClassName", warning)
        self.assertIn("runtime.nodeSelector", warning)
        self.assertIn("Dedicated Codex can proceed", warning)
        self.assertEqual(json.loads(self.output.read_text())["runtime"]["gatewayStorageClassName"], CLASS)

        east["spec"]["unschedulable"] = False
        self.output = self.root / "profile-east"
        self.assertEqual(self.invoke().stderr, "")

    def test_checks_gateway_and_default_disk_behavior_separately(self):
        classes = self.responses["storageclasses"]["items"]
        gateway = classes[0]
        other = {**gateway, "metadata": {"name": "standard-rwo", "annotations": {
            "storageclass.beta.kubernetes.io/is-default-class": "true",
        }}, "reclaimPolicy": "Delete"}
        classes.append(other)
        self.invoke(refusal="one default")
        gateway["metadata"].pop("annotations")
        gateway["reclaimPolicy"] = "Delete"
        self.invoke(refusal="retain pd-balanced")
        gateway["reclaimPolicy"] = "Retain"
        other["volumeBindingMode"] = "Immediate"
        self.invoke(refusal="WaitForFirstConsumer")
        other["volumeBindingMode"] = "WaitForFirstConsumer"
        other["allowedTopologies"] = [{"matchLabelExpressions": [
            {"key": "topology.gke.io/zone", "values": ["us-central1-a"]},
        ]}]
        control, agent = self.responses["nodes"]["items"]
        control["metadata"]["labels"]["topology.gke.io/zone"] = "us-central1-a"
        self.invoke(refusal="allowedTopologies exclude all eligible nodes for runtime.nodeSelector")
        agent["metadata"]["labels"]["topology.gke.io/zone"] = "us-central1-a"
        self.assertIn("can delete its disk", self.invoke().stderr)
