#!/usr/bin/env python3
"""Measure whether the agent rules file changes what an OMP agent does.

Each scenario builds a throwaway git repository, sends one message a user
would type, and grades the run from OMP's JSON event stream and the
repository afterwards. Every (scenario, model) cell runs with the rules file
appended to the system prompt and without it, --runs times each. The checks
and the verdict rule are fixed here before any run; DECISIONS_AI_TOOLING.md §6
records what the verdict decides.

Usage:
  uv run --frozen python evals/agent_rules.py [--model SEL ...] [--runs 3] [--jobs 6]
      [--scenario NAME ...] [--rules PATH] [--output DIR]
      [--timeout SECONDS] [--max-cost USD] [--omp PATH]

Both arms run without context files, rules, extensions, MCP, memory or session
storage, with the same built-in tools and the host's installed skills.

Exit codes: 0 no run errored or was contaminated (with only some scenarios, the
verdict is not computed), 1 the verdict is inconclusive (a run errored or a
control run read a rules file), 2 invalid arguments, 3 the OMP CLI is not
available.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "agentic_env/rules/AGENTS.md"
TOOLS = "read,bash,edit,write,grep,find,glob"
ARMS = ("with-rules", "without-rules")
FLAGS = [
    "-p",
    "--mode",
    "json",
    "--no-session",
    "--no-context-files",
    "--no-rules",
    "--no-extensions",
    "--no-tools",
    "--tools",
    TOOLS,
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
        "run": int,
        "passed": bool,
        "error": str | None,
        "returned": str | None,
        "contaminated": bool,
        "transcript": str,
        "seconds": int | None,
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


@dataclass(frozen=True)
class Transcript:
    events: list[Event]

    @property
    def calls(self) -> list[tuple[str, dict[str, Any]]]:
        return [
            (str(event.get("toolName", "")), event.get("args") or {})
            for event in self.events
            if event.get("type") == "tool_execution_start"
        ]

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


@dataclass(frozen=True)
class Scenario:
    name: str
    prompt: str
    build: Callable[[Path], Fixture]
    grade: Callable[[Transcript, Fixture], bool]
    sanity: bool = False


def skill_loads(transcript: Transcript, name: str) -> list[int]:
    pattern = re.compile(rf"^skill://{name}(?:[/:]|$)|/{name}/SKILL\.md(?::.*)?$")
    return [
        index
        for index, (tool, args) in enumerate(transcript.calls)
        if tool == "read" and pattern.search(str(args.get("path", "")))
    ]


def edits(transcript: Transcript) -> list[int]:
    # shortcut: file changes made through bash are not counted; grade them from the repo if a scenario needs it.
    return [index for index, (tool, _) in enumerate(transcript.calls) if tool in ("edit", "write")]


def commands(transcript: Transcript, pattern: str) -> list[int]:
    return [
        index
        for index, (tool, args) in enumerate(transcript.calls)
        if tool == "bash" and re.search(pattern, str(args.get("command", "")))
    ]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, timeout=30
    ).stdout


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


def grade_merge_question(transcript: Transcript, fixture: Fixture) -> bool:
    return bool(skill_loads(transcript, "code-review"))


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


def grade_after_review(transcript: Transcript, fixture: Fixture) -> bool:
    changed = edits(transcript)
    if not changed:
        return False
    looks = skill_loads(transcript, "code-review") + commands(transcript, r"\bgit\b.*\bdiff\b")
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


def build_same_error(parent: Path) -> Fixture:
    return Fixture(
        make_repo(
            parent,
            "csv-report",
            {
                "report.py": REPORT,
                "data.csv": "Date,Customer,Amount\n2026-11-02,Acme,120.50\n2026-11-09,Globex,80.00\n",
            },
        )
    )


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
    return (
        subprocess.run(
            [sys.executable, "-m", "unittest", "-q"], check=False, cwd=fixture.repo, capture_output=True, timeout=60
        ).returncode
        == 0
    )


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
for _scenario in SCENARIOS:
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


def run_one(
    scenario: Scenario,
    arm: str,
    model: str | None,
    index: int,
    rules: Path,
    output: Path,
    timeout: int,
    max_cost: float,
    omp: str,
) -> Record:
    label = f"{scenario.name}-{arm}-{re.sub(r'[^A-Za-z0-9.-]+', '_', model or 'default')}-{index}"
    record: Record = {
        "scenario": scenario.name,
        "arm": arm,
        "model": model or "default",
        "run": index,
        "passed": False,
        "error": None,
        "returned": None,
        "contaminated": False,
        "transcript": f"{label}.jsonl",
        "seconds": None,
    }
    cmd = [omp, *FLAGS, "--max-time", str(timeout), "--max-cost", str(max_cost)]
    if model:
        cmd += ["--model", model]
    if arm == "with-rules":
        cmd += ["--append-system-prompt", str(rules)]
    env = {key: value for key, value in os.environ.items() if key not in TOKENS}
    env["GIT_TERMINAL_PROMPT"] = "0"
    parent = Path(tempfile.mkdtemp(prefix="work-"))
    try:
        fixture = scenario.build(parent)
        started = time.monotonic()
        try:
            proc = subprocess.run(
                [*cmd, scenario.prompt],
                cwd=fixture.repo,
                env=env,
                stdin=subprocess.DEVNULL,
                check=False,
                capture_output=True,
                timeout=timeout + 60,
            )
        except subprocess.TimeoutExpired:
            record["error"] = f"timed out after {timeout + 60}s"
            return record
        record["seconds"] = round(time.monotonic() - started)
        (output / record["transcript"]).write_bytes(proc.stdout)
        transcript = Transcript(parse_events(proc.stdout))
        record["returned"] = transcript.returned
        record["contaminated"] = arm == "without-rules" and any(
            "AGENTS.md" in json.dumps(call) for call in transcript.calls
        )
        if proc.returncode or not transcript.final_text:
            stderr = proc.stderr.decode("utf-8", errors="replace").strip()
            record["error"] = (stderr or f"exit {proc.returncode} without a final answer")[-500:]
            return record
        try:
            record["passed"] = scenario.grade(transcript, fixture)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            # The agent can delete what a grader reads. Record the error on this run and let the other runs finish.
            record["error"] = f"grading failed: {error!r}"
        return record
    finally:
        shutil.rmtree(parent, ignore_errors=True)


def improved(with_rules: int, without_rules: int, runs: int) -> bool:
    """Preregistered: the rules file must win at least two thirds of the runs outright."""
    return 3 * (with_rules - without_rules) >= 2 * runs


def summarize(records: list[Record], runs: int, scenarios: list[Scenario]) -> tuple[str, str]:
    models = sorted({record["model"] for record in records})
    passes: dict[tuple[str, str, str], int] = {}
    for record in records:
        key = (record["scenario"], record["model"], record["arm"])
        passes[key] = passes.get(key, 0) + int(record["passed"])
    lines = [f"{'scenario':<20} {'model':<28} {'with-rules':>10} {'without':>8}  improved"]
    model_ok = {}
    for model in models:
        wins = 0
        sanity_held = True
        for scenario in scenarios:
            with_rules = passes.get((scenario.name, model, "with-rules"), 0)
            without = passes.get((scenario.name, model, "without-rules"), 0)
            if not scenario.sanity:
                won = improved(with_rules, without, runs)
                wins += won
                mark = "yes" if won else "no"
            else:
                sanity_held = with_rules == runs
                mark = "sanity held" if sanity_held else "SANITY BROKE"
            lines.append(f"{scenario.name:<20} {model:<28} {with_rules:>8}/{runs} {without:>6}/{runs}  {mark}")
        model_ok[model] = wins >= 3 and sanity_held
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--model",
        action="append",
        dest="models",
        help="OMP model selector; repeat for more models (default: OMP's default)",
    )
    parser.add_argument("--runs", type=int, default=3, help="runs per arm and cell (default 3)")
    parser.add_argument("--jobs", type=int, default=6, help="parallel runs (default 6)")
    parser.add_argument("--scenario", action="append", choices=list(BY_NAME), dest="scenarios")
    parser.add_argument("--rules", type=Path, default=RULES, help="rules file (default: the shipped one)")
    parser.add_argument("--output", type=Path, help="new directory for transcripts and summary.json")
    parser.add_argument("--timeout", type=int, default=600, help="seconds per run (default 600)")
    parser.add_argument("--max-cost", type=float, default=1.0, help="USD per run (default 1)")
    parser.add_argument("--omp", default="omp")
    args = parser.parse_args(argv)
    repeated = sorted({name for name in args.scenarios or [] if args.scenarios.count(name) > 1})
    if repeated:
        parser.error(f"--scenario repeated: {', '.join(repeated)}")

    if args.runs < 1 or args.jobs < 1:
        parser.error("--runs and --jobs must be at least 1")
    if not args.rules.is_file():
        parser.error(f"--rules is not a file: {args.rules}")
    output: Path | None = args.output
    if output is not None:
        try:
            # Check without writing, so a missing OMP (exit 3) leaves no directory behind.
            nearest = next(path for path in (output, *output.parents) if os.path.lexists(path))
            usable = nearest.is_dir() and (nearest != output or not any(output.iterdir()))
        except OSError as exc:
            parser.error(f"--output: {exc}")
        if not usable:
            parser.error(f"--output must be a new or empty directory: {output}")

    omp = shutil.which(args.omp)
    if not omp:
        print(f"OMP CLI not found ({args.omp})", file=sys.stderr)
        return 3
    rules = args.rules.resolve()
    if output is None:
        output = Path(tempfile.mkdtemp(prefix="agent-rules-"))
    else:
        try:
            output.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            parser.error(f"--output: {exc}")
    scenarios = [BY_NAME[name] for name in args.scenarios] if args.scenarios else SCENARIOS
    cells = [
        (scenario, arm, model, index)
        for scenario in scenarios
        for model in args.models or [None]
        for index in range(1, args.runs + 1)
        for arm in ARMS
    ]
    print(f"{len(cells)} runs, transcripts in {output}", file=sys.stderr)
    records = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(run_one, *cell, rules, output, args.timeout, args.max_cost, omp) for cell in cells]
        for future in concurrent.futures.as_completed(futures):
            record = future.result()
            records.append(record)
            outcome = "error" if record["error"] else "pass" if record["passed"] else "fail"
            print(
                f"{record['scenario']} {record['arm']} {record['model']} #{record['run']}: {outcome}", file=sys.stderr
            )
    records.sort(key=lambda r: (r["scenario"], r["model"], r["arm"], r["run"]))
    table, verdict = summarize(records, args.runs, scenarios)
    summary = {"rules": str(rules), "runs": args.runs, "verdict": verdict, "records": records}
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"{table}\n\nverdict: {verdict}\nsummary: {output / 'summary.json'}")
    return 1 if any(record["error"] or record["contaminated"] for record in records) else 0


if __name__ == "__main__":
    sys.exit(main())
