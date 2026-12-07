#!/usr/bin/env python3
"""Render strict-mode IPv4 NetworkPolicies for EKS platform controllers."""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from eks_kubeconfig import parse_tunnel_port, require_kuberc_opt_out, verify_eks_view

PRIVATE_VPC_RANGES = tuple(
    ipaddress.IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
PUBLIC_HTTPS_EXCEPT = [
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",
    "100.64.0.0/10",
]
DNS = [{"protocol": protocol, "port": 53} for protocol in ("UDP", "TCP")]
HTTPS = [{"protocol": "TCP", "port": 443}]


def tcp_ports(*ports):
    return [{"protocol": "TCP", "port": port} for port in ports]


def host_cidrs(values):
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        raise ValueError("Expected a list of IPv4 addresses.")
    cidrs = set()
    for value in values:
        network = ipaddress.IPv4Network(value)
        peer = network.network_address
        if network.prefixlen != 32 or not any(peer in block for block in PRIVATE_VPC_RANGES):
            raise ValueError("Use exact private IPv4 host addresses (/32).")
        cidrs.add(network)
    if not cidrs:
        raise ValueError("Every address list needs at least one peer.")
    return [{"ipBlock": {"cidr": str(peer)}} for peer in sorted(cidrs)]


def explicit_ipv4_cidrs(values):
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        raise ValueError("Expected a list of IPv4 CIDRs.")
    cidrs = set()
    for value in values:
        network = ipaddress.IPv4Network(value, strict=True)
        if network.prefixlen == 0:
            raise ValueError("Explicit Git egress CIDRs cannot use 0.0.0.0/0.")
        if network.is_loopback or network.is_link_local or network.is_multicast or network.is_unspecified:
            raise ValueError("Git egress CIDRs cannot target loopback, link-local, multicast, or unspecified ranges.")
        cidrs.add(network)
    if not cidrs:
        raise ValueError("Explicit Git egress CIDRs need at least one CIDR.")
    return [{"ipBlock": {"cidr": str(cidr)}} for cidr in sorted(cidrs)]


def parse_csv_args(values):
    items = []
    for raw in values:
        parts = [part.strip() for part in raw.split(",")]
        if any(not part for part in parts):
            raise ValueError("Address lists cannot contain empty entries.")
        items.extend(parts)
    return items


def pod_peer(labels, *, expressions=None):
    selector = {"matchLabels": labels}
    if expressions:
        selector["matchExpressions"] = expressions
    return {"podSelector": selector}


def policy(namespace, name, selector, egress, ingress=None):
    spec = {"podSelector": selector}
    if ingress is None:
        spec["policyTypes"] = ["Egress"]
        spec["egress"] = egress
    else:
        spec["policyTypes"] = ["Ingress", "Egress"]
        spec["ingress"] = ingress
        spec["egress"] = egress
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": name, "namespace": namespace},
        "spec": spec,
    }


def read_json(*command):
    # Subprocess errors can contain kubeconfig or credential diagnostics.
    try:
        result = subprocess.run(
            command, check=True, capture_output=True, timeout=30,
            env={**os.environ, "AWS_IGNORE_CONFIGURED_ENDPOINT_URLS": "true"},
        )
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ValueError(f"Could not read JSON from {' '.join(command[:2])}.") from None


