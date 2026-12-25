from __future__ import annotations

import ctypes
import json
import os
import platform
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from agentic_env import isolated_omp, isolation_client
from agentic_env.stack_metadata import OMP_VERSION


class IsolatedOmpTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.instance = self.root / "instance"
        self.manifest = self.instance / "manifest.json"
        self.binary = self.root / "omp"
        self.binary.write_bytes(b"\x7fELFtest snapshot")
        self.binary.chmod(0o700)
        self.archive = self.root / "release.tar.gz"
        # Exercise publication on either host without executing Linux binaries or claiming kernel enforcement.
        self.enterContext(patch.object(isolated_omp, "_tool_dirs", side_effect=lambda release: [str(release)]))
        self.enterContext(patch.object(isolated_omp, "verified_download", return_value=nullcontext(self.archive)))
        self.release_with_output(f"omp/{OMP_VERSION}")

    def release_with_output(self, version: str, status: int = 0) -> None:
        nono = self.root / "nono"
        nono.write_text(f"#!/bin/sh\necho '{version}'\nexit {status}\n")
        with tarfile.open(self.archive, "w:gz") as archive:
            archive.add(nono, arcname="release/nono")

    def initialize(self) -> isolated_omp._Snapshot:
        isolated_omp._initialize(self.instance, self.project, str(self.binary))
        return isolated_omp._load(self.instance)

    def invoke(self, *args: str) -> int:
        with patch.object(isolated_omp, "_host_check"):
            return isolated_omp.main(["--instance", str(self.instance), *args])

    def test_changed_policy_or_executable_never_launches(self) -> None:
        snapshot = self.initialize()
        for name in ("policy.json", "nono", "omp"):
            with self.subTest(name=name):
                path = snapshot.release / name
                path.chmod(0o700)
                original = path.read_bytes()
                path.write_text("unreviewed replacement")
                with patch.object(subprocess, "run") as launch, patch.object(isolated_omp, "gateway") as start:
                    self.assertEqual(self.invoke("run"), 1)
                    self.assertEqual(self.invoke("login"), 1)
                    self.assertEqual(self.invoke("update", "--omp", str(self.binary)), 1)
                    launch.assert_not_called()
                    start.assert_not_called()
                path.write_bytes(original)

    def test_manifest_cannot_omit_integrity_checks_or_adopt_direct_login_state(self) -> None:
        self.initialize()
        data = json.loads(self.manifest.read_text())
        del data["sha256"]["policy.json"]
        self.manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            isolated_omp._load(self.instance)
        self.manifest.write_text(json.dumps({"project": str(self.project), "nono_version": "0.81.0"}))
        with self.assertRaisesRegex(ValueError, "legacy"):
            isolated_omp._load(self.instance, updating=True)

    def test_instance_symlinks_and_writable_control_paths_are_rejected(self) -> None:
        alias = self.root / "alias"
        alias.symlink_to(self.project, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "canonical"):
            isolated_omp._canonical(alias / "control")
        for instance, project in (
            (self.project / "control", self.project),
            (self.root, self.project),
            (self.instance, Path.home().resolve()),
            (Path("/usr/local/private"), self.project),
            (self.instance, Path(isolated_omp.__file__).resolve().parent),
        ):
            with self.subTest(instance=instance, project=project), self.assertRaises(ValueError):
                isolated_omp._guard_paths(instance, project)
        self.initialize()
        for name in ("vault", "runtime", "broker"):
            directory = self.instance / name
            saved = directory.rename(self.instance / "previous")
            directory.symlink_to(self.project, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "directory changed"):
                isolated_omp._load(self.instance)
            directory.unlink()
            saved.rename(directory)

    def test_project_cannot_grant_host_authority_even_through_a_relocated_store(self) -> None:
        home = self.root / "home"
        home.mkdir()
        (home / ".ssh").mkdir()
        (home / ".dotfiles").symlink_to(self.project, target_is_directory=True)
        with patch.object(Path, "home", return_value=home):
            for path in (home / ".ssh", self.project, Path("/usr/bin")):
                with self.subTest(path=path):
                    self.assertEqual(self.invoke("init", "--project", str(path), "--omp", str(self.binary)), 1)
                    self.assertFalse(self.instance.exists())

    def test_untrusted_omp_is_not_promoted_to_host_service(self) -> None:
        local = self.binary.rename(self.project / "omp")
        self.binary.symlink_to(local)
        with patch.object(subprocess, "run") as launch:
            for path in (local, self.binary):
                self.assertEqual(self.invoke("init", "--project", str(self.project), "--omp", str(path)), 1)
                self.assertFalse(self.instance.exists())
            launch.assert_not_called()

    def test_unsupported_host_never_launches(self) -> None:
        with patch.object(platform, "system", return_value="Darwin"), patch.object(subprocess, "run") as launch:
            self.assertEqual(isolated_omp.main(["--instance", str(self.instance), "run"]), 1)
            launch.assert_not_called()
        with (
            patch.object(platform, "system", return_value="Linux"),
            patch.object(platform, "machine", return_value="x86_64"),
            patch.object(os, "geteuid", return_value=1000) as uid,
            patch.object(ctypes, "CDLL") as libc,
        ):
            libc.return_value.syscall.return_value = 5
            with self.assertRaisesRegex(ValueError, "ABI >= 6"):
                isolated_omp._host_check()
            uid.return_value = 0
            libc.return_value.syscall.return_value = 6
            with self.assertRaisesRegex(ValueError, "not root"):
                isolated_omp._host_check()

    def test_supervisor_child_does_not_inherit_operator_authority(self) -> None:
        hostile = {
            "OPENAI_API_KEY": "secret",
            "NONO_ALLOW": "/",
            "NONO_CAPABILITY_ELEVATION": "true",
            "SSH_AUTH_SOCK": "operator-socket",
            "PYTHONPATH": "poison",
            "OMP_AUTH_BROKER_TOKEN": "personal",
        }
        with patch.dict(os.environ, hostile | {"PATH": str(self.project)}):
            result = subprocess.run(
                [sys.executable, "-I", "-c", "import json, os; print(json.dumps(dict(os.environ)))"],
                env=isolated_omp._environment(self.instance / "broker"),
                capture_output=True,
                text=True,
                check=True,
            )
        actual = json.loads(result.stdout)
        self.assertFalse(hostile.keys() & actual.keys())
        self.assertEqual(actual["PATH"], "/usr/bin:/bin")
        self.assertEqual(actual["HOME"], str(self.instance / "broker"))

    def test_initialization_refuses_collision_and_rolls_back_enforcement_failure(self) -> None:
        self.instance.mkdir()
        sentinel = self.instance / "operator-state"
        sentinel.write_text("preserve")
        with self.assertRaises(FileExistsError):
            self.initialize()
        self.assertEqual(sentinel.read_text(), "preserve")
        sentinel.unlink()
        self.instance.rmdir()
        self.release_with_output("failure", status=1)
        with self.assertRaises(subprocess.CalledProcessError):
            self.initialize()
        self.assertFalse(self.instance.exists())
        self.assertEqual(list(self.project.iterdir()), [])

    def test_update_refreshes_only_verified_release_and_preserves_login(self) -> None:
        original = self.initialize()
        login = original.vault / "agent.db"
        login.write_bytes(b"dedicated")
        state = self.instance / "runtime" / "state" / "sentinel"
        state.write_bytes(b"preserved")
        self.binary.write_bytes(b"\x7fELFnew snapshot")
        data = json.loads(self.manifest.read_text())
        for field, value in (("nono_version", "0.83.0"), ("omp_version", "omp/18.18.7")):
            self.manifest.write_text(json.dumps(data | {field: value}))
            with self.assertRaisesRegex(ValueError, "run update"):
                isolated_omp._load(self.instance)
        self.release_with_output("omp/99.0.0")
        self.assertEqual(self.invoke("update", "--omp", str(self.binary)), 0)
        current = isolated_omp._load(self.instance)
        self.assertEqual(current.version, "omp/99.0.0")
        self.assertEqual(current.omp.read_bytes(), self.binary.read_bytes())
        self.assertFalse(original.release.exists())
        self.assertEqual(current.project, self.project)
        self.assertEqual(login.read_bytes(), b"dedicated")
        self.assertEqual(state.read_bytes(), b"preserved")

    def test_failed_upgrade_keeps_previous_executable_and_manifest(self) -> None:
        self.release_with_output("omp/99.1.0")
        old = self.initialize()
        manifest = self.manifest.read_bytes()
        for version in ("omp/18.18.7", "nono/99.8.9", "omp/99.0.0", "omp/99.2.0-rc.1"):
            with self.subTest(version=version):
                self.release_with_output(version)
                self.assertEqual(self.invoke("update", "--omp", str(self.binary)), 1)
        self.release_with_output("omp/99.2.0")
        with patch.object(isolated_omp, "write_atomic_text", return_value=False):
            self.assertEqual(self.invoke("update", "--omp", str(self.binary)), 1)
        self.assertEqual(self.manifest.read_bytes(), manifest)
        self.assertEqual(isolated_omp._load(self.instance), old)
        self.assertEqual(list(self.instance.glob("release-*")), [old.release])

    def test_login_is_fixed_and_outside_both_writable_grants(self) -> None:
        snapshot = self.initialize()
        with patch.object(subprocess, "run") as launch, patch.dict(os.environ, {"OMP_AUTH_BROKER_URL": "personal"}):
            launch.return_value.returncode = 7
            self.assertEqual(self.invoke("login"), 7)
            for args in (["login", "openai-codex-device"], ["auth-broker", "login", "openai-codex-device"], ["setup"]):
                with self.subTest(args=args):
                    self.assertEqual(self.invoke("run", "--", *args), 1)
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0], [snapshot.omp, "auth-broker", "login", "openai-codex-device"])
            self.assertEqual(launch.call_args.kwargs["cwd"], snapshot.vault)
            env = launch.call_args.kwargs["env"]
            self.assertEqual(env["HOME"], str(snapshot.vault))
            self.assertEqual(env["PI_CODING_AGENT_DIR"], str(snapshot.vault / "agent"))
            self.assertNotIn("OMP_AUTH_BROKER_URL", env)

    def test_authenticated_profile_is_ephemeral_and_never_grants_broker_or_vault(self) -> None:
        snapshot = self.initialize()
        route = "http://127.0.0.1:51312"
        with (
            patch.object(isolated_omp, "gateway", return_value=nullcontext((route, "limited-client"))),
            isolated_omp._session(snapshot, authenticated=True) as (policy, env),
        ):
            self.assertEqual(env["AGENTIC_GATEWAY_CLIENT"], "limited-client")
            self.assertNotIn("limited-client", policy.read_text())
            profile = json.loads(policy.read_text())
            self.assertEqual(profile["filesystem"]["allow"], [str(self.project), str(self.instance / "runtime")])
            self.assertNotIn(str(snapshot.vault), policy.read_text())
            self.assertNotIn("AGENTIC_GATEWAY_CLIENT", profile["environment"]["allow_vars"])
            self.assertFalse({"auth.openai.com", "chatgpt.com"} & set(profile["network"]["allow_domain"]))
            self.assertNotIn("open_port", profile["network"])
            credential = profile["network"]["custom_credentials"]["isolated"]
            self.assertEqual(credential["upstream"], route)
            self.assertEqual(
                credential["endpoint_rules"],
                [{"method": "GET", "path": "/v1/pi/models"}, {"method": "POST", "path": "/v1/pi/stream"}],
            )
            for namespace in ("mounts", "network", "ipc", "uts"):
                self.assertTrue(profile["linux"]["isolate"][namespace])
            self.assertEqual(profile["linux"]["af_unix_mediation"], "pathname")
            self.assertFalse(any(key.startswith("unix_socket") for key in profile["filesystem"]))
            self.assertTrue(profile["security"]["session_socket_auth"])
            self.assertFalse(profile["security"]["capability_elevation"])
        self.assertFalse(policy.exists())
        self.assertNotIn(route, (snapshot.release / "policy.json").read_text())

    def test_client_rebinds_only_managed_config_and_requires_a_session_phantom(self) -> None:
        script = Path(isolation_client.__file__).read_text()
        env = {
            "PI_CODING_AGENT_DIR": str(self.project),
            "ISOLATED_API_KEY": "session-token",
            "NONO_PROXY_TOKEN": "session-token",
        }
        command = [
            sys.executable,
            "-I",
            "-c",
            script,
            sys.executable,
            "-I",
            "-c",
            "import os, sys; print(sys.argv[1], os.environ.get('OMP_SKIP_SETUP'))",
            "a b",
        ]
        models = self.project / "models.yml"
        for port in (4100, 5100):
            env["ISOLATED_BASE_URL"] = f"http://127.0.0.1:{port}/isolated"
            result = subprocess.run(command, env=env, text=True, capture_output=True, check=True)
            self.assertEqual(result.stdout.strip(), "a b 1")
            self.assertNotIn("session-token", models.read_text())
            self.assertEqual(
                json.loads(models.read_text().split("\n", 1)[1])["providers"]["openai-codex"],
                {"baseUrl": env["ISOLATED_BASE_URL"], "transport": "pi-native", "apiKey": "ISOLATED_API_KEY"},
            )
        for key in ("ISOLATED_API_KEY", "ISOLATED_BASE_URL", "AGENTIC_GATEWAY_CLIENT"):
            result = subprocess.run(command, env=env | {key: "unexpected"}, text=True, capture_output=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
        models.write_text("operator configuration")
        self.assertNotEqual(subprocess.run(command, env=env, capture_output=True, check=False).returncode, 0)
        self.assertEqual(models.read_text(), "operator configuration")


if __name__ == "__main__":
    unittest.main()
