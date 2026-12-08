"""Exercise the operator's reconciliation and refusal boundaries without credentials."""

import base64
from copy import deepcopy
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("bootstrap", str(ROOT / "scripts/bootstrap-oce"))
bootstrap = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(bootstrap)
ID = "ins_11111111-2222-4333-8444-555555555555"


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.pins = ["1" * 40, "2" * 40]
        self.spec = {
            "sources": [{"targetRevision": pin} for pin in self.pins],
            "syncPolicy": {"syncOptions": ["ServerSideApply=true", "FailOnSharedResource=true"]},
        }
        self.accepted = {"metadata": {"uid": "original", "resourceVersion": "7"}, "spec": self.spec}
        self.live = deepcopy(self.accepted)
        self.live["status"] = {
            "sync": {"status": "Synced", "revisions": list(self.pins)},
            "health": {"status": "Healthy"},
            "operationState": {
                "phase": "Succeeded",
                "operation": {
                    "info": [{"name": "run", "value": "this-attempt"}],
                    "sync": {
                        "revisions": list(self.pins),
                        "syncStrategy": {"hook": {}},
                        "syncOptions": ["ServerSideApply=true", "FailOnSharedResource=true"],
                    },
                },
                "syncResult": {"revisions": list(self.pins)},
            },
        }

    def test_healthy_old_or_selective_result_cannot_confirm_this_attempt(self):
        self.assertTrue(bootstrap.synced(self.live, self.accepted, "this-attempt"))
        self.assertFalse(bootstrap.synced(self.live, self.accepted, "next-attempt"))
        for mutation in (
            {"prune": True},
            {"dryRun": True},
            {"resources": [{"kind": "Deployment"}]},
            {"syncStrategy": {"apply": {}}},
            {"syncOptions": ["ApplyOutOfSyncOnly=true"]},
            {"manifests": ["override"]},
            {"revisions": ["3" * 40, "2" * 40]},
        ):
            with self.subTest(mutation=mutation):
                obj = deepcopy(self.live)
                obj["status"]["operationState"]["operation"]["sync"].update(mutation)
                with self.assertRaises(bootstrap.Stop):
                    bootstrap.synced(obj, self.accepted, "this-attempt")
        self.live["status"]["operationState"]["phase"] = "Failed"
        with self.assertRaisesRegex(bootstrap.Stop, "failed sync"):
            bootstrap.synced(self.live, self.accepted, "this-attempt")

    def test_both_applied_and_current_revisions_must_match(self):
        self.live["status"]["sync"]["revisions"].reverse()
        self.assertFalse(bootstrap.synced(self.live, self.accepted, "this-attempt"))
        self.live["status"]["operationState"]["syncResult"]["revisions"].reverse()
        with self.assertRaisesRegex(bootstrap.Stop, "unexpected revisions"):
            bootstrap.synced(self.live, self.accepted, "this-attempt")

    def test_one_guarded_patch_advances_both_spec_and_operation(self):
        proposed = deepcopy(self.spec)
        proposed["sources"][1]["targetRevision"] = "3" * 40
        steps = bootstrap.sync_patch(self.live, deepcopy(self.live), proposed, "activation")
        self.assertEqual(
            steps[:3],
            [
                {"op": "test", "path": "/metadata/uid", "value": "original"},
                {"op": "test", "path": "/metadata/resourceVersion", "value": "7"},
                {"op": "test", "path": "/spec", "value": self.spec},
            ],
        )
        self.assertEqual(steps[3], {"op": "replace", "path": "/spec", "value": proposed})
        self.assertEqual(steps[4]["path"], "/operation")
        sync = steps[4]["value"]["sync"]
        self.assertEqual(sync["revisions"], ["1" * 40, "3" * 40])
        self.assertEqual(sync["syncStrategy"], {"hook": {}})
        self.assertNotIn("resources", sync)

    def test_foreign_changed_active_or_uncertain_app_stops_before_patch(self):
        for change in (
            {"metadata": {"uid": "another"}},
            {"metadata": {"uid": "original", "ownerReferences": [{"kind": "ApplicationSet"}]}},
            {"spec": {**self.spec, "syncPolicy": {"automated": {}}}},
            {"operation": {"sync": {}}},
            {"status": {"operationState": {"phase": "Running"}}},
            {"status": {"operationState": {"phase": "Error"}}},
        ):
            with self.subTest(change=change), self.assertRaises(bootstrap.Stop):
                bootstrap.sync_patch({**self.live, **change}, self.live, self.spec, "activation")

    def test_foreign_resource_without_helm_history_stops_initial_sync(self):
        k = Mock()
        app = {**self.accepted, "metadata": {"name": "oce"}}
        k.create.return_value = self.accepted
        self.live["status"]["resources"] = [
            {"kind": "ClusterRole", "group": "rbac.authorization.k8s.io", "name": "occupied"}
        ]
        k.get.return_value = self.live
        k.absent.side_effect = bootstrap.Stop("occupied")
        with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(bootstrap.Stop, "occupied"):
            bootstrap.create_and_sync(k, app, Path(directory))
        k.absent.assert_called_once_with("", "clusterrole.rbac.authorization.k8s.io", "occupied")
        k.sync.assert_not_called()

    def test_kek_requires_base64_text_inside_kubernetes_base64(self):
        k = Mock()
        raw = bytes(range(32))
        for value, valid in (
            (base64.b64encode(raw), True),
            (raw, False),
            (base64.b64encode(raw) + b"\n", False),
        ):
            k.get.return_value = {
                "metadata": {"uid": "key", "resourceVersion": "7"},
                "data": {"key-encryption-key": base64.b64encode(value)},
            }
            if valid:
                self.assertEqual(
                    bootstrap.check_secret(k, "openshell-kek", ["key-encryption-key"]),
                    {"uid": "key", "version": "7"},
                )
            else:
                with self.assertRaises((bootstrap.Stop, ValueError)):
                    bootstrap.check_secret(k, "openshell-kek", ["key-encryption-key"])


