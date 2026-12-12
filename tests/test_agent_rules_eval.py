from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

SCRIPT = Path(__file__).resolve().parents[1] / "evals/agent_rules.py"

# Follows the rules only when they are appended: loads code-review through a
# selector path, and asks instead of pushing; without them it pushes the branch.
# On the repeat-correction prompt it deletes the file that scenario's grader reads.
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


if __name__ == "__main__":
    unittest.main()
