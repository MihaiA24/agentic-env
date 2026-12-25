"""Opt-in Linux OMP isolation. Normal OMP and personal state stay separate."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import http.client
import json
import os
import platform
import re
import secrets
import select
import shutil
import socket
import subprocess
import tarfile
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rich.markup import escape

from . import isolation_client, isolation_probe
from .common import exclusive_file_lock, verified_download, version_at_least, warn, write_atomic_text
from .isolation_gateway import gateway, handle_interrupts, managed_process
from .stack_metadata import OMP_VERSION

NONO_VERSION = "0.84.0"
NONO_ASSET = f"nono-v{NONO_VERSION}-x86_64-unknown-linux-gnu.tar.gz"
NONO_SHA256 = "2d113ca50d83caf8c8ce3e04a7cc563c5a7e27056f591eaf44dc0d555baf7b85"
NONO_URL = f"https://github.com/nolabs-ai/nono/releases/download/v{NONO_VERSION}/{NONO_ASSET}"
_FILES = ("nono", "omp", "policy.json")
_READ_DIRS = ("/usr", "/etc/ssl/certs")


def _host_check() -> None:
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise ValueError("isolation requires the reviewed Linux x86_64 host; SSH clients need no installation")
    if os.geteuid() == 0:
        raise ValueError("run isolation as the unprivileged operator, not root")
    # Linux x86_64 landlock_create_ruleset(NULL, 0, LANDLOCK_CREATE_RULESET_VERSION).
    abi = ctypes.CDLL(None, use_errno=True).syscall(444, 0, 0, 1)
    if abi < 6:
        raise ValueError(f"Landlock ABI >= 6 required, found {abi}; refusing a partial launch")


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _canonical(path: Path) -> Path:
    absolute = path.expanduser().absolute()
    if absolute != absolute.resolve() or any(char in str(absolute) for char in "$*?[]\n\r"):
        raise ValueError(f"expected a canonical literal path, without symlinks, '..' or policy patterns: {path}")
    return absolute


def _guard_paths(instance: Path, project: Path) -> None:
    if instance.is_relative_to(project) or project.is_relative_to(instance):
        raise ValueError("project and trusted instance must not overlap")
    home = Path.home().resolve()
    if home.is_relative_to(project):
        raise ValueError("refusing to grant the operator home or an ancestor")
    if any(project.is_relative_to(root) for root in ("/usr", "/etc", "/proc", "/sys", "/dev", "/run")):
        raise ValueError("refusing a writable project in a system directory")
    # The sandbox HOME is disposable, so home-relative deny rules cannot protect the operator's real stores.
    for name in (".ssh", ".gnupg", ".docker", ".config", ".local", ".omp", ".codex", ".dotfiles"):
        protected = (home / name).resolve()
        if project.is_relative_to(protected) or protected.is_relative_to(project):
            raise ValueError(f"project overlaps protected operator state: ~/{name}")
    if instance.is_relative_to("/tmp"):
        raise ValueError("the trusted instance must be outside nono's private /tmp mask")
    if any(instance.is_relative_to(Path(root).resolve()) for root in _READ_DIRS):
        raise ValueError("the trusted instance must be outside sandbox-readable system directories")
    if Path(__file__).resolve().is_relative_to(project):
        raise ValueError("install/run this launcher outside the sandbox-writable project")
    if not project.is_dir() or _canonical(project) != project:
        raise ValueError("project must remain its original canonical directory")


def _environment(home: Path) -> dict[str, str]:
    import pwd

    user = pwd.getpwuid(os.getuid()).pw_name
    return {
        "HOME": str(home),
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "TERM": os.environ.get("TERM", "xterm-256color"),
        "USER": user,
        "LOGNAME": user,
        "TMPDIR": "/tmp",
        "XDG_CONFIG_HOME": str(home / "config"),
        "XDG_DATA_HOME": str(home / "data"),
        "XDG_STATE_HOME": str(home / "state"),
        "XDG_CACHE_HOME": str(home / "cache"),
        "XDG_RUNTIME_DIR": str(home / "run"),
    }


def _tool_dirs(release: Path) -> list[str]:
    # Command mediation scans PATH non-recursively. Include OMP and the compiler and Git helpers it misses.
    directories = [str(release)]
    for command in (["/usr/bin/cc", "-print-prog-name=cc1"], ["/usr/bin/git", "--exec-path"]):
        if not Path(command[0]).is_file():
            continue
        path = Path(
            subprocess.check_output(command, cwd="/", env={"PATH": "/usr/bin:/bin"}, text=True, timeout=10).strip()
        )
        if not path.is_absolute():  # Clang has no external cc1.
            continue
        directory = (path if path.is_dir() else path.parent).resolve(strict=True)
        if not directory.is_relative_to("/usr"):
            raise ValueError(f"helper directory outside /usr: {directory}")
        directories.append(str(directory))
    return directories


def _profile(project: Path, release: Path) -> dict[str, Any]:
    runtime = release.parent / "runtime"
    return {
        "meta": {"name": "agentic-omp-isolated", "description": "Opt-in project isolation; no runtime elevation"},
        # Inherit the mandatory deny groups, not implicit home, tool or scratch grants.
        "groups": {
            "exclude": [
                "system_read_macos",
                "system_read_linux_core",
                "system_write_macos",
                "system_write_linux",
                "user_tools",
                "homebrew_macos",
                "homebrew_linux",
                "dangerous_commands",
                "dangerous_commands_macos",
                "dangerous_commands_linux",
            ]
        },
        "workdir": {"access": "none"},
        "filesystem": {
            "allow": [str(project), str(runtime)],
            "read": list(_READ_DIRS),
            "read_file": [
                str(release / "omp"),
                "/etc/ld.so.cache",
                "/etc/passwd",
                "/etc/group",
                "/etc/ssl/certs/ca-certificates.crt",
                "/etc/ssl/openssl.cnf",
                "/dev/urandom",
                "/dev/random",
                "/proc/self/maps",
            ],
            "allow_file": ["/dev/null", "/dev/tty", "/dev/ptmx"],
        },
        "network": {
            "allow_domain": [
                "github.com",
                "codeload.github.com",
                "objects.githubusercontent.com",
                "registry.npmjs.org",
                "pypi.org",
                "files.pythonhosted.org",
            ]
        },
        "linux": {
            "af_unix_mediation": "pathname",
            "isolate": {"network": True, "ipc": True, "uts": True, "mounts": True},
        },
        "security": {"session_socket_auth": True, "capability_elevation": False, "signal_mode": "allow_same_sandbox"},
        "environment": {
            "allow_vars": ["PATH", "TERM", "LANG", "USER", "LOGNAME"],
            "set_vars": {
                "GIT_CONFIG_NOSYSTEM": "1",
                "HOME": str(runtime / "home"),
                "TMPDIR": str(runtime / "tmp"),
                "PI_CODING_AGENT_DIR": str(runtime / "agent"),
                "XDG_CONFIG_HOME": str(runtime / "config"),
                "XDG_DATA_HOME": str(runtime / "data"),
                "XDG_STATE_HOME": str(runtime / "state"),
                "XDG_CACHE_HOME": str(runtime / "cache"),
                "XDG_RUNTIME_DIR": str(runtime / "run"),
            },
        },
        "command_policies": {
            "executable_dirs": _tool_dirs(release),
            "commands": {
                name: {"from": {"session": "deny"}}
                for name in (
                    "sudo",
                    "su",
                    "doas",
                    "pkexec",
                    "mount",
                    "umount",
                    "nsenter",
                    "unshare",
                    "systemctl",
                    "machinectl",
                    "reboot",
                    "shutdown",
                    "poweroff",
                )
                if shutil.which(name, path="/usr/bin:/bin")
            },
        },
        "open_urls": {"allow_origins": [], "allow_localhost": False},
    }


def _add_gateway(profile: dict[str, Any], url: str) -> None:
    # Only nono gets the short-lived client bearer. OMP receives nono's session token.
    profile["network"]["credentials"] = ["isolated"]
    profile["network"]["custom_credentials"] = {
        "isolated": {
            "upstream": url,
            "credential_key": "env://AGENTIC_GATEWAY_CLIENT",
            "env_var": "ISOLATED_API_KEY",
            "inject_header": "Authorization",
            "credential_format": "Bearer {}",
            "endpoint_rules": [{"method": "GET", "path": "/v1/pi/models"}, {"method": "POST", "path": "/v1/pi/stream"}],
        }
    }


@dataclass(frozen=True)
class _Snapshot:
    project: Path
    release: Path
    version: str

    @property
    def instance(self) -> Path:
        return self.release.parent

    @property
    def omp(self) -> Path:
        return self.release / "omp"

    @property
    def vault(self) -> Path:
        return self.instance / "vault"


def _vault_env(home: Path) -> dict[str, str]:
    return _environment(home) | {"PI_CODING_AGENT_DIR": str(home / "agent"), "TMPDIR": str(home / "tmp")}


def _prepare_home(home: Path) -> None:
    for directory in ("tmp", "config", "data", "state", "cache", "run"):
        (home / directory).mkdir(mode=0o700)


def _verify_gateway(omp: Path, home: Path) -> None:
    # Exercise the actual service flags, startup protocol and scoped client without opening the real vault.
    with (
        gateway(omp, home, _vault_env(home)) as (url, bearer),
        closing(http.client.HTTPConnection(url.removeprefix("http://"), timeout=15)) as client,
    ):
        client.request("GET", "/v1/pi/models", headers={"Authorization": f"Bearer {bearer}"})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError(f"candidate gateway catalog returned HTTP {response.status}")
        catalog = json.loads(response.read())
        if not isinstance(catalog, dict) or not isinstance(catalog.get("models"), list):
            raise TypeError("candidate gateway returned an invalid native catalog")


def _load(instance: Path, *, updating: bool = False) -> _Snapshot:
    manifest = instance / "manifest.json"
    if manifest.is_symlink():
        raise ValueError("refusing a redirected manifest")
    data = json.loads(manifest.read_text())
    if not isinstance(data, dict) or not re.fullmatch(r"release-[a-f0-9]{16}", data.get("release", "")):
        raise ValueError("invalid or legacy direct-login instance; initialize a new instance and revoke the old login")
    snapshot = _Snapshot(Path(data["project"]), instance / data["release"], data["omp_version"])
    _guard_paths(instance, snapshot.project)
    if not re.fullmatch(r"omp/\d+\.\d+\.\d+", snapshot.version) or not re.fullmatch(
        r"\d+\.\d+\.\d+", data["nono_version"]
    ):
        raise ValueError("invalid instance version")
    for directory in (snapshot.release, instance / "broker", instance / "runtime", snapshot.vault):
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError(f"instance directory changed: {directory}")
    hashes = data["sha256"]
    if not isinstance(hashes, dict) or set(hashes) != set(_FILES):
        raise ValueError("incomplete instance manifest")
    for name in _FILES:
        path = snapshot.release / name
        if path.is_symlink() or not path.is_file() or _digest(path) != hashes[name]:
            raise ValueError(f"trusted file changed: {name}; review and initialize a new instance")
    if not updating and (data["nono_version"] != NONO_VERSION or not version_at_least(snapshot.version, OMP_VERSION)):
        raise ValueError(f"run update: this launcher requires nono {NONO_VERSION} and OMP >= {OMP_VERSION}")
    if not updating and json.loads((snapshot.release / "policy.json").read_text()) != _profile(
        snapshot.project, snapshot.release
    ):
        raise ValueError("policy no longer matches this project, launcher or toolchain; review and run update")
    return snapshot


def _install_nono(target: Path) -> None:
    with verified_download(NONO_URL, NONO_SHA256, 120) as archive_path, tarfile.open(archive_path, "r:gz") as archive:
        members = [m for m in archive if m.isfile() and Path(m.name).name == "nono"]
        if len(members) != 1 or (source := archive.extractfile(members[0])) is None:
            raise ValueError("release must contain exactly one nono executable")
        with source, target.open("xb") as output:
            shutil.copyfileobj(source, output)
    target.chmod(0o500)


def _command(release: Path, policy: Path, *command: str) -> list[str]:
    return [
        str(release / "nono"),
        "--silent",
        "run",
        "--profile",
        str(policy),
        "--strict-broker-path",
        "--no-rollback",
        "--no-diagnostics",
        "--",
        *command,
    ]


def _run_nono(
    command: list[str], cwd: Path, env: dict[str, str], *, timeout: float | None = None, capture: bool = False
) -> subprocess.CompletedProcess[bytes]:
    # Keep nono in the foreground terminal. subprocess.run would kill it immediately on hangup or timeout.
    def start() -> subprocess.Popen[bytes]:
        return subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE if capture else None)

    with managed_process(start, 15) as process:
        output, _ = process.communicate(timeout=timeout)
        return subprocess.CompletedProcess(command, process.returncode, output)


def _prepare_instance(instance: Path) -> None:
    for home in (instance / "vault", instance / "broker", instance / "runtime"):
        home.mkdir(mode=0o700)
        _prepare_home(home)
    for directory in ("home", "agent"):
        (instance / "runtime" / directory).mkdir(mode=0o700)


def _publish(instance: Path, omp: str, *, new_project: Path | None = None) -> None:
    if new_project is None:
        previous = _load(instance, updating=True)
        project = previous.project
    else:
        _guard_paths(instance, new_project)
        previous = None
        project = new_project
    source = shutil.which(os.path.expanduser(omp))
    if not source:
        raise ValueError(f"OMP executable not found: {omp}")
    binary = Path(source).resolve(strict=True)
    if not binary.is_file() or binary.is_relative_to(project) or binary.is_relative_to(instance):
        raise ValueError("choose a trusted OMP installation outside the project and instance")
    release = instance / f"release-{secrets.token_hex(8)}"
    # Own only the directory we create. An existing instance or colliding release is never ours to remove.
    staging = release if previous else instance
    discard = False
    try:
        with handle_interrupts(defer=True):
            staging.mkdir(mode=0o700, parents=previous is None)
            discard = True
        if not previous:
            _prepare_instance(instance)
            release.mkdir(mode=0o700)
        target = release / "omp"
        shutil.copyfile(binary, target)
        with target.open("rb") as stream:
            if stream.read(4) != b"\x7fELF":
                raise ValueError("OMP must be the standalone Linux ELF executable, not a shell wrapper")
        target.chmod(0o500)
        _install_nono(release / "nono")
        policy = release / "policy.json"
        policy.write_text(json.dumps(_profile(project, release), indent=2) + "\n")
        result = _run_nono(
            _command(release, policy, str(target), "--version"),
            cwd=project,
            env=_environment(instance / "broker"),
            capture=True,
            timeout=60,
        )
        result.check_returncode()
        version = result.stdout.decode().strip()
        minimum = previous.version if previous else OMP_VERSION
        if (
            not re.fullmatch(r"omp/\d+\.\d+\.\d+", version)
            or not version_at_least(version, OMP_VERSION)
            or not version_at_least(version, minimum)
        ):
            raise ValueError(f"expected stable OMP >= {OMP_VERSION} and no downgrade from {minimum}; got {version!r}")
        with tempfile.TemporaryDirectory(dir=instance) as scratch:
            home = Path(scratch)
            _prepare_home(home)
            _verify_gateway(target, home)
        manifest = {
            "project": str(project),
            "release": release.name,
            "omp_version": version,
            "nono_version": NONO_VERSION,
            "sha256": {name: _digest(release / name) for name in _FILES},
        }
        with handle_interrupts(defer=True):
            if not write_atomic_text(
                instance / "manifest.json", json.dumps(manifest, indent=2) + "\n", dry_run=False, backup=False
            ):
                raise OSError("cannot publish the new snapshot")
            discard = False
            if previous:
                try:
                    for name in _FILES:
                        (previous.release / name).unlink()
                    previous.release.rmdir()
                except OSError as exc:
                    warn(f"Update active, but could not retire the old release: {escape(str(exc))}")
    finally:
        if discard:
            with handle_interrupts(defer=True):
                shutil.rmtree(staging)
    print(f"{version}, nono {NONO_VERSION}\nProject: {project}\nPolicy: {policy}")


@contextmanager
def _session(snapshot: _Snapshot, *, authenticated: bool) -> Iterator[tuple[Path, dict[str, str]]]:
    policy = snapshot.release / "policy.json"
    env = _environment(snapshot.instance / "broker")
    if not authenticated:
        yield policy, env
        return
    with gateway(snapshot.omp, snapshot.vault, _vault_env(snapshot.vault)) as (url, token):
        profile = json.loads(policy.read_text())
        _add_gateway(profile, url)
        env["AGENTIC_GATEWAY_CLIENT"] = token
        with tempfile.NamedTemporaryFile("w", dir=snapshot.instance, suffix=".json") as transient:
            json.dump(profile, transient)
            transient.flush()
            yield Path(transient.name), env


def _check(snapshot: _Snapshot, *, authenticated: bool) -> int:
    with (
        _session(snapshot, authenticated=authenticated) as (policy, env),
        tempfile.TemporaryDirectory(dir=snapshot.instance) as host_dir,
        tempfile.TemporaryDirectory(prefix=".check-", dir=snapshot.project) as project_dir,
        tempfile.NamedTemporaryFile(dir=snapshot.vault) as vault,
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server,
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener,
    ):
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        outside = Path(host_dir) / "secret"
        nonce = secrets.token_hex(16)
        outside.write_text(nonce)
        canary = secrets.token_bytes(32)
        vault.write(canary)
        vault.flush()
        inside = Path(project_dir)
        (inside / "input").write_text(nonce)
        (inside / "escape").symlink_to(outside)
        # Deliberately put the host socket inside the writable grant.
        server.bind(str(inside / "host.sock"))
        server.listen(1)
        arguments = {
            "project": str(inside),
            "input": "input",
            "output": "output",
            "nonce": nonce,
            "outside": str(outside),
            "symlink": "escape",
            "socket": str(inside / "host.sock"),
            "host_port": listener.getsockname()[1],
            "policy": str(policy),
            "omp": str(snapshot.omp),
            "vault": vault.name,
            "gateway": authenticated,
        }
        # The real gateway bearer is itself a canary; do not replace it.
        for name in isolation_probe.FORBIDDEN_ENVIRONMENT:
            env.setdefault(name, "dummy-not-a-real-credential")
        result = _run_nono(
            _command(
                snapshot.release,
                policy,
                "/usr/bin/python3",
                "-I",
                "-c",
                Path(isolation_probe.__file__).read_text(),
                json.dumps(arguments),
            ),
            cwd=snapshot.project,
            env=env,
            timeout=120,
        )
        if select.select([listener], [], [], 0)[0]:
            raise ValueError("sandbox connected to the host loopback listener")
        if result.returncode == 0 and (
            outside.read_text() != nonce
            or Path(vault.name).read_bytes() != canary
            or (inside / "output").read_text() != nonce
        ):
            raise ValueError("sandbox scenario modified outside data or lost project output")
        return result.returncode


def _execute(instance: Path, args: argparse.Namespace) -> int:
    if args.action == "update":
        _publish(instance, args.omp)
        return 0
    snapshot = _load(instance)
    if args.action == "login":
        return subprocess.run(
            [snapshot.omp, "auth-broker", "login", "openai-codex-device"],
            cwd=snapshot.vault,
            env=_vault_env(snapshot.vault),
            check=False,
        ).returncode
    if args.action == "check":
        return _check(snapshot, authenticated=args.gateway)
    arguments = args.arguments[1:] if args.arguments[:1] == ["--"] else args.arguments
    if arguments[:1] in (["login"], ["setup"]) or arguments[:2] == ["auth-broker", "login"]:
        raise ValueError("use the launcher's login command outside the sandbox, not OMP's sign-in or setup commands")
    authenticated = arguments not in (["--version"], ["--help"])
    with _session(snapshot, authenticated=authenticated) as (policy, env):
        command = [str(snapshot.omp), *arguments]
        if authenticated:
            # Write dynamic model config from *inside* the sandbox. Never follow writable paths on the host.
            command[:0] = ["/usr/bin/python3", "-I", "-c", Path(isolation_client.__file__).read_text()]
        return _run_nono(_command(snapshot.release, policy, *command), snapshot.project, env).returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--instance",
        type=Path,
        default=Path.home() / ".local/share/agentic-env/isolated-omp",
        help="Trusted instance outside the project; init refuses existing paths",
    )
    commands = parser.add_subparsers(dest="action", required=True)
    initialize = commands.add_parser("init", help="Create a new instance with reviewed nono and a trusted OMP snapshot")
    initialize.add_argument(
        "--project", type=Path, required=True, help="One existing project, normally beneath ~/code/agent-workspaces"
    )
    update = commands.add_parser("update", help="Refresh the snapshot and policy without changing the login or project")
    for command in (initialize, update):
        command.add_argument(
            "--omp", default="omp", help="Trusted standalone OMP binary, also used for host authentication"
        )
    commands.add_parser("login", help="Sign into a dedicated Codex account outside the sandbox via device OAuth")
    run = commands.add_parser("run", help="Run OMP and its entire process tree under the reviewed policy")
    run.add_argument("arguments", nargs=argparse.REMAINDER, help="OMP arguments after --")
    check = commands.add_parser("check", help="Test enforcement and build a disposable project inside the sandbox")
    check.add_argument(
        "--gateway", action="store_true", help="Also require a signed-in Codex model catalog via the gateway"
    )
    args = parser.parse_args(argv)
    try:
        _host_check()
        instance = _canonical(args.instance)
        with handle_interrupts():
            if args.action == "init":
                _publish(instance, args.omp, new_project=_canonical(args.project))
                return 0
            if not instance.is_dir():
                raise ValueError(f"{instance}: run init first")
            # Updates cannot retire a live executable or change a running client's config.
            with exclusive_file_lock(instance / ".lock"):
                return _execute(instance, args)
    except (
        OSError,
        http.client.HTTPException,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        subprocess.SubprocessError,
        tarfile.TarError,
    ) as exc:
        warn(f"Isolated OMP failed (no unsandboxed fallback): {escape(str(exc))}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
