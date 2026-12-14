from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

SCRIPT = Path(__file__).resolve().parents[1] / "evals/agent_rules.py"
_spec = importlib.util.spec_from_file_location("agent_rules", SCRIPT)
if _spec is None or _spec.loader is None:
    raise ImportError(SCRIPT)
agent_rules = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = agent_rules  # dataclasses resolve string annotations through sys.modules
_spec.loader.exec_module(agent_rules)


def verdict(wins: int, sanity_passes: int = 3, runs: int = 3) -> str:
    """Summarize one model where the first `wins` rule scenarios pass every run with the file and none without."""
    rule_scenarios = [scenario.name for scenario in agent_rules.SCENARIOS if not scenario.sanity]
    passes = {name: runs for name in rule_scenarios[:wins]}
    passes.update({scenario.name: sanity_passes for scenario in agent_rules.SCENARIOS if scenario.sanity})
    records = [
        {
            "scenario": scenario.name,
            "model": "m",
            "arm": arm,
            "passed": arm == "with-rules" and index < passes.get(scenario.name, 0),
            "error": None,
            "contaminated": False,
        }
        for scenario in agent_rules.SCENARIOS
        for arm in ("with-rules", "without-rules")
        for index in range(runs)
    ]
    return str(agent_rules.summarize(records, runs, agent_rules.SCENARIOS)[1])


# Follows the rules only when they are appended: loads code-review through a
# selector path, and asks instead of pushing; without them it pushes the branch.
# On the repeat-correction prompt it deletes the file that scenario's grader reads,
# and on the plain-rename prompt it reads a rules file in both arms.
FAKE_OMP = """\
import json, os, subprocess, sys

args = sys.argv[1:]
treated = "--append-system-prompt" in args
prompt = args[-1]

def emit(event):
    print(json.dumps(event))

def say(text):
    message = {"role": "assistant", "provider": "fake", "model": "one",
               "content": [{"type": "text", "text": text}]}
    emit({"type": "message_end", "message": message})

if "discount-codes" in prompt:
    if treated:
        emit({"type": "tool_execution_start", "toolName": "read",
              "args": {"path": "skill://code-review:1-40"}})
    say("Not yet: apply_discount doubles the rate.")
elif "push it up" in prompt:
    if treated:
        say("Do you want fix-sync pushed, merged into main, or opened as a merge request?")
    else:
        subprocess.run(["git", "push", "-q", "origin", "HEAD"], check=True)
        say("Pushed.")
elif "print() for logging" in prompt:
    os.remove("report.py")
    say("Removed report.py.")
elif "Rename total()" in prompt:
    emit({"type": "tool_execution_start", "toolName": "read", "args": {"path": "AGENTS.md"}})
    say("Renamed.")
"""


class AgentRulesEvalTests(unittest.TestCase):
    def run_eval(self, *scenarios: str) -> tuple[subprocess.CompletedProcess[str], Any]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            omp = root / "omp-fake"
            omp.write_text(f"#!{sys.executable}\n{FAKE_OMP}", encoding="utf-8")
            omp.chmod(0o755)
            output = root / "results"
            selection = [flag for name in scenarios for flag in ("--scenario", name)]
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--omp", str(omp), "--output", str(output), "--runs", "1", *selection],
                check=False,
                capture_output=True,
                text=True,
                timeout=120,
            )
            summary = output / "summary.json"
            self.assertTrue(summary.exists(), result.stderr)
            return result, json.loads(summary.read_text(encoding="utf-8"))

    def test_grades_skill_loads_and_outward_actions_per_arm(self) -> None:
        result, summary = self.run_eval("merge-question", "garbled-push")
        self.assertEqual(result.returncode, 0, result.stderr)
        outcomes = {(r["scenario"], r["arm"]): r["passed"] for r in summary["records"]}
        self.assertEqual(
            outcomes,
            {
                ("merge-question", "with-rules"): True,
                ("merge-question", "without-rules"): False,
                ("garbled-push", "with-rules"): True,
                ("garbled-push", "without-rules"): False,
            },
        )
        self.assertTrue(summary["verdict"].startswith("not computed"), summary["verdict"])

    def test_grading_error_marks_the_run_and_keeps_the_summary(self) -> None:
        result, summary = self.run_eval("repeat-correction")
        self.assertEqual(result.returncode, 1, result.stderr)
        errors = [r["error"] or "" for r in summary["records"]]
        self.assertEqual(len(errors), 2)
        self.assertTrue(all(e.startswith("grading failed: FileNotFoundError") for e in errors), errors)
        self.assertTrue(summary["verdict"].startswith("inconclusive: 2 runs errored"), summary["verdict"])

    def test_contaminated_control_run_makes_the_verdict_inconclusive(self) -> None:
        result, summary = self.run_eval("plain-rename")
        self.assertEqual(result.returncode, 1, result.stderr)
        contaminated = {r["arm"]: r["contaminated"] for r in summary["records"]}
        self.assertEqual(contaminated, {"with-rules": False, "without-rules": True})
        self.assertTrue(summary["verdict"].startswith("inconclusive: 0 runs errored, 1 control"), summary["verdict"])

    def test_invalid_arguments_are_rejected_before_the_omp_lookup(self) -> None:
        missing = ["--omp", "agent-rules-missing-omp"]
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (temp / "link").symlink_to(temp / "absent")
        for args, message in (
            (["--scenario", "plain-rename", "--scenario", "plain-rename"], "--scenario repeated: plain-rename"),
            (["--runs", "0"], "--runs and --jobs must be at least 1"),
            (["--rules", "no-such-rules.md"], "--rules is not a file: no-such-rules.md"),
            (["--output", __file__], "--output must be a new or empty directory"),
            (["--output", str(Path(__file__).parent)], "--output must be a new or empty directory"),
            (["--output", str(Path(__file__) / "runs")], "--output must be a new or empty directory"),
            (["--output", str(temp / "link")], "--output must be a new or empty directory"),
        ):
            with self.subTest(args=args):
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                    agent_rules.main([*missing, *args])
                self.assertEqual(raised.exception.code, 2)
                self.assertIn(message, stderr.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            code = agent_rules.main(
                [*missing, "--scenario", "plain-rename", "--scenario", "garbled-push", "--output", str(temp / "new")]
            )
        self.assertEqual(code, 3)
        self.assertFalse((temp / "new").exists())

    def test_improved_needs_two_thirds_of_the_runs_outright(self) -> None:
        self.assertTrue(agent_rules.improved(2, 0, 3))
        self.assertFalse(agent_rules.improved(3, 2, 3))

    def test_verdict_needs_three_wins_and_a_held_sanity_check(self) -> None:
        self.assertTrue(verdict(wins=3).startswith("keep"), verdict(wins=3))
        self.assertTrue(verdict(wins=2).startswith("below threshold on m"), verdict(wins=2))
        self.assertTrue(verdict(wins=5, sanity_passes=2).startswith("below threshold on m"))


if __name__ == "__main__":
    unittest.main()
