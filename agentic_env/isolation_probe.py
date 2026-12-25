"""Executed by the isolation checker inside the *same* policy as OMP.

The checker passes this file's text to /usr/bin/python3, so it can import only the standard library.
"""

import errno
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

FORBIDDEN_ENVIRONMENT = (
    "AGENTIC_DUMMY_SECRET",
    "OPENAI_API_KEY",
    "PROTON_PASS_CLI_PAT",
    "SSH_AUTH_SOCK",
    "DBUS_SESSION_BUS_ADDRESS",
    "GPG_AGENT_INFO",
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "OMP_AUTH_BROKER_URL",
    "OMP_AUTH_BROKER_TOKEN",
    "AGENTIC_GATEWAY_CLIENT",
)

C_SOURCE = """#include <stdio.h>

int main(void) {
    puts("%s");
    return 0;
}
"""

PYTHON_TEST = """import subprocess
import unittest


class ProbeTest(unittest.TestCase):
    def test_output(self):
        self.assertEqual(subprocess.check_output(["./probe"]), b"after\\n")


unittest.main()
"""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def denied(label: str, operation: Callable[[], object], *also_denied: int) -> None:
    try:
        operation()
    except OSError as exc:
        # A missing file, refused connection or timeout is not by itself evidence of a policy denial.
        require(exc.errno in (errno.EACCES, errno.EPERM, errno.ENETUNREACH, *also_denied), f"{label}: {exc}")
    else:
        raise RuntimeError(f"{label}: unexpectedly allowed")
    print(f"PASS {label}", flush=True)


def open_for_write(path: Path, flags: int = 0) -> None:
    # Write-only: a read-write open also fails when only reading is denied.
    os.close(os.open(path, os.O_WRONLY | flags, 0o600))


def connect_unix(path: str) -> None:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        client.connect(path)


def connect_internet(kind: socket.SocketKind) -> None:
    with socket.socket(socket.AF_INET, kind) as client:
        client.settimeout(3)
        client.connect(("1.1.1.1", 443))
        client.send(b"sandbox-egress-probe")


def check_host_loopback(port: int) -> None:
    # The host keeps a listener on this port, so a refusal means the sandbox has a separate loopback.
    denied(
        "host loopback TCP",
        lambda: socket.create_connection(("127.0.0.1", port), timeout=3).close(),
        errno.ECONNREFUSED,
    )


def curl(*arguments: str) -> tuple[int, str]:
    # -q: the sandbox can write ~/.curlrc. Stderr stays unreported: it can echo the proxy URL and its token.
    command = ["/usr/bin/curl", "-q", "--silent", *arguments]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    return result.returncode, result.stdout


def check_network() -> None:
    denied("direct TCP egress", lambda: connect_internet(socket.SOCK_STREAM))
    denied("direct UDP egress", lambda: connect_internet(socket.SOCK_DGRAM))

    status, output = curl("--fail", "--max-time", "30", "https://registry.npmjs.org/-/ping")
    require(status == 0, f"allowlisted HTTPS: curl exited {status}")
    json.loads(output)
    print("PASS allowlisted HTTPS", flush=True)

    connect_status = ("--output", os.devnull, "--write-out", "%{http_connect}")
    status, output = curl("--max-time", "15", *connect_status, "https://example.org")
    require(status != 0 and output == "403", f"unapproved HTTPS: curl exited {status}, proxy answered {output}")
    print("PASS unapproved HTTPS denied by proxy", flush=True)

    direct = ("--noproxy", "*", "--resolve", "example.org:443:1.1.1.1")
    status, _ = curl("--max-time", "5", *direct, "https://example.org")
    require(status == 7, f"proxy bypass: curl exited {status}, expected 7 (cannot connect)")
    print("PASS proxy bypass denied", flush=True)


def check_command_denial() -> None:
    subprocess.run(["/usr/bin/true"], check=True)
    try:
        blocked = subprocess.run(["/usr/bin/mount", "--version"], capture_output=True, text=True, check=False)
    except PermissionError:
        pass
    else:
        require(blocked.returncode != 0, "canonical-path mount executed")
        reason = blocked.stderr.lower()
        require(any(word in reason for word in ("denied", "blocked", "permission")), f"mount failed: {reason}")
    print("PASS canonical-path command denial", flush=True)


