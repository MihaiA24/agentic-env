"""Shared helpers for agentic env scripts."""

import contextlib
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path, PurePosixPath
from typing import NamedTuple, cast

import questionary
from rich.console import Console
from rich.prompt import Confirm

console = Console()
_VERBOSE_OUTPUT = False
_BACKUP_SUFFIX = ".agentic-env.bak"


def set_verbose(enabled: bool) -> None:
    global _VERBOSE_OUTPUT
    _VERBOSE_OUTPUT = bool(enabled)


def cmd_exists(name: str) -> bool:
    return shutil.which(name) is not None


def split_csv(values: list[str] | None) -> list[str]:
    """Flatten repeated `--flag a,b` arguments into a list of trimmed values."""
    parsed: list[str] = []
    for raw in values or ():
        for item in raw.split(","):
            value = item.strip()
            if value:
                parsed.append(value)
    return parsed


_VERSION_PATTERN = re.compile(r"(\d+)\.(\d+)\.(\d+)(-[0-9A-Za-z])?")


def _parse_version(text: str) -> tuple[int, int, int, bool] | None:
    match = _VERSION_PATTERN.search(text)
    if match is None:
        return None
    major, minor, patch, prerelease = match.groups()
    # A prerelease (`1.2.3-rc.1`) sorts below its release.
    return int(major), int(minor), int(patch), prerelease is None


def version_at_least(found: str, minimum: str) -> bool:
    """True when the first semver in `found` is >= `minimum`.

    Reviewed versions are floors, not pins: a host ahead of the reviewed
    release satisfies the contract. Unparseable output fails closed."""
    found_version = _parse_version(found)
    minimum_version = _parse_version(minimum)
    if found_version is None or minimum_version is None:
        return False
    return found_version >= minimum_version


def cmd_version_at_least(name: str, minimum: str, args: Iterable[str] = ("--version",)) -> bool:
    try:
        result = subprocess.run(
            [name, *args],
            check=True,
            capture_output=True,
            text=True,
            # Cold-start venv CLIs (hermes) need ~10s on first run.
            timeout=60,
        )
    except Exception:  # noqa: BLE001 — An unavailable version never satisfies the floor.
        return False
    return version_at_least(result.stdout + result.stderr, minimum)


def ask(prompt: str, *, default: bool, non_interactive: bool) -> bool:
    if non_interactive:
        return default
    return Confirm.ask(f"[cyan]?[/] {prompt}", default=default)


class Option(NamedTuple):
    """One checkbox row. `description` shows under the list while the row is pointed at."""

    value: str
    label: str
    checked: bool = False
    description: str | None = None


