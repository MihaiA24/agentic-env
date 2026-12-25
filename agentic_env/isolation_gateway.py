"""Per-session OMP auth broker and gateway, so the sandbox never holds the provider login."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

_START_TIMEOUT = 60.0
_GATEWAY_STOP_TIMEOUT = 15.0
# After SIGTERM the broker takes up to 125 s to save a refresh in flight; killing it sooner can lose the login.
_BROKER_STOP_TIMEOUT = 130.0
_LISTENING = re.compile(r'listening\b.*?(http://127\.0\.0\.1:\d+)["\s]')


def _listening_url(process: subprocess.Popen[bytes], log: Path, name: str) -> str:
    deadline = time.monotonic() + _START_TIMEOUT
    while True:
        # Poll first, so the log read below includes everything an exited process wrote.
        code = process.poll()
        text = log.read_text(errors="replace")
        if code is None and (match := _LISTENING.search(text)):
            return match[1]
        if code is not None or time.monotonic() >= deadline:
            problem = "did not listen in time" if code is None else f"exited with status {code} before listening"
            # OMP prints token paths, not tokens; redact token-length runs in case a future version differs.
            output = re.sub(r"[\w-]{32,}", "[redacted]", text).strip()[-2000:]
            raise subprocess.SubprocessError(f"omp {name} {problem}: {output or 'no output'}")
        time.sleep(0.05)


@contextmanager
def handle_interrupts(*, defer: bool = False) -> Iterator[None]:
    # A blocked signal mask would be inherited by a child spawned inside the critical section.
    first: int | None = None

    def interrupt(signum: int, _frame: object) -> None:
        nonlocal first
        if first is not None:
            return
        first = signum
        if not defer:
            if signum == signal.SIGINT:
                raise KeyboardInterrupt
            raise SystemExit(128 + signum)

    previous = {}
    try:
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            if sig == signal.SIGTERM or signal.getsignal(sig) != signal.SIG_IGN:
                previous[sig] = signal.signal(sig, interrupt)
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        if defer and first is not None:
            signal.raise_signal(first)


@contextmanager
def managed_process(
    start: Callable[[], subprocess.Popen[bytes]], stop_timeout: float
) -> Iterator[subprocess.Popen[bytes]]:
    process = None
    try:
        with handle_interrupts(defer=True):
            process = start()
        yield process
    finally:
        if process is not None:
            with handle_interrupts(defer=True), process:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(stop_timeout)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()


@contextmanager
def _serve(
    omp: Path, name: str, arguments: list[str], home: Path, env: dict[str, str], log: Path, stop_timeout: float
) -> Iterator[str]:
    command = [str(omp), name, "serve", "--bind=127.0.0.1:0", *arguments]

    def start() -> subprocess.Popen[bytes]:
        # Ctrl-C reaches only the launcher, which stops the services in order.
        with log.open("wb") as output:
            return subprocess.Popen(
                command,
                cwd=home,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

    with managed_process(start, stop_timeout) as process:
        yield _listening_url(process, log, name)


@contextmanager
def gateway(omp: Path, home: Path, env: dict[str, str]) -> Iterator[tuple[str, str]]:
    """Yield the gateway URL and a bearer that works only for this session and only for openai-codex models.

    Both services run outside the sandbox with `home` as HOME. It holds the login and the unscoped admin tokens,
    so the sandbox must not be able to read it."""
    env = {**env, "HOME": str(home)}
    bearer = secrets.token_urlsafe(32)
    client = {"tokenSha256": hashlib.sha256(bearer.encode()).hexdigest(), "models": ["openai-codex/*"]}
    with tempfile.TemporaryDirectory(prefix="gateway-", dir=home) as temporary:
        session = Path(temporary)
        clients = session / "clients.json"
        clients.write_text(json.dumps({"isolated-omp": client}))
        with (
            _serve(omp, "auth-broker", [], home, env, session / "broker.log", _BROKER_STOP_TIMEOUT) as broker_url,
            _serve(
                omp,
                "auth-gateway",
                [f"--clients={clients}"],
                home,
                {**env, "OMP_AUTH_BROKER_URL": broker_url},
                session / "gateway.log",
                _GATEWAY_STOP_TIMEOUT,
            ) as gateway_url,
        ):
            yield gateway_url, bearer