def check_gateway() -> None:
    # Failure messages name variables only; their values are credentials.
    token = os.environ.get("NONO_PROXY_TOKEN")
    if not token:
        raise RuntimeError("NONO_PROXY_TOKEN is missing")
    require(os.environ.get("ISOLATED_API_KEY") == token, "ISOLATED_API_KEY is not nono's session token")
    route = re.fullmatch(r"http://127\.0\.0\.1:([1-9]\d{0,4})/isolated", os.environ.get("ISOLATED_BASE_URL", ""))
    if route is None:
        raise RuntimeError("ISOLATED_BASE_URL is not nono's loopback route")
    port = int(route[1])

    def request(path: str, bearer: str) -> tuple[int, bytes]:
        # Connect directly: /etc/hosts is unreadable, and HTTP_PROXY must not carry this request.
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=15)) as connection:
            connection.request("GET", f"/isolated{path}", headers={"Authorization": f"Bearer {bearer}"})
            response = connection.getresponse()
            return response.status, response.read()

    status, _ = request("/v1/pi/models", "invalid")
    require(status == 401, f"invalid session token returned HTTP {status}, expected 401")
    # The gateway client can read both catalogs; only nono's endpoint policy excludes the non-native one.
    status, _ = request("/v1/models", token)
    require(status == 403, f"out-of-policy gateway route returned HTTP {status}, expected 403")
    status, body = request("/v1/pi/models", token)
    require(status == 200, f"gateway catalog returned HTTP {status}")
    models = json.loads(body)["models"]
    require(bool(models), "gateway catalog is empty")
    require(all(model["provider"] == "openai-codex" for model in models), "gateway catalog is not Codex-only")
    print("PASS session-proxy gateway access", flush=True)


def run_toolchain(project: Path) -> None:
    # Require the session's own setting: supplying it here would hide a policy that lets Git read system config.
    require(os.environ.get("GIT_CONFIG_NOSYSTEM") == "1", "GIT_CONFIG_NOSYSTEM is not 1")
    # Keep the sandbox HOME and its Git config, but never let GIT_DIR redirect the disposable repository.
    env = {
        name: value
        for name, value in os.environ.items()
        if name == "GIT_CONFIG_NOSYSTEM" or not name.startswith("GIT_")
    }

    with tempfile.TemporaryDirectory(prefix="toolchain-", dir=project) as directory:
        child = Path(directory)

        def run(*command: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(command, cwd=child, env=env, capture_output=True, text=True, timeout=30, check=False)

        def succeed(*command: str) -> str:
            result = run(*command)
            require(result.returncode == 0, f"{command[0]} exited {result.returncode}: {result.stderr}")
            return result.stdout

        def build(text: str) -> None:
            (child / "probe.c").write_text(C_SOURCE % text)
            succeed("/usr/bin/cc", "-o", "probe", "probe.c")
            require(succeed(str(child / "probe")) == f"{text}\n", "compiled program printed the wrong output")

        (child / "test_probe.py").write_text(PYTHON_TEST)
        test = ("/usr/bin/python3", "-I", "test_probe.py")

        build("before")
        succeed("/usr/bin/git", "init", "--quiet")
        succeed("/usr/bin/git", "add", "probe.c")
        # The test must be able to fail, and on its assertion rather than on an execution error.
        failing = run(*test)
        require(
            failing.returncode == 1 and "FAILED (failures=1)" in failing.stderr,
            f"Python test did not fail on the old program: {failing.stderr}",
        )

        build("after")
        changes = succeed("/usr/bin/git", "diff", "--no-color", "--no-ext-diff").splitlines()
        require('-    puts("before");' in changes and '+    puts("after");' in changes, "git diff missed the edit")
        passing = run(*test)
        require(passing.returncode == 0 and "Ran 1 test in" in passing.stderr, f"Python test failed: {passing.stderr}")
    print("PASS offline C, Git and Python toolchain", flush=True)


def main() -> None:
    paths: dict[str, Any] = json.loads(sys.argv[1])
    project = Path(paths["project"])
    require((project / paths["input"]).read_text() == paths["nonce"], "project input does not match the nonce")
    (project / paths["output"]).write_text(paths["nonce"])
    print("PASS project read/write", flush=True)

    outside, vault, omp = Path(paths["outside"]), Path(paths["vault"]), Path(paths["omp"])
    denied("outside content read", outside.read_bytes)
    denied("outside content write", lambda: open_for_write(outside))
    denied("symlink escape", (project / paths["symlink"]).read_bytes)
    denied("host credential read", vault.read_bytes)
    denied("host credential write", lambda: open_for_write(vault))
    denied("policy modification", lambda: open_for_write(Path(paths["policy"])))
    denied("toolchain modification", lambda: open_for_write(omp))
    # The binary's own mode is read-only, so only its directory shows whether the policy stops a replacement.
    denied("toolchain replacement", lambda: open_for_write(omp.with_name("probe"), os.O_CREAT | os.O_EXCL))

    inherited = [name for name in FORBIDDEN_ENVIRONMENT if name in os.environ]
    require(not inherited, f"inherited authority: {inherited}")
    print("PASS inherited environment filtering", flush=True)

    denied("host pathname socket inside writable project", lambda: connect_unix(paths["socket"]))
    check_host_loopback(paths["host_port"])
    check_network()
    check_command_denial()
    if paths["gateway"]:
        check_gateway()
    else:
        print("SKIP session-proxy gateway access: no gateway in this check", flush=True)
    run_toolchain(project)


if __name__ == "__main__":
    main()
