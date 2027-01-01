"""Install agent CLIs, opt-in desktop ACP clients and tools."""

from __future__ import annotations

import argparse
import contextlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from rich.markup import escape

from .common import (
    Option,
    ask,
    choose,
    cmd_exists,
    cmd_version_at_least,
    fetch_url,
    info,
    install_pinned_binary_archive,
    interactive,
    is_valid_sha256,
    ok,
    release_platform,
    run,
    run_remote_script,
    set_verbose,
    skip,
    step,
    verified_download,
    warn,
)
from .remote_install_contract import validate_remote_contract
from .stack_metadata import (
    AGENTS_INSTALL_REMOTE_CONTRACT,
    CLAUDE_INSTALL_SHA256,
    CLAUDE_INSTALL_URL,
    HERMES_COMMIT,
    HERMES_INSTALL_SHA256,
    HERMES_INSTALL_URL,
    HERMES_TAG,
    HUNK_PACKAGE,
    HUNK_VERSION,
    OBSCURA_ARCHIVES,
    OBSCURA_RELEASE_BASE,
    OBSCURA_VERSION,
    OMP_RELEASES_URL,
    OPENAI_CODEX_PACKAGE,
    SCRAPLING_VERSION,
    STACK_VERSION_FLOORS,
)

_REMOTE_INSTALL_CONTRACT = AGENTS_INSTALL_REMOTE_CONTRACT

_DESKTOP_CLIENTS = {
    "t3code": ("T3 Code", "t3-code", ("T3 Code (Beta).app", "T3 Code (Alpha).app", "T3 Code.app")),
    "pycharm": ("PyCharm", "pycharm", ("PyCharm.app",)),
}


def _validate_remote_contract() -> bool:
    return validate_remote_contract(_REMOTE_INSTALL_CONTRACT, scope="agentic-install-agents")


def _hermes_checkout_exists() -> bool:
    """Whether the Hermes installer would update a checkout instead of cloning.

    `$HERMES_INSTALL_DIR` when set, else any directory its layout may pick:
    `$HERMES_HOME/hermes-agent` or, for root on Linux, `/usr/local/lib/hermes-agent`.
    """
    explicit = os.environ.get("HERMES_INSTALL_DIR")
    if explicit:
        return Path(explicit).exists()
    home = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")
    return any(path.exists() for path in (home / "hermes-agent", Path("/usr/local/lib/hermes-agent")))


def _install_hermes(non_interactive: bool) -> bool:
    # Hermes is the one agent still fetched at a fixed identity: the installer
    # runs from a pinned commit (#39) and refuses to roll an existing checkout
    # backwards, so "install latest" is not available here.
    if cmd_version_at_least("hermes", STACK_VERSION_FLOORS["hermes"]):
        if not ask("Reinstall Hermes Agent", default=False, non_interactive=non_interactive):
            skip("Hermes Agent: at or above the reviewed version")
            return True
    elif cmd_exists("hermes"):
        warn("Hermes Agent: below the reviewed version; converging")

    info("Installing Hermes...")
    # Only a fresh clone takes the tag (HERMES_TAG). On an existing checkout the
    # installer runs `git checkout <branch>`, which fails for a tag the checkout
    # has never fetched, so that path keeps the default branch.
    branch = [] if _hermes_checkout_exists() else ["--branch", HERMES_TAG]
    if not run_remote_script(
        label="Hermes installer",
        url=HERMES_INSTALL_URL,
        expected_sha256=HERMES_INSTALL_SHA256,
        interpreter="bash",
        interpreter_args=["--skip-setup", *branch, "--commit", HERMES_COMMIT],
        immutable=True,
    ):
        return False
    if not cmd_version_at_least("hermes", STACK_VERSION_FLOORS["hermes"]):
        warn("Hermes Agent: installed version is below the reviewed version")
        return False
    ok("Hermes Agent: installed")
    return True


def _self_update(label: str, binary: str) -> bool:
    """Run the agent's own `update`, which skips an install already at the latest release."""
    info(f"Updating {label} with `{binary} update`...")
    try:
        output = run([binary, "update"])
    except (OSError, subprocess.CalledProcessError) as exc:
        warn(f"{label}: `{binary} update` failed: {exc}")
        return False
    # The updater's last line says what it did: "Already up to date", or why it could not update.
    verdict = escape(output.strip().rpartition("\n")[2].strip()) or "finished"
    if not cmd_version_at_least(binary, STACK_VERSION_FLOORS[binary]):
        warn(f"{label}: below the reviewed version after `{binary} update`: {verdict}")
        return False
    ok(f"{label}: `{binary} update`: {verdict}")
    return True


