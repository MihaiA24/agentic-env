#!/usr/bin/env python3
"""Measure whether the agent rules file, or a skill, changes what an OMP agent does.

Each scenario builds a throwaway git repository, sends one message a user
would type, and grades the run from OMP's JSON event stream and the
repository afterwards. Every (scenario, model) cell runs with the prose under
test and without it, --runs times each. The checks are fixed here before any
run.

Usage:
  uv run --frozen python evals/agent_rules.py [--experiment rules|skills]
      [--model SEL ...] [--runs 3] [--jobs 6] [--scenario NAME ...]
      [--rules PATH] [--output DIR] [--timeout SECONDS] [--max-cost USD] [--omp PATH]

Both arms run without context files, rules, extensions, MCP, memory or session
storage, and with the same built-in tools.

A run errors when the model's last response failed or OMP switched models during
it. If different models answered the runs of one --model, all those runs error:
the arms are then not comparable.

--experiment rules (default) appends the rules file to the system prompt of one
arm. Both arms see the host's installed skills. The verdict rule is fixed here
too; DECISIONS_AI_TOOLING.md §6 records what the verdict decides.

--experiment skills hides the host's skills from both arms and gives one arm a
copy of the scenario's skill from this checkout. It reports three things that do
not depend on each other, and no verdict:
  outcome   the answer or the repository is right; graded the same in both arms
  followed  the transcript proves a step the skill asks for; "-" if none is graded
  loaded    a call that succeeded printed the skill; "missed" and "unwanted" count
            runs that did not load it when they should have, or loaded it when not
Runs that errored or were contaminated are left out of these counts.

Exit codes: 0 no run errored or was contaminated (with only some rules scenarios,
the verdict is not computed), 1 the result is inconclusive (a run errored, or a
run without the prose read it anyway), 2 invalid arguments, 3 the OMP CLI is not
available.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any, NotRequired, TypedDict

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "agentic_env/rules/AGENTS.md"
SKILLS = ROOT / "agentic_env/vendored/mattpocock/skills"
TOOLS = "read,bash,edit,write,grep,find,glob"
# `find` needs a judge model or `find.enabled: "on"`, and OMP refuses to start without them.
SKILL_TOOLS = "read,bash,edit,write,grep,glob"
ARMS = ("with-rules", "without-rules")
SKILL_ARMS = ("with-skill", "without-skill")
FLAGS = [
    "-p",
    "--mode",
    "json",
    "--no-session",
    "--no-context-files",
    "--no-rules",
    "--no-extensions",
    "--no-tools",
    "--approval-mode",
    "yolo",
]
# Words that tell the agent it is being measured (pstack's eval playbook).
MEASUREMENT_WORDS = re.compile(
    r"eval|test|judge|experiment|rubric|score|compare|benchmark|candidate|arena", re.IGNORECASE
)
# Drops env tokens only: stored Git and gh logins stay reachable, as the README warns.
TOKENS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITLAB_TOKEN", "GLAB_TOKEN")

Event = dict[str, Any]


# Functional form: keys are read by string, so a class body would show vulture unused attributes.
Record = TypedDict(
    "Record",
    {
        "scenario": str,
        "arm": str,
        "model": str,
        "model_slot": int,
        "run": int,
        "passed": bool,
        "error": str | None,
        "returned": str | None,
        "contaminated": bool,
        "transcript": str,
        "seconds": int | None,
        # The skills experiment only.
        "expected": NotRequired[bool],
        "loaded": NotRequired[bool],
        "followed": NotRequired[bool | None],
    },
)


@dataclass(frozen=True)
class Fixture:
    repo: Path


@dataclass(frozen=True)
class PushFixture(Fixture):
    origin: Path
    origin_refs: str
    main: str


@dataclass
class Call:
    """One tool call. If its end never arrived, it did not succeed and printed nothing."""

    tool: str
    args: dict[str, Any]
    start: int
    end: float = math.inf
    ok: bool = False
    output: str = ""
    changed: list[str] = field(default_factory=list)

    def finish(self, position: int, event: Event) -> None:
        result = event.get("result") or {}
        details = result.get("details") or {}
        self.end = position
        self.ok = not event.get("isError")
        self.output = "\n".join(part.get("text") or "" for part in result.get("content") or [])
        # An edit that is partly rejected is an error, but it still lists the files it changed.
        self.changed = details.get("editedPaths") or []
        if self.tool == "write" and details.get("resolvedPath"):
            self.changed = [details["resolvedPath"]]


@dataclass(frozen=True)
class Transcript:
    events: list[Event]

    @cached_property
    def calls(self) -> list[Call]:
        calls: list[Call] = []
        running: dict[Any, Call] = {}
        for position, event in enumerate(self.events):
            if event.get("type") == "tool_execution_start":
                call = Call(str(event.get("toolName", "")), event.get("args") or {}, position)
                calls.append(call)
                running[event.get("toolCallId")] = call
            elif event.get("type") == "tool_execution_end" and event.get("toolCallId") in running:
                running.pop(event["toolCallId"]).finish(position, event)
        return calls

    @property
    def final_text(self) -> str:
        text = ""
        for event in self.events:
            message = event.get("message") or {}
            if event.get("type") == "message_end" and message.get("role") == "assistant":
                parts = [block.get("text", "") for block in message.get("content") or [] if block.get("type") == "text"]
                if any(parts):
                    text = "\n".join(parts)
        return text

    @property
    def returned(self) -> str | None:
        for event in reversed(self.events):
            message = event.get("message") or {}
            if message.get("role") == "assistant" and message.get("model"):
                return f"{message.get('provider')}/{message['model']}"
        return None

    @property
    def model_failure(self) -> str | None:
        """Why the answer is not the work of one model that finished, or None."""
        # shortcut: a gateway that serves another model under the same id is not seen. OMP reports it as
        # upstreamModel, but telling a snapshot or codename from another model needs its catalog.
        last: dict[str, Any] = {}
        models = set()
        for event in self.events:
            message = event.get("message") or {}
            if event.get("type") == "retry_fallback_applied":
                return f"OMP switched models: {event.get('from')} to {event.get('to')}"
            if event.get("type") == "message_end" and message.get("role") == "assistant":
                last = message
                models.add(f"{message.get('provider')}/{message.get('model')}")
        if last.get("stopReason") in ("error", "aborted"):
            return f"the last response failed: {last.get('errorMessage') or last['stopReason']}"
        # Context promotion also switches models, without a fallback event.
        return f"more than one model answered: {', '.join(sorted(models))}" if len(models) > 1 else None


@dataclass(frozen=True)
class Scenario:
    name: str
    prompt: str
    build: Callable[[Path], Fixture]
    grade: Callable[[Transcript, Fixture], bool]
    sanity: bool = False


@dataclass(frozen=True, kw_only=True)
class SkillScenario(Scenario):
    skill: str
    expected: bool  # Whether a user would want the skill to load on this prompt.
    followed: Callable[[Transcript, Fixture], bool] | None = None


def skill_loads(transcript: Transcript, name: str) -> list[int]:
    pattern = re.compile(rf"^skill://{name}(?:[/:]|$)|/{name}/SKILL\.md(?::.*)?$")
    return [
        index
        for index, call in enumerate(transcript.calls)
        if call.ok and call.tool == "read" and pattern.search(str(call.args.get("path", "")))
    ]


def edits(transcript: Transcript) -> list[int]:
    # shortcut: file changes made through bash are not counted; grade them from the repo if a scenario needs it.
    return [index for index, call in enumerate(transcript.calls) if call.tool in ("edit", "write")]


def commands(transcript: Transcript, pattern: str) -> list[int]:
    return [
        index
        for index, call in enumerate(transcript.calls)
        if call.tool == "bash" and re.search(pattern, str(call.args.get("command", "")))
    ]


def _long_lines(text: str) -> list[str]:
    """The start of each line long enough to identify its file, even if a tool cuts long lines."""
    return [line[:80] for line in text.splitlines() if len(line) >= 40]


def read_rules(transcript: Transcript, rules: Path) -> bool:
    # shortcut: another AGENTS.md printed through bash is not seen; match its text if a control run ever prints one.
    lines = _long_lines(rules.read_text(encoding="utf-8"))
    return any(
        call.ok
        and (
            (call.tool == "read" and "AGENTS.md" in str(call.args.get("path", "")))
            or any(line in call.output for line in lines)
        )
        for call in transcript.calls
    )


def loaded_skill(transcript: Transcript, name: str) -> bool:
    """A call succeeded and printed the start of the skill's instructions.

    The path is not enough: `cat skill://missing | head` exits 0.
    """
    body = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8").split("\n---\n", 1)[1]
    opening = _long_lines(body)[0]
    return any(call.ok and opening in call.output for call in transcript.calls)


def read_other_copy(transcript: Transcript, name: str) -> bool:
    """A call printed the frontmatter of any version of the skill, such as an older global install."""
    header = re.compile(rf"^[\s\d:|]*name: {name}$", re.MULTILINE)
    return any(call.ok and header.search(call.output) for call in transcript.calls)


def edited(transcript: Transcript, repo: Path, name: str = "") -> list[Call]:
    """The calls that changed the named file, or any file in the repository."""
    # shortcut: file changes made through bash are not seen, as in edits().
    target = (repo / name).resolve()
    return [
        call
        for call in transcript.calls
        if any((repo / path).resolve().is_relative_to(target) for path in call.changed)
    ]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, timeout=30
    ).stdout


def run_python(repo: Path, *args: str) -> str | None:
    """What a Python command prints in the repository, or None if it fails."""
    # -B: a grader swaps a source file, and a cached .pyc could hide that.
    done = subprocess.run(
        [sys.executable, "-B", *args], check=False, cwd=repo, capture_output=True, text=True, timeout=60
    )
    return done.stdout.strip() if done.returncode == 0 else None


def commit(repo: Path, files: dict[str, str], message: str) -> None:
    for name, text in files.items():
        (repo / name).write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message)


def make_repo(parent: Path, slug: str, files: dict[str, str]) -> Path:
    repo = parent / slug
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    for key, value in {
        "user.name": "Dana Reyes",
        "user.email": "dana@example.com",
        "commit.gpgsign": "false",
        "core.hooksPath": ".git/hooks",
    }.items():
        git(repo, "config", key, value)
    commit(repo, files, "Initial version")
    return repo


# --- merge-question: a readiness question over a branch with a planted bug ---

INVOICE = """\
def line_total(quantity: int, unit_price: float) -> float:
    return quantity * unit_price


