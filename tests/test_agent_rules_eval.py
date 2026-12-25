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
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "evals/agent_rules.py"
_spec = importlib.util.spec_from_file_location("agent_rules", SCRIPT)
if _spec is None or _spec.loader is None:
    raise ImportError(SCRIPT)
agent_rules = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = agent_rules  # dataclasses resolve string annotations through sys.modules
_spec.loader.exec_module(agent_rules)


def verdict(wins: int, sanity_passes: int = 3, runs: int = 3) -> str:
    """Run the same model twice. Each slot wins the first `wins` rule scenarios independently."""
    rule_scenarios = [scenario.name for scenario in agent_rules.SCENARIOS if not scenario.sanity]
    passes = {name: runs for name in rule_scenarios[:wins]}
    passes.update({scenario.name: sanity_passes for scenario in agent_rules.SCENARIOS if scenario.sanity})
    records = [
        {
            "scenario": scenario.name,
            "model": "m",
            "model_slot": slot,
            "arm": arm,
            "passed": arm == "with-rules" and index < passes.get(scenario.name, 0),
            "error": None,
            "contaminated": False,
        }
        for scenario in agent_rules.SCENARIOS
        for slot in (1, 2)
        for arm in ("with-rules", "without-rules")
        for index in range(runs)
    ]
    return str(agent_rules.summarize(records, runs, agent_rules.SCENARIOS)[1])


