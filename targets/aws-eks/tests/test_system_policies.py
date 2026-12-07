import json
from pathlib import Path
import unittest

from policy_fixture import ARN, PolicyTestCase


def ip_ports(policy):
    return {
        (peer["ipBlock"]["cidr"], port["protocol"], port["port"])
        for rule in policy["egress"]
        for peer in rule["to"]
        if "ipBlock" in peer
        for port in rule["ports"]
    }


class SystemPolicyTest(PolicyTestCase):
    example = Path(__file__).resolve().parents[1] / "examples" / "system-policies.py"

    def test_rendered_policies_scope_aws_access_to_the_controller(self):
        result = self.render()
        self.assertEqual(result.returncode, 0, result.stderr)
        policies = json.loads(result.stdout)["items"]
        self.assertEqual({policy["metadata"]["namespace"] for policy in policies}, {"kube-system"})
        dns, controller, node = (policy["spec"] for policy in policies)
        self.assertEqual(
            [policy["podSelector"]["matchLabels"] for policy in (dns, controller, node)],
            [{"k8s-app": "kube-dns"}, {"app": "ebs-csi-controller"}, {"app": "ebs-csi-node"}],
        )
        self.assertEqual(dns["ingress"], [{
            "from": [{"namespaceSelector": {}}],
            "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}],
        }])
        api = {("172.20.0.1/32", "TCP", 443), ("10.42.16.10/32", "TCP", 443)}
        resolvers = {(ip + "/32", protocol, 53) for ip in ["10.42.0.2", "169.254.169.253"] for protocol in ("TCP", "UDP")}
        cluster_dns = {("172.20.0.10/32", protocol, 53) for protocol in ("TCP", "UDP")}
        aws = {("10.42.255." + ip + "/32", "TCP", 443) for ip in ("229", "245", "230", "246")}
        self.assertEqual(ip_ports(dns), api | resolvers)
        self.assertEqual(ip_ports(controller), api | cluster_dns | aws)
        self.assertEqual(ip_ports(node), api | cluster_dns)
        self.assertEqual(controller["ingress"], [])
        self.assertEqual(node["ingress"], [])

    def test_rejects_inventory_from_another_cluster_before_kubernetes_read(self):
        self.inventory["eks"]["clusterArn"] = ARN.replace("123456789012", "111111111111")
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["network"])

    def test_rejects_kubeconfig_with_another_ca_before_live_dns_read(self):
        self.connection["certificate-authority-data"] = "Y2hhbmdlZA=="
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["network", "config"])

    def test_accepts_the_explicitly_selected_tunnel_for_the_pinned_dns_read(self):
        self.connection.update({
            "server": "https://127.0.0.1:18444",
            "tls-server-name": "example.eks.us-east-2.amazonaws.com",
        })
        result = self.render("--tunnel-port", "18444")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(json.loads(result.stdout)["items"]), 3)
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["network", "config", "dns"])

    def test_refuses_tunnel_without_the_explicit_port_before_live_dns_read(self):
        self.connection.update({
            "server": "https://127.0.0.1:18444",
            "tls-server-name": "example.eks.us-east-2.amazonaws.com",
        })
        result = self.render()

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["network", "config"])

    def test_refuses_tunnel_with_changed_transport_before_live_dns_read(self):
        expected = {
            "server": "https://127.0.0.1:18444",
            "tls-server-name": "example.eks.us-east-2.amazonaws.com",
            "certificate-authority-data": "Y2E=",
        }
        for change in (
            {"server": "https://127.0.0.1:18445"},
            {"server": "http://127.0.0.1:18444"},
            {"server": "https://10.42.1.10:18444"},
            {"tls-server-name": "wrong.example.com"},
            {"certificate-authority-data": "Y2hhbmdlZA=="},
            {"proxy-url": "http://proxy.example.invalid"},
            {"insecure-skip-tls-verify": True},
        ):
            with self.subTest(change=change):
                self.connection = {**expected, **change}
                result = self.render("--tunnel-port", "18444")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertEqual((self.root / "calls").read_text().splitlines(), ["network", "config"])

    def test_refuses_credentials_without_explicit_preference_opt_out(self):
        result = self.render(opt_out=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("credential owner", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertFalse((self.root / "calls").exists())

    def test_refuses_non_aws_plugin_before_live_dns_read(self):
        result = self.render(token_command="other-plugin")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stock AWS token command", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["network", "config"])

    def test_bad_or_broad_peer_produces_no_manifest(self):
        for target, key, invalid in (
            (self.inventory, "apiCidrs", []),
            (self.inventory, "apiCidrs", ["10.42.0.0/16"]),
            (self.network, "resolver_ipv4", ["169.254.169.254"]),
            (self.network, "ec2_endpoint_ipv4", ["1.1.1.1"]),
            (self.network, "sts_endpoint_ipv4", ["2001:db8::10"]),
            (self.network, "sts_endpoint_ipv4", ["10.42.255.230"]),
        ):
            with self.subTest(key=key, invalid=invalid):
                old, target[key] = target[key], invalid
                try:
                    result = self.render()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")
                finally:
                    target[key] = old


if __name__ == "__main__":
    unittest.main()