def interactive() -> bool:
    """True when a prompt can both draw and read on this terminal."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def choose(prompt: str, options: Sequence[Option | str]) -> list[str]:
    """Checkbox picker over `Option` rows; a bare str row is a heading.

    Returns the picked values in row order, and an empty list when there is no
    terminal to prompt on. Ctrl-C exits with status 130.
    """
    if not interactive():
        return []

    rows = [
        questionary.Separator(f"── {option} ──")
        if isinstance(option, str)
        else questionary.Choice(
            option.label, value=option.value, checked=option.checked, description=option.description
        )
        for option in options
    ]
    picked = questionary.checkbox(
        prompt,
        choices=rows,
        instruction="(↑↓ move · space toggle · a all · i invert · enter confirm)",
        # prompt_toolkit's default renders checked rows in reverse video (white blocks).
        style=questionary.Style([("selected", "noreverse fg:ansigreen"), ("highlighted", "bold")]),
    ).ask()
    if picked is None:
        raise SystemExit(130)
    return cast("list[str]", picked)


def run(cmd: Iterable[str], *, cwd: str | None = None) -> str:
    """Run `cmd`, raising on failure; return its output (empty when verbose streams it)."""
    command = list(cmd)
    quiet = not _VERBOSE_OUTPUT
    result = subprocess.run(
        command,
        check=False,
        text=True,
        cwd=cwd,
        # Quiet runs fold stderr into stdout so the output keeps its emission order.
        stdout=subprocess.PIPE if quiet else None,
        stderr=subprocess.STDOUT if quiet else None,
    )
    if result.returncode != 0:
        if result.stdout:
            warn(result.stdout.rstrip())
        raise subprocess.CalledProcessError(result.returncode, command, output=result.stdout)
    return result.stdout or ""


def is_valid_sha256(value: str | None) -> bool:
    return bool(re.fullmatch(r"[0-9a-fA-F]{64}", value or ""))


def fetch_url(url: str, timeout_sec: int) -> bytes:
    # Some CDNs (omp.sh, claude.ai) reject the default Python-urllib UA with 403.
    request = urllib.request.Request(url, headers={"User-Agent": "agentic-env/1.0"})
    with urllib.request.urlopen(request, timeout=timeout_sec) as response:
        return cast("bytes", response.read())


@contextlib.contextmanager
def exclusive_file_lock(path: Path) -> Iterator[None]:
    """Lock a stable sidecar inode; only cooperating POSIX writers participate."""
    try:
        import fcntl
    except ImportError as exc:
        raise OSError("Managed installation requires POSIX file locking") from exc

    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{path}: lock is not a regular file")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


@contextlib.contextmanager
def verified_download(url: str, expected_sha256: str, timeout_sec: int) -> Iterator[Path]:
    """Yield checksum-verified bytes on disk; cache only immutable caller identities.

    Locks are per URL/checksum, never per run. Keep lock files: unlinking a lock
    lets waiters lock a different inode. A killed writer leaves only .partial,
    which the next miss overwrites before atomic publication.
    """
    if not is_valid_sha256(expected_sha256):
        raise ValueError(f"invalid sha256 checksum in contract: {expected_sha256}")
    expected = expected_sha256.lower()

    def valid(path: Path) -> bool:
        if not path.is_file():
            return False
        with path.open("rb") as source:
            return hashlib.file_digest(source, "sha256").hexdigest() == expected

    def download(path: Path) -> None:
        request = urllib.request.Request(url, headers={"User-Agent": "agentic-env/1.0"})
        digest = hashlib.sha256()
        with urllib.request.urlopen(request, timeout=timeout_sec) as response, path.open("wb") as target:
            while chunk := response.read(1 << 20):
                digest.update(chunk)
                target.write(chunk)
        if digest.hexdigest() != expected:
            raise ValueError(f"checksum mismatch for {url}; expected {expected}")

    cache = os.environ.get("AGENTIC_ARTIFACT_CACHE")
    if not cache:
        with tempfile.TemporaryDirectory(prefix="agentic-download-") as temporary:
            path = Path(temporary) / "artifact"
            download(path)
            yield path
        return

    # Acceptance runs on POSIX; don't require fcntl for the Windows-only copier.
    import fcntl

    root = Path(cache)
    root.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(f"{url}\0{expected}".encode()).hexdigest()
    path = root / key
    partial = root / f"{key}.partial"
    with (root / f"{key}.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not valid(path):
            path.unlink(missing_ok=True)
            try:
                download(partial)
                os.replace(partial, path)
            finally:
                partial.unlink(missing_ok=True)
        yield path


def run_remote_script(
    *,
    label: str,
    url: str,
    expected_sha256: str | None,
    interpreter: str,
    interpreter_args: list[str] | None = None,
    timeout_sec: int = 30,
    immutable: bool = False,
) -> bool:
    """Download and execute a remote installer script with optional checksum pinning."""
    try:
        if immutable and expected_sha256 is not None:
            with verified_download(url, expected_sha256, timeout_sec) as source:
                payload = source.read_bytes()
        else:
            # Floating scripts must still be fetched to detect upstream drift.
            payload = fetch_url(url, timeout_sec)
    except Exception as exc:  # noqa: BLE001 — Download and cache failures are installer failures.
        warn(f"{label}: failed to download installer script: {exc}")
        return False

    if expected_sha256 is not None:
        if not is_valid_sha256(expected_sha256):
            warn(f"{label}: invalid sha256 checksum in contract: {expected_sha256}")
            return False
        actual = hashlib.sha256(payload).hexdigest()
        if actual.lower() != expected_sha256.lower():
            warn(f"{label}: installer checksum mismatch for {url}")
            warn(f"{label}: expected {expected_sha256}, got {actual}")
            return False

    fd, script_path = tempfile.mkstemp(prefix="agentic-install-", suffix=".sh")
    script_command = [interpreter, script_path]
    if interpreter_args:
        script_command.extend(interpreter_args)

    try:
        with os.fdopen(fd, "wb") as file:
            file.write(payload)
        os.chmod(script_path, 0o700)
        # Neutral cwd: installers must not inherit our project context
        # (e.g. Hermes runs `uv venv --python 3.11`, which refuses under a
        # pyproject that pins requires-python >= 3.12).
        run(script_command, cwd=str(Path.home()))
    except subprocess.CalledProcessError:
        warn(f"{label}: installer script execution failed")
        return False
    except Exception as exc:  # noqa: BLE001 — Keep the installer diagnostic and cleanup.
        warn(f"{label}: installer script execution failed: {exc}")
        return False
    finally:
        with contextlib.suppress(OSError):
            os.remove(script_path)

    return True


def release_platform() -> tuple[str, str] | None:
    system = platform.system().lower()
    machine = platform.machine().lower()
    architecture = {"x86_64": "amd64", "amd64": "amd64", "arm64": "arm64", "aarch64": "arm64"}.get(machine)
    if system not in {"darwin", "linux"} or architecture is None:
        warn(f"Unsupported platform: {system}/{machine}")
        return None
    return system, architecture


def install_pinned_binary_archive(
    *, label: str, binaries: tuple[str, ...], url: str, expected_sha256: str, timeout_sec: int = 60
) -> bool:
    """Stage every requested executable before publishing any of them."""
    install_dir = Path.home() / ".local" / "bin"
    try:
        install_dir.mkdir(parents=True, exist_ok=True)
        with (
            verified_download(url, expected_sha256, timeout_sec) as source,
            tarfile.open(source, mode="r|gz") as archive,
            tempfile.TemporaryDirectory(dir=install_dir) as staging,
        ):
            for member in archive:
                name = PurePosixPath(member.name).name
                if not member.isfile() or name not in binaries:
                    continue
                stream = archive.extractfile(member)
                if stream is None:
                    raise ValueError(f"cannot read {name} from release archive")
                staged = Path(staging) / name
                with stream, staged.open("xb") as target:
                    shutil.copyfileobj(stream, target)
                staged.chmod(0o755)
            for name in binaries:
                if not (Path(staging) / name).is_file():
                    raise ValueError(f"release archive is missing {name}")
            for name in binaries:
                os.replace(Path(staging) / name, install_dir / name)
    except Exception as exc:  # noqa: BLE001 — Download and archive failures are installer failures.
        warn(f"{label}: failed to install release: {exc}")
        return False

    return True


def info(message: str) -> None:
    console.print(f"[blue]•[/] {message}")


def ok(message: str) -> None:
    console.print(f"[green]\u2713[/] {message}")


def skip(message: str) -> None:
    console.print(f"[yellow]-[/] {message}")


def warn(message: str) -> None:
    console.print(f"[red]![/] {message}")


# A phase returns only an exit code; bootstrap clears this before each phase and reads it after.
failed_steps: list[str] = []


def step(name: str, succeeded: bool) -> bool:
    """Pass a step's result through, naming a failed one for bootstrap's summary."""
    if not succeeded:
        failed_steps.append(name)
    return succeeded


def load_json_object(path: Path) -> dict[str, object] | None:
    """Parsed JSON object; ``{}`` when absent, ``None`` (after a warning) when unusable."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        warn(f"{path}: unreadable JSON ({exc}); skipped")
        return None
    if not isinstance(value, dict):
        warn(f"{path}: root JSON value is not an object; skipped")
        return None
    return value


def write_atomic_text(path: Path, content: str, *, dry_run: bool, backup: bool = True) -> bool:
    # A symlinked config (e.g. dotfiles-managed) keeps its link: write the resolved
    # target, with temp file and backup beside the target.
    if path.is_symlink():
        try:
            path = path.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            warn(f"{path}: refusing to write through dangling or looping symlink ({exc})")
            return False

    if dry_run:
        skip(f"dry-run: would write {path}")
        return True

    path.parent.mkdir(parents=True, exist_ok=True)
    backup_path = path.with_suffix(path.suffix + _BACKUP_SUFFIX)
    if backup and path.exists():
        if backup_path.exists():
            try:
                backup_path.unlink()
            except OSError as exc:
                warn(f"{path}: failed to clear stale backup {backup_path}: {exc}")
                return False
        try:
            shutil.copy2(path, backup_path)
        except OSError as exc:
            warn(f"{path}: failed to create backup {backup_path}: {exc}")
            return False

    temp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            temp_path = Path(stream.name)
        os.replace(temp_path, path)
        return True
    except Exception as exc:  # noqa: BLE001 — Keep the write diagnostic and cleanup.
        warn(f"{path}: atomic write failed: {exc}")
        if temp_path is not None and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
        return False