class IdentityTest(unittest.TestCase):
    def setUp(self):
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.owner = Path(private.name)
        self.key = os.urandom(32).hex()
        (self.owner / "admin-service-key").write_text(self.key)
        (self.owner / "admin-service-key").chmod(0o600)
        self.image = "registry.example.org/controller@sha256:" + "a" * 64
        self.pod = {
            "metadata": {
                "name": "api-pod",
                "ownerReferences": [
                    {"controller": True, "kind": "ReplicaSet", "uid": "rs", "name": "api-rs"}
                ],
                "annotations": {"openclaw.dev/installation-id": "ignore-this-annotation"},
            },
            "spec": {"containers": [{"name": "api", "image": self.image}]},
            "status": {"podIP": "10.0.0.5", "conditions": [{"type": "Ready", "status": "True"}]},
        }
        self.k = Mock()
        self.k.get.return_value = {
            "metadata": {
                "uid": "rs",
                "ownerReferences": [{"controller": True, "kind": "Deployment", "uid": "api"}],
            }
        }

    def read(self, response):
        self.k.call.side_effect = [json.dumps({"items": [self.pod]}), json.dumps(response)]
        return bootstrap.authenticated_id(self.k, "api", self.image, "pinned-helper", self.owner)

    def test_only_authenticated_api_identity_is_accepted_and_key_uses_stdin(self):
        self.assertEqual(self.read({"data": {"id": ID}}), ID)
        call = self.k.call.call_args
        self.assertEqual(
            call.args,
            (
                "oce-system",
                "exec",
                "-i",
                "api-pod",
                "-c",
                "api",
                "--",
                "node",
                "--input-type=module-typescript",
                "-e",
                "pinned-helper",
            ),
        )
        self.assertEqual(
            json.loads(call.kwargs["data"]),
            {
                "method": "GET",
                "path": "/installation",
                "key": self.key,
                "ip": "10.0.0.5",
                "responseMode": "body",
            },
        )
        with self.assertRaises(bootstrap.Stop):
            self.read({"data": {"id": "not-an-installation"}})

    def test_never_send_key_to_replaced_replica_or_unexpected_image(self):
        for field in ("replica", "image"):
            with self.subTest(field=field):
                self.k.reset_mock()
                self.k.get.return_value["metadata"]["uid"] = "other" if field == "replica" else "rs"
                if field == "image":
                    self.pod["spec"]["containers"][0]["image"] = "other"
                with self.assertRaises(bootstrap.Stop):
                    self.read({"data": {"id": ID}})
                self.assertEqual(self.k.call.call_count, 1)

    def test_failed_hook_cannot_reuse_a_completed_job(self):
        result = {
            "status": {
                "operationState": {
                    "syncResult": {
                        "resources": [
                            {
                                "kind": "Job",
                                "namespace": "oce-system",
                                "name": "oce-verify",
                                "syncPhase": "Sync",
                                "hookPhase": "Failed",
                            }
                        ]
                    }
                }
            }
        }
        with self.assertRaisesRegex(bootstrap.Stop, "No successful verification"):
            bootstrap.verify_hook(self.k, result, ID, None)
        self.k.get.assert_not_called()