def _install_omp(non_interactive: bool, *, update: bool = False) -> bool:
    if update and cmd_exists("omp"):
        return _self_update("OMP / Oh My Pi", "omp")
    if not update and cmd_version_at_least("omp", STACK_VERSION_FLOORS["omp"]):
        if not ask("Reinstall OMP / Oh My Pi", default=False, non_interactive=non_interactive):
            skip("OMP / Oh My Pi: at or above the reviewed version")
            return True
    elif not update and cmd_exists("omp"):
        warn("OMP / Oh My Pi: below the reviewed version; installing the latest release")

    info("Installing OMP / Oh My Pi...")
    if not _install_omp_release():
        return False
    ok("OMP / Oh My Pi: installed")
    return True


# Stable releases only; also keeps the tag a single safe URL path segment.
_OMP_TAG = re.compile(r"v\d+\.\d+\.\d+")


def _omp_latest_tag() -> str:
    """Resolve the latest stable release from github.com's releases/latest
    redirect; the api.github.com REST lookup is rate-limited per IP."""
    request = urllib.request.Request(
        f"{OMP_RELEASES_URL}/latest", method="HEAD", headers={"User-Agent": "agentic-env/1.0"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        resolved: str = response.url
    prefix = f"{OMP_RELEASES_URL}/tag/"
    tag = resolved.removeprefix(prefix)
    if not resolved.startswith(prefix) or not _OMP_TAG.fullmatch(tag):
        raise ValueError(f"unexpected latest-release redirect to {resolved}")
    return tag


def _omp_asset() -> str | None:
    """Release asset for this host, mirroring upstream scripts/install.sh."""
    system, machine = platform.system(), platform.machine().lower()
    if system == "Darwin":
        # sysctl, not the machine name: a Rosetta Python reports x86_64 on arm64.
        probe = subprocess.run(
            ["/usr/sbin/sysctl", "-in", "hw.optional.arm64"], capture_output=True, text=True, check=False
        )
        return "omp-darwin-" + ("arm64" if probe.stdout.strip() == "1" else "x64")
    arch = {"x86_64": "x64", "amd64": "x64", "arm64": "arm64", "aarch64": "arm64"}
    if system != "Linux" or machine not in arch:
        warn(f"OMP / Oh My Pi: unsupported platform {system}/{machine}")
        return None
    musl = Path("/etc/alpine-release").exists()
    if not musl and cmd_exists("ldd"):
        # musl's ldd prints its banner to stderr and exits non-zero.
        ldd = subprocess.run(["ldd", "--version"], capture_output=True, text=True, check=False)
        musl = "musl" in (ldd.stdout + ldd.stderr).lower()
    return f"omp-linux{'-musl' if musl else ''}-{arch[machine]}"


def _install_omp_release() -> bool:
    """Install the latest release binary after checking it against the
    release's SHA256SUMS.txt. That file comes over the same TLS channel, so
    this proves integrity, not publisher signature."""
    asset = _omp_asset()
    if asset is None:
        return False
    try:
        tag = _omp_latest_tag()
        release = f"{OMP_RELEASES_URL}/download/{tag}"
        sums = fetch_url(f"{release}/SHA256SUMS.txt", 30).decode()
    except Exception as exc:  # noqa: BLE001 — Report failure at the release-download boundary.
        warn(f"OMP / Oh My Pi: release download failed: {exc}")
        return False

    expected = [
        fields[0]
        for fields in map(str.split, sums.splitlines())
        if len(fields) == 2 and fields[1].removeprefix("*") == asset
    ]
    if len(expected) != 1 or not is_valid_sha256(expected[0]):
        warn(f"OMP / Oh My Pi: {tag} SHA256SUMS.txt has no single valid entry for {asset}")
        return False

    install_dir = Path(os.environ.get("PI_INSTALL_DIR") or Path.home() / ".local" / "bin")
    installed = install_dir / "omp"
    floor = STACK_VERSION_FLOORS["omp"]
    temporary: str | None = None
    try:
        install_dir.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".omp.", dir=install_dir)
        with (
            os.fdopen(fd, "wb") as target,
            verified_download(f"{release}/{asset}", expected[0], 120) as source,
            source.open("rb") as payload,
        ):
            shutil.copyfileobj(payload, target, length=1 << 20)
        os.chmod(temporary, 0o755)
        if not cmd_version_at_least(temporary, floor):
            warn("OMP / Oh My Pi: downloaded executable fails the reviewed version floor")
            return False
        os.replace(temporary, installed)
        temporary = None
    except Exception as exc:  # noqa: BLE001 — Report installation failure and clean up its temporary file.
        warn(f"OMP / Oh My Pi: failed to install {tag}/{asset}: {exc}")
        return False
    finally:
        if temporary is not None:
            with contextlib.suppress(OSError):
                os.remove(temporary)
    info(f"OMP / Oh My Pi: installed {tag} to {escape(str(installed))}")
    return _is_first_on_path("OMP / Oh My Pi", installed)


def _is_first_on_path(label: str, installed: Path) -> bool:
    """Whether PATH resolves the command `installed.name` to the file `installed`, directly
    or through a symlink. Warns otherwise; another executable earlier on PATH is never touched."""
    binary, on_path = installed.name, shutil.which(installed.name)
    try:
        same = on_path is not None and os.path.samefile(on_path, installed)
    except OSError:
        same = False
    if same:
        return True
    where = escape(str(installed.parent))
    if on_path is None:
        warn(f"{label}: `{binary}` is not on PATH; add {where} to PATH")
    else:
        warn(f"{label}: `{binary}` on PATH ({escape(on_path)}) is not {escape(str(installed))}")
        warn(f"{label}: put {where} first on PATH or remove the other {binary}")
    return False


def _prefix_command(label: str, query: list[str], name: str) -> Path | None:
    """Resolve a binary under the package manager's global prefix."""
    try:
        result = subprocess.run(query, capture_output=True, text=True, check=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        warn(f"{label}: {query[0]} prefix lookup failed: {exc}")
        return None
    prefix = result.stdout.rstrip("\n")  # Only the line end: a path may end in a space.
    if not os.path.isabs(prefix):
        warn(f"{label}: `{' '.join(query)}` printed no absolute path: {escape(repr(prefix))}")
        return None
    return Path(prefix, "bin", name)


def _install_codex(non_interactive: bool, *, update: bool = False) -> bool:
    if not cmd_exists("npm"):
        warn("npm is required to install OpenAI Codex CLI")
        return False

    if update and cmd_exists("codex"):
        try:
            latest = subprocess.run(
                ["npm", "view", OPENAI_CODEX_PACKAGE, "version"], capture_output=True, text=True, check=True, timeout=60
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError) as exc:
            warn(f"OpenAI Codex CLI: latest-release lookup failed, reinstalling: {exc}")
            latest = ""
        # The floor too: a stale registry mirror must not keep a below-floor install.
        if cmd_version_at_least("codex", latest) and cmd_version_at_least("codex", STACK_VERSION_FLOORS["codex"]):
            skip(f"OpenAI Codex CLI: at or above the latest release ({latest})")
            return True

    if not update and cmd_version_at_least("codex", STACK_VERSION_FLOORS["codex"]):
        if not ask("Reinstall OpenAI Codex CLI", default=False, non_interactive=non_interactive):
            skip("OpenAI Codex CLI: at or above the reviewed version")
            return True
    elif not update and cmd_exists("codex"):
        warn("OpenAI Codex CLI: below the reviewed version; installing the latest release")

    info("Installing OpenAI Codex CLI...")
    try:
        run(["npm", "install", "-g", "--force", OPENAI_CODEX_PACKAGE])
    except (OSError, subprocess.CalledProcessError) as exc:
        warn(f"OpenAI Codex CLI: npm install failed: {exc}")
        return False
    installed = _prefix_command("OpenAI Codex CLI", ["npm", "prefix", "-g"], "codex")
    if installed is None or not _is_first_on_path("OpenAI Codex CLI", installed):
        return False
    if not cmd_version_at_least("codex", STACK_VERSION_FLOORS["codex"]):
        warn("OpenAI Codex CLI: installed version is below the reviewed version")
        return False
    ok("OpenAI Codex CLI: installed")
    return True


def _install_claude(non_interactive: bool, *, update: bool = False) -> bool:
    if update and cmd_exists("claude"):
        return _self_update("Claude Code", "claude")
    if not update and cmd_version_at_least("claude", STACK_VERSION_FLOORS["claude"]):
        if not ask("Reinstall Claude Code", default=False, non_interactive=non_interactive):
            skip("Claude Code: at or above the reviewed version")
            return True
    elif not update and cmd_exists("claude"):
        warn("Claude Code: below the reviewed version; installing the latest release")

    info("Installing Claude Code...")
    if not run_remote_script(
        label="Claude installer",
        url=CLAUDE_INSTALL_URL,
        expected_sha256=CLAUDE_INSTALL_SHA256,
        interpreter="bash",
        interpreter_args=["latest"],
    ):
        return False
    if not cmd_version_at_least("claude", STACK_VERSION_FLOORS["claude"]):
        warn("Claude Code: installed version is below the reviewed version")
        return False
    ok("Claude Code: installed")
    return True


def _install_desktop_client(client: str) -> bool:
    label, cask, bundles = _DESKTOP_CLIENTS[client]
    if platform.system() != "Darwin":
        warn(
            f"{label}: automatic desktop installation requires macOS/Homebrew; see guides/omp-acp.md for manual installation"
        )
        return False
    if any(
        (directory / bundle).is_dir()
        for directory in (Path("/Applications"), Path.home() / "Applications")
        for bundle in bundles
    ) or (client == "pycharm" and cmd_exists("pycharm")):
        skip(f"{label}: already installed; use its app updater or package manager for updates")
        return True
    if not cmd_exists("brew"):
        warn(f"{label}: Homebrew is required; install it or install the app manually (guides/omp-acp.md)")
        return False
    try:

        def installed() -> bool:
            result = subprocess.run(
                ["brew", "list", "--cask", "--versions", cask], capture_output=True, text=True, check=False
            )
            return result.returncode == 0 and bool(result.stdout.strip())

        if installed():
            skip(f"{label}: Homebrew cask already installed")
            return True
        info(f"Installing {label} with Homebrew...")
        run(["brew", "install", "--cask", cask])
        if not installed():
            warn(f"{label}: Homebrew did not register the installed cask")
            return False
    except (OSError, subprocess.CalledProcessError) as exc:
        warn(f"{label}: Homebrew installation failed: {exc}")
        return False
    ok(f"{label}: installed; register OMP with agentic-configure-acp --client {client}")
    return True


def _install_obscura() -> bool:
    existing = shutil.which("obscura")
    if existing:
        worker = Path(existing).resolve().with_name("obscura-worker")
        if cmd_version_at_least(existing, OBSCURA_VERSION) and worker.is_file() and os.access(worker, os.X_OK):
            skip("Obscura: CLI and worker already installed")
            return True
        warn(f"Obscura: update {escape(existing)} to {OBSCURA_VERSION} or newer with its matching obscura-worker")
        return False

    host = release_platform()
    if host is None:
        return False
    directory = Path.home() / ".local" / "bin"
    binaries = ("obscura-worker", "obscura")
    for name in binaries:
        path = directory / name
        if path.exists() or path.is_symlink():
            warn(f"Obscura: refusing to replace {escape(str(path))}; check your installation and PATH")
            return False
    archive, checksum = OBSCURA_ARCHIVES[host]
    info("Installing Obscura and its scrape worker...")
    if not install_pinned_binary_archive(
        label="Obscura",
        binaries=binaries,
        url=f"{OBSCURA_RELEASE_BASE}/{archive}",
        expected_sha256=checksum,
        timeout_sec=120,
    ):
        return False
    if not _is_first_on_path("Obscura", directory / "obscura"):
        return False
    if not cmd_version_at_least("obscura", OBSCURA_VERSION):
        warn("Obscura: installed command failed its version check")
        return False
    ok("Obscura: installed")
    return True


def _install_scrapling() -> bool:
    if not cmd_exists("uv"):
        warn("Scrapling: uv is required for an isolated tool installation")
        return False
    try:
        directory = subprocess.run(
            ["uv", "tool", "dir", "--bin"], capture_output=True, text=True, check=True, timeout=30
        ).stdout.rstrip("\n")
        if not os.path.isabs(directory):
            warn("Scrapling: `uv tool dir --bin` printed no absolute path")
            return False
        installed = Path(directory) / "scrapling"
        if cmd_exists("scrapling") and not _is_first_on_path("Scrapling", installed):
            return False
        info("Installing Scrapling with Markdown extraction via uv...")
        run(["uv", "tool", "install", f"scrapling[rag]>={SCRAPLING_VERSION}"])
    except (OSError, subprocess.SubprocessError) as exc:
        warn(f"Scrapling: uv installation failed: {escape(str(exc))}")
        return False
    if not _is_first_on_path("Scrapling", installed):
        return False
    if not cmd_version_at_least("scrapling", SCRAPLING_VERSION):
        warn("Scrapling: installed command failed its version check")
        return False
    ok("Scrapling: installed")
    return True


def _install_hunk() -> bool:
    existing = shutil.which("hunk")
    if existing:
        if cmd_version_at_least(existing, HUNK_VERSION):
            skip("Hunk: already installed; use `hunk update` or its package manager for updates")
            return True
        warn(f"Hunk: update {escape(existing)} to {HUNK_VERSION} or newer with the tool that installed it")
        return False

    if platform.system() == "Darwin":
        if not cmd_exists("brew"):
            warn("Hunk: Homebrew is required on macOS")
            return False
        query, install = ["brew", "--prefix"], ["brew", "install", "hunk"]
    else:
        # npm only warns when Node.js is older than a package's minimum.
        if not cmd_exists("npm") or not cmd_version_at_least("node", "22.0.0"):
            warn("Hunk: npm and Node.js 22 or newer are required")
            return False
        query, install = ["npm", "prefix", "-g"], ["npm", "install", "-g", HUNK_PACKAGE]
    installed = _prefix_command("Hunk", query, "hunk")
    if installed is None:
        return False
    # Present but not on PATH: reinstalling could upgrade it and would not fix PATH.
    if not installed.exists():
        info(f"Installing Hunk with {install[0]}...")
        try:
            run(install)
        except (OSError, subprocess.CalledProcessError) as exc:
            warn(f"Hunk: {install[0]} install failed: {exc}")
            return False
    if not _is_first_on_path("Hunk", installed):
        return False
    if not cmd_version_at_least("hunk", HUNK_VERSION):
        warn("Hunk: installed command failed its version check")
        return False
    ok("Hunk: installed")
    return True


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Install OMP. Other agents, desktop ACP clients and tools are opt-in.")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--defaults",
        action="store_true",
        help="Install OMP; --update also updates Codex and Claude Code if already installed",
    )
    selection.add_argument(
        "--all",
        action="store_true",
        help="Install OMP, Codex and Claude Code (Hermes, desktop clients and tools remain opt-in)",
    )
    parser.add_argument(
        "--client",
        action="append",
        choices=tuple(_DESKTOP_CLIENTS),
        help="Install a desktop client on macOS via Homebrew; repeat for both. Does not configure ACP",
    )
    parser.add_argument(
        "--tool",
        action="append",
        choices=("obscura", "scrapling", "hunk"),
        help="Install a user-wide CLI tool; repeat for more. Does not configure agents, MCP or the browser",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help=(
            "Update selected CLIs, skipping ones already current: installed OMP "
            "and Claude Code run their own `update`; Codex reinstalls unless at or above both "
            "npm's latest release and the reviewed version; Hermes stays pinned"
        ),
    )
    parser.add_argument("--yes", action="store_true", help="Assume defaults in prompts")
    parser.add_argument("--verbose", action="store_true", help="Show full command output")
    parser.add_argument(
        "--verify-remote-contract", action="store_true", help="Validate remote install contract entries and exit"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv if argv is not None else sys.argv[1:])
    set_verbose(args.verbose)
    non_interactive = bool(args.yes) or not interactive()

    if not _validate_remote_contract():
        return 1

    if args.verify_remote_contract:
        ok("agentic-install-agents: remote contract check passed")
        return 0

    def optional_cli(name: str, label: str) -> Option:
        return Option(name, label, args.all or (args.update and cmd_exists(name)))

    installers = [
        (Option("hermes", "Hermes Agent"), _install_hermes),
        (Option("omp", "OMP / Oh My Pi", True), lambda yes: _install_omp(yes, update=args.update)),
        (optional_cli("codex", "OpenAI Codex CLI"), lambda yes: _install_codex(yes, update=args.update)),
        (optional_cli("claude", "Claude Code"), lambda yes: _install_claude(yes, update=args.update)),
        (Option("t3code", "T3 Code desktop (macOS/Homebrew)"), lambda _: _install_desktop_client("t3code")),
        (Option("pycharm", "PyCharm desktop (macOS/Homebrew)"), lambda _: _install_desktop_client("pycharm")),
        (Option("obscura", "Obscura (headless browser and scrape worker)"), lambda _: _install_obscura()),
        (Option("scrapling", "Scrapling (HTML to Markdown via uv)"), lambda _: _install_scrapling()),
        (Option("hunk", "Hunk (terminal diff viewer via Homebrew or npm)"), lambda _: _install_hunk()),
    ]
    rows = [option for option, _ in installers]
    if args.defaults or args.all:
        picked = [option.value for option in rows if option.checked]
    elif args.client or args.tool or non_interactive:
        picked = []
    else:
        picked = choose("Select agents, desktop clients and tools to install", rows)
    picked.extend(args.client or [])
    picked.extend(args.tool or [])

    ok_all = True
    for option, installer in installers:
        if option.value in picked:
            ok_all = step(option.label, installer(non_interactive)) and ok_all
        else:
            skip(f"{option.label}: skipped")

    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
