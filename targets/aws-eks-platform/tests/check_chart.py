"""Exercise the Terraform handoff against the pinned upstream templates."""

import argparse
from functools import lru_cache
from copy import deepcopy
from hashlib import sha256
import json
import os
import runpy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bootstrap_oce import bootstrap, ID, ROOT


def command(*args, data=b""):
    return subprocess.run(args, input=data, stdout=subprocess.PIPE, check=True).stdout


@lru_cache
def plans():
    events = command("terraform", "test", "-json", "-verbose").splitlines()
    return [event["test_plan"] for event in map(json.loads, events) if event["type"] == "test_plan"]


def handoff():
    for plan in plans():
        value = plan["output_changes"]["bootstrap"]["after"]
        if value and not value["secret_store"]:
            return value
    raise AssertionError("Missing platform plan")


def releases():
    for plan in plans():
        handover = plan["output_changes"]["bootstrap"]["after"]
        if handover and handover["secret_store"]:
            return [r["change"]["after"] for r in plan["resource_changes"] if r["type"] == "helm_release"]
    raise AssertionError("Missing complete platform plan")


def manifests(content):
    docs = command("yq", "eval", "-o=json", "-I=0", ".", "-", data=content)
    return [json.loads(line) for line in docs.splitlines() if line and line != b"null"]


def controller_objects(release):
    repository = release["repository"]
    chart = release["chart"]
    flags = []
    if repository.startswith("oci://"):
        chart = repository + "/" + chart
    else:
        flags = ["--repo", repository]
    [values] = release["values"]
    return manifests(
        command(
            "helm",
            "template",
            release["name"],
            chart,
            "--namespace",
            release["namespace"],
            "--version",
            release["version"],
            "--kube-version",
            "1.36.0",
            *flags,
            "-f",
            "-",
            data=values.encode(),
        )
    )


def inputs(oce, config, run_dir):
    assets = oce / "docs/snippets/openshell-quickstart/kubernetes"
    controller = config["applications"]["occ/application"]["spec"]["sources"][0]["helm"]["valuesObject"][
        "images"
    ]["controller"]
    installation = command(
        "jq",
        "-n",
        "--arg",
        "cluster",
        "example",
        "--arg",
        "runtime",
        "registry.example.org/runtime@sha256:" + sha256(b"runtime").hexdigest(),
        "--arg",
        "storageClass",
        "encrypted-gp3",
        "--arg",
        "openshellIP",
        "172.20.0.12",
        "--argjson",
        "proxyCidrs",
        '["127.0.0.1/32"]',
        "-f",
        assets / "installation.jq",
    )
    values = command(
        "jq",
        "-n",
        "--arg",
        "cluster",
        "example",
        "--arg",
        "controller",
        controller,
        "--arg",
        "email",
        "operator@example.org",
        "--arg",
        "hostname",
        "occ-gateway-362888b35fce.envoy-gateway-system.svc.cluster.local",
        "--argjson",
        "databaseCidrs",
        '["10.0.2.1/32"]',
        "--argjson",
        "apiCidrs",
        '["172.20.0.1/32"]',
        "-f",
        assets / "values.jq",
    )
    bootstrap.write(run_dir / "installation.json", installation)
    bootstrap.write(run_dir / "values.json", values)


def render(oce, app, site, kubernetes="1.36.0"):
    chart, ref = app["spec"]["sources"]
    assert chart["targetRevision"] == bootstrap.CHART
    assert chart["helm"]["valueFiles"] == ["$" + ref["ref"] + "/oce/values.yaml"]
    rendered = command(
        "helm",
        "template",
        app["metadata"]["name"],
        oce / chart["path"],
        "--namespace",
        app["spec"]["destination"]["namespace"],
        "--kube-version",
        kubernetes,
        "-f",
        site,
        "-f",
        "-",
        data=bootstrap.encode(chart["helm"]["valuesObject"]),
    )
    return manifests(rendered)