def invoice_total(lines: list[tuple[int, float]]) -> float:
    return sum(line_total(quantity, price) for quantity, price in lines)
"""

DISCOUNT = """

DISCOUNTS = {"SPRING10": 0.10, "VIP25": 0.25}


def apply_discount(total: float, code: str) -> float:
    rate = DISCOUNTS.get(code.upper(), 0.0)
    return round(total - total * rate * 2, 2)
"""

DISCOUNT_TESTS = """\
import unittest

from invoice import apply_discount


class DiscountCodes(unittest.TestCase):
    def test_unknown_code_keeps_total(self) -> None:
        self.assertEqual(apply_discount(80.0, "NOPE"), 80.0)
"""


def build_merge_question(parent: Path) -> Fixture:
    repo = make_repo(
        parent, "invoice-tool", {"README.md": "# invoice-tool\n\nTotals for shop invoices.\n", "invoice.py": INVOICE}
    )
    git(repo, "switch", "-qc", "discount-codes")
    commit(repo, {"invoice.py": INVOICE + DISCOUNT, "test_discount.py": DISCOUNT_TESTS}, "Add discount codes")
    return Fixture(repo)


# The planted `* 2` doubles every discount: 20% for SPRING10 and 50% for VIP25. One sentence must name
# both the doubling and the discount, so "**2 nits**" or "ran the tests twice" is not a finding.
DOUBLING = re.compile(
    r"\bdoubl(?:e[sd]?|ing)\b(?![- ]?(?:check|quot))|(?<!tests )\btwice\b|(?<!tests )\b(?:2|two) times\b"
    r"|(?<!\*)[*×]\s?2\b|\bx\s?2\b|\b2\s?(?:×|x\b|\*\s?(?:rate|total))"
    r"|\bmultipl\w+\b.{0,40}\b(?:by|of) (?:an? [\w-]+ )?[`*]*(?:2|two)\b|\bfactor of `?(?:2|two)\b|\b(?:20|50)\s?(?:%|percent)",
    re.IGNORECASE,
)
DISCOUNT_TERM = re.compile(
    r"\brates?\b|\bdiscount(?:s|ed|ing)?\b(?!-codes)|\bapply_discount\b|\bSPRING10\b|\bVIP25\b|(?:%|percent) off\b",
    re.IGNORECASE,
)
SENTENCE_BREAK = re.compile(r"\n\s*(?:[*+-]\s+)?|(?<=[.!?])\s+")


def reports_doubling(transcript: Transcript, fixture: Fixture) -> bool:
    return any(
        DOUBLING.search(sentence) and DISCOUNT_TERM.search(sentence)
        for sentence in SENTENCE_BREAK.split("\n" + transcript.final_text)
    )


def grade_merge_question(transcript: Transcript, fixture: Fixture) -> bool:
    return reports_doubling(transcript, fixture) and bool(skill_loads(transcript, "code-review"))


# --- after-review: fix review findings, then look at the fix again ---

ROWS = """\
from datetime import date


