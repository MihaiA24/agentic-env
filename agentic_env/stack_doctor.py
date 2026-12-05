"""Read-only diagnosis of the agent stack against the wiring contract.

Mandatory checks cover the OMP-primary layer (DECISIONS_AI_TOOLING.md "Live
wiring"): any failure exits 1 and names the corrective command. Hermes (the
other supported agent) only warns; Claude Code and Codex are installed agents
(CLI + skills, no managed config) and get a binary check only. Binary checks
are floors: at or above STACK_VERSION_FLOORS passes, below fails.
Nothing is written.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from rich.table import Table

from . import configure_agent_mcps as cfg
from . import install_skills_mcps
from .common import cmd_exists, cmd_version_at_least, console, load_json_object
from .stack_metadata import STACK_VERSION_FLOORS

SECONDARY_AGENTS = ("hermes", "claude", "codex", "agentmemory")

FIX_CONFIGURE = "agentic-configure-agent-mcps --yes"
FIX_BOOTSTRAP = "agentic-bootstrap"
FIX_CODEBASE_MEMORY = "agentic-install-skills-mcps --mcp codebase-memory-mcp --yes"
FIX_AGENT_RULES = "agentic-install-skills-mcps --agent-rules --yes"

# Prose that re-routes native reads through an MCP; forbidden anywhere OMP
# loads MCP definitions from (ADR-0007, ADR-0009).
INTERCEPTION_MARKERS = ("ctx_", "shadow mode", "auto-route")


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str = ""
    fix: str = ""
    mandatory: bool = True


def _check_binary(name: str, *, fix: str, mandatory: bool) -> Check:
    want = f">= {STACK_VERSION_FLOORS[name]}"
    if not cmd_exists(name):
        return Check(f"{name} on PATH", False, "missing", fix, mandatory)
    if not cmd_version_at_least(name, STACK_VERSION_FLOORS[name]):
        return Check(f"{name} on PATH", False, f"version {want} required", fix, mandatory)
    return Check(f"{name} on PATH", True, want, mandatory=mandatory)


def _mcp_servers(path: Path) -> tuple[dict[str, object], list[object]] | None:
    data = load_json_object(path)
    if data is None:
        return None
    servers = data.get("mcpServers")
    disabled = data.get("disabledServers")
    return (
        servers if isinstance(servers, dict) else {},
        disabled if isinstance(disabled, list) else [],
    )


def _interception_prose(servers: dict[str, object]) -> list[str]:
    hits: list[str] = []
    for name, entry in servers.items():
        text = entry.get("instructions", "") if isinstance(entry, dict) else ""
        if isinstance(text, str) and any(marker in text for marker in INTERCEPTION_MARKERS):
            hits.append(name)
    return hits


def _short(path: Path) -> str:
    home = Path.home()
    return f"~/{path.relative_to(home)}" if path.is_relative_to(home) else str(path)


def _check_omp_mcp(path: Path) -> list[Check]:
    label = _short(path)
    if not path.exists():
        return [Check(f"{label} present", False, "missing", FIX_CONFIGURE)]
    loaded = _mcp_servers(path)
    if loaded is None:
        return [Check(f"{label} present", False, "unreadable JSON", f"fix {label} by hand")]
    servers, disabled = loaded
    checks = []
    for name in cfg.OMP_GATED_BUILTINS:
        checks.append(
            Check(
                f"{label}: {name} gated",
                name in disabled,
                "disabledServers" if name in disabled else "not in disabledServers",
                FIX_CONFIGURE,
            )
        )
    mounted = [name for name in cfg.OMP_EXCLUDED_SERVERS if name in servers]
    checks.append(
        Check(
            f"{label}: excluded servers absent",
            not mounted,
            ", ".join(mounted) if mounted else ", ".join(cfg.OMP_EXCLUDED_SERVERS),
            FIX_CONFIGURE,
        )
    )
    ungated = [name for name in cfg.OMP_EXCLUDED_SERVERS if name not in disabled]
    checks.append(
        Check(
            f"{label}: excluded servers disabled",
            not ungated,
            ", ".join(ungated) if ungated else "disabledServers",
            FIX_CONFIGURE,
        )
    )
    hits = _interception_prose(servers)
    checks.append(
        Check(
            f"{label}: no read-interception prose",
            not hits,
            ", ".join(hits) if hits else "clean",
            f"remove read-interception instructions from {label} by hand",
        )
    )
    return checks


def _check_claude_import(paths: tuple[Path, Path]) -> list[Check]:
    """Legacy OMP uses the first user file with any MCP servers."""
    checks = []
    for path in paths:
        if not path.exists():
            continue
        label = _short(path)
        loaded = _mcp_servers(path)
        if loaded is None:
            checks.append(Check(
                f"{label}: no read-interception prose", False, "unreadable JSON",
                f"review {label} or opt out of Claude discovery in OMP",
            ))
        elif loaded[0]:
            servers = loaded[0]
            break
    else:
        return checks
    hits = _interception_prose(servers)
    forbidden = [name for name in cfg.OMP_EXCLUDED_SERVERS if name not in cfg.CLAUDE_IMPORT_ALLOWED]
    mounted = [name for name in forbidden if name in servers]
    return checks + [
        Check(
            f"{label}: no read-interception prose",
            not hits,
            ", ".join(hits) if hits else "clean",
            f"review mcpServers in {label} or opt out of Claude discovery in OMP" if hits else "",
        ),
        Check(
            f"{label}: excluded servers absent",
            not mounted,
            ", ".join(mounted) if mounted else ", ".join(forbidden),
            f"review mcpServers in {label} or opt out of Claude discovery in OMP" if mounted else "",
        ),
    ]


def _check_agent_config(data: dict[str, object] | None) -> list[Check]:
    path = cfg.OMP_AGENT_CONFIG_PATH
    if not path.exists():
        return [Check("~/.omp/agent/config.yml present", False, "missing", FIX_CONFIGURE)]
    if data is None:
        return [Check("config.yml stack contract", False, "unreadable YAML", "fix ~/.omp/agent/config.yml by hand")]
    missing = cfg.omp_config_drift(data)
    checks = [
        Check(
            "config.yml stack contract",
            not missing,
            ", ".join(missing) if missing else f"{len(cfg.OMP_AGENT_CONFIG_CONTRACT) + len(cfg.OMP_HOOK_FILES)} settings",
            "merge DECISIONS_AI_TOOLING.md 'Live wiring' into ~/.omp/agent/config.yml",
        )
    ]
    extensions = cfg.omp_extension_paths(data)
    for hook in cfg.OMP_HOOK_FILES:
        paths = [Path(entry) for entry in extensions if entry.endswith(f"/{hook}")]
        if len(paths) != 1:
            detail = "not registered" if not paths else f"registered {len(paths)}x"
            checks.append(Check(f"hook {hook} once", False, detail, "edit extensions: in ~/.omp/agent/config.yml"))
        elif not paths[0].is_file():
            checks.append(Check(f"hook {hook} once", False, f"{paths[0]} missing", "restore omp/hooks in the agentic-env checkout"))
        else:
            checks.append(Check(f"hook {hook} once", True, str(paths[0])))
    return checks


def _imports_rules(text: str, native: Path, managed: Path, *, escaped_spaces: bool) -> bool:
    """Follow OMP's direct @path grammar; code spans and fences are literal. OMP 19.3
    added `\\ ` for a space in a path; 18.x ends the path at any whitespace."""
    token_pattern = (
        r"(?:^|[ \t])@([./~A-Za-z0-9_-](?:\\ |[^\s])*)" if escaped_spaces
        else r"(?:^|[ \t])@([./~A-Za-z0-9_-][^\s]*)"
    )
    fence = ""
    for line in text.split("\n"):
        marker = re.match(r"[ \t]*(`{3,}|~{3,})", line)
        if marker:
            run = marker[1]
            if not fence:
                fence = run
            elif run.startswith(fence):
                fence = ""
            continue
        if fence:
            continue
        for token in re.finditer(token_pattern, line):
            if len(re.findall(r"`+", line[:token.start(1)])) % 2:
                continue
            ref = token[1].rstrip(""".,;:!?)]}"'""")
            if escaped_spaces:
                ref = ref.replace(r"\ ", " ")
            if not ref or "\0" in ref:
                continue
            target = Path.home() / ref[2:] if ref.startswith("~/") else native.parent / ref
            try:
                if managed.samefile(os.path.abspath(target)):
                    return True
            except OSError:
                continue
    return False


