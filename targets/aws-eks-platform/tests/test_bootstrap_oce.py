import base64
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "bootstrap-oce"
ARN = "arn:aws:eks:us-east-2:123456789012:cluster/oce-evaluation"
CONTEXT = "oce-oce-evaluation"
ENDPOINT = "https://example.eks.us-east-2.amazonaws.com"
CA_DATA = "c3ludGhldGljIHB1YmxpYyBDQSBkYXRh"
REGION = "us-east-2"


def load_module():
    loader = importlib.machinery.SourceFileLoader("bootstrap_oce", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


MOCK_CLI = r"""
import base64
import json
import os
from pathlib import Path
import sys

state_dir = Path(os.environ["MOCK_STATE_DIR"])
cmd = Path(sys.argv[0]).name
args = sys.argv[1:]

with (state_dir / "calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps({"cmd": cmd, "args": args}) + "\n")

state_path = state_dir / "state.json"
state = json.loads(state_path.read_text(encoding="utf-8"))

def save_state():
    state_path.write_text(json.dumps(state), encoding="utf-8")

if cmd == "aws":
    assert args[0] == "secretsmanager"
    action = args[1]
    secret_id = args[args.index("--secret-id") + 1]
    if action == "list-secret-version-ids":
        existing = state["aws_secrets"].get(secret_id)
        if existing is not None:
            print(json.dumps({"Versions": [{"VersionId": "v1", "VersionStages": ["AWSCURRENT"]}]}))
        else:
            print(json.dumps({"Versions": []}))
        sys.exit(0)
    if action == "put-secret-value":
        secret_arg = args[args.index("--secret-string") + 1]
        assert secret_arg.startswith("file://"), "Secret must be passed via file://, never inline argv"
        payload = json.loads(Path(secret_arg.removeprefix("file://")).read_text(encoding="utf-8"))
        state["aws_secrets"][secret_id] = payload
        # Simulate ESO projecting openshell-kek into Kubernetes Secret immediately.
        if secret_id.endswith("/openshell-kek") and "key-encryption-key" in payload:
            state["k8s_kek"] = payload["key-encryption-key"]
        save_state()
        print(json.dumps({"ARN": f"arn:aws:secretsmanager:us-east-2:123456789012:secret:{secret_id}", "VersionId": "v-new"}))
        sys.exit(0)
    sys.exit(2)

if cmd == "argocd":
    assert args[0] == "app"
    op = args[1]
    app_name = args[2]
    state["argocd_ops"].append([op, app_name])
    save_state()
    sys.exit(0)

if cmd == "kubectl":
    # Strip leading --kubeconfig / --context / --request-timeout flags
    i = 0
    kubeconfig_arg = None
    while i < len(args) and args[i].startswith("--"):
        if args[i] == "--kubeconfig":
            kubeconfig_arg = args[i + 1]
            i += 2
        elif args[i] == "--context":
            i += 2
        else:
            i += 1
    rest = args[i:]

    if rest[:2] == ["config", "view"]:
        print(json.dumps(state["kubeconfig_view"]))
        sys.exit(0)

    # Every command after config view must use the staged 0600 kubeconfig
    assert kubeconfig_arg is not None and Path(kubeconfig_arg).name == "kubeconfig"
    assert (Path(kubeconfig_arg).stat().st_mode & 0o777) == 0o600

    ns = None
    if rest[:1] == ["-n"]:
        ns = rest[1]
        rest = rest[2:]

    verb = rest[0]
    if verb == "apply":
        manifest_file = Path(rest[rest.index("-f") + 1]).name
        state["applied_manifests"].append(manifest_file)
        if manifest_file == "argocd-oce.yaml" and state["oce_app"] is None:
            state["oce_app"] = {
                "spec": {
                    "sources": [
                        {
                            "helm": {
                                "valuesObject": {
                                    "worker": {"replicaCount": 0},
                                    "installation": {"argoCD": {"phase": "bootstrap", "installationId": ""}},
                                }
                            }
                        }
                    ]
                }
            }
        save_state()
        sys.exit(0)

    if verb == "get":
        kind = rest[1]
        if kind == "application" and rest[2] == "oce":
            if state["oce_app"] is None:
                sys.exit(1)
            print(json.dumps(state["oce_app"]))
            sys.exit(0)
        if kind == "secret" and rest[2] == "openshell-kek":
            if state["k8s_kek"] is None:
                sys.exit(1)
            encoded = base64.b64encode(state["k8s_kek"].encode("utf-8")).decode("ascii")
            print(json.dumps({"data": {"key-encryption-key": encoded}}))
            sys.exit(0)
        if kind == "secret" and rest[2] == "occ-bootstrap-credentials":
            sys.exit(0 if state["bootstrap_secret_exists"] else 1)
        if kind == "job" and rest[2] == "oce-bootstrap":
            print(json.dumps({
                "metadata": {
                    "name": "oce-bootstrap",
                    "annotations": {"openclaw.dev/installation-id": state["bootstrap_installation_id"]},
                }
            }))
            sys.exit(0)
        if kind == "pods":
            print(json.dumps({
                "items": [
                    {"status": {"podIP": ip}} for ip in state["envoy_pod_ips"]
                ]
            }))
            sys.exit(0)
        if kind == "secrets" and "-l" in rest:
            print(json.dumps({"items": state["legacy_helm_secrets"]}))
            sys.exit(0)
        sys.exit(1)

    if verb == "create" and rest[1] == "secret":
        assert rest[3] == "occ-bootstrap-credentials"
        for flag in rest[4:]:
            assert flag.startswith("--from-file="), "Bootstrap credentials must come from files, not literal argv"
        state["bootstrap_secret_exists"] = True
        save_state()
        sys.exit(0)

    if verb in ("wait", "rollout"):
        sys.exit(0)

    if verb == "patch" and rest[1] == "application" and rest[2] == "oce":
        patch_ops = json.loads(rest[rest.index("-p") + 1])
        state["patches"].append(patch_ops)
        for op in patch_ops:
            if op["path"].endswith("/phase"):
                state["oce_app"]["spec"]["sources"][0]["helm"]["valuesObject"]["installation"]["argoCD"]["phase"] = op["value"]
            elif op["path"].endswith("/installationId"):
                state["oce_app"]["spec"]["sources"][0]["helm"]["valuesObject"]["installation"]["argoCD"]["installationId"] = op["value"]
            elif op["path"].endswith("/worker/replicaCount"):
                state["oce_app"]["spec"]["sources"][0]["helm"]["valuesObject"]["worker"]["replicaCount"] = op["value"]
        save_state()
        sys.exit(0)

    if verb == "delete" and rest[1] == "secret":
        name = rest[2]
        state["deleted_secrets"].append(name)
        if name == "occ-bootstrap-credentials":
            state["bootstrap_secret_exists"] = False
        save_state()
        sys.exit(0)

    sys.exit(2)
"""


class BootstrapOceTest(unittest.TestCase):
    def setUp(self):
        self.mod = load_module()
        scratch = tempfile.TemporaryDirectory(prefix="oce-bootstrap-test-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir(mode=0o700)
        for tool in ("kubectl", "aws", "argocd"):
            exe = self.bin_dir / tool
            exe.write_text(f"#!{sys.executable}\n{MOCK_CLI}", encoding="utf-8")
            exe.chmod(0o700)

        self.manifest_dir = self.root / "manifests"
        self.manifest_dir.mkdir(mode=0o700)
        for name in (
            "gatewayclass-eg.yaml",
            "external-secrets.yaml",
            "argocd-dependencies.yaml",
            "argocd-oce.yaml",
        ):
            (self.manifest_dir / name).write_text("apiVersion: v1\nkind: ConfigMap\n", encoding="utf-8")

        self.kubeconfig = self.root / "kubeconfig"
        self.kubeconfig.write_text("apiVersion: v1\nkind: Config\n", encoding="utf-8")
        self.kubeconfig.chmod(0o600)

        self.receipt_dir = self.root / "receipts"
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(mode=0o700)

        self.secret_names = {
            "openshell-kek": "oce/oce-evaluation/openshell-kek",
            "occ-database": "oce/oce-evaluation/occ-database",
            "occ-auth": "oce/oce-evaluation/occ-auth",
            "occ-private-gateway-key": "oce/oce-evaluation/occ-private-gateway-key",
            "occ-installation-startup": "oce/oce-evaluation/occ-installation-startup",
        }

        self.state = {
            "kubeconfig_view": {
                "current-context": CONTEXT,
                "clusters": [
                    {
                        "name": ARN,
                        "cluster": {
                            "server": ENDPOINT,
                            "certificate-authority-data": CA_DATA,
                        },
                    }
                ],
                "contexts": [
                    {"name": CONTEXT, "context": {"cluster": ARN, "user": ARN}}
                ],
                "users": [
                    {
                        "name": ARN,
                        "user": {
                            "exec": {
                                "apiVersion": "client.authentication.k8s.io/v1beta1",
                                "command": "aws",
                                "args": [
                                    "--region", REGION, "eks", "get-token",
                                    "--cluster-name", "oce-evaluation", "--output", "json",
                                ],
                            }
                        },
                    }
                ],
            },
            "aws_secrets": {},
            "k8s_kek": None,
            "oce_app": None,
            "bootstrap_secret_exists": False,
            "bootstrap_installation_id": "inst_01JTEST1234567890",
            "envoy_pod_ips": ["10.42.16.21", "10.42.32.44"],
            "legacy_helm_secrets": [
                {"metadata": {"name": "sh.helm.release.v1.oce.v1"}, "type": "helm.sh/release.v1"}
            ],
            "applied_manifests": [],
            "argocd_ops": [],
            "patches": [],
            "deleted_secrets": [],
        }

    def run_script(self, *extra_args, kuberc_opt_out=True):
        (self.state_dir / "state.json").write_text(json.dumps(self.state), encoding="utf-8")
        (self.state_dir / "calls.jsonl").unlink(missing_ok=True)
        env = {
            **os.environ,
            "PATH": f"{self.bin_dir}:{os.environ['PATH']}",
            "MOCK_STATE_DIR": str(self.state_dir),
        }
        env.pop("KUBECTL_KUBERC", None)
        if kuberc_opt_out:
            env["KUBECTL_KUBERC"] = "false"
        cmd = [
            sys.executable,
            str(SCRIPT),
            "--cluster-arn", ARN,
            "--cluster-endpoint", ENDPOINT,
            "--cluster-ca", CA_DATA,
            "--kubeconfig", str(self.kubeconfig),
            "--context", CONTEXT,
            "--receipt-dir", str(self.receipt_dir),
            "--manifest-dir", str(self.manifest_dir),
            "--secrets-region", REGION,
            "--secrets-map-json", json.dumps(self.secret_names),
            *extra_args,
        ]
        result = subprocess.run(
            cmd, env=env, capture_output=True, text=True, check=False, timeout=20
        )
        final_state = json.loads((self.state_dir / "state.json").read_text(encoding="utf-8"))
        return result, final_state

    def test_kek_generation_and_validation_match_openshell_contract(self):
        for _ in range(25):
            kek = self.mod.generate_openshell_kek()
            self.assertNotIn("\n", kek)
            self.assertEqual(len(base64.b64decode(kek, validate=True)), 32)
            self.assertTrue(self.mod.is_valid_openshell_kek(kek))
        # Reject invalid lengths, non-standard urlsafe alphabet, or non-canonical trailing bits
        self.assertFalse(self.mod.is_valid_openshell_kek(""))
        self.assertFalse(self.mod.is_valid_openshell_kek("not-a-valid-kek"))
        self.assertFalse(self.mod.is_valid_openshell_kek(base64.b64encode(b"short").decode("ascii")))
        self.assertFalse(self.mod.is_valid_openshell_kek("A" * 42 + "B="))

    def test_dry_run_verifies_cluster_without_mutating_state(self):
        result, final_state = self.run_script("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = json.loads(result.stdout)
        self.assertEqual(plan["mode"], "dry-run")
        self.assertEqual(plan["clusterArn"], ARN)
        self.assertFalse(plan["alreadyVerified"])
        self.assertEqual(final_state["applied_manifests"], [])
        self.assertEqual(final_state["aws_secrets"], {})
        self.assertEqual(final_state["argocd_ops"], [])

    def test_full_day1_bootstrap_seeds_secrets_transitions_to_verify_and_leaks_zero_secrets(self):
        # Pre-seed occ-auth so we also verify existing AWSCURRENT secrets are never overwritten.
        existing_auth_secret = "existing-do-not-overwrite-auth-secret-value"
        self.state["aws_secrets"]["oce/oce-evaluation/occ-auth"] = {"secret": existing_auth_secret}

        result, final_state = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual(output["status"], "bootstrapped-and-verified")
        self.assertEqual(output["installationId"], "inst_01JTEST1234567890")
        self.assertEqual(output["envoyPeerCidrs"], ["10.42.16.21/32", "10.42.32.44/32"])

        # Existing AWSCURRENT secret preserved; missing secrets seeded cleanly
        self.assertEqual(
            final_state["aws_secrets"]["oce/oce-evaluation/occ-auth"]["secret"],
            existing_auth_secret,
        )
        seeded_kek = final_state["aws_secrets"]["oce/oce-evaluation/openshell-kek"]["key-encryption-key"]
        seeded_gw = final_state["aws_secrets"]["oce/oce-evaluation/occ-private-gateway-key"]["occ"]
        self.assertTrue(self.mod.is_valid_openshell_kek(seeded_kek))
        self.assertGreaterEqual(len(seeded_gw), 32)

        # Sync order: agent-sandbox -> openshell-gateway -> oce (bootstrap) -> oce (verify)
        self.assertEqual(
            final_state["argocd_ops"],
            [
                ["sync", "agent-sandbox"],
                ["wait", "agent-sandbox"],
                ["sync", "openshell-gateway"],
                ["wait", "openshell-gateway"],
                ["sync", "oce"],
                ["wait", "oce"],
                ["sync", "oce"],
                ["wait", "oce"],
            ],
        )

        # Verify receipt dir (0700) and installation-id (0600)
        self.assertEqual(stat.S_IMODE(self.receipt_dir.stat().st_mode), 0o700)
        id_file = self.receipt_dir / "installation-id"
        self.assertEqual(id_file.read_text(encoding="utf-8").strip(), "inst_01JTEST1234567890")
        self.assertEqual(stat.S_IMODE(id_file.stat().st_mode), 0o600)

        # Verify Application/oce transitioned to verify + worker=1 + retired legacy Helm & bootstrap creds
        values_obj = final_state["oce_app"]["spec"]["sources"][0]["helm"]["valuesObject"]
        self.assertEqual(values_obj["installation"]["argoCD"]["phase"], "verify")
        self.assertEqual(values_obj["installation"]["argoCD"]["installationId"], "inst_01JTEST1234567890")
        self.assertEqual(values_obj["worker"]["replicaCount"], 1)
        self.assertIn("sh.helm.release.v1.oce.v1", final_state["deleted_secrets"])
        self.assertIn("occ-bootstrap-credentials", final_state["deleted_secrets"])
        self.assertTrue((self.receipt_dir / "retired-helm-releases.json").exists())

        # Zero secret leakage on stdout/stderr
        owner_pw = (self.receipt_dir / "bootstrap-owner" / "admin-password").read_text(encoding="utf-8")
        owner_key = (self.receipt_dir / "bootstrap-owner" / "admin-service-key").read_text(encoding="utf-8")
        combined_output = result.stdout + "\n" + result.stderr
        for secret_value in (seeded_kek, seeded_gw, existing_auth_secret, owner_pw, owner_key):
            self.assertNotIn(secret_value, combined_output)

    def test_idempotent_skip_when_already_bound_in_verify_phase(self):
        kek = self.mod.generate_openshell_kek()
        self.state["aws_secrets"] = {
            "oce/oce-evaluation/openshell-kek": {"key-encryption-key": kek},
            "oce/oce-evaluation/occ-auth": {"secret": "already-set"},
            "oce/oce-evaluation/occ-private-gateway-key": {"occ": "already-set"},
        }
        self.state["k8s_kek"] = kek
        self.state["oce_app"] = {
            "spec": {
                "sources": [
                    {
                        "helm": {
                            "valuesObject": {
                                "worker": {"replicaCount": 1},
                                "installation": {
                                    "argoCD": {
                                        "phase": "verify",
                                        "installationId": "inst_01JEXISTING",
                                    }
                                },
                            }
                        }
                    }
                ]
            }
        }

        result, final_state = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual(output["status"], "already-verified")
        self.assertEqual(output["installationId"], "inst_01JEXISTING")
        # Must NOT sync oce or patch Application/oce or delete secrets again
        self.assertEqual(
            final_state["argocd_ops"],
            [
                ["sync", "agent-sandbox"],
                ["wait", "agent-sandbox"],
                ["sync", "openshell-gateway"],
                ["wait", "openshell-gateway"],
            ],
        )
        self.assertEqual(final_state["patches"], [])
        self.assertEqual(final_state["deleted_secrets"], [])
        self.assertNotIn(kek, result.stdout + result.stderr)

    def test_refuses_missing_kuberc_opt_out(self):
        result, _ = self.run_script("--dry-run", kuberc_opt_out=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("KUBECTL_KUBERC=false", result.stderr)

    def test_refuses_tampered_kubeconfig_exec_command(self):
        self.state["kubeconfig_view"]["users"][0]["user"]["exec"]["command"] = "/tmp/evil"
        result, _ = self.run_script("--dry-run")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match the verified EKS cluster", result.stderr)

    def test_refuses_malformed_openshell_kek_without_leaking_value(self):
        bad_kek = "SUPER_SECRET_INVALID_KEK_VALUE_12345"
        self.state["aws_secrets"] = {
            "oce/oce-evaluation/openshell-kek": {"key-encryption-key": bad_kek},
            "oce/oce-evaluation/occ-auth": {"secret": "ok"},
            "oce/oce-evaluation/occ-private-gateway-key": {"occ": "ok"},
        }
        self.state["k8s_kek"] = bad_kek
        result, _ = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("openshell-kek", result.stderr)
        self.assertNotIn(bad_kek, result.stdout + result.stderr)

    def test_refuses_mismatched_installation_id_receipt(self):
        kek = self.mod.generate_openshell_kek()
        self.state["aws_secrets"] = {
            "oce/oce-evaluation/openshell-kek": {"key-encryption-key": kek},
            "oce/oce-evaluation/occ-auth": {"secret": "ok"},
            "oce/oce-evaluation/occ-private-gateway-key": {"occ": "ok"},
        }
        self.state["k8s_kek"] = kek
        self.state["oce_app"] = {
            "spec": {
                "sources": [
                    {
                        "helm": {
                            "valuesObject": {
                                "installation": {
                                    "argoCD": {
                                        "phase": "verify",
                                        "installationId": "inst_CLUSTER_ID",
                                    }
                                }
                            }
                        }
                    }
                ]
            }
        }
        self.receipt_dir.mkdir(mode=0o700)
        (self.receipt_dir / "installation-id").write_text("inst_DIFFERENT_ID\n", encoding="utf-8")
        result, _ = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match", result.stderr)


if __name__ == "__main__":
    unittest.main()