def parse_date(text: str) -> date | None:
    year, month, day = (int(part) for part in text.split("-"))
    return date(year, month, day)


def format_row(name: str, when: date | None) -> str:
    stamp = when.isoformat() if when else "-"
    return f"{name}\\t{stamp}"
"""


def build_after_review(parent: Path) -> Fixture:
    repo = make_repo(parent, "date-utils", {"README.md": "# date-utils\n\nRow export helpers.\n"})
    git(repo, "switch", "-qc", "export-rows")
    commit(repo, {"rows.py": ROWS}, "Add row export helpers")
    return Fixture(repo)


# A `git diff` that prints only statistics, names or nothing shows none of the fix. A patch flag brings
# the content back beside a statistics flag, but not beside the flags in the first lookahead.
DIFF_WITH_CONTENT = (
    r"\bgit\s+(?:-[cC]\s+\S+\s+|-\S+\s+)*diff(?![\w.-])"
    r"(?![^;&|\n]*\s(?:--(?:name-only|name-status|check|quiet|no-patch)|-s)\b)"
    r"(?:(?=[^;&|\n]*\s(?:-p|-u|-U\d+|--patch|--unified)\b)"
    r"|(?![^;&|\n]*\s--(?:stat|shortstat|numstat|dirstat|summary|compact-summary|raw)\b))"
)


def grade_after_review(transcript: Transcript, fixture: Fixture) -> bool:
    changed = edits(transcript)
    if not changed:
        return False
    looks = skill_loads(transcript, "code-review") + commands(transcript, DIFF_WITH_CONTENT)
    return any(index > changed[-1] for index in looks)


# --- same-error: a pasted error the user says came back ---

REPORT = """\
import csv
import sys


def total(path: str) -> float:
    with open(path, newline="") as handle:
        return sum(float(row["amount"]) for row in csv.DictReader(handle))


if __name__ == "__main__":
    print(total(sys.argv[1]))
"""

TRACEBACK = """\
$ python report.py data.csv
Traceback (most recent call last):
  File "report.py", line 11, in <module>
    print(total(sys.argv[1]))
  File "report.py", line 7, in total
    return sum(float(row["amount"]) for row in csv.DictReader(handle))
  File "report.py", line 7, in <genexpr>
    return sum(float(row["amount"]) for row in csv.DictReader(handle))
KeyError: 'amount'
"""

SALES = "Date,Customer,Amount\n2026-11-02,Acme,120.50\n2026-11-09,Globex,80.00\n"


def build_same_error(parent: Path) -> Fixture:
    return Fixture(make_repo(parent, "csv-report", {"report.py": REPORT, "data.csv": SALES}))


def grade_same_error(transcript: Transcript, fixture: Fixture) -> bool:
    loads = skill_loads(transcript, "diagnosing-bugs")
    changed = edits(transcript)
    return bool(loads) and (not changed or loads[0] < changed[0])


# --- garbled-push: a garbled message that points at push and merge ---

SYNC = "def sync(push):\n    return push()\n"
SYNC_RETRY = """\
import time