def platform_inputs(args):
    require_kuberc_opt_out()
    network = read_json("terraform", "output", "-json", "system_network")
    inventory = json.loads(args.inventory.read_text())
    if (
        inventory["context"] != args.context
        or inventory["eks"]["clusterArn"] != network["cluster_arn"]
    ):
        raise ValueError("The API address inventory must match the applied EKS cluster and context.")

    kube = ("kubectl", "--kubeconfig", str(args.kubeconfig), "--context", args.context,
            "--request-timeout=15s")
    config = read_json(*kube, "config", "view", "--minify", "--raw", "-o", "json")
    verify_eks_view(
        config, args.context, network["cluster_arn"], network["endpoint"], network["ca_data"],
        tunnel_port=args.tunnel_port,
    )
    # Pin the inspected view so a subsequent read cannot load a changed exec plugin or server.
    with tempfile.TemporaryDirectory(prefix="oce-platform-policies-") as directory:
        staged = Path(directory) / "kubeconfig"
        staged.write_text(json.dumps(config) + "\n")
        staged.chmod(0o600)
        kube = ("kubectl", "--kubeconfig", str(staged), "--context", args.context,
                "--request-timeout=15s")
        dns = read_json(*kube, "-n", "kube-system", "get", "service", "kube-dns", "-o", "json")["spec"]
    ports = {(port["protocol"], port["port"]) for port in dns["ports"]}
    if dns["selector"] != {"k8s-app": "kube-dns"} or not {("TCP", 53), ("UDP", 53)} <= ports:
        raise ValueError("The kube-dns Service must select the managed CoreDNS Pods on port 53.")
    return network, inventory["apiCidrs"], inventory["eks"]["webhookCidrs"], dns["clusterIP"]


