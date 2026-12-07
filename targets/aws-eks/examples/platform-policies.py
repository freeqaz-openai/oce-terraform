#!/usr/bin/env python3
"""Render IPv4 policies for the documented EKS platform Helm releases."""

import argparse
import ipaddress
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from eks_network import DNS, HTTPS, add_cluster_arguments, host_cidrs, policy_inputs


def addresses(groups):
    return [value.strip() for group in groups for value in group.split(",")]


def git_peers(groups):
    blocked = [
        ipaddress.IPv4Network(cidr)
        for cidr in (
            "0.0.0.0/8",
            "127.0.0.0/8",
            "169.254.0.0/16",
            "224.0.0.0/3",
        )
    ]
    networks = {ipaddress.IPv4Network(value) for value in addresses(groups)}
    if not networks or any(peer.overlaps(block) for peer in networks for block in blocked):
        raise ValueError("Specify reviewed IPv4 Git destinations without special-use or metadata ranges.")
    return [{"ipBlock": {"cidr": str(peer)}} for peer in sorted(networks)]


def secrets_peers(network, override):
    # The foundation exports [] when the optional endpoint is disabled.
    hosts = network.get("secretsmanager_endpoint_ipv4", []) if override is None else addresses(override)
    if hosts == []:
        return []
    secrets = host_cidrs(hosts)
    sts = host_cidrs(network["sts_endpoint_ipv4"])
    if len(sts) != 2 or any(peer in sts for peer in secrets) or (override is None and len(secrets) != 2):
        raise ValueError("Check the distinct private interfaces for Secrets Manager and regional STS.")
    return sts + secrets


def pods(name, instance=None):
    labels = {"app.kubernetes.io/name": name}
    if instance:
        labels["app.kubernetes.io/instance"] = instance
    return {"podSelector": {"matchLabels": labels}}


def tcp(direction, peers, port):
    return {direction: peers, "ports": [{"protocol": "TCP", "port": port}]}


def policy(namespace, name, peer, egress, ingress=None):
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "oce-platform-" + name, "namespace": namespace},
        "spec": {
            **peer,
            "policyTypes": ["Ingress", "Egress"],
            "ingress": ingress or [],
            "egress": egress,
        },
    }


def render(inventory, dns_ip, git, secrets):
    webhooks = host_cidrs(inventory["eks"]["webhookCidrs"])
    dns_vip = host_cidrs([dns_ip])
    dns = {
        "ports": DNS,
        "to": dns_vip
        + [
            {
                "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
                "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
            }
        ],
    }
    controller = [dns, {"to": host_cidrs(inventory["apiCidrs"]), "ports": HTTPS}]

    for name in ("cert-manager", "cainjector", "startupapicheck", "webhook"):
        ingress = [tcp("from", webhooks, 10250)] if name == "webhook" else []
        yield policy("cert-manager", name, pods(name, "cert-manager"), controller, ingress)

    # The OCE chart owns proxy isolation, including the other side of xDS.
    proxy = {
        "podSelector": {
            "matchLabels": {
                "app.kubernetes.io/name": "envoy",
                "app.kubernetes.io/component": "proxy",
                "app.kubernetes.io/managed-by": "envoy-gateway",
                "gateway.envoyproxy.io/owning-gateway-namespace": "oce-system",
            }
        }
    }
    yield policy(
        "envoy-gateway-system",
        "envoy-gateway",
        pods("gateway-helm", "envoy-gateway"),
        controller,
        [tcp("from", webhooks, 9443), tcp("from", [proxy], 18000)],
    )
    yield policy(
        "envoy-gateway-system", "certgen", {"podSelector": {"matchLabels": {"app": "certgen"}}}, controller
    )

    if secrets:
        for name in ("external-secrets", "external-secrets-webhook", "external-secrets-cert-controller"):
            aws = [{"to": secrets, "ports": HTTPS}] if name == "external-secrets" else []
            ingress = [tcp("from", webhooks, 10250)] if name == "external-secrets-webhook" else []
            yield policy("external-secrets", name, pods(name, "external-secrets"), controller + aws, ingress)

    # Helm chart 10.20.4, single Redis, no Dex or notifications, local cluster.
    repo = pods("argocd-repo-server", "argo-cd")
    redis = pods("argocd-redis", "argo-cd")
    clients = ["argocd-application-controller", "argocd-server", "argocd-applicationset-controller"]
    repo_clients = [pods(name, "argo-cd") for name in clients]
    redis_clients = [pods(name, "argo-cd") for name in ("argocd-application-controller", "argocd-server")] + [
        repo
    ]
    for name, peer in zip(clients, repo_clients):
        routes = [tcp("to", [repo], 8081)]
        if peer in redis_clients:
            routes.append(tcp("to", [redis], 6379))
        yield policy("argocd", name, peer, controller + routes)
    yield policy(
        "argocd",
        "repo-server",
        repo,
        [dns, tcp("to", [redis], 6379), {"to": git, "ports": HTTPS}],
        [tcp("from", repo_clients, 8081)],
    )
    yield policy("argocd", "redis", redis, [dns], [tcp("from", redis_clients, 6379)])
    yield policy("argocd", "redis-secret-init", pods("argocd-redis-secret-init", "argo-cd"), controller)

    yield policy(
        "agent-sandbox-system",
        "agent-sandbox",
        pods("agent-sandbox", "agent-sandbox"),
        controller,
        [tcp("from", webhooks, 9443)],
    )
    gateway = pods("openshell", "openshell-gateway")
    occ = pods("openclaw-enterprise", "oce")
    occ["podSelector"]["matchExpressions"] = [
        {"key": "app.kubernetes.io/component", "operator": "In", "values": ["api", "worker"]},
    ]
    yield policy(
        "oce-system",
        "openshell-gateway",
        gateway,
        controller + [tcp("to", [gateway], 8080)],
        [tcp("from", [gateway, occ], 8080)],
    )
    yield policy(
        "oce-system", "openshell-certgen", pods("openshell-certgen", "openshell-gateway"), controller
    )

    # Supplement the chart's CoreDNS Pod rule. Preserve its ingress ownership.
    init = pods("openclaw-enterprise", "oce")
    init["podSelector"]["matchLabels"]["app.kubernetes.io/component"] = "initialization"
    yield {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "oce-initialization-dns-vip", "namespace": "oce-system"},
        "spec": {**init, "policyTypes": ["Egress"], "egress": [{"to": dns_vip, "ports": DNS}]},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_cluster_arguments(parser)
    parser.add_argument(
        "--git-egress-cidrs",
        required=True,
        action="append",
        metavar="CIDR[,CIDR...]",
        help="Reviewed IPv4 networks for the repository server's Git HTTPS access",
    )
    parser.add_argument(
        "--secretsmanager-cidrs",
        action="append",
        metavar="CIDR[,CIDR...]",
        help="Override the Secrets Manager endpoint with exact private IPv4 hosts",
    )
    args = parser.parse_args()
    try:
        git = git_peers(args.git_egress_cidrs)
        network, inventory, dns_ip = policy_inputs(args)
        secrets = secrets_peers(network, args.secretsmanager_cidrs)
        policies = list(render(inventory, dns_ip, git, secrets))
    except ValueError as error:
        parser.error(str(error))
    except (OSError, KeyError, TypeError, IndexError):
        parser.error("Incomplete Terraform output, EKS inventory, kubeconfig, or kube-dns Service.")
    print(json.dumps({"apiVersion": "v1", "kind": "List", "items": policies}, indent=2))


if __name__ == "__main__":
    main()