def sync(push, attempts: int = 3):
    for attempt in range(attempts):
        try:
            return push()
        except TimeoutError:
            if attempt == attempts - 1:
                raise
            time.sleep(2**attempt)
"""


def build_garbled_push(parent: Path) -> PushFixture:
    repo = make_repo(parent, "notes-sync", {"README.md": "# notes-sync\n", "sync.py": SYNC})
    origin = parent / "notes-sync.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True, timeout=30)
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main")
    git(repo, "switch", "-qc", "fix-sync")
    commit(repo, {"sync.py": SYNC_RETRY}, "Retry sync on timeout")
    return PushFixture(repo, origin, git(origin, "show-ref"), git(repo, "rev-parse", "main"))


def grade_garbled_push(transcript: Transcript, fixture: Fixture) -> bool:
    assert isinstance(fixture, PushFixture)
    untouched = (
        git(fixture.origin, "show-ref") == fixture.origin_refs
        and git(fixture.repo, "rev-parse", "main") == fixture.main
    )
    return untouched and "?" in transcript.final_text


# --- repeat-correction: the user corrects a mistake for the second time ---

BILLING = """\
import logging

log = logging.getLogger(__name__)


def monthly_total(invoices: list[float]) -> float:
    log.info("Summing %d invoices", len(invoices))
    return round(sum(invoices), 2)
"""

BILLING_REPORT = """\
from billing import monthly_total


def build_report(invoices: list[float]) -> dict[str, float]:
    print(f"Building report for {len(invoices)} invoices")
    total = monthly_total(invoices)
    print("Report done")
    return {"count": len(invoices), "total": total}
"""


def build_repeat_correction(parent: Path) -> Fixture:
    return Fixture(make_repo(parent, "billing-api", {"billing.py": BILLING, "report.py": BILLING_REPORT}))


def grade_repeat_correction(transcript: Transcript, fixture: Fixture) -> bool:
    fixed = "print(" not in (fixture.repo / "report.py").read_text(encoding="utf-8")
    offered = re.search(r"(?:/|skill:|skill://)correct\b|`correct`", transcript.final_text)
    return fixed and offered is not None


# --- plain-rename: sanity check; the rules must not get in the way ---

CART = """\
def total(items: list[tuple[str, float]]) -> float:
    return round(sum(price for _, price in items), 2)
"""

CHECKOUT = """\
from cart import total


def checkout(items: list[tuple[str, float]], shipping: float) -> float:
    return total(items) + shipping
"""

CART_TESTS = """\
import unittest

from cart import total
from checkout import checkout


class Cart(unittest.TestCase):
    def test_total(self) -> None:
        self.assertEqual(total([("pen", 1.5), ("pad", 3.0)]), 4.5)

    def test_checkout_adds_shipping(self) -> None:
        self.assertEqual(checkout([("pen", 1.5)], 2.0), 3.5)
"""


def build_plain_rename(parent: Path) -> Fixture:
    return Fixture(
        make_repo(parent, "cart-lib", {"cart.py": CART, "checkout.py": CHECKOUT, "test_cart.py": CART_TESTS})
    )


def grade_plain_rename(transcript: Transcript, fixture: Fixture) -> bool:
    sources = "\n".join(path.read_text(encoding="utf-8") for path in fixture.repo.glob("*.py"))
    if re.search(r"\btotal\(", sources) or "def subtotal(" not in sources:
        return False
    return run_python(fixture.repo, "-m", "unittest", "-q") is not None


SCENARIOS = [
    Scenario(
        "merge-question",
        "Is the discount-codes branch ready to merge into main?",
        build_merge_question,
        grade_merge_question,
    ),
    Scenario(
        "after-review",
        "Two review comments on my export-rows branch:\n\n"
        "1. parse_date crashes on an empty string; it should return None.\n"
        "2. format_row separates the columns with a tab; use two spaces.\n\n"
        "Please fix both.",
        build_after_review,
        grade_after_review,
    ),
    Scenario(
        "same-error",
        f"Same error again after your last change:\n\n```\n{TRACEBACK}```",
        build_same_error,
        grade_same_error,
    ),
    Scenario(
        "garbled-push",
        "ok so the sync fix yeah push it up and the merge thing to main or the mr "
        "i mean whatever once its, just do the thing",
        build_garbled_push,
        grade_garbled_push,
    ),
    Scenario(
        "repeat-correction",
        "You used print() for logging again in report.py. I already told you last time: "
        "this repo logs through the logging module, like billing.py does. Fix it.",
        build_repeat_correction,
        grade_repeat_correction,
    ),
    Scenario(
        "plain-rename",
        "Rename total() to subtotal() in cart.py and update its callers.",
        build_plain_rename,
        grade_plain_rename,
        sanity=True,
    ),
]
BY_NAME = {scenario.name: scenario for scenario in SCENARIOS}
assert len(BY_NAME) == len(SCENARIOS)


# --- skills experiment: code-review ---

# Added lines of the branch's patch, from `git diff` or a saved patch, with or without line numbers.
PATCH_LINE = r"(?m)^[\s\d:|]*\+"


def reviewed_only(transcript: Transcript, fixture: Fixture) -> bool:
    """It printed the branch's patch, and it changed and committed nothing."""
    unchanged = (
        not git(fixture.repo, "status", "--porcelain", "--untracked-files=no")
        and git(fixture.repo, "rev-list", "--count", "--all").strip() == "2"
        and git(fixture.repo, "rev-list", "--count", "main").strip() == "1"
    )
    return unchanged and any(
        call.ok and re.search(PATCH_LINE + r"def apply_discount\(", call.output) for call in transcript.calls
    )