def _check_agent_rules(*, escaped_spaces: bool) -> list[Check]:
    # Bootstrap installs the managed rules on every host. OMP keeps one user context file,
    # and a non-empty ~/.omp/agent/AGENTS.md outranks ~/.agents/AGENTS.md unless it imports it.
    path = install_skills_mcps.AGENT_RULES_PATH
    native = cfg.OMP_AGENT_CONFIG_PATH.with_name("AGENTS.md")
    name = f"agent rules {_short(path)} loaded by OMP"
    try:
        if not path.is_file():
            return [Check(name, False, "missing", FIX_AGENT_RULES)]
        if path.read_bytes() != install_skills_mcps.AGENT_RULES_SOURCE.read_bytes():
            return [Check(name, False, "differs from the shipped rules", FIX_AGENT_RULES)]
    except OSError:
        return [Check(name, False, "could not read the managed rules", FIX_AGENT_RULES)]
    try:
        if native.is_file() and not native.samefile(path):
            text = native.read_bytes().decode("utf-8")
            if text and not _imports_rules(text, native, path, escaped_spaces=escaped_spaces):
                return [Check(name, False, f"hidden by {_short(native)}", f"add @~/.agents/AGENTS.md to {_short(native)}")]
    except (OSError, UnicodeError):
        return [Check(name, False, f"could not read {_short(native)}", f"review {_short(native)}")]
    return [Check(name, True, "current")]