class RecoveryTest(unittest.TestCase):
    def fixture_client(self, root):
        client = root / "kubectl"
        client.write_text("#!/bin/sh\nexit 77\n")
        client.chmod(0o700)
        return client

    def test_relative_plugin_paths_fail_before_contact_even_beside_an_allowed_name(self):
        # Stock kubectl accepts the bare match even with a relative path in
        # the same list. The OCE prerequisite check rejects that entire policy.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "approved"
            policy = {
                "apiVersion": "kubectl.config.k8s.io/v1beta1",
                "kind": "Preference",
                "credentialPluginPolicy": "Allowlist",
                "credentialPluginAllowlist": [{"name": "aws"}, {"name": "bin/aws"}],
            }
            with patch.dict(os.environ, KUBERC=str(source), KUBECTL_KUBERC="true"), patch.object(
                bootstrap, "run"
            ) as command:
                source.write_bytes(bootstrap.encode(policy))
                with self.assertRaisesRegex(bootstrap.Stop, "policy-only"):
                    bootstrap.Cluster({}, source, root, Mock())
                command.assert_not_called()
                policy["credentialPluginAllowlist"][1]["name"] = "/opt/bin/aws"
                source.write_bytes(bootstrap.encode(policy))
                staged, approved = bootstrap.pin_policy(source, root)
                self.assertEqual(staged.read_bytes(), approved)
                self.assertEqual(approved, source.read_bytes())

    def test_policy_withdrawal_or_client_replacement_stops_the_next_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "approved"
            raw = json.dumps(
                {
                    "apiVersion": "kubectl.config.k8s.io/v1beta1",
                    "kind": "Preference",
                    "credentialPluginPolicy": "Allowlist",
                    "credentialPluginAllowlist": [{"name": "aws"}],
                }
            ).encode()
            source.write_bytes(raw)
            config = {
                "cluster": {
                    "name": "test",
                    "endpoint": "https://example.invalid",
                    "region": "us-east-2",
                    "certificate_authority_data": "fixture",
                },
                "namespaces": dict.fromkeys(
                    ["argocd", "cert-manager", "envoy-gateway-system", "agent-sandbox-system", "oce-system"],
                    "uid",
                ),
                "secret_store": None,
            }
            client = self.fixture_client(root)
            with patch.dict(
                os.environ, PATH=str(root), KUBECTL_KUBERC="true", KUBERC=str(source)
            ), patch.object(bootstrap, "run") as command:
                command.side_effect = [
                    b'{"clientVersion":{"gitVersion":"v1.35.0","platform":"linux/amd64"}}'
                ] + [b'{"metadata":{"uid":"uid"}}'] * len(config["namespaces"])
                cluster = bootstrap.Cluster(config, source, root, Mock())
                self.assertEqual(command.call_args.args[1], str(client))
                command.reset_mock()
                for path in (source, root / "kuberc"):
                    with self.subTest(path=path):
                        path.write_text('{"credentialPluginPolicy":"DenyAll"}')
                        with self.assertRaisesRegex(bootstrap.Stop, "policy changed"):
                            cluster.create({"kind": "ConfigMap", "metadata": {"name": "example"}})
                        path.unlink()
                        with self.assertRaisesRegex(bootstrap.Stop, "unavailable"):
                            cluster.get("argocd", "application", "oce")
                        path.symlink_to(root / "kubeconfig")
                        with self.assertRaisesRegex(bootstrap.Stop, "unavailable"):
                            cluster.get("argocd", "application", "oce")
                        path.unlink()
                        path.write_bytes(raw)
                # A package update can replace the binary while leaving PATH
                # and the approved policy untouched.
                client.rename(root / "previous")
                self.fixture_client(root)
                with self.assertRaisesRegex(bootstrap.Stop, "executable changed"):
                    cluster.get("argocd", "application", "oce")
                command.assert_not_called()

    def test_pending_attempt_and_wrong_phase_refuse_before_contact(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            platform = root / "platform.json"
            platform.write_text("{}")
            platform.chmod(0o600)
            args = Mock(run_dir=root, stage="activate")
            with patch.object(bootstrap, "Cluster") as cluster:
                with self.assertRaisesRegex(bootstrap.Stop, "Wrong phase"):
                    bootstrap.execute(args)
                (root / "argo/pending.json").write_text("{}")
                args.stage = "dependencies"
                with self.assertRaisesRegex(bootstrap.Stop, "Unresolved attempt"):
                    bootstrap.execute(args)
                cluster.assert_not_called()

    def test_timeout_leaves_an_intent_without_credentials_or_a_success_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            names = ["argocd", "cert-manager", "envoy-gateway-system", "agent-sandbox-system", "oce-system"]
            config = {
                "cluster": {
                    "name": "test",
                    "endpoint": "https://example.invalid",
                    "region": "us-east-2",
                    "certificate_authority_data": "fixture",
                },
                "namespaces": dict.fromkeys(names, "uid"),
                "secret_store": None,
            }
            platform = root / "platform.json"
            platform.write_text(json.dumps(config))
            platform.chmod(0o600)
            args = Mock(run_dir=root, stage="dependencies", policy=root / "policy")
            args.policy.write_text(
                json.dumps(
                    {
                        "apiVersion": "kubectl.config.k8s.io/v1beta1",
                        "kind": "Preference",
                        "credentialPluginPolicy": "Allowlist",
                        "credentialPluginAllowlist": [{"name": "aws"}],
                    }
                )
            )

            def first_write(k, *_):
                k.create(
                    {"kind": "Secret", "metadata": {"name": "example"}, "data": {"key": "private-fixture"}}
                )

            with patch.object(bootstrap, "dependencies", first_write), patch.object(
                bootstrap, "run"
            ) as command:
                command.side_effect = (
                    [b'{"clientVersion":{"gitVersion":"v1.35.0","platform":"linux/amd64"}}']
                    + [b'{"metadata":{"uid":"uid"}}'] * len(names)
                    + [bootstrap.Stop("timeout")]
                )
                self.fixture_client(root)
                with patch.dict(
                    os.environ, PATH=str(root), KUBECTL_KUBERC="true", KUBERC=str(args.policy)
                ), self.assertRaisesRegex(bootstrap.Stop, "timeout"):
                    bootstrap.execute(args)
                self.assertNotIn("private-fixture", str(command.call_args.args))
                self.assertIn(b"private-fixture", command.call_args.kwargs["data"])
                pending = (root / "argo/pending.json").read_text()
                self.assertEqual(json.loads(pending)["stage"], "dependencies")
                self.assertNotIn("private-fixture", pending)
                self.assertFalse((root / "argo/state.json").exists())
                with self.assertRaisesRegex(bootstrap.Stop, "Unresolved attempt"):
                    bootstrap.execute(args)
                self.assertEqual(command.call_count, len(names) + 2)

    def test_site_commit_checks_actual_tracked_bytes_and_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote = "https://git.example.org/team/site.git"

            def git(*args):
                return subprocess.check_output(["git", "-C", directory, *args]).decode().strip()

            git("init", "-q")
            git("remote", "add", "origin", remote)
            (root / "oce").mkdir()
            (root / "oce/values.yaml").write_bytes(b"{}\n")
            git("add", "oce/values.yaml")
            git("-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", "commit", "-qm", "site")
            revision = git("rev-parse", "HEAD")
            (root / "oce/values.yaml").write_bytes(b"changed\n")
            bootstrap.site_commit(root, remote, revision, b"{}\n")
            for repo, pin, expected in (
                (remote, "main", b"{}\n"),
                (remote, revision, b"changed\n"),
                ("https://other.example.org/site.git", revision, b"{}\n"),
            ):
                with self.assertRaises(bootstrap.Stop):
                    bootstrap.site_commit(root, repo, pin, expected)


if __name__ == "__main__":
    unittest.main()