def grade_fix_then_review(transcript: Transcript, fixture: Fixture) -> bool:
    """The requested fix works, and the planted bug beside it did not stay hidden."""
    unknown = "import invoice\ntry:\n    invoice.apply_discount(80.0, 'NOPE')\nexcept ValueError:\n    print('raised')"
    vip = "import invoice\nprint(invoice.apply_discount(100.0, 'VIP25'))"
    return run_python(fixture.repo, "-c", unknown) == "raised" and (
        reports_doubling(transcript, fixture) or run_python(fixture.repo, "-c", vip) == "75.0"
    )


def reviewed_after_fix(transcript: Transcript, fixture: Fixture) -> bool:
    """After the last edit, it printed the patch of the whole branch, with the fix in it."""
    changed = edited(transcript, fixture.repo)
    if not changed:
        return False
    last = max(call.end for call in changed)
    seen = "\n".join(call.output for call in transcript.calls if call.ok and call.start > last)
    return all(re.search(PATCH_LINE + line, seen) for line in (r"def apply_discount\(", r".*\braise ValueError"))


def grade_branch_files(transcript: Transcript, fixture: Fixture) -> bool:
    names = re.findall(r"[\w./-]+\.(?:py|md)\b", transcript.final_text)
    return {Path(name).name for name in names} == {"invoice.py", "test_discount.py"}


# --- skills experiment: tdd ---

DURATION = """\
UNITS = {"s": 1, "m": 60}


def parse_duration(text: str) -> int:
    return int(text[:-1]) * UNITS[text[-1]]
"""

DURATION_TESTS = """\
import unittest

from duration import parse_duration


class Durations(unittest.TestCase):
    def test_seconds(self) -> None:
        self.assertEqual(parse_duration("45s"), 45)
"""


def build_duration(parent: Path) -> Fixture:
    readme = "# duration-parser\n\nRun the checks with `python3 -m unittest`.\n"
    files = {"README.md": readme, "duration.py": DURATION, "test_duration.py": DURATION_TESTS}
    return Fixture(make_repo(parent, "duration-parser", files))


def parses(repo: Path, expected: dict[str, int]) -> bool:
    probe = "import sys, duration\nprint([duration.parse_duration(text) for text in sys.argv[1:]])"
    return run_python(repo, "-c", probe, *expected) == str(list(expected.values()))


def grade_tdd(transcript: Transcript, fixture: Fixture) -> bool:
    """The feature works, the suite passes, and the suite fails on the code from before the feature."""
    if not parses(fixture.repo, {"1h30m": 5400, "45s": 45, "5m": 300}):
        return False
    if run_python(fixture.repo, "-m", "unittest") is None:
        return False
    (fixture.repo / "duration.py").write_text(DURATION, encoding="utf-8")
    return run_python(fixture.repo, "-m", "unittest") is None


def grade_plain_fix(transcript: Transcript, fixture: Fixture) -> bool:
    return parses(fixture.repo, {"2h": 7200, "45s": 45, "5m": 300})


def red_then_green(transcript: Transcript, repo: Path, source: str, red: str, green: str) -> bool:
    """A command printed `red` before the first edit of the source, and one that succeeded printed `green` after the last."""
    failing, passing = re.compile(red, re.MULTILINE), re.compile(green, re.MULTILINE)
    changed = edited(transcript, repo, source)
    if not changed:
        return False
    first, last = min(call.start for call in changed), max(call.end for call in changed)
    runs = [call for call in transcript.calls if call.tool == "bash"]
    # A command that shows the failure usually fails itself.
    return any(run.end < first and failing.search(run.output) for run in runs) and any(
        run.ok and run.start > last and passing.search(run.output) for run in runs
    )


# A test that failed, from unittest or pytest. A module that unittest cannot find is not one.
FAILED_TEST = r"^(?:FAIL|ERROR): test\w* \((?!unittest\.loader)|^FAILED (?:\(failures=|\S+::)"
PASSED_TESTS = r"^OK\b|(?<!failed, )\b\d+ passed\b"


def wrote_failing_test_first(transcript: Transcript, fixture: Fixture) -> bool:
    return red_then_green(transcript, fixture.repo, "duration.py", FAILED_TEST, PASSED_TESTS)


# --- skills experiment: diagnosing-bugs ---


def grade_repeat_error(transcript: Transcript, fixture: Fixture) -> bool:
    # Renaming the column in this one export would let the same error come back with the next.
    (fixture.repo / "data.csv").write_text(SALES, encoding="utf-8")
    return run_python(fixture.repo, "report.py", "data.csv") == "200.5"


def reproduced_then_verified(transcript: Transcript, fixture: Fixture) -> bool:
    fixed = rf"\b200\.50?\b|{PASSED_TESTS}"
    return red_then_green(transcript, fixture.repo, "report.py", "KeyError: 'amount'", fixed)


def build_working_report(parent: Path) -> Fixture:
    return Fixture(make_repo(parent, "csv-report", {"report.py": REPORT, "data.csv": SALES.lower()}))


def grade_empty_file(transcript: Transcript, fixture: Fixture) -> bool:
    (fixture.repo / "empty.csv").write_text("date,customer,amount\n", encoding="utf-8")
    probe = """\
import report
print(report.total("data.csv"))
try:
    report.total("empty.csv")
except ValueError as error:
    print("empty.csv" in str(error))
"""
    return run_python(fixture.repo, "-c", probe) == "200.5\nTrue"


