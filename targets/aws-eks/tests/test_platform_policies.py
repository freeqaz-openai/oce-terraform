import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "platform-policies.py"
ARN = "arn:aws:eks:us-east-2:123456789012:cluster/oce-evaluation"
CONTEXT = "oce-oce-evaluation"
ENDPOINT = "https://example.eks.us-east-2.amazonaws.com"

FIXTURE = """
import json
from pathlib import Path
import sys

command = Path(sys.argv[0]).name
args = sys.argv[1:]
if command == "terraform":
    assert args == ["output", "-json", "system_network"]
    source = "network"
else:
    assert args[0] == "--kubeconfig"
    assert args[2:5] == ["--context", "oce-oce-evaluation", "--request-timeout=15s"]
    if args[5:] == ["config", "view", "--minify", "--raw", "-o", "json"]:
        assert args[1] == "config"
        source = "config"
    else:
        assert args[5:] == ["-n", "kube-system", "get", "service", "kube-dns", "-o", "json"]
        staged = Path(args[1])
        assert staged.name == "kubeconfig" and args[1] != "config"
        assert json.loads(staged.read_text()) == json.loads(Path("config.json").read_text())
        assert staged.stat().st_mode & 0o777 == 0o600
        source = "dns"
with Path("calls").open("a") as calls:
    calls.write(source + "\\n")
print(Path(source + ".json").read_text())
"""


def ip_ports(rules, key):
    return {
        (peer["ipBlock"]["cidr"], port["protocol"], port["port"])
        for rule in rules
        for peer in rule[key]
        if "ipBlock" in peer
        for port in rule["ports"]
    }


def by_key(policies):
    indexed = {}
    for item in policies:
        key = (item["metadata"]["namespace"], item["metadata"]["name"])
        assert key not in indexed, f"duplicate policy {key}"
        indexed[key] = item
    return indexed


class PlatformPolicyTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="oce-platform-policy-test-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        for command in ("terraform", "kubectl"):
            fixture = self.root / command
            fixture.write_text(f"#!{sys.executable}\n{FIXTURE}")
            fixture.chmod(0o500)
        self.network = {
            "cluster_arn": ARN,
            "endpoint": ENDPOINT,
            "ca_data": "Y2E=",
            "resolver_ipv4": ["10.42.0.2", "169.254.169.253"],
            "ec2_endpoint_ipv4": ["10.42.255.229", "10.42.255.245"],
            "sts_endpoint_ipv4": ["10.42.255.230", "10.42.255.246"],
            "secretsmanager_endpoint_ipv4": ["10.42.255.231", "10.42.255.247"],
        }
        self.inventory = {
            "context": CONTEXT,
            "eks": {
                "clusterArn": ARN,
                "webhookCidrs": ["10.42.16.20/32", "10.42.17.20/32"],
            },
            "apiCidrs": ["172.20.0.1/32", "10.42.16.10/32"],
        }
        self.connection = {"server": ENDPOINT, "certificate-authority-data": "Y2E="}
        self.dns = {
            "selector": {"k8s-app": "kube-dns"},
            "ports": [{"port": 53, "protocol": protocol} for protocol in ("UDP", "TCP")],
            "clusterIP": "172.20.0.10",
        }

    def render(self, *args, opt_out=True, token_command="aws"):
        config = {
            "current-context": CONTEXT,
            "clusters": [{"name": ARN, "cluster": self.connection}],
            "contexts": [{"name": CONTEXT, "context": {"cluster": ARN, "user": ARN}}],
            "users": [{"name": ARN, "user": {"exec": {
                "apiVersion": "client.authentication.k8s.io/v1beta1",
                "command": token_command,
                "args": ["--region", "us-east-2", "eks", "get-token",
                         "--cluster-name", "oce-evaluation", "--output", "json"],
            }}}],
        }
        fixtures = {
            "network": self.network,
            "inventory": self.inventory,
            "config": config,
            "dns": {"spec": self.dns},
        }
        for name, fixture in fixtures.items():
            (self.root / f"{name}.json").write_text(json.dumps(fixture))
        (self.root / "calls").unlink(missing_ok=True)
        env = {**os.environ, "PATH": f"{self.root}:{os.environ['PATH']}"}
        env.pop("KUBECTL_KUBERC", None)
        if opt_out:
            env["KUBECTL_KUBERC"] = "false"
        return subprocess.run(
            [sys.executable, EXAMPLE, "--inventory", "inventory.json", "--kubeconfig", "config", "--context", CONTEXT, *args],
            cwd=self.root, env=env,
            capture_output=True, check=False, text=True, timeout=10,
        )

    def test_renders_all_six_platform_namespaces_and_exact_rules(self):
        result = self.render()
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = json.loads(result.stdout)
        self.assertEqual(manifest["apiVersion"], "v1")
        self.assertEqual(manifest["kind"], "List")
        policies = manifest["items"]
        self.assertEqual(
            {p["metadata"]["namespace"] for p in policies},
            {
                "cert-manager",
                "envoy-gateway-system",
                "external-secrets",
                "argocd",
                "agent-sandbox-system",
                "oce-system",
            },
        )
        indexed = by_key(policies)

        api = {("172.20.0.1/32", "TCP", 443), ("10.42.16.10/32", "TCP", 443)}
        dns_vip = {("172.20.0.10/32", "UDP", 53), ("172.20.0.10/32", "TCP", 53)}
        webhooks = lambda port: {("10.42.16.20/32", "TCP", port), ("10.42.17.20/32", "TCP", port)}
        sts = {("10.42.255.230/32", "TCP", 443), ("10.42.255.246/32", "TCP", 443)}
        sm = {("10.42.255.231/32", "TCP", 443), ("10.42.255.247/32", "TCP", 443)}
        coredns_peer = {
            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
            "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
        }

        # 1. cert-manager
        for name, labels, expected_ingress in (
            ("oce-platform-cert-manager-controller", {"app.kubernetes.io/name": "cert-manager", "app.kubernetes.io/component": "controller"}, set()),
            ("oce-platform-cert-manager-cainjector", {"app.kubernetes.io/name": "cainjector", "app.kubernetes.io/component": "cainjector"}, set()),
            ("oce-platform-cert-manager-webhook", {"app.kubernetes.io/name": "webhook", "app.kubernetes.io/component": "webhook"}, webhooks(10250)),
        ):
            spec = indexed[("cert-manager", name)]["spec"]
            self.assertEqual(spec["podSelector"], {"matchLabels": labels})
            self.assertEqual(ip_ports(spec["egress"], "to"), api | dns_vip)
            self.assertIn(coredns_peer, spec["egress"][1]["to"])
            self.assertEqual(ip_ports(spec["ingress"], "from"), expected_ingress)

        # 2. envoy-gateway-system
        eg = indexed[("envoy-gateway-system", "oce-platform-envoy-gateway")]["spec"]
        self.assertEqual(eg["podSelector"], {"matchLabels": {"app.kubernetes.io/name": "gateway-helm"}})
        self.assertEqual(ip_ports(eg["egress"], "to"), api | dns_vip)
        self.assertEqual(ip_ports(eg["ingress"], "from"), webhooks(9443))
        proxy_labels = {
            "app.kubernetes.io/component": "proxy",
            "app.kubernetes.io/managed-by": "envoy-gateway",
            "app.kubernetes.io/name": "envoy",
        }
        self.assertIn(
            {"from": [{"podSelector": {"matchLabels": proxy_labels}}], "ports": [{"protocol": "TCP", "port": p} for p in (18000, 8081, 19001)]},
            eg["ingress"],
        )
        envoy_proxy = indexed[("envoy-gateway-system", "oce-platform-envoy-proxy-control")]["spec"]
        self.assertEqual(envoy_proxy["podSelector"], {"matchLabels": proxy_labels})
        self.assertEqual(ip_ports(envoy_proxy["egress"], "to"), dns_vip)
        self.assertIn(
            {"to": [{"podSelector": {"matchLabels": {"app.kubernetes.io/name": "gateway-helm"}}}], "ports": [{"protocol": "TCP", "port": p} for p in (18000, 8081, 19001)]},
            envoy_proxy["egress"],
        )

        # 3. external-secrets
        eso = indexed[("external-secrets", "oce-platform-external-secrets")]["spec"]
        self.assertEqual(eso["podSelector"], {"matchLabels": {"app.kubernetes.io/name": "external-secrets"}})
        self.assertEqual(ip_ports(eso["egress"], "to"), api | dns_vip | sts | sm)
        self.assertEqual(eso["ingress"], [])

        eso_wh = indexed[("external-secrets", "oce-platform-external-secrets-webhook")]["spec"]
        self.assertEqual(eso_wh["podSelector"], {"matchLabels": {"app.kubernetes.io/name": "external-secrets-webhook"}})
        self.assertEqual(ip_ports(eso_wh["egress"], "to"), api | dns_vip)
        self.assertEqual(ip_ports(eso_wh["ingress"], "from"), webhooks(10250))

        eso_cert = indexed[("external-secrets", "oce-platform-external-secrets-cert-controller")]["spec"]
        self.assertEqual(eso_cert["podSelector"], {"matchLabels": {"app.kubernetes.io/name": "external-secrets-cert-controller"}})
        self.assertEqual(ip_ports(eso_cert["egress"], "to"), api | dns_vip)
        self.assertEqual(eso_cert["ingress"], [])

        # 4. argocd
        argo_dns = indexed[("argocd", "oce-platform-argocd-dns")]["spec"]
        self.assertEqual(argo_dns["podSelector"], {})
        self.assertEqual(argo_dns["policyTypes"], ["Egress"])
        self.assertEqual(ip_ports(argo_dns["egress"], "to"), dns_vip)

        for name in (
            "argocd-application-controller",
            "argocd-server",
            "argocd-applicationset-controller",
        ):
            spec = indexed[("argocd", f"oce-platform-{name}")]["spec"]
            self.assertEqual(spec["podSelector"], {"matchLabels": {"app.kubernetes.io/name": name}})
            self.assertEqual(ip_ports(spec["egress"], "to"), api | dns_vip)
            self.assertIn({"to": [{"podSelector": {"matchLabels": {"app.kubernetes.io/name": "argocd-repo-server"}}}], "ports": [{"protocol": "TCP", "port": 8081}]}, spec["egress"])
            self.assertIn({"to": [{"podSelector": {"matchLabels": {"app.kubernetes.io/name": "argocd-redis"}}}], "ports": [{"protocol": "TCP", "port": 6379}]}, spec["egress"])

        repo = indexed[("argocd", "oce-platform-argocd-repo-server")]["spec"]
        self.assertEqual(repo["podSelector"], {"matchLabels": {"app.kubernetes.io/name": "argocd-repo-server"}})
        self.assertEqual(ip_ports(repo["egress"], "to"), dns_vip | {("0.0.0.0/0", "TCP", 443)})
        git_blocks = [peer["ipBlock"] for rule in repo["egress"] for peer in rule["to"] if peer.get("ipBlock", {}).get("cidr") == "0.0.0.0/0"]
        self.assertEqual(len(git_blocks), 1)
        self.assertTrue({"10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16"} <= set(git_blocks[0]["except"]))
        self.assertEqual(repo["ingress"][0]["ports"], [{"protocol": "TCP", "port": 8081}])
        self.assertEqual(
            {p["podSelector"]["matchLabels"]["app.kubernetes.io/name"] for p in repo["ingress"][0]["from"]},
            {"argocd-application-controller", "argocd-server", "argocd-applicationset-controller"},
        )

        redis = indexed[("argocd", "oce-platform-argocd-redis")]["spec"]
        self.assertEqual(redis["podSelector"], {"matchLabels": {"app.kubernetes.io/name": "argocd-redis"}})
        self.assertEqual(ip_ports(redis["egress"], "to"), dns_vip)
        self.assertEqual(redis["ingress"][0]["ports"], [{"protocol": "TCP", "port": 6379}])
        self.assertEqual(
            {p["podSelector"]["matchLabels"]["app.kubernetes.io/name"] for p in redis["ingress"][0]["from"]},
            {"argocd-application-controller", "argocd-server", "argocd-applicationset-controller", "argocd-repo-server"},
        )

        # 5. agent-sandbox-system
        sandbox = indexed[("agent-sandbox-system", "oce-platform-agent-sandbox")]["spec"]
        self.assertEqual(
            sandbox["podSelector"],
            {"matchLabels": {"app.kubernetes.io/name": "agent-sandbox", "app.kubernetes.io/instance": "agent-sandbox"}},
        )
        self.assertEqual(ip_ports(sandbox["egress"], "to"), api | dns_vip)
        self.assertEqual(ip_ports(sandbox["ingress"], "from"), webhooks(9443))

        # 6. oce-system
        gw = indexed[("oce-system", "oce-platform-openshell-gateway")]["spec"]
        gw_labels = {"app.kubernetes.io/name": "openshell", "app.kubernetes.io/instance": "openshell-gateway"}
        occ_selector = {
            "matchLabels": {"app.kubernetes.io/name": "openclaw-enterprise", "app.kubernetes.io/instance": "oce"},
            "matchExpressions": [{"key": "app.kubernetes.io/component", "operator": "In", "values": ["api", "worker"]}],
        }
        self.assertEqual(gw["podSelector"], {"matchLabels": gw_labels})
        self.assertEqual(ip_ports(gw["egress"], "to"), api | dns_vip)
        self.assertIn({"to": [{"podSelector": {"matchLabels": gw_labels}}], "ports": [{"protocol": "TCP", "port": 8080}]}, gw["egress"])
        self.assertEqual(
            gw["ingress"],
            [{
                "from": [{"podSelector": {"matchLabels": gw_labels}}, {"podSelector": occ_selector}],
                "ports": [{"protocol": "TCP", "port": 8080}],
            }],
        )

        certgen = indexed[("oce-system", "oce-platform-openshell-certgen")]["spec"]
        self.assertEqual(
            certgen["podSelector"],
            {"matchLabels": {"app.kubernetes.io/name": "openshell-certgen", "app.kubernetes.io/instance": "openshell-gateway"}},
        )
        self.assertEqual(ip_ports(certgen["egress"], "to"), api | dns_vip)
        self.assertEqual(certgen["ingress"], [])

        # Exact match to cluster-installation.md:161-169
        self.assertEqual(
            indexed[("oce-system", "oce-initialization-dns-vip")],
            {
                "apiVersion": "networking.k8s.io/v1",
                "kind": "NetworkPolicy",
                "metadata": {"name": "oce-initialization-dns-vip", "namespace": "oce-system"},
                "spec": {
                    "podSelector": {
                        "matchLabels": {
                            "app.kubernetes.io/name": "openclaw-enterprise",
                            "app.kubernetes.io/instance": "oce",
                            "app.kubernetes.io/component": "initialization",
                        }
                    },
                    "policyTypes": ["Egress"],
                    "egress": [{
                        "to": [{"ipBlock": {"cidr": "172.20.0.10/32"}}],
                        "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}],
                    }],
                },
            },
        )

        occ_egress = indexed[("oce-system", "oce-platform-occ-openshell-egress")]["spec"]
        self.assertEqual(occ_egress["podSelector"], occ_selector)
        self.assertEqual(occ_egress["policyTypes"], ["Egress"])
        self.assertEqual(
            occ_egress["egress"],
            [{"to": [{"podSelector": {"matchLabels": gw_labels}}], "ports": [{"protocol": "TCP", "port": 8080}]}],
        )

    def test_secretsmanager_endpoint_absent_and_cli_override(self):
        del self.network["secretsmanager_endpoint_ipv4"]
        result = self.render()
        self.assertEqual(result.returncode, 0, result.stderr)
        eso = by_key(json.loads(result.stdout)["items"])[("external-secrets", "oce-platform-external-secrets")]["spec"]
        expected_base = {
            ("172.20.0.1/32", "TCP", 443),
            ("10.42.16.10/32", "TCP", 443),
            ("172.20.0.10/32", "UDP", 53),
            ("172.20.0.10/32", "TCP", 53),
            ("10.42.255.230/32", "TCP", 443),
            ("10.42.255.246/32", "TCP", 443),
        }
        self.assertEqual(ip_ports(eso["egress"], "to"), expected_base)

        result = self.render("--secretsmanager-cidrs", "10.42.255.231/32,10.42.255.247/32")
        self.assertEqual(result.returncode, 0, result.stderr)
        eso = by_key(json.loads(result.stdout)["items"])[("external-secrets", "oce-platform-external-secrets")]["spec"]
        self.assertEqual(
            ip_ports(eso["egress"], "to"),
            expected_base | {("10.42.255.231/32", "TCP", 443), ("10.42.255.247/32", "TCP", 443)},
        )

    def test_git_egress_cidrs_override(self):
        result = self.render(
            "--git-egress-cidrs", "140.82.112.0/20,192.30.252.0/22",
            "--git-egress-cidrs", "10.42.10.5/32",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        repo = by_key(json.loads(result.stdout)["items"])[("argocd", "oce-platform-argocd-repo-server")]["spec"]
        self.assertEqual(
            ip_ports(repo["egress"], "to"),
            {
                ("172.20.0.10/32", "UDP", 53),
                ("172.20.0.10/32", "TCP", 53),
                ("10.42.10.5/32", "TCP", 443),
                ("140.82.112.0/20", "TCP", 443),
                ("192.30.252.0/22", "TCP", 443),
            },
        )

    def test_rejects_missing_or_invalid_webhook_cidrs(self):
        for invalid in (None, [], ["10.42.16.0/24"], ["1.1.1.1/32"], ["169.254.169.254/32"], ["2001:db8::1/128"]):
            with self.subTest(webhookCidrs=invalid):
                old = self.inventory["eks"]["webhookCidrs"]
                try:
                    if invalid is None:
                        del self.inventory["eks"]["webhookCidrs"]
                    else:
                        self.inventory["eks"]["webhookCidrs"] = invalid
                    result = self.render()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")
                finally:
                    self.inventory["eks"]["webhookCidrs"] = old

    def test_rejects_inventory_context_or_arn_mismatch_before_kubernetes_read(self):
        self.inventory["eks"]["clusterArn"] = ARN.replace("123456789012", "111111111111")
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["network"])

        self.inventory["eks"]["clusterArn"] = ARN
        self.inventory["context"] = "oce-other"
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["network"])

    def test_rejects_kubeconfig_tampering_and_supports_tunnel_port(self):
        self.connection["certificate-authority-data"] = "Y2hhbmdlZA=="
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["network", "config"])

        self.connection = {
            "server": "https://127.0.0.1:18444",
            "tls-server-name": "example.eks.us-east-2.amazonaws.com",
            "certificate-authority-data": "Y2E=",
        }
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["network", "config"])

        result = self.render("--tunnel-port", "18444")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["network", "config", "dns"])

    def test_refuses_missing_kuberc_opt_out_and_non_aws_plugin(self):
        result = self.render(opt_out=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("credential owner", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertFalse((self.root / "calls").exists())

        result = self.render(token_command="other-plugin")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stock AWS token command", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["network", "config"])

    def test_bad_or_broad_peers_produce_no_manifest(self):
        for target, key, invalid in (
            (self.inventory, "apiCidrs", []),
            (self.inventory, "apiCidrs", ["10.42.0.0/16"]),
            (self.inventory, "apiCidrs", ["1.1.1.1/32"]),
            (self.network, "sts_endpoint_ipv4", ["10.42.255.230"]),
            (self.network, "sts_endpoint_ipv4", ["10.42.255.230", "10.42.255.230"]),
            (self.network, "sts_endpoint_ipv4", ["1.1.1.1", "10.42.255.246"]),
            (self.network, "secretsmanager_endpoint_ipv4", []),
            (self.network, "secretsmanager_endpoint_ipv4", ["10.42.255.231"]),
            (self.network, "secretsmanager_endpoint_ipv4", ["10.42.255.230", "10.42.255.247"]),
            (self.network, "secretsmanager_endpoint_ipv4", ["10.42.255.0/28", "10.42.255.247"]),
        ):
            with self.subTest(key=key, invalid=invalid):
                old, target[key] = target[key], invalid
                try:
                    result = self.render()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")
                finally:
                    target[key] = old

        for cli_args in (
            ("--secretsmanager-cidrs", ""),
            ("--secretsmanager-cidrs", "10.42.255.0/28"),
            ("--secretsmanager-cidrs", "1.1.1.1/32"),
            ("--secretsmanager-cidrs", "10.42.255.230/32"),
            ("--git-egress-cidrs", ""),
            ("--git-egress-cidrs", "0.0.0.0/0"),
            ("--git-egress-cidrs", "169.254.169.254/32"),
            ("--git-egress-cidrs", "127.0.0.1/32"),
            ("--git-egress-cidrs", "140.82.112.1/20"),
            ("--git-egress-cidrs", "2001:db8::/32"),
        ):
            with self.subTest(cli_args=cli_args):
                result = self.render(*cli_args)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")

    def test_output_is_deterministic_across_peer_order(self):
        first = self.render("--git-egress-cidrs", "192.30.252.0/22,140.82.112.0/20")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.inventory["apiCidrs"].reverse()
        self.inventory["eks"]["webhookCidrs"].reverse()
        self.network["sts_endpoint_ipv4"].reverse()
        self.network["secretsmanager_endpoint_ipv4"].reverse()
        second = self.render("--git-egress-cidrs", "140.82.112.0/20,192.30.252.0/22")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(first.stdout, second.stdout)


if __name__ == "__main__":
    unittest.main()