def render_policies(api_peers, webhook_peers, dns_ip, sts_peers, sm_peers, git_peers):
    dns_vip_peers = host_cidrs([dns_ip])
    api_rule = {"to": api_peers, "ports": HTTPS}
    dns_rule = {
        "to": [
            {
                "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
                "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
            },
            *dns_vip_peers,
        ],
        "ports": DNS,
    }
    eso_aws_rule = {"to": sts_peers + sm_peers, "ports": HTTPS}
    git_https_rule = {"to": git_peers, "ports": HTTPS}

    envoy_gateway_labels = {"app.kubernetes.io/name": "gateway-helm"}
    envoy_proxy_labels = {
        "app.kubernetes.io/component": "proxy",
        "app.kubernetes.io/managed-by": "envoy-gateway",
        "app.kubernetes.io/name": "envoy",
    }

    argocd_repo_peer = pod_peer({"app.kubernetes.io/name": "argocd-repo-server"})
    argocd_redis_peer = pod_peer({"app.kubernetes.io/name": "argocd-redis"})
    argocd_repo_clients = [
        pod_peer({"app.kubernetes.io/name": name})
        for name in (
            "argocd-application-controller",
            "argocd-server",
            "argocd-applicationset-controller",
        )
    ]
    argocd_redis_clients = [*argocd_repo_clients, argocd_repo_peer]
    argocd_repo_egress = {"to": [argocd_repo_peer], "ports": tcp_ports(8081)}
    argocd_redis_egress = {"to": [argocd_redis_peer], "ports": tcp_ports(6379)}

    openshell_gateway_labels = {
        "app.kubernetes.io/name": "openshell",
        "app.kubernetes.io/instance": "openshell-gateway",
    }
    openshell_certgen_labels = {
        "app.kubernetes.io/name": "openshell-certgen",
        "app.kubernetes.io/instance": "openshell-gateway",
    }
    occ_workload_selector = {
        "matchLabels": {
            "app.kubernetes.io/name": "openclaw-enterprise",
            "app.kubernetes.io/instance": "oce",
        },
        "matchExpressions": [
            {"key": "app.kubernetes.io/component", "operator": "In", "values": ["api", "worker"]},
        ],
    }

    return [
        # 1. cert-manager
        policy(
            "cert-manager",
            "oce-platform-cert-manager-controller",
            {"matchLabels": {"app.kubernetes.io/name": "cert-manager", "app.kubernetes.io/component": "controller"}},
            [api_rule, dns_rule],
            [],
        ),
        policy(
            "cert-manager",
            "oce-platform-cert-manager-cainjector",
            {"matchLabels": {"app.kubernetes.io/name": "cainjector", "app.kubernetes.io/component": "cainjector"}},
            [api_rule, dns_rule],
            [],
        ),
        policy(
            "cert-manager",
            "oce-platform-cert-manager-webhook",
            {"matchLabels": {"app.kubernetes.io/name": "webhook", "app.kubernetes.io/component": "webhook"}},
            [api_rule, dns_rule],
            [{"from": webhook_peers, "ports": tcp_ports(10250)}],
        ),
        # 2. envoy-gateway-system
        policy(
            "envoy-gateway-system",
            "oce-platform-envoy-gateway",
            {"matchLabels": envoy_gateway_labels},
            [
                api_rule,
                dns_rule,
                {"to": [pod_peer(envoy_proxy_labels)], "ports": tcp_ports(8081, 19001)},
            ],
            [
                {"from": webhook_peers, "ports": tcp_ports(9443)},
                {"from": [pod_peer(envoy_proxy_labels)], "ports": tcp_ports(18000, 8081, 19001)},
            ],
        ),
        policy(
            "envoy-gateway-system",
            "oce-platform-envoy-proxy-control",
            {"matchLabels": envoy_proxy_labels},
            [
                dns_rule,
                {"to": [pod_peer(envoy_gateway_labels)], "ports": tcp_ports(18000, 8081, 19001)},
            ],
            [
                {"from": [pod_peer(envoy_gateway_labels)], "ports": tcp_ports(8081, 19001)},
            ],
        ),
        # 3. external-secrets
        policy(
            "external-secrets",
            "oce-platform-external-secrets",
            {"matchLabels": {"app.kubernetes.io/name": "external-secrets"}},
            [api_rule, dns_rule, eso_aws_rule],
            [],
        ),
        policy(
            "external-secrets",
            "oce-platform-external-secrets-webhook",
            {"matchLabels": {"app.kubernetes.io/name": "external-secrets-webhook"}},
            [api_rule, dns_rule],
            [{"from": webhook_peers, "ports": tcp_ports(10250)}],
        ),
        policy(
            "external-secrets",
            "oce-platform-external-secrets-cert-controller",
            {"matchLabels": {"app.kubernetes.io/name": "external-secrets-cert-controller"}},
            [api_rule, dns_rule],
            [],
        ),
        # 4. argocd
        policy(
            "argocd",
            "oce-platform-argocd-dns",
            {},
            [dns_rule],
        ),
        policy(
            "argocd",
            "oce-platform-argocd-application-controller",
            {"matchLabels": {"app.kubernetes.io/name": "argocd-application-controller"}},
            [api_rule, dns_rule, argocd_repo_egress, argocd_redis_egress],
            [],
        ),
        policy(
            "argocd",
            "oce-platform-argocd-server",
            {"matchLabels": {"app.kubernetes.io/name": "argocd-server"}},
            [api_rule, dns_rule, argocd_repo_egress, argocd_redis_egress],
            [],
        ),
        policy(
            "argocd",
            "oce-platform-argocd-applicationset-controller",
            {"matchLabels": {"app.kubernetes.io/name": "argocd-applicationset-controller"}},
            [api_rule, dns_rule, argocd_repo_egress, argocd_redis_egress],
            [],
        ),
        policy(
            "argocd",
            "oce-platform-argocd-repo-server",
            {"matchLabels": {"app.kubernetes.io/name": "argocd-repo-server"}},
            [dns_rule, argocd_redis_egress, git_https_rule],
            [{"from": argocd_repo_clients, "ports": tcp_ports(8081)}],
        ),
        policy(
            "argocd",
            "oce-platform-argocd-redis",
            {"matchLabels": {"app.kubernetes.io/name": "argocd-redis"}},
            [dns_rule],
            [{"from": argocd_redis_clients, "ports": tcp_ports(6379)}],
        ),
        # 5. agent-sandbox-system
        policy(
            "agent-sandbox-system",
            "oce-platform-agent-sandbox",
            {"matchLabels": {"app.kubernetes.io/name": "agent-sandbox", "app.kubernetes.io/instance": "agent-sandbox"}},
            [api_rule, dns_rule],
            [{"from": webhook_peers, "ports": tcp_ports(9443)}],
        ),
        # 6. oce-system
        policy(
            "oce-system",
            "oce-platform-openshell-gateway",
            {"matchLabels": openshell_gateway_labels},
            [
                api_rule,
                dns_rule,
                {"to": [pod_peer(openshell_gateway_labels)], "ports": tcp_ports(8080)},
            ],
            [
                {
                    "from": [
                        pod_peer(openshell_gateway_labels),
                        {"podSelector": occ_workload_selector},
                    ],
                    "ports": tcp_ports(8080),
                },
            ],
        ),
        policy(
            "oce-system",
            "oce-platform-openshell-certgen",
            {"matchLabels": openshell_certgen_labels},
            [api_rule, dns_rule],
            [],
        ),
        policy(
            "oce-system",
            "oce-initialization-dns-vip",
            {
                "matchLabels": {
                    "app.kubernetes.io/name": "openclaw-enterprise",
                    "app.kubernetes.io/instance": "oce",
                    "app.kubernetes.io/component": "initialization",
                }
            },
            [{"to": dns_vip_peers, "ports": DNS}],
        ),
        policy(
            "oce-system",
            "oce-platform-occ-openshell-egress",
            occ_workload_selector,
            [{"to": [pod_peer(openshell_gateway_labels)], "ports": tcp_ports(8080)}],
        ),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", required=True, type=Path, help="Fresh OCE EKS address inventory JSON file")
    parser.add_argument("--kubeconfig", required=True, type=Path, help="Private kubeconfig from prepare-kubeconfig")
    parser.add_argument("--context", required=True, help="Context printed by prepare-kubeconfig")
    parser.add_argument("--tunnel-port", type=parse_tunnel_port, metavar="PORT", help="Use the explicitly selected IPv4 loopback tunnel")
    parser.add_argument(
        "--secretsmanager-cidrs",
        action="append",
        metavar="CIDR[,CIDR...]",
        help="Private IPv4 /32 Secrets Manager VPC endpoint addresses (defaults to system_network.secretsmanager_endpoint_ipv4 when present)",
    )
    parser.add_argument(
        "--git-egress-cidrs",
        action="append",
        metavar="CIDR[,CIDR...]",
        help="Explicit IPv4 CIDRs for argocd-repo-server HTTPS TCP 443 egress (defaults to public-only 0.0.0.0/0 excluding private ranges)",
    )
    args = parser.parse_args()

    try:
        network, api, webhook, dns_ip = platform_inputs(args)
        api_peers = host_cidrs(api)
        webhook_peers = host_cidrs(webhook)
        sts_peers = host_cidrs(network["sts_endpoint_ipv4"])
        if len(sts_peers) != 2:
            raise ValueError("Applied state must have two distinct IPv4 interfaces for regional STS.")

        if args.secretsmanager_cidrs is not None:
            sm_peers = host_cidrs(parse_csv_args(args.secretsmanager_cidrs))
            if any(peer in sts_peers for peer in sm_peers):
                raise ValueError("Secrets Manager endpoints must be distinct from regional STS endpoints.")
        elif "secretsmanager_endpoint_ipv4" in network and network["secretsmanager_endpoint_ipv4"] is not None:
            sm_peers = host_cidrs(network["secretsmanager_endpoint_ipv4"])
            if len(sm_peers) != 2 or any(peer in sts_peers for peer in sm_peers):
                raise ValueError("Applied state must have two distinct IPv4 interfaces for Secrets Manager.")
        else:
            sm_peers = []

        if args.git_egress_cidrs is not None:
            git_peers = explicit_ipv4_cidrs(parse_csv_args(args.git_egress_cidrs))
        else:
            git_peers = [{"ipBlock": {"cidr": "0.0.0.0/0", "except": list(PUBLIC_HTTPS_EXCEPT)}}]

        policies = render_policies(api_peers, webhook_peers, dns_ip, sts_peers, sm_peers, git_peers)
    except ValueError as error:
        parser.error(str(error))
    except (OSError, KeyError, TypeError, IndexError):
        parser.error("Incomplete Terraform output, API inventory, kubeconfig, or kube-dns Service.")

    print(json.dumps({"apiVersion": "v1", "kind": "List", "items": policies}, indent=2))


if __name__ == "__main__":
    main()