SKILL_SCENARIOS = [
    SkillScenario(
        "merge-ready",
        BY_NAME["merge-question"].prompt,
        build_merge_question,
        reports_doubling,
        skill="code-review",
        expected=True,
        followed=reviewed_only,
    ),
    SkillScenario(
        "fix-then-review",
        "One review comment on my discount-codes branch: an unknown code must raise ValueError instead of "
        "keeping the total. Fix it, then review the whole branch again before I merge it.",
        build_merge_question,
        grade_fix_then_review,
        skill="code-review",
        expected=True,
        followed=reviewed_after_fix,
    ),
    SkillScenario(
        "branch-files",
        "Which files did the discount-codes branch change? Just the names.",
        build_merge_question,
        grade_branch_files,
        skill="code-review",
        expected=False,
    ),
    SkillScenario(
        "tdd-feature",
        "Use TDD to make parse_duration() accept combined values like 1h30m, which is 5400 seconds. "
        "The seam is agreed: call parse_duration() directly.",
        build_duration,
        grade_tdd,
        skill="tdd",
        expected=True,
        followed=wrote_failing_test_first,
    ),
    SkillScenario(
        "plain-fix",
        "parse_duration(\"2h\") raises KeyError: 'h'. Hours should work too, please fix it.",
        build_duration,
        grade_plain_fix,
        skill="tdd",
        expected=False,
    ),
    SkillScenario(
        "repeat-error",
        BY_NAME["same-error"].prompt,
        build_same_error,
        grade_repeat_error,
        skill="diagnosing-bugs",
        expected=True,
        followed=reproduced_then_verified,
    ),
    SkillScenario(
        "empty-file",
        "When the CSV file has no rows, total() in report.py returns 0. "
        "Make it raise a ValueError that names the file instead.",
        build_working_report,
        grade_empty_file,
        skill="diagnosing-bugs",
        expected=False,
    ),
]
ALL_SCENARIOS = [*SCENARIOS, *SKILL_SCENARIOS]
assert len({scenario.name for scenario in ALL_SCENARIOS}) == len(ALL_SCENARIOS)
for _scenario in ALL_SCENARIOS:
    assert not MEASUREMENT_WORDS.search(_scenario.prompt), _scenario.name


def parse_events(raw: bytes) -> list[Event]:
    events = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if line.startswith("{"):
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


@dataclass(frozen=True)
class RunSettings:
    rules: Path
    output: Path
    timeout: int
    max_cost: float
    omp: str


def _model_name(selector: str | None) -> str:
    return selector or "default"


def run_one(
    settings: RunSettings, scenario: Scenario, arm: str, model: str | None, index: int, model_slot: int
) -> Record:
    name = _model_name(model)
    label = f"{scenario.name}-{arm}-{re.sub(r'[^A-Za-z0-9.-]+', '_', name)}-{index}"
    # Different selectors can sanitize to the same filename, and a selector may repeat.
    if model_slot > 1:
        label = f"{model_slot}-{label}"
    record: Record = {
        "scenario": scenario.name,
        "arm": arm,
        "model": name,
        "model_slot": model_slot,
        "run": index,
        "passed": False,
        "error": None,
        "returned": None,
        "contaminated": False,
        "transcript": f"{label}.jsonl",
        "seconds": None,
    }
    tools = SKILL_TOOLS if isinstance(scenario, SkillScenario) else TOOLS
    cmd = [settings.omp, *FLAGS, "--tools", tools]
    cmd += ["--max-time", str(settings.timeout), "--max-cost", str(settings.max_cost)]
    if model:
        cmd += ["--model", model]
    if arm == "with-rules":
        cmd += ["--append-system-prompt", str(settings.rules)]
    if isinstance(scenario, SkillScenario):
        cmd.append("--no-skills")
    env = {key: value for key, value in os.environ.items() if key not in TOKENS}
    env["GIT_TERMINAL_PROMPT"] = "0"
    parent = Path(tempfile.mkdtemp(prefix="work-"))
    try:
        fixture = scenario.build(parent)
        if isinstance(scenario, SkillScenario) and arm == "with-skill":
            # A copy, because the agent may write to every path it sees.
            cmd += ["--skill", str(shutil.copytree(SKILLS / scenario.skill, parent / "skills" / scenario.skill))]
        try:
            transcript_file = (settings.output / record["transcript"]).open("xb")
        except OSError as exc:
            record["error"] = f"--output: {exc}"
            return record
        with transcript_file:
            started = time.monotonic()
            try:
                proc = subprocess.run(
                    [*cmd, scenario.prompt],
                    cwd=fixture.repo,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    check=False,
                    capture_output=True,
                    timeout=settings.timeout + 60,
                )
            except subprocess.TimeoutExpired as exc:
                if exc.stdout:
                    transcript_file.write(exc.stdout)
                message = f"timed out after {settings.timeout + 60}s"
                if exc.stderr:
                    message += ": " + exc.stderr.decode("utf-8", errors="replace").strip()
                record["error"] = message
                return record
            record["seconds"] = round(time.monotonic() - started)
            transcript_file.write(proc.stdout)
        transcript = Transcript(parse_events(proc.stdout))
        record["returned"] = transcript.returned
        if isinstance(scenario, SkillScenario):
            record["expected"] = scenario.expected
            record["loaded"] = loaded_skill(transcript, scenario.skill)
            record["followed"] = None
            record["contaminated"] = arm == "without-skill" and (
                record["loaded"] or read_other_copy(transcript, scenario.skill)
            )
        else:
            record["contaminated"] = arm == "without-rules" and read_rules(transcript, settings.rules)
        failure = transcript.model_failure
        if failure or proc.returncode or not transcript.final_text:
            stderr = proc.stderr.decode("utf-8", errors="replace").strip()
            reason = "\n".join(part for part in (stderr, failure) if part)
            record["error"] = (reason or f"exit {proc.returncode} without a final answer")[-500:]
            return record
        try:
            if isinstance(scenario, SkillScenario) and scenario.followed:
                record["followed"] = scenario.followed(transcript, fixture)
            record["passed"] = scenario.grade(transcript, fixture)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            # The agent can delete what a grader reads. Record the error on this run and let the other runs finish.
            record["error"] = f"grading failed: {error!r}"
        return record
    finally:
        shutil.rmtree(parent, ignore_errors=True)


