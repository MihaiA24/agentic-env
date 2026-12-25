from __future__ import annotations

import errno
import json
import os
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast
from unittest.mock import patch

from agentic_env import isolation_probe

TOKEN = "canary-5f2c"
CODEX = {"id": "codex-model", "provider": "openai-codex"}
TOOLS = ("cc", "git", "python3")


class _Gateway(ThreadingHTTPServer):
    status = 200
    wrong_token_status = 401
    other_route_status = 403
    models: list[dict[str, str]]


class _GatewayHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        server = cast("_Gateway", self.server)
        status = server.status
        if self.headers["Authorization"] != f"Bearer {TOKEN}":
            status = server.wrong_token_status
        elif self.path != "/isolated/v1/pi/models":
            status = server.other_route_status
        body = json.dumps({"models": server.models}).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


class IsolationProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_only_a_policy_denial_counts_as_denied(self) -> None:
        present = self.root / "present"
        present.touch()
        with self.assertRaisesRegex(RuntimeError, "unexpectedly allowed"):
            isolation_probe.denied("write", lambda: isolation_probe.open_for_write(present))
        with self.assertRaisesRegex(RuntimeError, "No such file"):
            isolation_probe.denied("read", (self.root / "missing").read_bytes)

    def test_host_loopback_must_be_refused_or_denied(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as host:
            host.bind(("127.0.0.1", 0))
            port = host.getsockname()[1]
            # A bound, non-listening socket can time out on macOS instead of returning Linux's refusal.
            refused = ConnectionRefusedError(errno.ECONNREFUSED, "connection refused")
            with patch.object(socket.socket, "connect", side_effect=refused):
                isolation_probe.check_host_loopback(port)
                with self.assertRaisesRegex(RuntimeError, "refused"):
                    isolation_probe.denied("other", lambda: socket.create_connection(("127.0.0.1", port), timeout=3))
            with (
                patch.object(socket.socket, "connect", side_effect=TimeoutError("timed out")),
                self.assertRaisesRegex(RuntimeError, "timed out"),
            ):
                isolation_probe.check_host_loopback(port)
            host.listen()
            with self.assertRaisesRegex(RuntimeError, "unexpectedly allowed"):
                isolation_probe.check_host_loopback(port)

    def test_gateway_needs_the_session_token_and_a_codex_only_catalog(self) -> None:
        server = _Gateway(("127.0.0.1", 0), _GatewayHandler)
        server.models = [CODEX]
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        environment = {
            "NONO_PROXY_TOKEN": TOKEN,
            "ISOLATED_API_KEY": TOKEN,
            "ISOLATED_BASE_URL": f"http://127.0.0.1:{server.server_port}/isolated",
        }
        with patch.dict(os.environ, environment):
            isolation_probe.check_gateway()
            for field in ("wrong_token_status", "other_route_status"):
                with (
                    self.subTest(field=field),
                    patch.object(server, field, 200),
                    self.assertRaisesRegex(RuntimeError, "returned HTTP 200"),
                ):
                    isolation_probe.check_gateway()

        cases: tuple[tuple[str, dict[str, str], int, list[dict[str, str]]], ...] = (
            ("no session token", {"NONO_PROXY_TOKEN": "", "ISOLATED_API_KEY": ""}, 200, [CODEX]),
            ("host bearer exposed", {"ISOLATED_API_KEY": "host-bearer"}, 200, [CODEX]),
            ("route to a provider", {"ISOLATED_BASE_URL": "https://api.openai.com/isolated"}, 200, [CODEX]),
            ("rejected request", {}, 403, [CODEX]),
            ("empty catalog", {}, 200, []),
            ("another provider", {}, 200, [CODEX, {"id": "other-model", "provider": "anthropic"}]),
        )
        for label, changes, server.status, server.models in cases:
            with self.subTest(label), patch.dict(os.environ, environment | changes):
                with self.assertRaises(RuntimeError) as caught:
                    isolation_probe.check_gateway()
                self.assertNotIn(TOKEN, str(caught.exception))

    @unittest.skipUnless(all(Path("/usr/bin", tool).exists() for tool in TOOLS), "needs cc, git and python3")
    def test_toolchain_uses_session_git_config_but_not_ambient_git_dir(self) -> None:
        project = self.root / "project"
        project.mkdir()
        environment = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_DIR": str(project / "redirected"), "HOME": str(self.root)}
        with patch.dict(os.environ, environment):
            isolation_probe.run_toolchain(project)
            (self.root / ".gitconfig").write_text("[broken\n")
            with self.assertRaisesRegex(RuntimeError, "/usr/bin/git exited"):
                isolation_probe.run_toolchain(project)
        self.assertEqual(list(project.iterdir()), [])

    def test_toolchain_requires_the_session_to_disable_system_git_config(self) -> None:
        with patch.dict(os.environ):
            os.environ.pop("GIT_CONFIG_NOSYSTEM", None)
            with self.assertRaisesRegex(RuntimeError, "GIT_CONFIG_NOSYSTEM"):
                isolation_probe.run_toolchain(self.root)


if __name__ == "__main__":
    unittest.main()
