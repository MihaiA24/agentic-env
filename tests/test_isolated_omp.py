from __future__ import annotations

import ctypes
import io
import json
import os
import platform
import signal
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from agentic_env import isolated_omp, isolation_client, isolation_probe
from agentic_env.common import write_atomic_text
from agentic_env.stack_metadata import OMP_VERSION


class IsolatedOmpTests(unittest.TestCase):
    def setUp(self) -> None:
        # Linux masks /tmp inside nono. Keep the fixture path short enough for the Unix socket probe.
        temporary = tempfile.TemporaryDirectory(dir="/var/tmp")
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
        self.verify_gateway = self.enterContext(patch.object(isolated_omp, "_verify_gateway"))
        self.release_with_output(f"omp/{OMP_VERSION}")

    def release_with_output(self, version: str, status: int = 0) -> None:
        self.release_with_script(f"#!/bin/sh\necho '{version}'\nexit {status}\n")

    def release_with_script(self, script: str) -> None:
        nono = self.root / "nono"
        nono.write_text(script)
        with tarfile.open(self.archive, "w:gz") as archive:
            archive.add(nono, arcname="release/nono")

    def initialize(self) -> isolated_omp._Snapshot:
        isolated_omp._publish(self.instance, str(self.binary), new_project=self.project)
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
                with patch.object(subprocess, "Popen") as launch, patch.object(isolated_omp, "gateway") as start:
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
        for pattern in "$*?[]":
            with self.subTest(pattern=pattern), self.assertRaisesRegex(ValueError, "policy patterns"):
                isolated_omp._canonical(self.root / f"private{pattern}")
        for instance, project in (
            (self.project / "control", self.project),
            (self.root, self.project),
            (self.instance, Path.home().resolve()),
            (Path("/usr/local/private"), self.project),
            (Path("/etc/ssl/certs").resolve() / "private-instance", self.project),
            (Path("/tmp/private-instance"), self.project),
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
        with patch.object(subprocess, "Popen") as launch:
            for path in (local, self.binary):
                self.assertEqual(self.invoke("init", "--project", str(self.project), "--omp", str(path)), 1)
                self.assertFalse(self.instance.exists())
            launch.assert_not_called()

    def test_unsupported_host_never_launches(self) -> None:
        with patch.object(platform, "system", return_value="Darwin"), patch.object(subprocess, "Popen") as launch:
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

    def test_interruption_reaps_nono_before_cleaning_staged_state(self) -> None:
        driver = """
import shutil, signal, sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch
from agentic_env import isolated_omp as launcher

signal.signal(signal.SIGHUP, signal.SIG_DFL)
remove = shutil.rmtree
def interrupt_cleanup(path, **kwargs):
    if Path(path).name == "instance" or Path(path).name.startswith("release-"):
        signal.raise_signal(signal.SIGTERM)
        signal.raise_signal(signal.SIGHUP)
    remove(path, **kwargs)
with (
    patch.object(launcher, "_host_check"),
    patch.object(shutil, "rmtree", interrupt_cleanup),
    patch.object(launcher, "_tool_dirs", side_effect=lambda release: [str(release)]),
    patch.object(launcher, "verified_download", return_value=nullcontext(Path(sys.argv[1]))),
):
    sys.exit(launcher.main(sys.argv[2:]))
"""
        for action, sig in (("init", signal.SIGHUP), ("update", signal.SIGTERM)):
            with self.subTest(action=action):
                if action == "update":
                    self.release_with_output(f"omp/{OMP_VERSION}")
                    original = self.initialize()
                self.release_with_script(
                    "#!/bin/sh\ntrap 'echo stopped > stopped; exit 0' TERM\n"
                    f'kill -{int(sig)} "$PPID"\nwhile :; do sleep 0.05; done\n'
                )
                args = [action, "--omp", str(self.binary)]
                if action == "init":
                    args += ["--project", str(self.project)]
                result = subprocess.run(
                    [sys.executable, "-c", driver, str(self.archive), "--instance", str(self.instance), *args],
                    timeout=10,
                    check=False,
                )
                self.assertEqual(result.returncode, 128 + sig)
                marker = self.project / "stopped"
                self.assertEqual(marker.read_text(), "stopped\n")
                marker.unlink()
                if action == "init":
                    self.assertFalse(self.instance.exists())
                else:
                    self.assertEqual(isolated_omp._load(self.instance), original)
                    self.assertEqual(list(self.instance.glob("release-*")), [original.release])

    def test_signal_during_manifest_switch_never_deletes_the_published_release(self) -> None:
        original = self.initialize()

        def interrupt(path: Path, content: str, *, dry_run: bool, backup: bool) -> bool:
            result = write_atomic_text(path, content, dry_run=dry_run, backup=backup)
            signal.raise_signal(signal.SIGTERM)
            return result

        with patch.object(isolated_omp, "write_atomic_text", interrupt), self.assertRaises(SystemExit):
            self.invoke("update", "--omp", str(self.binary))
        self.assertNotEqual(isolated_omp._load(self.instance).release, original.release)
        self.assertFalse(original.release.exists())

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

    def test_incompatible_gateway_does_not_replace_a_usable_snapshot(self) -> None:
        old = self.initialize()
        manifest = self.manifest.read_bytes()
        self.release_with_output("omp/99.0.0")
        self.verify_gateway.side_effect = ValueError("unsupported [/clients] [redacted]")
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(self.invoke("update", "--omp", str(self.binary)), 1)
        self.assertIn("[/clients] [redacted]", " ".join(output.getvalue().split()))
        candidate, home = self.verify_gateway.call_args.args
        self.assertNotEqual(candidate, old.omp)
        self.assertNotEqual(home, old.vault)
        self.assertFalse(home.exists())
        self.assertEqual(self.manifest.read_bytes(), manifest)
        self.assertEqual(list(self.instance.glob("release-*")), [old.release])
        self.assertEqual(self.invoke("run", "--", "--version"), 0)

    def test_check_without_enforcement_fails_at_the_outside_canary(self) -> None:
        self.release_with_script(
            '#!/bin/sh\nwhile [ "$1" != -- ]; do shift; done\nshift\n'
            f'if [ "$2" = --version ]; then echo omp/{OMP_VERSION}; exit; fi\n'
            'exec "$@" 2>probe-error\n'
        )
        self.initialize()
        self.assertNotEqual(self.invoke("check"), 0)
        self.assertIn("outside content read: unexpectedly allowed", (self.project / "probe-error").read_text())
        self.assertFalse(list(self.project.glob(".check-*")))

    def test_check_detects_host_connection_even_if_child_claims_success(self) -> None:
        self.release_with_script(
            f"#!{sys.executable}\n"
            "import json, os, socket, sys\nfrom pathlib import Path\n"
            f"if sys.argv[-1] == '--version': print('omp/{OMP_VERSION}'); sys.exit()\n"
            "args = json.loads(sys.argv[-1])\n"
            "Path(args['project'], args['output']).write_text(args['nonce'])\n"
            "Path('seeded').write_text(json.dumps([args['gateway'], sorted(os.environ), "
            "os.environ['AGENTIC_GATEWAY_CLIENT'] == 'limited-client']))\n"
            "socket.create_connection(('127.0.0.1', args['host_port'])).close()\n"
        )
        self.initialize()
        for args in ([], ["--gateway"]):
            with (
                self.subTest(args=args),
                patch.object(
                    isolated_omp, "gateway", return_value=nullcontext(("http://127.0.0.1:4102", "limited-client"))
                ),
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(self.invoke("check", *args), 1)
                self.assertIn("host loopback", " ".join(output.getvalue().split()))
                active, names, preserved = json.loads((self.project / "seeded").read_text())
                self.assertTrue(set(isolation_probe.FORBIDDEN_ENVIRONMENT).issubset(names))
                self.assertEqual((active, preserved), (bool(args), bool(args)))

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
            self.assertEqual(profile["environment"]["set_vars"]["GIT_CONFIG_NOSYSTEM"], "1")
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