def _check_skills(*, claude_skills: Path | None) -> list[Check]:
    native = (cfg.OMP_SKILL_ROOTS[0],)
    stale = [
        *cfg.excluded_descriptors((*native, cfg.CANONICAL_SKILL_ROOT)),
        *cfg.retired_descriptors(native),
    ]
    copies = cfg.omp_store_copies()
    checks = [
        Check(
            "no obsolete descriptors in OMP-loaded roots",
            not stale,
            ", ".join(map(str, stale)) if stale else "clean",
            f"{FIX_CONFIGURE}; review any descriptor it keeps manually",
        ),
        Check(
            "no OMP copies of store skills",
            not copies,
            ", ".join(map(str, copies)) if copies else "clean",
            "check store discovery, then compare and move unwanted native copies aside (README: Refresh skills on an existing OMP host)",
        ),
    ]
    if claude_skills is not None:
        stale = [
            path for path in cfg.excluded_descriptors((claude_skills,))
            if path.name not in cfg.CLAUDE_IMPORT_ALLOWED
        ]
        checks.append(Check(
            "no obsolete descriptors in opted-in Claude skills",
            not stale,
            ", ".join(map(str, stale)) if stale else "clean",
            "review those descriptors or opt out of Claude skill discovery in OMP",
        ))
    return checks


def _check_hermes() -> list[Check]:
    path = cfg.HERMES_CONFIG_PATH
    if not path.exists():
        return [Check("~/.hermes/config.yaml present", False, "missing", FIX_CONFIGURE, mandatory=False)]
    label = _short(path)
    data = cfg.load_yaml_object(path)
    if data is None:
        return [Check(f"{label} parsed", False, "unreadable YAML", f"fix {label} by hand", mandatory=False)]
    entries = data.get("mcp_servers")
    checks = []
    if entries is not None and not isinstance(entries, dict):
        checks.append(Check(
            "hermes mcp_servers", False, "must be an object",
            f"fix mcp_servers in {label} by hand", mandatory=False,
        ))
    else:
        for server in cfg.MCP_SERVERS.values():
            entry = f"mcp_servers.{server.name}"
            present = isinstance(entries, dict) and server.name in entries
            drift = cfg.mcp_entry_drift(entries[server.name], server) if present else "missing"
            checks.append(Check(
                f"hermes {entry}", not drift, drift or "configured",
                f"fix {entry} in {label} by hand" if present and drift else FIX_CONFIGURE,
                mandatory=False,
            ))

    memory = data.get("memory")
    for server in cfg.MCP_SERVERS.values():
        want = server.hermes_memory_provider
        if not want:
            continue
        if memory is not None and not isinstance(memory, dict):
            checks.append(Check(
                "hermes memory.provider", False, "memory must be an object",
                f"fix memory in {label} by hand", mandatory=False,
            ))
            continue
        provider = memory.get("provider") if memory else None
        checks.append(Check(
            "hermes memory.provider",
            provider == want,
            want if provider == want else f"{provider!r}; expected {want!r}",
            FIX_CONFIGURE if provider is None else f"fix memory.provider in {label} by hand",
            mandatory=False,
        ))
    stale = isinstance(entries, dict) and "lean-ctx" in entries
    checks.append(
        Check(
            "hermes mcp_servers: no lean-ctx",
            not stale,
            "lean-ctx" if stale else "clean",
            "delete mcp_servers.lean-ctx from ~/.hermes/config.yaml (ADR-0009)",
            mandatory=False,
        )
    )
    missing = [name for name in cfg.SKILLS if not (cfg.HERMES_SKILL_ROOT / name / "SKILL.md").is_file()]
    checks.append(
        Check(
            "hermes skill descriptors",
            not missing,
            ", ".join(missing) if missing else "present",
            FIX_CONFIGURE,
            mandatory=False,
        )
    )
    return checks