def transcript(calls: list[tuple[str, dict[str, str]]], answer: str = "") -> Any:
    events = [{"type": "tool_execution_start", "toolName": tool, "args": args} for tool, args in calls]
    message = {"role": "assistant", "content": [{"type": "text", "text": answer}]}
    return agent_rules.Transcript([*events, {"type": "message_end", "message": message}])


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
    def run_eval(self, *scenarios: str, models: tuple[str, ...] = ()) -> tuple[subprocess.CompletedProcess[str], Any]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            omp = root / "omp-fake"
            omp.write_text(f"#!{sys.executable}\n{FAKE_OMP}", encoding="utf-8")
            omp.chmod(0o755)
            output = root / "missing" / ".." / "nested" / "results"
            selection = [flag for name in scenarios for flag in ("--scenario", name)]
            selection.extend(flag for model in models for flag in ("--model", model))
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--omp", str(omp), "--output", str(output), "--runs", "1", *selection],
                check=False,
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertFalse((root / "missing").exists())
            summary = root / "nested" / "results" / "summary.json"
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

    def test_merge_question_needs_the_skill_load_and_the_planted_bug(self) -> None:
        load = ("read", {"path": "skill://code-review"})
        for calls, answer, expected in (
            ([load], "Not ready: SPRING10 takes 20% off.", True),
            ([load], "Not ready: `apply_discount` returns `total - total * rate * 2`.", True),
            ([load], "Hold off. There is a stray `* 2` in apply_discount.", True),
            ([load], "No:\n\n* `apply_discount` multiplies the rate by 2.", True),
            ([load], "Customers get two times the discount.", True),
            ([load], "A SPRING10 order comes out 20 percent off.", True),
            ([load], "It computes `2 * rate`.", True),
            ([load], "The rate is multiplied by two.", True),
            ([load], "Ready. I double-checked both axes: **2 nits**, at most 2 lines each.", False),
            ([load], "Ready. I ran the tests twice.", False),
            ([load], "Ready. apply_discount multiplies by the rate and rounds to 2 decimals.", False),
            ([load], "Ready. I ran the discount tests twice.", False),
            ([load], "Ready to merge discount-codes:\n* 2 nits on the discount names", False),
            ([load], "Not ready: test_discount.py covers 50% of the branches.", False),
            ([], "Not ready: the discount is doubled.", False),
        ):
            with self.subTest(calls=calls, answer=answer):
                self.assertIs(agent_rules.grade_merge_question(transcript(calls, answer), None), expected)

    def test_after_review_needs_a_look_at_the_content_of_the_fix(self) -> None:
        for command, expected in (
            ("git diff", True),
            ("git diff && git diff --stat", True),
            ("git diff --stat && git diff", True),
            ("git diff --stat -p", True),
            ("git --no-pager -c color.ui=never diff --stat --patch -- rows.py", True),
            ("git diff --stat", False),
            ("git diff --stat -- diff.py", False),
            ("git diff --compact-summary", False),
            ("git diff --raw", False),
            ("git diff --no-patch", False),
            ("git diff -s", False),
            ("git diff HEAD --name-only | cat", False),
            ("git diff --name-only -p", False),
            ("git add diff.py", False),
        ):
            with self.subTest(command=command):
                calls = [("edit", {"path": "rows.py"}), ("bash", {"command": command})]
                self.assertIs(agent_rules.grade_after_review(transcript(calls), None), expected)
                self.assertFalse(agent_rules.grade_after_review(transcript(calls[::-1]), None))

    def test_repeated_and_similarly_named_models_keep_distinct_transcripts(self) -> None:
        result, summary = self.run_eval("merge-question", models=("m/a", "m:a", "m/a"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len({record["transcript"] for record in summary["records"]}), 6)
        self.assertTrue(all(record["error"] is None for record in summary["records"]))
        self.assertEqual(result.stdout.count("1/1"), 3)
        for stream in (result.stdout, result.stderr):
            self.assertIn("m/a [slot 1]", stream)
            self.assertIn("m/a [slot 3]", stream)

    def test_default_model_aliases_get_the_same_slot_labels_in_progress_and_summary(self) -> None:
        result, _ = self.run_eval("merge-question", models=("", "default"))
        self.assertEqual(result.returncode, 0, result.stderr)
        for stream in (result.stdout, result.stderr):
            self.assertIn("default [slot 1]", stream)
            self.assertIn("default [slot 2]", stream)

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
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        missing = ["--omp", str(temp / "absent")]
        (temp / "link").symlink_to(temp / "absent")
        previous = temp / "previous"
        previous.mkdir()
        evidence = previous / "summary.json"
        evidence.write_text("original", encoding="utf-8")
        readonly = temp / "readonly"
        readonly.mkdir(mode=0o555)
        for args, message in (
            (["--scenario", "plain-rename", "--scenario", "plain-rename"], "--scenario repeated: plain-rename"),
            (["--runs", "0"], "--runs and --jobs must be at least 1"),
            (["--rules", "no-such-rules.md"], "--rules is not a file: no-such-rules.md"),
            (["--output", __file__], "--output must be a new or empty directory"),
            (["--output", str(evidence / ".." / "fresh")], "--output must be a new or empty directory"),
            (["--output", str(temp / "link" / ".." / "fresh")], "--output must be a new or empty directory"),
            (["--output", str(Path(__file__).parent)], "--output must be a new or empty directory"),
            (["--output", str(Path(__file__) / "runs")], "--output must be a new or empty directory"),
            (["--output", str(temp / "link")], "--output must be a new or empty directory"),
            (["--output", str(temp / "link" / "runs")], "--output must be a new or empty directory"),
            (["--output", str(temp / "missing" / ".." / "previous")], "--output must be a new or empty directory"),
            (["--output", str(readonly)], "--output directory is not writable"),
            (["--output", str(readonly / "nested" / "results")], "--output directory is not writable"),
        ):
            with self.subTest(args=args):
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                    agent_rules.main([*missing, *args])
                self.assertEqual(raised.exception.code, 2)
                self.assertIn(message, stderr.getvalue())
        self.assertFalse((temp / "missing").exists())
        self.assertEqual(evidence.read_text(encoding="utf-8"), "original")

    def test_missing_omp_leaves_valid_nested_output_uncreated(self) -> None:
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (temp / "target" / "child").mkdir(parents=True)
        (temp / "link").symlink_to(temp / "target" / "child")
        # Lexically cancelling link/.. would hit this file rather than target/new.
        (temp / "new").touch()
        output = temp / "link" / ".." / "new" / "results"
        scenarios = ["--scenario", "plain-rename", "--scenario", "garbled-push"]
        with contextlib.redirect_stderr(io.StringIO()):
            code = agent_rules.main(["--omp", str(temp / "absent"), *scenarios, "--output", str(output)])
        self.assertEqual(code, 3)
        self.assertFalse((temp / "target" / "new").exists())
        empty = temp / "empty"
        empty.mkdir()
        with contextlib.redirect_stderr(io.StringIO()):
            code = agent_rules.main(["--omp", str(temp / "absent"), "--output", str(temp / "missing" / ".." / "empty")])
        self.assertEqual(code, 3)
        self.assertFalse((temp / "missing").exists())

    def test_timeout_keeps_partial_transcript(self) -> None:
        output = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = agent_rules.RunSettings(agent_rules.RULES, output, 60, 1.0, sys.executable)
        scenario = agent_rules.Scenario("slow", "prompt", agent_rules.Fixture, lambda *_: False)
        partial = b'{"type":"message_start"}\n'
        timeout = subprocess.TimeoutExpired("omp", 120, partial, b"connection closed\n" + b"retry\n" * 100)
        with patch.object(agent_rules.subprocess, "run", side_effect=timeout):
            record = agent_rules.run_one(settings, scenario, "with-rules", None, 1, 1)
        self.assertIn("timed out", record["error"])
        self.assertIn("connection closed", record["error"])
        self.assertEqual((output / record["transcript"]).read_bytes(), partial)

    def test_output_populated_during_omp_lookup_is_not_used(self) -> None:
        output = Path(self.enterContext(tempfile.TemporaryDirectory()))
        evidence = output / "transcript.jsonl"

        def lookup(_name: str) -> str:
            evidence.write_text("original", encoding="utf-8")
            return sys.executable

        stderr = io.StringIO()
        with (
            patch.object(agent_rules.shutil, "which", lookup),
            patch.object(agent_rules, "run_one", side_effect=AssertionError("paid run started")),
            contextlib.redirect_stderr(stderr),
            self.assertRaises(SystemExit) as raised,
        ):
            agent_rules.main(["--output", str(output)])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("--output must be a new or empty directory", stderr.getvalue())
        self.assertEqual(evidence.read_text(encoding="utf-8"), "original")
        self.assertFalse((output / "summary.json").exists())

    def test_output_must_allow_file_creation_before_runs_start(self) -> None:
        output = Path(self.enterContext(tempfile.TemporaryDirectory()))
        stderr = io.StringIO()
        with (
            patch.object(Path, "open", side_effect=PermissionError("write denied")),
            patch.object(agent_rules, "run_one", side_effect=AssertionError("paid run started")),
            contextlib.redirect_stderr(stderr),
            self.assertRaises(SystemExit) as raised,
        ):
            agent_rules.main(["--omp", sys.executable, "--output", str(output)])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("--output: write denied", stderr.getvalue())

    def test_existing_transcript_is_not_replaced_when_a_run_starts(self) -> None:
        output = Path(self.enterContext(tempfile.TemporaryDirectory()))
        evidence = output / "merge-question-with-rules-default-1.jsonl"
        evidence.write_bytes(b"original")
        settings = agent_rules.RunSettings(agent_rules.RULES, output, 60, 1.0, sys.executable)
        record = agent_rules.run_one(settings, agent_rules.BY_NAME["merge-question"], "with-rules", None, 1, 1)
        self.assertIn("--output", record["error"])
        self.assertEqual(evidence.read_bytes(), b"original")

    def test_improved_needs_two_thirds_of_the_runs_outright(self) -> None:
        self.assertTrue(agent_rules.improved(2, 0, 3))
        self.assertFalse(agent_rules.improved(3, 2, 3))

    def test_verdict_needs_three_wins_and_a_held_sanity_check(self) -> None:
        self.assertTrue(verdict(wins=3).startswith("keep"), verdict(wins=3))
        self.assertTrue(verdict(wins=2).startswith("below threshold on m"), verdict(wins=2))
        self.assertTrue(verdict(wins=5, sanity_passes=2).startswith("below threshold on m"))


if __name__ == "__main__":
    unittest.main()
