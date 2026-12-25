from __future__ import annotations

import hashlib
import json
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from agentic_env import isolated_omp, isolation_gateway
from agentic_env.isolation_gateway import gateway

SECRET = "s3cret-" * 6
# Prints what the real services print and records its shutdown; it opens no socket.
OMP = """#!/bin/sh
trap 'sleep 0.2; echo "$1 stopped" >>"$HOME/events"; exit 0' TERM
if [ "$FAULT $1" = "interrupt auth-broker" ]; then
    trap 'kill -INT "$PPID"; sleep 0.2; echo "$1 stopped" >>"$HOME/events"; exit 0' TERM
fi
case "$1 $FAULT" in
  "auth-broker hang") ;;
  "auth-broker "*) echo '{"message":"auth-broker listening","url":"http://127.0.0.1:4101"}' ;;
  "auth-gateway exit") echo "Error: rejected clients file $SECRET" >&2; exit 3 ;;
  *) echo "broker $OMP_AUTH_BROKER_URL" >>"$HOME/events"; echo "auth-gateway listening on http://127.0.0.1:4102" ;;
esac
while :; do sleep 0.05; done
"""


class IsolationGatewayTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve() / "home"
        self.home.mkdir()
        self.omp = self.home.parent / "omp"
        self.omp.write_text(OMP)
        self.omp.chmod(0o500)
        self.env = {"PATH": "/usr/bin:/bin", "FAULT": "", "SECRET": SECRET}

    def events(self) -> list[str]:
        return (self.home / "events").read_text().splitlines()

    def test_client_is_scoped_to_codex_and_its_bearer_stays_off_disk(self) -> None:
        with gateway(self.omp, self.home, self.env) as (url, bearer):
            self.assertEqual(url, "http://127.0.0.1:4102")
            (clients,) = self.home.glob("*/clients.json")
            (client,) = json.loads(clients.read_text()).values()
            self.assertEqual(
                client, {"tokenSha256": hashlib.sha256(bearer.encode()).hexdigest(), "models": ["openai-codex/*"]}
            )
            for path in self.home.rglob("*"):
                if path.is_file():
                    self.assertNotIn(bearer.encode(), path.read_bytes())
        with gateway(self.omp, self.home, self.env) as (_, next_bearer):
            self.assertNotEqual(next_bearer, bearer)

    def test_interruption_stops_the_gateway_then_lets_the_broker_finish(self) -> None:
        with self.assertRaises(KeyboardInterrupt), gateway(self.omp, self.home, self.env):
            raise KeyboardInterrupt
        self.assertEqual(self.events(), ["broker http://127.0.0.1:4101", "auth-gateway stopped", "auth-broker stopped"])
        self.assertEqual([path.name for path in self.home.iterdir()], ["events"])

    def test_candidate_rejects_an_incompatible_native_catalog_even_on_http_success(self) -> None:
        class IncompatibleCatalog(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"data":[]}')

        with HTTPServer(("127.0.0.1", 0), IncompatibleCatalog) as server:
            server.timeout = 3
            thread = threading.Thread(target=server.handle_request)
            thread.start()
            route = (f"http://127.0.0.1:{server.server_port}", "test-client")
            with (
                patch.object(isolated_omp, "gateway", return_value=nullcontext(route)),
                self.assertRaisesRegex(TypeError, "invalid native catalog"),
            ):
                isolated_omp._verify_gateway(self.omp, self.home)
            thread.join()

    def test_interrupted_spawn_reaps_even_a_child_that_ignores_termination(self) -> None:
        child = (
            "import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('ready', flush=True); signal.pause()"
        )
        with subprocess.Popen([sys.executable, "-c", child], stdout=subprocess.PIPE) as process:
            try:
                assert process.stdout is not None
                self.assertEqual(process.stdout.readline(), b"ready\n")

                def start() -> subprocess.Popen[bytes]:
                    signal.raise_signal(signal.SIGTERM)
                    return process

                with (
                    self.assertRaises(SystemExit),
                    isolation_gateway.handle_interrupts(),
                    isolation_gateway.managed_process(start, 0.1),
                ):
                    self.fail("started work after interruption")
                self.assertEqual(process.returncode, -signal.SIGKILL)
            finally:
                process.kill()

    def test_interrupt_during_broker_shutdown_waits_for_the_refresh(self) -> None:
        # Signal only a disposable launcher, never the test runner.
        driver = """
import sys
from pathlib import Path
from agentic_env.isolation_gateway import gateway

home = Path(sys.argv[1])
try:
    with gateway(home.parent / "omp", home, {"PATH": "/usr/bin:/bin", "FAULT": "interrupt"}):
        pass
except KeyboardInterrupt:
    print((home / "events").read_text())
"""
        result = subprocess.run(
            [sys.executable, "-c", driver, str(self.home)], capture_output=True, text=True, timeout=10, check=True
        )
        self.assertIn("auth-gateway stopped\nauth-broker stopped", result.stdout)
        self.assertFalse(list(self.home.glob("gateway-*")))

    def test_failed_gateway_reports_redacted_output_and_stops_the_broker(self) -> None:
        self.env["FAULT"] = "exit"
        with self.assertRaises(subprocess.SubprocessError) as caught, gateway(self.omp, self.home, self.env):
            self.fail("yielded without a gateway")
        self.assertIn("auth-gateway exited with status 3", str(caught.exception))
        self.assertIn("rejected clients file", str(caught.exception))
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertEqual(self.events(), ["auth-broker stopped"])

    def test_service_that_never_listens_is_stopped(self) -> None:
        self.env["FAULT"] = "hang"
        with (
            patch.object(isolation_gateway, "_START_TIMEOUT", 0.2),
            self.assertRaisesRegex(subprocess.SubprocessError, "auth-broker did not listen"),
            gateway(self.omp, self.home, self.env),
        ):
            self.fail("yielded without a broker")
        self.assertEqual(list(self.home.glob("gateway-*")), [])


if __name__ == "__main__":
    unittest.main()
