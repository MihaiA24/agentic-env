from __future__ import annotations

import contextlib
import hashlib
import os
import platform
import shlex
import sys
import tempfile
import threading
import unittest
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock, patch

from agentic_env import install_agents, stack_metadata


@patch("agentic_env.install_agents.warn")
@patch("agentic_env.install_agents.cmd_exists", return_value=True)
class InstallHermesTests(unittest.TestCase):
    @patch("agentic_env.install_agents.run_remote_script")
    @patch("agentic_env.install_agents.cmd_version_at_least", return_value=True)
    def test_version_at_or_above_floor_is_left_alone(
        self, _at_least: MagicMock, remote_script: MagicMock, _exists: MagicMock, _warn: MagicMock
    ) -> None:
        self.assertTrue(install_agents._install_hermes(True))
        remote_script.assert_not_called()

    @patch("agentic_env.install_agents.run_remote_script", return_value=True)
    @patch("agentic_env.install_agents.cmd_version_at_least", return_value=False)
    def test_version_below_floor_converges_and_fails_when_still_below(
        self, _at_least: MagicMock, remote_script: MagicMock, _exists: MagicMock, _warn: MagicMock
    ) -> None:
        self.assertFalse(install_agents._install_hermes(True))
        remote_script.assert_called_once()
        self.assertIn("--commit", remote_script.call_args.kwargs["interpreter_args"])


class HermesCheckoutExistsTests(unittest.TestCase):
    def test_detects_the_directory_the_installer_uses(self) -> None:
        # Passing the tag to an existing checkout aborts the installer's update
        # path, so detection must check the directory the installer will use.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "hermes-home"
            (home / "hermes-agent").mkdir(parents=True)
            explicit = root / "explicit"
            with patch.dict(os.environ, {"HERMES_HOME": str(home)}):
                os.environ.pop("HERMES_INSTALL_DIR", None)
                self.assertTrue(install_agents._hermes_checkout_exists())
                os.environ["HERMES_INSTALL_DIR"] = str(explicit)
                self.assertFalse(install_agents._hermes_checkout_exists())
                explicit.mkdir()
                self.assertTrue(install_agents._hermes_checkout_exists())


@patch("agentic_env.install_agents._validate_remote_contract", return_value=True)
@patch("agentic_env.install_agents._install_hermes", return_value=True)
@patch("agentic_env.install_agents._install_omp", return_value=True)
@patch("agentic_env.install_agents._install_claude", return_value=True)
class InstallCodexFailureTests(unittest.TestCase):
    def test_failed_npm_install_fails_codex_and_later_steps_still_run(
        self, claude: MagicMock, _omp: MagicMock, _hermes: MagicMock, _contract: MagicMock
    ) -> None:
        with tempfile.TemporaryDirectory() as temp:
            npm = Path(temp) / "npm"
            npm.write_text(f"#!{sys.executable}\nimport sys\nsys.exit(1)\n", encoding="utf-8")
            npm.chmod(0o755)
            for failure in (None, FileNotFoundError(2, "No such file", "npm")):
                with (
                    self.subTest(failure=failure),
                    patch.dict(os.environ, {"PATH": temp}),
                    patch("agentic_env.install_agents.run", side_effect=failure)
                    if failure
                    else contextlib.nullcontext(),
                ):
                    claude.reset_mock()
                    self.assertEqual(install_agents.main(["--all"]), 1)
                    claude.assert_called_once()


class _ReleaseServer(ThreadingHTTPServer):
    routes: dict[str, tuple[int, dict[str, str], bytes]]
    requests: list[tuple[str, str]]


class _ReleaseHost(BaseHTTPRequestHandler):
    """Serves `server.routes` ({path: (status, headers, body)}) and logs requests."""

    def _respond(self, with_body: bool) -> None:
        server = cast("_ReleaseServer", self.server)
        server.requests.append((self.command, self.path))
        status, headers, body = server.routes.get(self.path, (404, {}, b""))
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        if "Content-Length" not in headers:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if with_body:
            self.wfile.write(body)

    def do_HEAD(self) -> None:
        self._respond(False)

    def do_GET(self) -> None:
        self._respond(True)

    def log_message(self, *args: object) -> None:
        pass