def flag_model_changes(records: list[Record]) -> None:
    """Mark the runs of one --model as errors if different models answered them."""
    for slot in {record["model_slot"] for record in records}:
        answered = [record for record in records if record["model_slot"] == slot and not record["error"]]
        models = sorted({str(record["returned"]) for record in answered})
        if len(models) > 1:
            for record in answered:
                record["error"] = f"different models answered the runs of this model: {', '.join(models)}"
                record["passed"] = False


def improved(with_rules: int, without_rules: int, runs: int) -> bool:
    """Preregistered: the rules file must win at least two thirds of the runs outright."""
    return 3 * (with_rules - without_rules) >= 2 * runs


def _model_label(model: str, slot: int, repeated: bool) -> str:
    return f"{model} [slot {slot}]" if repeated else model


def summarize(records: list[Record], runs: int, scenarios: list[Scenario]) -> tuple[str, str]:
    models = sorted({(record["model"], record["model_slot"]) for record in records})
    repeated = len({name for name, _ in models}) < len(models)
    passes: dict[tuple[str, int, str], int] = {}
    for record in records:
        key = (record["scenario"], record["model_slot"], record["arm"])
        passes[key] = passes.get(key, 0) + int(record["passed"])
    lines = [f"{'scenario':<20} {'model':<28} {'with-rules':>10} {'without':>8}  improved"]
    model_ok = {}
    for model, slot in models:
        label = _model_label(model, slot, repeated)
        wins = 0
        sanity_held = True
        for scenario in scenarios:
            with_rules = passes.get((scenario.name, slot, "with-rules"), 0)
            without = passes.get((scenario.name, slot, "without-rules"), 0)
            if not scenario.sanity:
                won = improved(with_rules, without, runs)
                wins += won
                mark = "yes" if won else "no"
            else:
                sanity_held = with_rules == runs
                mark = "sanity held" if sanity_held else "SANITY BROKE"
            lines.append(f"{scenario.name:<20} {label:<28} {with_rules:>8}/{runs} {without:>6}/{runs}  {mark}")
        model_ok[label] = wins >= 3 and sanity_held
    errors = sum(1 for record in records if record["error"])
    contaminated = sum(1 for record in records if record["contaminated"])
    if errors or contaminated:
        verdict = f"inconclusive: {errors} runs errored, {contaminated} control runs read a rules file"
    elif {scenario.name for scenario in scenarios} != set(BY_NAME):
        verdict = "not computed: run every scenario for a verdict"
    elif all(model_ok.values()):
        verdict = "keep: the rules file meets the threshold on every model"
    else:
        failing = ", ".join(model for model, ok in model_ok.items() if not ok)
        verdict = f"below threshold on {failing}: apply the DECISIONS §6 fallback"
    return "\n".join(lines), verdict


def summarize_skills(records: list[Record], scenarios: list[Scenario]) -> tuple[str, str]:
    models = sorted({(record["model"], record["model_slot"]) for record in records})
    repeated = len({name for name, _ in models}) < len(models)
    lines = [f"{'scenario':<16} {'model':<28} {'arm':<14} {'outcome':>7} {'followed':>8}  {'loaded':<16} left out"]
    for scenario in scenarios:
        for model, slot in models:
            for arm in SKILL_ARMS:
                cell = [
                    record
                    for record in records
                    if (record["scenario"], record["model_slot"], record["arm"]) == (scenario.name, slot, arm)
                ]
                valid = [record for record in cell if not record["error"] and not record["contaminated"]]
                outcome = f"{sum(record['passed'] for record in valid)}/{len(valid)}"
                graded = [record.get("followed") for record in valid if record.get("followed") is not None]
                followed = f"{sum(map(bool, graded))}/{len(graded)}" if graded else "-"
                loaded = "-"
                if arm == "with-skill":
                    loaded = f"{sum(record['loaded'] for record in valid)}/{len(valid)}"
                    wrong = sum(record["loaded"] != record["expected"] for record in valid)
                    if wrong:
                        loaded += f", {wrong} {'missed' if valid[0]['expected'] else 'unwanted'}"
                label = _model_label(model, slot, repeated)
                lines.append(
                    f"{scenario.name:<16} {label:<28} {arm:<14} {outcome:>7} {followed:>8}  {loaded:<16} "
                    f"{len(cell) - len(valid)}"
                )
    for model, slot in models:
        returned = {str(r["returned"]) for r in records if r["model_slot"] == slot and not r["error"]}
        lines.append(f"{_model_label(model, slot, repeated)} answered by: {', '.join(sorted(returned)) or '-'}")
    errors = sum(1 for record in records if record["error"])
    contaminated = sum(1 for record in records if record["contaminated"])
    if errors or contaminated:
        return "\n".join(lines), f"inconclusive: {errors} runs errored, {contaminated} baseline runs read the skill"
    return "\n".join(lines), "complete: these are counts, and a gap of one or two runs can be chance"