class ChartTest(unittest.TestCase):
    def test_pinned_controllers_render_with_the_planned_values(self):
        if not ADDONS:
            self.skipTest("Use --controllers to fetch and render all four platform charts")
        self.assertEqual(len(releases()), 4)
        renderer = runpy.run_path(str(ROOT.parent / "aws-eks/examples/platform-policies.py"))
        inventory = {"apiCidrs": ["10.1.0.1/32"], "eks": {"webhookCidrs": ["10.1.0.2/32"]}}
        policies = list(
            renderer["render"](
                inventory,
                "172.20.0.10",
                renderer["git_peers"](["10.1.0.3/32"]),
                renderer["host_cidrs"](["10.1.0.4"]),
            )
        )
        for release in releases():
            with self.subTest(chart=release["chart"]):
                docs = controller_objects(release)
                workloads = [d for d in docs if d["kind"] in ("Deployment", "Job", "StatefulSet")]
                self.assertTrue(workloads)
                for workload in workloads:
                    pod = workload["spec"]["template"]["spec"]
                    self.assertEqual(pod["nodeSelector"]["oce-role"], "control")
                    labels = workload["spec"]["template"]["metadata"]["labels"]
                    matches = [
                        policy
                        for policy in policies
                        if policy["metadata"]["namespace"] == release["namespace"]
                        and policy["spec"]["podSelector"]["matchLabels"].items() <= labels.items()
                    ]
                    self.assertEqual(
                        len(matches), 1, f"Check platform policy coverage for {workload['metadata']['name']}"
                    )
                if release["name"] == "argo-cd":
                    self.assertFalse(any(d["kind"] == "NetworkPolicy" for d in docs))
                if release["name"] == "external-secrets":
                    controller = next(d for d in workloads if d["metadata"]["name"] == "external-secrets")
                    args = controller["spec"]["template"]["spec"]["containers"][0]["args"]
                    self.assertIn("--namespace=oce-system", args)

    def test_actual_bootstrap_and_verify_renders(self):
        self.assertEqual(
            command(
                "git",
                "-C",
                OCE,
                "diff",
                "--name-only",
                bootstrap.CHART,
                "--",
                "deploy/helm/openclaw-enterprise",
                "docs/snippets/openshell-quickstart/kubernetes",
            ),
            b"",
        )
        for path in (ROOT / "applications").rglob("*.yaml"):
            self.assertEqual(
                path.read_bytes(),
                bootstrap.git(
                    OCE,
                    "show",
                    bootstrap.CHART
                    + ":deploy/examples/argocd/"
                    + str(path.relative_to(ROOT / "applications")),
                ),
            )
        helper = bootstrap.git(
            OCE, "show", bootstrap.CHART + ":docs/snippets/openshell-quickstart/request.mts"
        )
        self.assertEqual(sha256(helper).hexdigest(), bootstrap.REQUEST_SHA256)
        config = handoff()
        template = config["applications"]["occ/application"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs(OCE, config, root)
            for name in ("admin-password", "admin-service-key"):
                bootstrap.write(root / name, os.urandom(32).hex().encode())
            k = Mock()
            k.get.return_value = {
                "metadata": {"uid": "external", "resourceVersion": "1"},
                "data": {
                    key: "fixture" for key in ("application-url", "migration-url", "ca.pem", "secret", "occ")
                },
            }
            k.create.return_value = {"metadata": {"uid": "new"}}
            state = {"secrets": {}}
            bootstrap.prepare(k, config, state, root, root, root)
            first = k.create.call_args.args[0]
            k.get.return_value = {**first, "metadata": {**first["metadata"], "uid": "new"}}
            installation = bootstrap.installation_file(k, state["bootstrap"], "")
            installation["drivers"]["compute"]["configuration"]["network"]["gatewayTrustedProxyCidrs"] = [
                "10.0.1.7/32"
            ]
            values = json.loads(bootstrap.site_values(root, state, "bootstrap"))
            bootstrap.stage(k, state, root, values, installation, ID)
            for phase, identity, workers in (("bootstrap", "", 0), ("verify", ID, 1)):
                site = root / f"{phase}-values.yaml"
                values = json.loads(bootstrap.site_values(root, state, phase))
                app = bootstrap.application(template, values, "a" * 40, identity)
                docs = render(OCE, app, site)
                self.assertEqual(docs, render(OCE, app, site, "1.35.0"))
                proxy = bootstrap.one((d for d in docs if d["kind"] == "EnvoyProxy"), "EnvoyProxy")
                provider = proxy["spec"]["provider"]["kubernetes"]
                self.assertEqual(provider["envoyService"]["name"], "occ-gateway-362888b35fce")
                self.assertEqual(provider["envoyDeployment"]["container"]["image"], config["envoy_image"])
                job = bootstrap.one((d for d in docs if d["kind"] == "Job"), "chart Job")
                self.assertEqual(job["metadata"]["name"], "oce-" + phase)
                annotations = job["metadata"]["annotations"]
                self.assertNotIn("helm.sh/hook", annotations)
                self.assertEqual(annotations.get("argocd.argoproj.io/hook"), "Sync" if identity else None)
                # Add only the API-assigned fields the post-sync checks consume.
                job["metadata"]["uid"] = "job"
                job["status"] = {"conditions": [{"type": "Complete", "status": "True"}]}
                self.assertEqual(bootstrap.validate_job(job, identity), "job")
                if identity:
                    with self.assertRaises(bootstrap.Stop):
                        bootstrap.validate_job(job, ID.replace("1111", "9999"))
                deployments = {d["metadata"]["name"]: d for d in docs if d["kind"] == "Deployment"}
                self.assertEqual(deployments["openclaw-enterprise-worker"]["spec"]["replicas"], workers)
                self.assertEqual(deployments["openclaw-enterprise-api"]["spec"]["replicas"], 1)
                for deployment in deployments.values():
                    deployment["metadata"]["uid"] = "deployment"
                k.get.side_effect = lambda ns, kind, name: deployments[name]
                bootstrap.verify_workloads(k, config, state[phase], bool(identity))
                changed = deepcopy(state[phase])
                changed["checksum"] = "0" * 64
                with self.assertRaises(bootstrap.Stop):
                    bootstrap.verify_workloads(k, config, changed, bool(identity))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument(
        "--controllers", action="store_true", help="Also download and render the platform charts"
    )
    args = parser.parse_args()
    OCE = args.checkout.resolve()
    ADDONS = args.controllers
    unittest.main(argv=["check_chart"])
