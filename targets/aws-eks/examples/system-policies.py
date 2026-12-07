#!/usr/bin/env python3
"""Render IPv4 NetworkPolicies for managed EKS DNS and EBS CSI."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from eks_network import DNS, HTTPS, add_cluster_arguments, host_cidrs, policy_inputs


def policy(name, labels, egress, ingress):
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": f"oce-system-{name}", "namespace": "kube-system"},
        "spec": {
            "podSelector": {"matchLabels": labels},
            "policyTypes": ["Ingress", "Egress"],
            "ingress": ingress,
            "egress": egress,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_cluster_arguments(parser)
    args = parser.parse_args()

    try:
        network, inventory, dns_ip = policy_inputs(args)
        api_rule = {"to": host_cidrs(inventory["apiCidrs"]), "ports": HTTPS}
        dns_rule = {
            "to": [
                {"podSelector": {"matchLabels": {"k8s-app": "kube-dns"}}},
                *host_cidrs([dns_ip]),
            ],
            "ports": DNS,
        }
        resolver_rule = {"to": host_cidrs(network["resolver_ipv4"], amazon_resolver=True), "ports": DNS}
        ec2_peers = host_cidrs(network["ec2_endpoint_ipv4"])
        sts_peers = host_cidrs(network["sts_endpoint_ipv4"])
        if len(ec2_peers) != 2 or len(sts_peers) != 2 or any(peer in ec2_peers for peer in sts_peers):
            raise ValueError("Applied state must have two distinct IPv4 interfaces for each AWS service.")
        aws_rule = {"to": ec2_peers + sts_peers, "ports": HTTPS}
    except ValueError as error:
        parser.error(str(error))
    except (OSError, KeyError, TypeError, IndexError):
        parser.error("Incomplete Terraform output, API inventory, kubeconfig, or kube-dns Service.")

    policies = [
        policy(
            "coredns",
            {"k8s-app": "kube-dns"},
            [api_rule, resolver_rule],
            [{"from": [{"namespaceSelector": {}}], "ports": DNS}],
        ),
        policy("ebs-controller", {"app": "ebs-csi-controller"}, [api_rule, dns_rule, aws_rule], []),
        policy("ebs-node", {"app": "ebs-csi-node"}, [api_rule, dns_rule], []),
    ]
    print(json.dumps({"apiVersion": "v1", "kind": "List", "items": policies}, indent=2))


if __name__ == "__main__":
    main()
