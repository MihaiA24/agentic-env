"""Install the stack on a new host, or bring an existing host up to date."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, redirect_stdout
from dataclasses import dataclass
from typing import Final, Literal

from . import configure_agent_mcps, install_agents, install_skills_mcps, stack_doctor
from .common import failed_steps, info, interactive, ok, set_verbose, skip, split_csv, warn
from .stack_metadata import (
    CONFIGURE_AGENT_CHOICES,
    DEFAULT_CONFIGURE_AGENTS,
    DEFAULT_SKILL_AGENTS,
    SKILL_AGENT_LOOKUP,
    SKILL_AGENTS,
)

_DEFAULT_SKILL_PROFILE = "default"
_DEFAULT_CONFIG_SERVERS: Final[tuple[str, ...]] = tuple(configure_agent_mcps.MCP_SERVERS.keys())
_SKILL_AGENT_CHOICES: Final[tuple[str, ...]] = tuple(agent for agent, _, _ in SKILL_AGENTS)
_PHASE_NAMES: Final[tuple[str, ...]] = ("install-agents", "install-skills", "configure", "doctor")
_INTERRUPTED: Final = "interrupted"


@dataclass(frozen=True)
class BootstrapPhase:
    name: str
    argv: list[str]
    main: Callable[[list[str]], int]
    requested: bool


@dataclass(frozen=True)
class BootstrapPhaseResult:
    name: str
    argv: list[str]
    requested: bool
    executed: bool = False
    error: str | None = None
    duration_ms: int = 0

    @property
    def skipped_reason(self) -> str | None:
        if self.requested:
            return None
        # Every phase's skip flag is --skip-<phase name>.
        return f"{self.name} phase skipped by --skip-{self.name} (omit that flag to run it)"


def _parse(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Install or update the agent CLIs, skills and MCP tooling, wire them, then run\n"
            "the doctor. A new host gets OMP, Codex, Claude Code and the --skill-profile packs;\n"
            "an existing host gets the latest CLIs, refreshes the roster skills it has, is\n"
            "offered each missing roster skill until declined or installed, and loses\n"
            "dropped skills nobody edited. Update this package first: git pull && uv tool install --force ."
        )
    )
    parser.add_argument("--skip-install-agents", action="store_true", help="Skip the install-agents phase.")
    parser.add_argument("--skip-install-skills", action="store_true", help="Skip the install-skills-mcps phase.")
    parser.add_argument("--skip-configure", action="store_true", help="Skip the configure-agent-mcps phase.")
    parser.add_argument("--skip-doctor", action="store_true", help="Skip the final stack-doctor phase.")
    parser.add_argument(
        "--configure-no-skills",
        action="store_true",
        help="During configure phase, skip adding or removing global skill descriptors.",
    )
    parser.add_argument(
        "--server",
        action="append",
        help=(
            "MCP server(s) to configure for the configure phase. Repeat or comma-separate. "
            f"Defaults to all: {', '.join(_DEFAULT_CONFIG_SERVERS)}"
        ),
    )
    parser.add_argument(
        "--agent",
        action="append",
        help=(
            f"Agent(s) to configure with MCP entries ({', '.join(CONFIGURE_AGENT_CHOICES)}). "
            f"Repeat or comma-separate. Defaults to: {', '.join(DEFAULT_CONFIGURE_AGENTS)}."
        ),
    )
    parser.add_argument(
        "--skill-agent",
        action="append",
        help=(
            f"Target agent name(s) for skill installation ({', '.join(_SKILL_AGENT_CHOICES)}). "
            f"Repeat or comma-separate. Defaults to: {', '.join(DEFAULT_SKILL_AGENTS)}."
        ),
    )
    parser.add_argument(
        "--skill-profile",
        default=_DEFAULT_SKILL_PROFILE,
        help=(f"Skill-pack profile name for install-skills-mcps phase. Defaults to '{_DEFAULT_SKILL_PROFILE}'."),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--interactive",
        action="store_true",
        help=(
            "Let the two install phases prompt with their checkbox pickers instead of "
            "installing the default CLIs and converging the skills."
        ),
    )
    mode.add_argument("--yes", action="store_true", help="Never prompt: roster skills this host lacks are not offered.")
    parser.add_argument("--dry-run", action="store_true", help="Show the commands that would run and exit.")
    parser.add_argument("--verbose", action="store_true", help="Show full command output")
    parser.add_argument(
        "--summary-format",
        choices=("text", "json"),
        default="text",
        help="Summary output mode (default: text). json prints one JSON document on stdout; progress goes to stderr.",
    )
    return parser.parse_args(argv)


def _normalize_values(
    values: list[str] | None,
    *,
    allowed: tuple[str, ...],
    default: tuple[str, ...],
    label: str,
    lookup: Mapping[str, str] | None = None,
) -> list[str] | None:
    selected = split_csv(values)
    if not selected:
        return list(default)

    canonical_lookup = lookup if lookup is not None else {name.lower(): name for name in allowed}
    out: list[str] = []
    unknown: list[str] = []
    for item in selected:
        canonical = canonical_lookup.get(item.lower())
        if canonical is None:
            unknown.append(item)
            continue
        if canonical not in out:
            out.append(canonical)

    if unknown:
        warn(f"Unknown {label}: {', '.join(sorted(unknown))}")
        warn(f"Available: {', '.join(allowed)}")
        return None

    return out


def _bootstrap_plan(args: argparse.Namespace) -> list[BootstrapPhase] | None:
    config_servers = _normalize_values(
        args.server, allowed=_DEFAULT_CONFIG_SERVERS, default=_DEFAULT_CONFIG_SERVERS, label="server"
    )
    if config_servers is None:
        return None

    config_agents = _normalize_values(
        args.agent, allowed=CONFIGURE_AGENT_CHOICES, default=DEFAULT_CONFIGURE_AGENTS, label="agent"
    )
    if config_agents is None:
        return None

    skill_agents = _normalize_values(
        args.skill_agent,
        allowed=_SKILL_AGENT_CHOICES,
        default=DEFAULT_SKILL_AGENTS,
        label="skill agent",
        lookup=SKILL_AGENT_LOOKUP,
    )
    if skill_agents is None:
        return None

    if args.interactive:
        install_args = []
        skill_args = []
        for skill_agent in split_csv(args.skill_agent):
            skill_args.extend(["--skill-agent", skill_agent])
    else:
        if not args.skip_install_skills:
            manifest = install_skills_mcps.load_skill_manifest(install_skills_mcps.SKILL_PACK_CONFIG_PATH)
            if manifest is None or manifest.profile(args.skill_profile) is None:
                return None
        install_args = ["--all", "--update", "--yes"]
        # agentmemory serves only Hermes, so it is opt-in with it.
        skill_args = ["--converge", "--mcp", "codebase-memory-mcp", "--agent-rules"]
        skill_args.extend(["--skill-profile", args.skill_profile])
        if args.yes:
            skill_args.append("--yes")
        for skill_agent in skill_agents:
            skill_args.extend(["--skill-agent", skill_agent])
    if args.verbose:
        install_args.append("--verbose")
        skill_args.append("--verbose")

    configure_args = ["--yes"]
    if args.configure_no_skills:
        configure_args.append("--no-skills")
    for server in config_servers:
        configure_args.extend(["--server", server])
    for agent in config_agents:
        configure_args.extend(["--agent", agent])
    if args.verbose:
        configure_args.append("--verbose")

    return [
        BootstrapPhase(
            name="install-agents", argv=install_args, main=install_agents.main, requested=not args.skip_install_agents
        ),
        BootstrapPhase(
            name="install-skills",
            argv=skill_args,
            main=install_skills_mcps.main,
            requested=not args.skip_install_skills,
        ),
        BootstrapPhase(
            name="configure", argv=configure_args, main=configure_agent_mcps.main, requested=not args.skip_configure
        ),
        BootstrapPhase(name="doctor", argv=[], main=stack_doctor.main, requested=not args.skip_doctor),
    ]


def _display_plan(phases: list[BootstrapPhase]) -> None:
    for phase in phases:
        if not phase.requested:
            continue
        skip(f"agentic-bootstrap [dry-run]: {phase.name}: {' '.join(shlex.quote(arg) for arg in phase.argv)}")


def _planned_result(phase: BootstrapPhase, error: str | None = None) -> BootstrapPhaseResult:
    return BootstrapPhaseResult(name=phase.name, argv=phase.argv, requested=phase.requested, error=error)


def _run_phase(phase: BootstrapPhase) -> BootstrapPhaseResult:
    if not phase.requested:
        return _planned_result(phase)

    ok(f"agentic-bootstrap: running {phase.name}")
    failed_steps.clear()
    started_at = time.perf_counter()
    try:
        exit_code = phase.main(phase.argv)
        error = None if exit_code == 0 else "phase returned non-zero"
        if error and failed_steps:
            error += f": {', '.join(dict.fromkeys(failed_steps))}"
    except (KeyboardInterrupt, SystemExit) as exc:
        # The pickers turn Ctrl-C into SystemExit(130).
        if isinstance(exc, SystemExit) and exc.code != 130:
            raise
        error = _INTERRUPTED
    except Exception as exc:  # noqa: BLE001 — Record a failed phase and still run the later ones.
        error = f"bootstrap phase raised {type(exc).__name__}: {exc}"
    return BootstrapPhaseResult(
        name=phase.name,
        argv=phase.argv,
        requested=True,
        executed=True,
        error=error,
        duration_ms=int((time.perf_counter() - started_at) * 1000),
    )


def _print_summary(results: list[BootstrapPhaseResult]) -> None:
    for phase in results:
        if phase.skipped_reason:
            warn(f"agentic-bootstrap: {phase.name}: {phase.skipped_reason}")
        if phase.error:
            warn(f"agentic-bootstrap: {phase.name}: {phase.error}")
    if any(phase.error for phase in results):
        info("agentic-bootstrap: to finish, fix any error above and run it again on a terminal without --yes")
        info("agentic-bootstrap: with --yes or no terminal, a rerun does not add missing skills")


def _summary(results: list[BootstrapPhaseResult], *, dry_run: bool) -> dict[str, object]:
    """Preserve the original JSON report fields; add the plan and dry-run state."""
    status: Literal["ok", "partial", "failed"]
    if any(result.error for result in results):
        status = "failed"
    elif any(result.requested for result in results) and any(not result.requested for result in results):
        status = "partial"
    else:
        status = "ok"
    return {
        "status": status,
        "dry_run": dry_run,
        "phases": [
            {
                "name": result.name,
                "argv": result.argv,
                "requested": result.requested,
                "executed": result.executed,
                "skipped": not result.requested,
                "skipped_reason": result.skipped_reason,
                "error": result.error,
                "duration_ms": result.duration_ms,
            }
            for result in results
        ],
    }


@contextmanager
def _stdout_to_stderr() -> Iterator[None]:
    """Send Python and child-process stdout to stderr, keeping stdout for the JSON summary."""
    original = sys.stdout
    original.flush()
    saved_fd = os.dup(1)
    os.dup2(2, 1)
    try:
        with redirect_stdout(sys.stderr):
            yield
    finally:
        sys.stderr.flush()
        original.flush()
        os.dup2(saved_fd, 1)
        os.close(saved_fd)


def _bootstrap(args: argparse.Namespace) -> list[BootstrapPhaseResult] | None:
    """Plan and run (or dry-run) the phases; None means invalid arguments."""
    if args.skip_install_agents and args.skip_install_skills and args.skip_configure and args.skip_doctor:
        skip("agentic-bootstrap: no phases selected")
        return [BootstrapPhaseResult(name=name, argv=[], requested=False) for name in _PHASE_NAMES]

    if not args.skill_profile.strip():
        warn("--skill-profile must not be empty")
        return None

    if args.interactive and not args.dry_run and not interactive():
        warn("--interactive needs a terminal")
        return None

    plan = _bootstrap_plan(args)
    if plan is None:
        return None

    if args.dry_run:
        _display_plan(plan)
        return [_planned_result(phase) for phase in plan]

    # A failed phase does not stop the later ones, Ctrl-C does; each result records its own error.
    results: list[BootstrapPhaseResult] = []
    interrupted = False
    for phase in plan:
        if interrupted and phase.requested:
            results.append(_planned_result(phase, "not run"))
            continue
        results.append(_run_phase(phase))
        interrupted = interrupted or results[-1].error == _INTERRUPTED
    _print_summary(results)
    return results


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    set_verbose(args.verbose)

    if args.summary_format == "json":
        with _stdout_to_stderr():
            results = _bootstrap(args)
        if results is not None:
            print(json.dumps(_summary(results, dry_run=args.dry_run)))
    else:
        results = _bootstrap(args)

    if results is not None and any(result.error == _INTERRUPTED for result in results):
        return 130
    if results is None or any(result.error for result in results):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