@patch("agentic_env.install_agents.info")
@patch("agentic_env.install_agents.ok")
@patch("agentic_env.install_agents.warn")
class InstallOmpReleaseTests(unittest.TestCase):
    """Drives the real HTTP boundary against a local stand-in for github.com."""

    TAG = "v99.0.0"

    def setUp(self) -> None:
        self.asset = install_agents._omp_asset()
        if self.asset is None:
            self.skipTest("host platform has no OMP release asset")
        server = _ReleaseServer(("127.0.0.1", 0), _ReleaseHost)
        server.routes, server.requests = {}, []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.server = server
        self.origin = f"http://127.0.0.1:{server.server_port}"
        self.base = f"{self.origin}/releases"

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.bin = Path(temporary.name) / "bin"
        for patcher in (
            patch.object(install_agents, "OMP_RELEASES_URL", self.base),
            patch.dict(
                os.environ, {"PI_INSTALL_DIR": str(self.bin), "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def publish(self, version: str = "99.0.0", *, digest: str | None = None) -> bytes:
        binary = f"#!/bin/sh\necho omp/{version}\n".encode()
        sums = (
            f"{'0' * 64}  omp-windows-x64.exe\n{digest or hashlib.sha256(binary).hexdigest()}  {self.asset}\n"
        ).encode()
        download = f"/releases/download/{self.TAG}"
        self.server.routes.update(
            {
                "/releases/latest": (302, {"Location": f"{self.base}/tag/{self.TAG}"}, b""),
                f"/releases/tag/{self.TAG}": (200, {}, b""),
                f"{download}/SHA256SUMS.txt": (200, {}, sums),
                f"{download}/{self.asset}": (200, {}, binary),
            }
        )
        return binary

    def paths(self) -> list[str]:
        # Python 3.12 follows the redirect with GET, 3.13+ keeps HEAD.
        return [path for _, path in self.server.requests]

    def installed_entries(self) -> list[str]:
        # Includes .omp.* temporaries: a failed install must leave none behind.
        return sorted(os.listdir(self.bin)) if self.bin.exists() else []

    def test_installs_latest_tag_verified_against_published_checksums(
        self, warn: MagicMock, ok: MagicMock, info: MagicMock
    ) -> None:
        binary = self.publish()
        # No omp on PATH: --update takes the fresh install.
        with patch.dict(os.environ, {"PATH": str(self.bin)}):
            self.assertTrue(install_agents._install_omp(True, update=True))

        installed = self.bin / "omp"
        self.assertEqual(installed.read_bytes(), binary)
        self.assertTrue(installed.stat().st_mode & 0o111)
        # The redirect alone names the release: no REST lookup, and the
        # resolved tag is the one every asset is fetched from.
        self.assertEqual(
            self.paths(),
            [
                "/releases/latest",
                f"/releases/tag/{self.TAG}",
                f"/releases/download/{self.TAG}/SHA256SUMS.txt",
                f"/releases/download/{self.TAG}/{self.asset}",
            ],
        )

    def test_cache_reuses_bytes_but_resolves_latest_for_each_fresh_install(
        self, warn: MagicMock, ok: MagicMock, info: MagicMock
    ) -> None:
        cache = self.bin.parent / "artifacts"
        with patch.dict(os.environ, {"AGENTIC_ARTIFACT_CACHE": str(cache)}):
            for number, tag in enumerate(("v99.0.0", "v99.0.0", "v99.0.1", "v99.0.0")):
                self.TAG = tag
                binary = self.publish(tag.removeprefix("v"))
                destination = self.bin.parent / f"fresh-{number}"
                with patch.dict(
                    os.environ,
                    {"PI_INSTALL_DIR": str(destination), "PATH": f"{destination}{os.pathsep}{os.environ['PATH']}"},
                ):
                    self.assertTrue(install_agents._install_omp_release())
                self.assertEqual((destination / "omp").read_bytes(), binary)
            self.assertEqual(self.paths().count("/releases/latest"), 4)
            for tag in ("v99.0.0", "v99.0.1"):
                self.assertEqual(self.paths().count(f"/releases/download/{tag}/{self.asset}"), 1)

    def test_below_floor_release_preserves_existing_executable(
        self, warn: MagicMock, ok: MagicMock, info: MagicMock
    ) -> None:
        self.bin.mkdir()
        installed = self.bin / "omp"
        previous = b"#!/bin/sh\necho omp/99.0.0\n"
        installed.write_bytes(previous)
        installed.chmod(0o755)
        self.publish("1.0.0")
        self.assertFalse(install_agents._install_omp_release())
        self.assertEqual(installed.read_bytes(), previous)
        self.assertEqual(sorted(p.name for p in self.bin.iterdir()), ["omp"])

    def test_shadowed_or_missing_path_omp_fails_without_touching_it(
        self, warn: MagicMock, ok: MagicMock, info: MagicMock
    ) -> None:
        # A different omp first on PATH fails even when it meets the floor.
        empty_dir = self.bin.parent / "empty"
        empty_dir.mkdir()
        binary = self.publish()
        for version in ("1.0.0", "99.0.0"):
            shadow_dir = self.bin.parent / f"shadow-{version}"
            shadow_dir.mkdir()
            shadow = shadow_dir / "omp"
            stale = f"#!/bin/sh\necho omp/{version}\n".encode()
            shadow.write_bytes(stale)
            shadow.chmod(0o755)
            for path in (f"{shadow_dir}{os.pathsep}{self.bin}", str(empty_dir)):
                with self.subTest(version=version, path=path), patch.dict(os.environ, {"PATH": path}):
                    self.assertFalse(install_agents._install_omp_release())
                    self.assertEqual((self.bin / "omp").read_bytes(), binary)
                    self.assertEqual(shadow.read_bytes(), stale)

    def test_path_alias_resolving_to_installed_omp_succeeds(
        self, warn: MagicMock, ok: MagicMock, info: MagicMock
    ) -> None:
        alias_dir = self.bin.parent / "alias"
        alias_dir.mkdir()
        (alias_dir / "omp").symlink_to(self.bin / "omp")
        binary = self.publish()
        with patch.dict(os.environ, {"PATH": f"{alias_dir}{os.pathsep}{self.bin}"}):
            self.assertTrue(install_agents._install_omp_release())
        self.assertEqual((self.bin / "omp").read_bytes(), binary)
        self.assertTrue((alias_dir / "omp").is_symlink())

    def test_unverifiable_binary_is_never_installed(self, warn: MagicMock, ok: MagicMock, info: MagicMock) -> None:
        asset_path = f"/releases/download/{self.TAG}/{self.asset}"
        for digest, fetches_asset in (("f" * 64, True), ("not-a-sha256", False)):
            with self.subTest(digest=digest):
                self.publish(digest=digest)
                self.server.requests.clear()
                self.assertFalse(install_agents._install_omp_release())
                self.assertEqual(asset_path in self.paths(), fetches_asset)
                self.assertEqual(self.installed_entries(), [])

    def test_failed_update_preserves_existing_executable(self, warn: MagicMock, ok: MagicMock, info: MagicMock) -> None:
        self.bin.mkdir()
        installed = self.bin / "omp"
        installed.write_bytes(b"previous installation")
        installed.chmod(0o755)
        asset_path = f"/releases/download/{self.TAG}/{self.asset}"
        for failure in ("checksum mismatch", "truncated body", "missing asset"):
            with self.subTest(failure=failure):
                binary = self.publish()
                if failure == "checksum mismatch":
                    self.publish(digest="f" * 64)
                elif failure == "truncated body":
                    headers = {"Content-Length": str(len(binary))}
                    self.server.routes[asset_path] = (200, headers, binary[:-4])
                elif failure == "missing asset":
                    del self.server.routes[asset_path]
                self.assertFalse(install_agents._install_omp_release())
                self.assertEqual(installed.read_bytes(), b"previous installation")
                self.assertEqual(installed.stat().st_mode & 0o777, 0o755)
                self.assertEqual(self.installed_entries(), ["omp"])

    def test_rejects_redirect_that_is_not_a_stable_release_tag(
        self, warn: MagicMock, ok: MagicMock, info: MagicMock
    ) -> None:
        for target in (
            f"{self.base}/tag/{self.TAG}-rc.1",
            f"{self.base}/tag/{self.TAG}/extra",
            self.base,
            f"{self.origin}/fork/releases/tag/{self.TAG}",
        ):
            with self.subTest(target=target):
                self.publish()
                path = target.removeprefix(self.origin) or "/"
                self.server.routes[path] = (200, {}, b"")
                self.server.routes["/releases/latest"] = (302, {"Location": target}, b"")
                self.server.requests.clear()
                self.assertFalse(install_agents._install_omp_release())
                self.assertFalse(any("/download/" in path for path in self.paths()))
                self.assertFalse(self.bin.exists())

    def test_lookup_failure_fails_without_fallback(self, warn: MagicMock, ok: MagicMock, info: MagicMock) -> None:
        self.publish()
        self.server.routes["/releases/latest"] = (403, {}, b"")
        self.assertFalse(install_agents._install_omp_release())
        self.assertEqual(self.server.requests, [("HEAD", "/releases/latest")])
        self.assertFalse(self.bin.exists())


class UpdateTests(unittest.TestCase):
    """`--update` against stand-in agents on an isolated PATH: an installed agent
    updates itself, or stays put when it is already the latest release."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.prefix = Path(temporary.name)
        self.bin = self.prefix / "bin"
        self.tools = self.prefix / "tools"  # npm's own directory, outside its global bin.
        self.bin.mkdir()
        self.tools.mkdir()
        self.log = self.prefix / "calls.log"
        patchers = (
            patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}{self.tools}"}),
            patch.object(install_agents, "_install_omp_release", return_value=True),
            patch.object(install_agents, "run_remote_script", return_value=True),
        )
        _, self.release, self.remote_script = (patcher.start() for patcher in patchers)
        for patcher in patchers:
            self.addCleanup(patcher.stop)

    def fake(self, name: str, output: str, *, fail: str = "never", path: Path | None = None) -> None:
        """Stand-in `name` at `path`, by default in the npm prefix's bin: logs its arguments,
        exits 1 when the first is `fail`, else prints `output`. A stand-in npm sits in its own
        directory, answers `prefix -g` with the prefix, and installs a Codex reporting `output`."""
        script, npm, q = path or self.bin / name, "", shlex.quote
        if name == "npm":
            script, release = self.tools / name, self.prefix / "codex-release"
            self.fake("codex", f"codex-cli {output}", path=release)
            npm = (
                f'[ "$*" = "prefix -g" ] && printf "%s\\n" {q(str(self.prefix))} && exit 0\n'
                f'[ "$*" = {q(f"install -g --force {stack_metadata.OPENAI_CODEX_PACKAGE}")} ] '
                f"&& command -p cp {q(str(release))} {q(str(self.bin / 'codex'))} && exit 0\n"
            )
        script.write_text(
            f'#!/bin/sh\necho "{name} $*" >> {q(str(self.log))}\n'
            f'[ "$1" = {q(fail)} ] && exit 1\n{npm}'
            f"echo {name}: warning >&2\nprintf '%s\\n' {q(output)}\n"
        )
        script.chmod(0o755)

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_default_update_only_updates_installed_optional_clis(self) -> None:
        self.fake("omp", "99.0.0")
        self.fake("npm", "99.0.0")
        args = ["--defaults", "--update", "--yes"]
        self.assertEqual(install_agents.main(args), 0)
        self.remote_script.assert_not_called()
        self.assertIn("omp update", self.calls())
        self.assertFalse((self.bin / "codex").exists())

        self.fake("claude", "99.0.0")
        self.assertEqual(install_agents.main(args), 0)
        self.assertIn("claude update", self.calls())
        self.assertFalse((self.bin / "codex").exists())

        (self.bin / "claude").unlink()
        self.fake("codex", "codex-cli 0.1.0")
        self.assertEqual(install_agents.main(args), 0)
        self.assertIn(f"npm install -g --force {stack_metadata.OPENAI_CODEX_PACKAGE}", self.calls())
        self.remote_script.assert_not_called()

    def test_installed_omp_and_claude_run_their_own_update(self) -> None:
        for name, install, fresh_install in (
            ("omp", install_agents._install_omp, self.release),
            ("claude", install_agents._install_claude, self.remote_script),
        ):
            with self.subTest(name=name):
                self.fake(name, f"{name} 99.0.0")
                self.assertTrue(install(True))
                self.assertNotIn(f"{name} update", self.calls())
                with patch.object(install_agents, "ok") as ok:
                    self.assertTrue(install(True, update=True))
                # The updater's last line, not its earlier stderr, is the verdict shown.
                self.assertTrue(ok.call_args.args[0].endswith(f"{name} 99.0.0"))
                self.assertIn(f"{name} update", self.calls())
                self.fake(name, f"{name} 99.0.0", fail="update")
                self.assertFalse(install(True, update=True))
                fresh_install.assert_not_called()
                # Not installed: --update falls back to the fresh install.
                (self.bin / name).unlink()
                install(True, update=True)
                fresh_install.assert_called_once()

    def test_codex_reinstalls_unless_at_latest_release_and_floor(self) -> None:
        install = f"npm install -g --force {stack_metadata.OPENAI_CODEX_PACKAGE}"
        for installed, latest, fail, installs, succeeds in (
            ("99.0.0", "99.0.0", "never", False, True),
            ("99.0.0", "99.1.0", "never", True, True),
            ("99.0.0", "99.1.0", "view", True, True),  # Registry lookup failed: install rather than guess.
            ("99.0.0-alpha.1", "99.0.0", "never", True, True),  # A prerelease is not the release.
            ("0.1.0", "0.1.0", "never", True, False),  # A stale registry never keeps a below-floor install.
        ):
            with self.subTest(installed=installed, latest=latest, fail=fail):
                self.log.unlink(missing_ok=True)
                self.fake("codex", f"codex-cli {installed}")
                self.fake("npm", latest, fail=fail)
                self.assertEqual(install_agents._install_codex(True, update=True), succeeds)
                self.assertEqual(install in self.calls(), installs)

    def test_codex_fails_when_another_codex_comes_first_on_path(self) -> None:
        # npm installs, then the other codex still runs: fail even when it meets the floor.
        shadow = self.prefix / "shadow"
        shadow.mkdir()
        self.fake("npm", "99.1.0")
        for update, version in ((True, "99.0.0"), (False, "0.1.0")):
            with self.subTest(update=update):
                (self.bin / "codex").unlink(missing_ok=True)
                self.fake("codex", f"codex-cli {version}", path=shadow / "codex")
                stub = (shadow / "codex").read_bytes()
                path = os.pathsep.join(map(str, (shadow, self.bin, self.tools)))
                with patch.dict(os.environ, {"PATH": path}), patch.object(install_agents, "warn") as warn:
                    self.assertFalse(install_agents._install_codex(True, update=update))
                self.assertTrue((self.bin / "codex").exists())  # Checked after npm installed it.
                mismatch = f"({shadow / 'codex'}) is not {self.bin / 'codex'}"
                self.assertTrue(any(mismatch in call.args[0] for call in warn.call_args_list))
                self.assertEqual((shadow / "codex").read_bytes(), stub)
        (self.bin / "codex").unlink()
        self.assertTrue(install_agents._install_codex(True))  # Without the other codex, npm's runs.


class InstallAgentsTests(unittest.TestCase):
    def test_failure_does_not_stop_remaining_installers(self) -> None:
        agents = ("omp", "codex", "claude")

        def install(
            _non_interactive: bool, *, agent: str, failed: str | None, attempted: list[str], **_kwargs: object
        ) -> bool:
            attempted.append(agent)
            return agent != failed

        for failed in (*agents, None):
            with self.subTest(failed=failed), contextlib.ExitStack() as patches:
                attempted: list[str] = []
                for agent in agents:
                    replacement = partial(install, agent=agent, failed=failed, attempted=attempted)
                    patches.enter_context(patch.object(install_agents, f"_install_{agent}", replacement))
                self.assertEqual(install_agents.main(["--all", "--yes"]), int(failed is not None))
                self.assertEqual(attempted, list(agents))

    @patch.object(install_agents, "interactive", return_value=True)
    @patch.object(install_agents, "_install_hermes", return_value=True)
    @patch.object(install_agents, "choose", return_value=["hermes"])
    def test_hermes_installs_only_from_its_unchecked_picker_row(
        self, choose: MagicMock, hermes: MagicMock, _interactive: MagicMock
    ) -> None:
        self.assertEqual(install_agents.main([]), 0)
        hermes.assert_called_once()
        rows = choose.call_args.args[1]
        self.assertEqual([row.value for row in rows if row.checked], ["omp"])


class OptionalToolTests(unittest.TestCase):
    def test_selected_tools_run_once_without_installing_agents_even_after_failure(self) -> None:
        for selected in (["hunk"], ["obscura", "hunk", "scrapling", "obscura", "hunk"]):
            with (
                self.subTest(selected=selected),
                patch.object(install_agents, "interactive", return_value=True),
                patch.object(install_agents, "_install_omp") as omp,
                patch.object(install_agents, "_install_obscura", return_value=False) as obscura,
                patch.object(install_agents, "_install_scrapling", return_value=True) as scrapling,
                patch.object(install_agents, "_install_hunk", return_value=True) as hunk,
            ):
                args = [arg for tool in selected for arg in ("--tool", tool)]
                self.assertEqual(install_agents.main(args), int("obscura" in selected))
                omp.assert_not_called()
                for name, installer in (("obscura", obscura), ("scrapling", scrapling), ("hunk", hunk)):
                    self.assertEqual(installer.call_count, int(name in selected), name)

    def test_default_and_all_never_manage_installed_tools(self) -> None:
        with (
            patch.object(install_agents, "cmd_exists", return_value=True),
            patch.object(install_agents, "_install_omp", return_value=True),
            patch.object(install_agents, "_install_claude", return_value=True),
            patch.object(install_agents, "_install_codex", return_value=True),
            patch.object(install_agents, "_install_obscura") as obscura,
            patch.object(install_agents, "_install_scrapling") as scrapling,
            patch.object(install_agents, "_install_hunk") as hunk,
        ):
            for selection in ("--defaults", "--all"):
                self.assertEqual(install_agents.main([selection, "--update", "--yes"]), 0)
            obscura.assert_not_called()
            scrapling.assert_not_called()
            hunk.assert_not_called()

    def test_picker_offers_tools_unchecked_and_installs_only_the_picked_one(self) -> None:
        with (
            patch.object(install_agents, "interactive", return_value=True),
            patch.object(install_agents, "choose", return_value=["hunk"]) as choose,
            patch.object(install_agents, "_install_omp") as omp,
            patch.object(install_agents, "_install_hunk", return_value=True) as hunk,
        ):
            self.assertEqual(install_agents.main([]), 0)
        omp.assert_not_called()
        hunk.assert_called_once()
        checked = {row.value: row.checked for row in choose.call_args.args[1]}
        self.assertEqual([checked[name] for name in ("obscura", "scrapling", "hunk")], [False] * 3)

    def test_orphan_worker_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"HOME": home, "PATH": ""}):
            worker = Path(home) / ".local" / "bin" / "obscura-worker"
            worker.parent.mkdir(parents=True)
            worker.write_bytes(b"personal copy")
            self.assertEqual(install_agents.main(["--tool", "obscura", "--yes"]), 1)
            self.assertEqual(worker.read_bytes(), b"personal copy")
            self.assertFalse((worker.parent / "obscura").exists())


class HunkTests(unittest.TestCase):
    """`--tool hunk` against stand-in package managers on an isolated PATH: Homebrew on macOS, npm on Linux."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.prefix = Path(temporary.name)
        self.bin = self.prefix / "bin"  # Where both package managers link commands.
        self.tools = self.prefix / "tools"
        self.bin.mkdir()
        self.tools.mkdir()
        self.log = self.prefix / "installs.log"
        self.enterContext(patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}{self.tools}"}))
        self.command(self.tools / "node", "echo v22.0.0")
        self.publish("99.0.0")

    def command(self, path: Path, body: str) -> None:
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)

    def publish(self, version: str) -> None:
        """Make both package managers install a Hunk that reports `version`."""
        q = shlex.quote
        release = self.prefix / "release"
        self.command(release, f"echo {version}")
        for name, query, install in (
            ("brew", "--prefix", "install hunk"),
            ("npm", "prefix -g", "install -g hunkdiff@latest"),
        ):
            self.command(
                self.tools / name,
                f'[ "$*" = {q(query)} ] && echo {q(str(self.prefix))} && exit 0\n'
                f'[ "$*" = {q(install)} ] || exit 2\n'
                f"echo {name} >> {q(str(self.log))}\n"
                f"command -p cp {q(str(release))} {q(str(self.bin / 'hunk'))}",
            )

    def install(self, system: str) -> tuple[int, str]:
        """Exit code and warnings of `--tool hunk` on `system`."""
        with patch.object(platform, "system", return_value=system), patch.object(install_agents, "warn") as warn:
            code = install_agents.main(["--tool", "hunk", "--yes"])
        return code, "\n".join(call.args[0] for call in warn.call_args_list)

    def installs(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_each_system_installs_once_with_its_own_package_manager(self) -> None:
        for system, manager in (("Darwin", "brew"), ("Linux", "npm")):
            with self.subTest(system=system):
                self.log.unlink(missing_ok=True)
                (self.bin / "hunk").unlink(missing_ok=True)
                for _ in range(2):  # The second run keeps the installed command.
                    self.assertEqual(self.install(system), (0, ""))
                    self.assertEqual(self.installs(), [manager])

    def test_outdated_hunk_is_never_upgraded_or_replaced(self) -> None:
        for system in ("Darwin", "Linux"):
            for directory in (self.bin, self.tools):  # The package manager's own copy, then another one.
                with self.subTest(system=system, directory=directory.name):
                    existing = directory / "hunk"
                    self.command(existing, "echo 0.1.0")
                    before = existing.read_bytes()
                    code, warnings = self.install(system)
                    self.assertEqual(code, 1)
                    self.assertIn(f"update {existing} to", warnings)
                    self.assertEqual(existing.read_bytes(), before)
                    self.assertEqual(self.installs(), [])
                    existing.unlink()

    def test_current_hunk_from_another_installer_needs_no_package_manager(self) -> None:
        for name in ("brew", "npm"):
            (self.tools / name).unlink()
        self.command(self.tools / "hunk", "echo 99.0.0")
        for system in ("Darwin", "Linux"):
            self.assertEqual(self.install(system), (0, ""))

    def test_missing_prerequisite_fails_before_installing(self) -> None:
        for system, command, body, message in (
            ("Linux", "node", "echo v20.19.0", "Node.js 22"),
            ("Linux", "npm", None, "npm"),
            ("Darwin", "brew", None, "Homebrew"),
        ):
            with self.subTest(system=system, command=command):
                path = self.tools / command
                original = path.read_text(encoding="utf-8")
                path.unlink()
                if body:
                    self.command(path, body)
                code, warnings = self.install(system)
                self.assertEqual(code, 1)
                self.assertIn(message, warnings)
                self.assertEqual(self.installs(), [])
                path.write_text(original, encoding="utf-8")
                path.chmod(0o755)

    def test_failed_install_or_outdated_release_is_reported(self) -> None:
        self.publish("0.1.0")  # For example a stale registry mirror or formula.
        code, warnings = self.install("Darwin")
        self.assertEqual(code, 1)
        self.assertIn("version check", warnings)
        (self.bin / "hunk").unlink()
        self.command(
            self.tools / "brew", f'[ "$1" = --prefix ] && echo {shlex.quote(str(self.prefix))} && exit 0\nexit 1'
        )
        code, warnings = self.install("Darwin")
        self.assertEqual(code, 1)
        self.assertIn("brew install failed", warnings)

    def test_bin_directory_missing_from_path_fails_without_reinstalling(self) -> None:
        with patch.dict(os.environ, {"PATH": str(self.tools)}):
            for _ in range(2):
                code, warnings = self.install("Darwin")
                self.assertEqual(code, 1)
                self.assertIn(f"add {self.bin} to PATH", warnings)
        self.assertEqual(self.installs(), ["brew"])


class DesktopClientTests(unittest.TestCase):
    """Public CLI against an isolated stand-in for the Homebrew boundary."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.apps = self.root / "Applications"
        self.state = self.root / "casks"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        brew = self.bin / "brew"
        brew.write_text(
            f"#!{sys.executable}\n"
            "import os, pathlib, sys\n"
            "state = pathlib.Path(os.environ['TEST_CASKS'])\n"
            "args = sys.argv[1:]\n"
            "cask = args[-1]\n"
            "installed = state.read_text().splitlines() if state.exists() else []\n"
            "if args[:3] == ['list', '--cask', '--versions']:\n"
            "    if cask not in installed: sys.exit(1)\n"
            "    print(cask + ' 1.0')\n"
            "elif args[:2] == ['install', '--cask']:\n"
            "    if cask == os.environ.get('TEST_FAIL_CASK'): sys.exit(1)\n"
            "    if cask != os.environ.get('TEST_MISSING_CASK'):\n"
            "        state.write_text('\\n'.join(installed + [cask]))\n"
            "else: sys.exit(2)\n",
            encoding="utf-8",
        )
        brew.chmod(0o755)
        # Redirect the macOS application root as well as HOME; never inspect
        # or modify host apps from a regression test.
        for patcher in (
            patch.object(platform, "system", return_value="Darwin"),
            patch.dict(os.environ, {"PATH": str(self.bin), "TEST_CASKS": str(self.state)}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        path_mock = self.enterContext(
            patch.object(install_agents, "Path", side_effect=lambda p: self.apps if p == "/Applications" else Path(p))
        )
        path_mock.home.return_value = self.root / "home"

    def test_explicit_clients_install_once_without_other_agents_or_acp_configuration(self) -> None:
        self.state.write_text("unrelated", encoding="utf-8")
        args = ["--client", "t3code", "--client", "pycharm", "--client", "t3code", "--yes"]
        self.assertEqual(install_agents.main(args), 0)
        self.assertEqual(self.state.read_text().splitlines(), ["unrelated", "t3-code", "pycharm"])
        before = self.state.read_bytes()
        self.assertEqual(install_agents.main(args), 0)
        self.assertEqual(self.state.read_bytes(), before)
        self.assertFalse((self.root / "home").exists())

    def test_failed_or_unregistered_install_still_installs_other_selected_client(self) -> None:
        for failure in ("TEST_FAIL_CASK", "TEST_MISSING_CASK"):
            with self.subTest(failure=failure), patch.dict(os.environ, {failure: "t3-code"}):
                self.state.unlink(missing_ok=True)
                self.assertEqual(install_agents.main(["--client", "t3code", "--client", "pycharm"]), 1)
                self.assertEqual(self.state.read_text().splitlines(), ["pycharm"])

    def test_existing_unmanaged_app_is_preserved_without_homebrew(self) -> None:
        app = self.apps / "PyCharm.app"
        app.mkdir(parents=True)
        marker = app / "user-installation"
        marker.write_text("keep", encoding="utf-8")
        with patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(install_agents.main(["--client", "pycharm"]), 0)
        self.assertEqual(marker.read_text(), "keep")
        self.assertFalse(self.state.exists())

    def test_unsupported_host_and_missing_brew_fail_without_installation(self) -> None:
        with patch.object(platform, "system", return_value="Linux"):
            self.assertEqual(install_agents.main(["--client", "t3code"]), 1)
        with patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(install_agents.main(["--client", "pycharm"]), 1)
        self.assertFalse(self.state.exists())


if __name__ == "__main__":
    unittest.main()
