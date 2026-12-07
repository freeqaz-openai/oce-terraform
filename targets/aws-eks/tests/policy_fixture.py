import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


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


class PolicyTestCase(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="oce-policy-test-")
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
        }
        self.inventory = {
            "context": CONTEXT,
            "eks": {"clusterArn": ARN},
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
            [sys.executable, self.example, "--inventory", "inventory.json", "--kubeconfig", "config", "--context", CONTEXT, *args],
            cwd=self.root, env=env,
            capture_output=True, check=False, text=True, timeout=10,
        )