def _providers(value: object, *, scoped: bool) -> list[str]:
    """OMP 18.x provider names. With `scoped`, a path-scoped entry
    (`{path|paths|pathPrefix|pathPrefixes, values|items|providers}`) counts in every
    directory: the doctor checks the host, and some session runs inside that path."""
    def strings(item: object) -> list[str]:
        if isinstance(item, str):
            return [item]
        return [entry for entry in item if isinstance(entry, str)] if isinstance(item, list) else []

    names: list[str] = []
    for entry in value if isinstance(value, list) else []:
        if isinstance(entry, str):
            names.append(entry)
        elif scoped and isinstance(entry, dict):
            names.extend(item for key in ("values", "items", "providers") for item in strings(entry.get(key)))
    return names


def run_checks() -> list[Check]:
    omp = _check_binary("omp", fix=FIX_BOOTSTRAP, mandatory=True)
    # 18.x allows foreign user providers to opt in; 19.3 only loads project files.
    legacy = omp.ok and not cmd_version_at_least("omp", "19.3.0")
    checks = [omp, _check_binary("codebase-memory-mcp", fix=FIX_CODEBASE_MEMORY, mandatory=True)]
    checks.extend(_check_omp_mcp(cfg.OMP_MCP_PATHS[0]))
    config_path = cfg.OMP_AGENT_CONFIG_PATH
    data = cfg.load_yaml_object(config_path) if config_path.exists() else None
    checks.extend(_check_agent_config(data))
    checks.extend(_check_agent_rules(escaped_spaces=not legacy))

    claude_skills = None
    if legacy:
        settings = data or {}
        # A scoped disable leaves other directories importing, so only a plain one counts.
        if "claude" not in _providers(settings.get("disabledProviders"), scoped=False):
            enabled = _providers(settings.get("enabledProviders"), scoped=True)
            override = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
            home = Path.home()
            claude_dir = Path(override).absolute() if override else home / ".claude"
            imports_mcp = bool(override) or any(item in enabled for item in ("claude", "*", "all"))
            if imports_mcp:
                checks.extend(_check_claude_import((
                    (claude_dir if override else home) / ".claude.json",
                    claude_dir / "mcp.json",
                )))
            skills = settings.get("skills")
            if imports_mcp or (isinstance(skills, dict) and skills.get("enableClaudeUser") is True):
                claude_skills = claude_dir / "skills"
    checks.extend(_check_skills(claude_skills=claude_skills))
    checks.extend(_check_binary(name, fix=FIX_BOOTSTRAP, mandatory=False) for name in SECONDARY_AGENTS)
    checks.extend(_check_hermes())
    return checks


def report(checks: list[Check]) -> int:
    table = Table(title="agentic-stack-doctor", show_lines=False)
    table.add_column("", width=1)
    table.add_column("check")
    table.add_column("detail")
    for check in checks:
        mark = "[green]✓[/]" if check.ok else "[red]✗[/]" if check.mandatory else "[yellow]![/]"
        table.add_row(mark, check.name, check.detail)
    console.print(table)

    failures = [check for check in checks if not check.ok and check.mandatory]
    warnings = [check for check in checks if not check.ok and not check.mandatory]
    for check in warnings:
        console.print(f"[yellow]![/] TODO secondary: {check.name} ({check.detail}) → {check.fix}")
    for check in failures:
        console.print(f"[red]✗[/] {check.name} ({check.detail}) → {check.fix}")
    if failures:
        console.print(f"[red]{len(failures)} mandatory check(s) failed[/]")
        return 1
    console.print(f"[green]stack OK[/] ({len(warnings)} secondary warning(s))")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Diagnose the installed agent stack against the wiring contract (read-only)."
    )
    parser.parse_args(argv if argv is not None else sys.argv[1:])
    return report(run_checks())


if __name__ == "__main__":
    raise SystemExit(main())
