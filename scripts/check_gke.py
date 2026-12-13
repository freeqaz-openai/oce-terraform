#!/usr/bin/env python3
"""Check the private GKE kubeconfig against oce_cluster JSON on stdin."""

import argparse
from contextlib import contextmanager
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

PD_DRIVER = "pd.csi.storage.gke.io"


def read_json(command, phase):
    # Neither provider errors nor a raw kubeconfig belong in operator logs.
    try:
        result = subprocess.run(
            command, check=True, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=60,
        )
        document = json.loads(result.stdout)
        if isinstance(document, dict):
            return document
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        pass
    raise SystemExit(f"Could not read {phase}. Check gcloud, kubectl, the GKE plugin, route and operator permissions.")


def kubectl(kube, *args):
    return read_json([*kube, *args, "-o", "json"], " ".join(args))


def supported(version):
    match = re.fullmatch(r"v1[.](\d+)[.]\d+(?:-gke[.]\d+)?", str(version))
    return match is not None and int(match[1]) >= 35


def check_cluster(cluster):
    try:
        project, zone, name, ca = (cluster[key] for key in (
            "project_id", "location", "name", "certificate_authority_data",
        ))
        address = str(IPv4Address(cluster["private_endpoint"]))
        if (
            cluster["private_endpoint"] != address or not isinstance(ca, str) or not ca
            or not all(re.fullmatch(r"[a-z][a-z0-9-]+", v) for v in (project, zone, name))
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise SystemExit("Use oce_cluster with the applied GKE project, zone, name, private endpoint and public CA.") from None

    live = read_json([
        "gcloud", "container", "clusters", "describe", name, "--project", project, "--zone", zone,
        "--format=json(name,location,status,controlPlaneEndpointsConfig,"
        "masterAuth.clusterCaCertificate,networkConfig.datapathProvider,addonsConfig.gcePersistentDiskCsiDriverConfig)",
    ], "the selected GKE cluster")
    access = live.get("controlPlaneEndpointsConfig") or {}
    endpoints = access.get("ipEndpointsConfig") or {}
    if (
        live.get("name") != name or live.get("location") != zone or live.get("status") != "RUNNING"
        or endpoints.get("enabled") is not True or endpoints.get("privateEndpoint") != address
        or endpoints.get("enablePublicEndpoint") or (access.get("dnsEndpointConfig") or {}).get("allowExternalTraffic")
        or (live.get("masterAuth") or {}).get("clusterCaCertificate") != ca
    ):
        raise SystemExit("The running private GKE cluster must match Terraform's zone, name, endpoint and CA. Refresh the handoff.")
    if (
        (live.get("networkConfig") or {}).get("datapathProvider") != "ADVANCED_DATAPATH"
        or not (live.get("addonsConfig") or {}).get("gcePersistentDiskCsiDriverConfig", {}).get("enabled")
    ):
        raise SystemExit("Enable GKE Dataplane V2 and the Compute Engine Persistent Disk CSI driver.")

    return f"gke_{project}_{zone}_{name}", address, ca


def checked_config(kubeconfig, context, address, ca):
    kube = ["kubectl", "--kubeconfig", str(kubeconfig.resolve()), "--request-timeout=15s"]
    config = kubectl(kube, "config", "view", "--raw")
    try:
        [selected] = config["contexts"]
        [server] = config["clusters"]
        [user] = config["users"]
        connection = server["cluster"]
        auth = user["user"]
        plugin = auth["exec"]
        matches = (
            config["current-context"] == selected["name"] == context
            and selected["context"]["cluster"] == server["name"] == context
            and selected["context"]["user"] == user["name"] == context
            and connection["server"] == f"https://{address}"
            and connection["certificate-authority-data"] == ca
            and set(connection) <= {"server", "certificate-authority-data", "extensions"}
            and set(auth) == {"exec"}
            and plugin["command"] == "gke-gcloud-auth-plugin"
            and plugin["apiVersion"] in ("client.authentication.k8s.io/v1beta1", "client.authentication.k8s.io/v1")
            and not plugin.get("env")
            and (plugin.get("args") or []) in ([], ["--use_application_default_credentials"])
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        matches = False
    if not matches:
        raise SystemExit("Expected a fresh gcloud GKE context, private endpoint, public CA and auth plugin matching Terraform.")

    return config


@contextmanager
def verify(cluster, kubeconfig):
    if os.environ.get("KUBECTL_KUBERC") != "false":
        raise SystemExit("If your credential policy permits kubectl without preferences, export KUBECTL_KUBERC=false first.")
    context, address, ca = check_cluster(cluster)
    config = checked_config(kubeconfig, context, address, ca)
    # All authenticated reads use the exact view we inspected, even if gcloud
    # subsequently updates the operator's file or changes its current context.
    with tempfile.TemporaryDirectory(prefix="oce-gke-") as directory:
        checked = Path(directory) / "kubeconfig"
        checked.write_text(json.dumps(config), encoding="utf-8")
        kube = ["kubectl", "--kubeconfig", str(checked), "--context", context, "--request-timeout=15s"]
        if not supported(kubectl(kube, "version").get("serverVersion", {}).get("gitVersion")):
            raise SystemExit("OCE needs a GKE API server running Kubernetes 1.35 or newer.")
        yield context, kube, address


def schedulable(node, selector):
    metadata = node.get("metadata", {})
    labels = metadata.get("labels", {})
    spec = node.get("spec", {})
    status = node.get("status", {})
    return (
        all(labels.get(key) == value for key, value in selector.items())
        and not metadata.get("deletionTimestamp")
        and not spec.get("unschedulable")
        and not any(t.get("effect") in ("NoSchedule", "NoExecute") for t in spec.get("taints") or [])
        and any(c.get("type") == "Ready" and c.get("status") == "True" for c in status.get("conditions") or [])
    )


def compatible(node, pool, zone, drivers):
    metadata = node["metadata"]
    labels = metadata["labels"]
    return (
        labels.get("cloud.google.com/gke-nodepool") == pool
        and labels.get("topology.kubernetes.io/zone") == zone
        and labels.get("kubernetes.io/os") == "linux"
        and labels.get("kubernetes.io/arch") == "amd64"
        and metadata.get("name") in drivers
        and supported(node["status"].get("nodeInfo", {}).get("kubeletVersion"))
    )


def matches_topology(term, labels):
    expressions = term.get("matchLabelExpressions")
    return bool(expressions) and all(labels.get(expr["key"]) in expr["values"] for expr in expressions)


def allows_placement(storage, eligible_labels):
    terms = storage.get("allowedTopologies")
    return not terms or any(matches_topology(term, labels) for labels in eligible_labels for term in terms)


def check_storage(classes, gateway, eligible_labels):
    defaults = []
    selected = None
    for storage in classes:
        metadata = storage.get("metadata", {})
        if metadata.get("name") == gateway:
            selected = storage
        annotations = metadata.get("annotations") or {}
        if any(annotations.get(key) == "true" for key in (
            "storageclass.kubernetes.io/is-default-class", "storageclass.beta.kubernetes.io/is-default-class",
        )):
            defaults.append(storage)
    if len(defaults) != 1:
        raise SystemExit("Review the cluster StorageClasses and select exactly one default for dedicated Agent claims.")
    for path, storage in (("runtime.gatewayNodeSelector", selected), ("runtime.nodeSelector", defaults[0])):
        if (
            not storage or storage.get("provisioner") != PD_DRIVER
            or storage.get("volumeBindingMode") != "WaitForFirstConsumer"
        ):
            raise SystemExit("The Gateway and default StorageClasses must exist and use GCE PD CSI with WaitForFirstConsumer.")
        if not allows_placement(storage, eligible_labels[path]):
            raise SystemExit(f"StorageClass allowedTopologies exclude all eligible nodes for {path}.")
    if selected.get("reclaimPolicy") != "Retain" or selected.get("parameters", {}).get("type") != "pd-balanced":
        raise SystemExit("The Gateway StorageClass must retain pd-balanced disks. Review examples/storage-class.yaml.")
    if not allows_placement(selected, eligible_labels["runtime.nodeSelector"]):
        print(
            "Warning for the embedded OpenClaw Gateway. The class in runtime.gatewayStorageClassName "
            "excludes all eligible Agent nodes. Before using embedded mode, ensure its allowedTopologies "
            "match at least one eligible node for runtime.nodeSelector. Dedicated Codex can proceed.",
            file=sys.stderr,
        )
    if defaults[0].get("reclaimPolicy") != "Retain":
        print("Warning: deleting a default-class Agent claim can delete its disk. Review retention.", file=sys.stderr)


def prepare(site, cluster, kubeconfig):
    with verify(cluster, kubeconfig) as (_, kube, address):
        control = site["controlPlane"]
        cidrs = [f"{address}/32"]
        if control.get("clusterCidrs", cidrs) != cidrs or control.get("clusterPort", 443) != 443:
            raise SystemExit("Site controlPlane.clusterCidrs or clusterPort conflicts with the private GKE API on TCP 443.")
        check_placement(site, cluster["location"], kube)
        control["clusterCidrs"] = cidrs


def check_placement(site, zone, kube):
    control = site["controlPlane"]
    runtime = site["runtime"]
    nodes = kubectl(kube, "get", "nodes").get("items", [])
    drivers = {
        item["metadata"]["name"] for item in kubectl(kube, "get", "csinodes").get("items", [])
        if any(driver.get("name") == PD_DRIVER for driver in item.get("spec", {}).get("drivers") or [])
    }
    eligible_labels = {}
    for path, selector, pool in (
        ("controlPlane.nodeSelector", control["nodeSelector"], "control"),
        ("runtime.gatewayNodeSelector", runtime["gatewayNodeSelector"], "control"),
        ("runtime.nodeSelector", runtime["nodeSelector"], "agents"),
    ):
        candidates = [node for node in nodes if schedulable(node, selector)]
        if not candidates:
            raise SystemExit(f"No eligible GKE node for {path}. Check labels, readiness, cordons and taints.")
        if not all(compatible(node, pool, zone, drivers) for node in candidates):
            raise SystemExit(
                f"{path} can select an incompatible GKE node. Check pool, zone, Linux amd64, "
                "kubelet 1.35+ and PD CSI registration on every match."
            )
        eligible_labels[path] = [node["metadata"]["labels"] for node in candidates]
    classes = kubectl(kube, "get", "storageclasses").get("items", [])
    check_storage(classes, runtime["gatewayStorageClassName"], eligible_labels)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kubeconfig", type=Path, help="New private gcloud --internal-ip kubeconfig")
    args = parser.parse_args()
    try:
        cluster = json.load(sys.stdin.buffer)
    except (ValueError, RecursionError):
        raise SystemExit("Pipe terraform output -json oce_cluster into this command.") from None
    with verify(cluster, args.kubeconfig) as (context, _, _):
        print(context)
