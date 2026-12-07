import json
from pathlib import Path
import unittest

from policy_fixture import ARN, PolicyTestCase


def addresses(rules, direction):
    return {
        (peer["ipBlock"]["cidr"], port["protocol"], port["port"])
        for rule in rules
        for peer in rule[direction]
        if "ipBlock" in peer
        for port in rule["ports"]
    }


def selected(policies, namespace, labels):
    matches = [
        item["spec"]
        for item in policies
        if item["metadata"]["namespace"] == namespace
        and item["spec"]["podSelector"]["matchLabels"].items() <= labels.items()
    ]
    [spec] = matches
    return spec


def labels(name, release):
    return {"app.kubernetes.io/name": name, "app.kubernetes.io/instance": release}


class PlatformPolicyTest(PolicyTestCase):
    example = Path(__file__).resolve().parents[1] / "examples" / "platform-policies.py"
    git = ("--git-egress-cidrs", "10.42.10.5/32")
    dns_peers = {("172.20.0.10/32", protocol, 53) for protocol in ("UDP", "TCP")}
    api = {("172.20.0.1/32", "TCP", 443), ("10.42.16.10/32", "TCP", 443)}

    def setUp(self):
        super().setUp()
        self.network["secretsmanager_endpoint_ipv4"] = ["10.42.255.231", "10.42.255.247"]
        self.inventory["eks"]["webhookCidrs"] = ["10.42.16.20/32", "10.42.17.20/32"]

    def policies(self, *extra):
        result = self.render(*self.git, *extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = json.loads(result.stdout)
        self.assertEqual(manifest["kind"], "List")
        return manifest["items"]

    def test_controllers_and_install_jobs_use_api_and_dns(self):
        policies = self.policies()
        for namespace, pod, webhook in (
            ("cert-manager", labels("cert-manager", "cert-manager"), None),
            ("cert-manager", labels("cainjector", "cert-manager"), None),
            ("cert-manager", labels("startupapicheck", "cert-manager"), None),
            ("cert-manager", labels("webhook", "cert-manager"), 10250),
            ("envoy-gateway-system", {"app": "certgen"}, None),
            ("external-secrets", labels("external-secrets-webhook", "external-secrets"), 10250),
            ("external-secrets", labels("external-secrets-cert-controller", "external-secrets"), None),
            ("argocd", labels("argocd-redis-secret-init", "argo-cd"), None),
            ("agent-sandbox-system", labels("agent-sandbox", "agent-sandbox"), 9443),
            ("oce-system", labels("openshell-certgen", "openshell-gateway"), None),
        ):
            with self.subTest(pod=pod):
                spec = selected(policies, namespace, pod)
                self.assertEqual(addresses(spec["egress"], "to"), self.api | self.dns_peers)
                if webhook:
                    self.assertEqual(
                        addresses(spec["ingress"], "from"),
                        {(peer, "TCP", webhook) for peer in self.inventory["eks"]["webhookCidrs"]},
                    )
                else:
                    self.assertEqual(spec["ingress"], [])

    def test_envoy_receives_xds_without_opening_proxy_metrics_or_listeners(self):
        policies = self.policies()
        spec = selected(policies, "envoy-gateway-system", labels("gateway-helm", "envoy-gateway"))
        self.assertEqual(
            addresses(spec["ingress"], "from"),
            {(peer, "TCP", 9443) for peer in self.inventory["eks"]["webhookCidrs"]},
        )
        [xds] = [r for r in spec["ingress"] if "podSelector" in r["from"][0]]
        self.assertEqual(xds["ports"], [{"protocol": "TCP", "port": 18000}])
        self.assertEqual(
            xds["from"][0]["podSelector"]["matchLabels"]["gateway.envoyproxy.io/owning-gateway-namespace"],
            "oce-system",
        )
        self.assertFalse(
            any(
                item["spec"]["podSelector"]["matchLabels"].get("app.kubernetes.io/component") == "proxy"
                for item in policies
            )
        )

    def test_argocd_git_is_scoped_and_internal_connections_work_in_both_directions(self):
        policies = self.policies("--git-egress-cidrs", "140.82.112.0/20")

        def argo(component):
            return selected(policies, "argocd", labels("argocd-" + component, "argo-cd"))

        repo = argo("repo-server")
        self.assertEqual(
            addresses(repo["egress"], "to"),
            self.dns_peers
            | {
                ("10.42.10.5/32", "TCP", 443),
                ("140.82.112.0/20", "TCP", 443),
            },
        )
        redis = argo("redis")
        self.assertEqual(addresses(redis["egress"], "to"), self.dns_peers)
        for component in ("application-controller", "server", "applicationset-controller"):
            client = argo(component)
            self.assertEqual(addresses(client["egress"], "to"), self.api | self.dns_peers)
            self.assert_route(client, repo, 8081)
            if component != "applicationset-controller":
                self.assert_route(client, redis, 6379)
        self.assert_route(repo, redis, 6379)

    def assert_route(self, client, server, port):
        def permits(rules, direction, selector):
            return any(
                {"podSelector": selector} in rule[direction]
                and {"protocol": "TCP", "port": port} in rule["ports"]
                for rule in rules
            )

        self.assertTrue(permits(client["egress"], "to", server["podSelector"]))
        self.assertTrue(permits(server["ingress"], "from", client["podSelector"]))

    def test_openshell_admits_occ_and_peers_without_wildcard_tenant_grants(self):
        policies = self.policies()
        gateway = selected(policies, "oce-system", labels("openshell", "openshell-gateway"))
        self.assert_route(gateway, gateway, 8080)
        self.assertEqual(addresses(gateway["egress"], "to"), self.api | self.dns_peers)
        [rule] = gateway["ingress"]
        [occ] = [peer for peer in rule["from"] if peer != {"podSelector": gateway["podSelector"]}]
        self.assertEqual(
            occ,
            {
                "podSelector": {
                    "matchLabels": labels("openclaw-enterprise", "oce"),
                    "matchExpressions": [
                        {"key": "app.kubernetes.io/component", "operator": "In", "values": ["api", "worker"]}
                    ],
                }
            },
        )
        init = selected(
            policies,
            "oce-system",
            {
                **labels("openclaw-enterprise", "oce"),
                "app.kubernetes.io/component": "initialization",
            },
        )
        self.assertEqual(init["policyTypes"], ["Egress"])
        self.assertEqual(addresses(init["egress"], "to"), self.dns_peers)

    def test_secrets_manager_enabled_disabled_and_external_endpoints(self):
        def eso_destinations(items):
            spec = selected(items, "external-secrets", labels("external-secrets", "external-secrets"))
            return addresses(spec["egress"], "to")

        regional = (
            self.api
            | self.dns_peers
            | {
                ("10.42.255.230/32", "TCP", 443),
                ("10.42.255.246/32", "TCP", 443),
            }
        )
        self.assertEqual(
            eso_destinations(self.policies()),
            regional
            | {
                ("10.42.255.231/32", "TCP", 443),
                ("10.42.255.247/32", "TCP", 443),
            },
        )
        self.network["secretsmanager_endpoint_ipv4"] = []
        self.assertFalse(any(p["metadata"]["namespace"] == "external-secrets" for p in self.policies()))
        del self.network["secretsmanager_endpoint_ipv4"]
        self.assertFalse(any(p["metadata"]["namespace"] == "external-secrets" for p in self.policies()))
        self.assertEqual(
            eso_destinations(self.policies("--secretsmanager-cidrs", "10.42.50.10/32")),
            regional | {("10.42.50.10/32", "TCP", 443)},
        )

    def test_rejects_unsafe_destinations_and_incomplete_inventory(self):
        for git in (
            (),
            ("--git-egress-cidrs", ""),
            ("--git-egress-cidrs", "0.0.0.0/0"),
            ("--git-egress-cidrs", "169.254.169.254/32"),
            ("--git-egress-cidrs", "169.0.0.0/8"),
            ("--git-egress-cidrs", "2001:db8::/32"),
        ):
            self.refused(self.render(*git))
        for hosts in (None, ["10.42.255.231"], ["10.42.255.230", "10.42.255.247"]):
            with self.subTest(hosts=hosts):
                self.network["secretsmanager_endpoint_ipv4"] = hosts
                self.refused(self.render(*self.git))
        self.network["secretsmanager_endpoint_ipv4"] = []
        for override in ("", "10.42.255.0/28", "1.1.1.1/32", "10.42.255.230/32"):
            self.refused(self.render(*self.git, "--secretsmanager-cidrs", override))
        for invalid in ([], ["10.42.16.0/24"], ["1.1.1.1/32"], ["169.254.169.254/32"]):
            self.inventory["eks"]["webhookCidrs"] = invalid
            self.refused(self.render(*self.git))
        del self.inventory["eks"]["webhookCidrs"]
        self.refused(self.render(*self.git))

    def refused(self, result):
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_checks_credential_opt_out_plugin_and_cluster_before_live_dns_read(self):
        self.refused(self.render(*self.git, opt_out=False))
        self.assertFalse((self.root / "calls").exists())
        self.refused(self.render(*self.git, token_command="other-plugin"))
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["network", "config"])
        self.inventory["eks"]["clusterArn"] = ARN.replace("123456789012", "111111111111")
        self.refused(self.render(*self.git))
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["network"])

    def test_order_is_stable_across_peer_permutations(self):
        first = self.policies("--git-egress-cidrs", "140.82.112.0/20,192.30.252.0/22")
        self.inventory["apiCidrs"].reverse()
        self.inventory["eks"]["webhookCidrs"].reverse()
        self.network["secretsmanager_endpoint_ipv4"].reverse()
        second = self.policies("--git-egress-cidrs", "192.30.252.0/22,140.82.112.0/20")
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
