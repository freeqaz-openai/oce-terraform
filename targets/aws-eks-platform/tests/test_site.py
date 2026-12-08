"""Run the offline handoff against a disposable private session and real local Git."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

from test_bootstrap_oce import ID, ROOT, bootstrap


class SiteTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.env = {
            "HOME": str(root),
            "PATH": os.environ["PATH"],
            "GIT_ALLOW_PROTOCOL": "",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        self.site = root / "site"
        self.site.mkdir()
        self.target = self.site / "oce/values.yaml"
        remote = "https://git.example.invalid/site.git"
        self.git("init", "-q")
        self.git("remote", "add", "origin", remote)
        self.run_dir = root / "run"
        self.data = self.run_dir / "argo"
        self.run_dir.mkdir(mode=0o700)
        self.data.mkdir(mode=0o700)
        spec = {"sources": [{}, {"repoURL": remote}]}
        config = bootstrap.encode({"applications": {"occ/application": {"spec": spec}}})
        self.save(self.run_dir / "platform.json", config)
        self.state = {"phase": "prepared", "config": sha256(config).hexdigest()}
        self.stage("bootstrap")
        self.record()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.site, *args], env=self.env).decode().strip()

    def save(self, path, content):
        path.write_bytes(content)
        path.chmod(0o600)

    def record(self):
        self.save(self.data / "state.json", bootstrap.encode(self.state))

    def stage(self, phase):
        values = {"installation": {}, "worker": {}, "controlPlane": {}}
        identity = "" if phase == "bootstrap" else ID

        cluster = Mock()
        cluster.create.return_value = {"metadata": {"uid": phase}}
        bootstrap.stage(cluster, self.state, self.data, values, {"private": "never-export"}, identity)
        for suffix in ("values.yaml", "installation.json"):
            (self.data / f"{phase}-{suffix}").chmod(0o600)

    def command(self, expected, success=True):
        result = subprocess.run(
            [
                ROOT / "scripts/bootstrap-oce",
                "--run-dir",
                self.run_dir,
                "--policy",
                "/unused",
                "site",
                "--site",
                self.site,
            ],
            capture_output=True,
            text=True,
            env=self.env,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0 if success else 1, output)
        self.assertIn(expected, output)
        self.assertNotIn("never-export", output)
        self.assertEqual((self.data / "state.json").read_bytes(), bootstrap.encode(self.state))
        return output

    def bind(self):
        self.command("before bootstrap")
        self.git("add", "oce/values.yaml")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "site")
        self.state.update(
            phase="bootstrapped", revision=self.git("rev-parse", "HEAD"), id=ID, bootstrap_uid="job1"
        )
        self.record()
        self.assertIn(ID, self.command("run bind"))
        self.stage("verify")
        self.state.update(phase="bound")
        self.record()

    def test_both_local_changes_resume_without_staging_or_advancing(self):
        self.command("before bootstrap")
        self.assertEqual(self.target.read_bytes(), (self.data / "bootstrap-values.yaml").read_bytes())
        self.command("already present")
        self.bind()
        self.command("before activate")
        self.assertEqual(self.target.read_bytes(), (self.data / "verify-values.yaml").read_bytes())
        self.assertNotIn(b"never-export", self.target.read_bytes())
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")
        self.command("already present")
        self.state.update(phase="active", verify_uid="job2", accepted={"private": "never-export"})
        self.record()
        receipt = self.command("last recorded phase is active")
        self.assertEqual(
            json.loads(receipt.splitlines()[0]), {"id": ID, "bootstrap_uid": "job1", "verify_uid": "job2"}
        )

    def test_activation_cannot_export_extra_values_even_with_a_matching_digest(self):
        self.bind()
        previous = self.target.read_bytes()
        path = self.data / "verify-values.yaml"
        extra = bootstrap.encode({**json.loads(path.read_bytes()), "unrelated": "never-export"})
        self.save(path, extra)
        self.state["verify"]["values"] = sha256(extra).hexdigest()
        self.record()
        self.command("Unexpected changes beyond", False)
        self.assertEqual(self.target.read_bytes(), previous)

    def test_refuses_a_private_run_directory_inside_the_site(self):
        moved = self.site / "private"
        self.run_dir.rename(moved)
        self.run_dir = moved
        self.data = moved / "argo"
        self.command("outside Git", False)
        self.assertFalse(self.target.exists())

    def test_pending_changed_values_or_wrong_origin_never_create_site_file(self):
        pending = self.data / "pending.json"
        pending.touch()
        self.command("Unresolved attempt", False)
        pending.unlink()
        values = self.data / "bootstrap-values.yaml"
        original = values.read_bytes()
        values.write_bytes(b"changed")
        self.command("Staged site settings changed", False)
        values.write_bytes(original)
        self.git("remote", "set-url", "origin", "https://git.example.invalid/other")
        self.command("Wrong site repository", False)
        self.assertFalse(self.target.parent.exists())

    def test_changed_handoff_and_missing_phase_cannot_prepare_values(self):
        self.state.update(phase="dependencies")
        self.record()
        self.command("Complete dependencies and prepare first", False)
        self.state.update(phase="prepared", config="changed")
        self.record()
        self.command("Changed platform handoff", False)
        self.assertFalse(self.target.parent.exists())

    def test_occupied_or_linked_destinations_are_preserved(self):
        self.target.parent.symlink_to(self.run_dir)
        self.command("regular oce directory", False)
        self.assertFalse((self.run_dir / "values.yaml").exists())
        self.target.parent.unlink()
        self.target.parent.mkdir()
        self.target.symlink_to(self.run_dir / "platform.json")
        self.command("regular site file", False)
        self.target.unlink()
        self.target.write_bytes(b"occupied")
        self.command("existing site file", False)
        self.assertEqual(self.target.read_bytes(), b"occupied")

    def test_verify_refuses_drift_in_base_worktree_and_index(self):
        self.bind()
        revision = self.state["revision"]
        self.state.update(revision="0" * 40)
        self.record()
        self.command("reviewed bootstrap commit", False)
        self.state.update(revision=revision)
        self.record()
        self.target.write_bytes(b"local")
        self.command("Preserve local changes", False)
        self.assertEqual(self.target.read_bytes(), b"local")
        self.git("add", "oce/values.yaml")
        self.target.write_bytes((self.data / "bootstrap-values.yaml").read_bytes())
        self.command("Review staged changes", False)
        self.assertEqual(self.git("show", ":oce/values.yaml"), "local")