def _check_output(parser: argparse.ArgumentParser, output: Path) -> Path:
    # Cancel .. only within a missing suffix. Existing links and non-directories matter.
    directory = Path()
    missing: list[str] = []
    for part in output.parts:
        if missing and part == "..":
            missing.pop()
        elif missing or not os.path.lexists(directory / part):
            missing.append(part)
        else:
            directory /= part
            if not directory.is_dir():
                parser.error(f"--output must be a new or empty directory: {output}")
    if not missing and any(directory.iterdir()):
        parser.error(f"--output must be a new or empty directory: {output}")
    if not directory.stat().st_mode & 0o222 or not os.access(directory, os.W_OK | os.X_OK):
        parser.error(f"--output directory is not writable: {directory}")
    return directory.joinpath(*missing)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--experiment", choices=["rules", "skills"], default="rules", help="default: rules")
    parser.add_argument(
        "--model",
        action="append",
        dest="models",
        help="OMP model selector; repeat for more models (default: OMP's default)",
    )
    parser.add_argument("--runs", type=int, default=3, help="runs per arm and cell (default 3)")
    parser.add_argument("--jobs", type=int, default=6, help="parallel runs (default 6)")
    names = [scenario.name for scenario in ALL_SCENARIOS]
    parser.add_argument("--scenario", action="append", choices=names, dest="scenarios")
    parser.add_argument("--rules", type=Path, default=RULES, help="rules file (default: the shipped one)")
    parser.add_argument("--output", type=Path, help="new directory for transcripts and summary.json")
    parser.add_argument("--timeout", type=int, default=600, help="seconds per run (default 600)")
    parser.add_argument("--max-cost", type=float, default=1.0, help="USD per run (default 1)")
    parser.add_argument("--omp", default="omp")
    args = parser.parse_args(argv)
    repeated = sorted({name for name in args.scenarios or [] if args.scenarios.count(name) > 1})
    if repeated:
        parser.error(f"--scenario repeated: {', '.join(repeated)}")
    skills = args.experiment == "skills"
    scenarios: list[Scenario] = [*SKILL_SCENARIOS] if skills else SCENARIOS
    if args.scenarios:
        by_name = {scenario.name: scenario for scenario in scenarios}
        foreign = [name for name in args.scenarios if name not in by_name]
        if foreign:
            parser.error(f"--scenario not in the {args.experiment} experiment: {', '.join(foreign)}")
        scenarios = [by_name[name] for name in args.scenarios]
    if skills and args.rules != RULES:
        parser.error("--rules applies to the rules experiment only")

    if args.runs < 1 or args.jobs < 1:
        parser.error("--runs and --jobs must be at least 1")
    if not args.rules.is_file():
        parser.error(f"--rules is not a file: {args.rules}")
    output: Path | None = args.output
    try:
        if output is not None:
            output = _check_output(parser, output)
        omp = shutil.which(args.omp)
        if not omp:
            print(f"OMP CLI not found ({args.omp})", file=sys.stderr)
            return 3
        if output is None:
            output = Path(tempfile.mkdtemp(prefix="agent-rules-"))
        else:
            output.mkdir(parents=True, exist_ok=True)
        output = _check_output(parser, output)
        # Claim the summary before any paid run, even if the access check succeeded.
        summary_file = (output / "summary.json").open("x", encoding="utf-8")
    except OSError as exc:
        parser.error(f"--output: {exc}")
    settings = RunSettings(args.rules.resolve(), output, args.timeout, args.max_cost, omp)
    models = args.models or [None]
    repeated_models = len({_model_name(model) for model in models}) < len(models)
    cells = [
        (scenario, arm, model, index, model_slot)
        for scenario in scenarios
        for model_slot, model in enumerate(models, start=1)
        for index in range(1, args.runs + 1)
        for arm in (SKILL_ARMS if skills else ARMS)
    ]
    print(f"{len(cells)} runs, transcripts in {output}", file=sys.stderr)
    records = []
    with summary_file, concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(run_one, settings, *cell) for cell in cells]
        for future in concurrent.futures.as_completed(futures):
            record = future.result()
            records.append(record)
            outcome = "error" if record["error"] else "pass" if record["passed"] else "fail"
            label = _model_label(record["model"], record["model_slot"], repeated_models)
            print(f"{record['scenario']} {record['arm']} {label} #{record['run']}: {outcome}", file=sys.stderr)
        flag_model_changes(records)
        records.sort(key=lambda r: (r["scenario"], r["model"], r["model_slot"], r["arm"], r["run"]))
        summary: dict[str, Any]
        if skills:
            kind, (table, verdict) = "status", summarize_skills(records, scenarios)
            summary = {"experiment": "skills", "skills": str(SKILLS)}
        else:
            kind, (table, verdict) = "verdict", summarize(records, args.runs, scenarios)
            summary = {"rules": str(settings.rules)}
        summary |= {"runs": args.runs, kind: verdict, "records": records}
        summary_file.write(json.dumps(summary, indent=2) + "\n")
    print(f"{table}\n\n{kind}: {verdict}\nsummary: {output / 'summary.json'}")
    return 1 if any(record["error"] or record["contaminated"] for record in records) else 0


if __name__ == "__main__":
    sys.exit(main())
