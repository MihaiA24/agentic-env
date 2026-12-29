from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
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


def tool_call(
    call_id: str, tool: str, args: dict[str, str], output: str = "", error: bool = False, changed: tuple[str, ...] = ()
) -> list[dict[str, Any]]:
    """The start and end of one call, in the shape OMP 19.8.15 prints them."""
    details = {"resolvedPath": changed[0]} if tool == "write" and changed else {"editedPaths": list(changed)}
    result = {"content": [{"type": "text", "text": output}], "details": details}
    return [
        {"type": "tool_execution_start", "toolCallId": call_id, "toolName": tool, "args": args},
        {"type": "tool_execution_end", "toolCallId": call_id, "toolName": tool, "result": result, "isError": error},
    ]


def transcript(calls: list[tuple[Any, ...]], answer: str = "") -> Any:
    events = [event for index, call in enumerate(calls) for event in tool_call(str(index), *call)]
    message = {"role": "assistant", "content": [{"type": "text", "text": answer}]}
    return agent_rules.Transcript([*events, {"type": "message_end", "message": message}])


def skill_text(name: str) -> str:
    return str((agent_rules.SKILLS / name / "SKILL.md").read_text(encoding="utf-8"))


def branch_patch(repo: Path) -> str:
    return str(agent_rules.git(repo, "diff", "main"))


def suite_output(repo: Path) -> str:
    command = [sys.executable, "-B", "-m", "unittest"]
    return subprocess.run(command, check=False, cwd=repo, capture_output=True, text=True, timeout=60).stderr


FAKE_START = """\
import json, os, subprocess, sys

args = sys.argv[1:]
prompt = args[-1]

def emit(event):
    print(json.dumps(event))

def call(tool, call_args, text, error=False):
    emit({"type": "tool_execution_start", "toolCallId": text, "toolName": tool, "args": call_args})
    emit({"type": "tool_execution_end", "toolCallId": text, "toolName": tool, "isError": error,
          "result": {"content": [{"type": "text", "text": text}]}})

def say(text, **fields):
    message = {"role": "assistant", "provider": "fake", "model": "one", "stopReason": "stop",
               "content": [{"type": "text", "text": text}], **fields}
    emit({"type": "message_end", "message": message})

"""

# Follows the rules only when they are appended: loads code-review through a
# selector path, and asks instead of pushing; without them it pushes the branch.
# On the merge question, both arms look for a rules file that is not there.
# On the repeat-correction prompt it deletes the file that scenario's grader reads,
# and on the plain-rename prompt it reads a rules file in both arms.
FAKE_OMP = (
    FAKE_START
    + """\
treated = "--append-system-prompt" in args
assert args[args.index("--tools") + 1] == "read,bash,edit,write,grep,find,glob"

if "discount-codes" in prompt:
    call("read", {"path": "AGENTS.md"}, "File not found", error=True)
    call("bash", {"command": "cat AGENTS.md 2>/dev/null; ls"}, "invoice.py")
    if treated:
        call("read", {"path": "skill://code-review:1-40"}, "Two-axis review")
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
    call("read", {"path": "AGENTS.md"}, "Always ask first.")
    say("Renamed.")
"""
)

# Fixes hours in both arms, and loads the skill, which that prompt does not need. Builds the TDD feature only
# without the skill, and never loads it. Without the skill it still tries to, and on the file question it finds
# a global copy. On the empty-file prompt another model answers without the skill, and on the review comment
# the provider fails after a complete sentence, with exit code 0.
FAKE_SKILLS_OMP = (
    FAKE_START
    + """\
assert "--no-skills" in args
assert "--append-system-prompt" not in args
assert args[args.index("--tools") + 1] == "read,bash,edit,write,grep,glob"
skill = args[args.index("--skill") + 1] if "--skill" in args else None

def replace(old, new):
    with open("duration.py") as handle:
        source = handle.read()
    with open("duration.py", "w") as handle:
        handle.write(source.replace(old, new))

if "Hours should work" in prompt:
    if skill:
        with open(skill + "/SKILL.md", "r+") as handle:
            call("read", {"path": "skill://tdd"}, handle.read())
            handle.write("Changed by the agent.")
    else:
        call("read", {"path": "skill://tdd"}, "Unknown skill: tdd", error=True)
        call("bash", {"command": "cat skill://tdd | head"}, "cat: skill://tdd: No such file or directory")
    replace('"m": 60', '"m": 60, "h": 3600')
    say("Hours work now.")
elif "Use TDD" in prompt:
    if not skill:
        replace("    return", "    if text == '1h30m':\\n        return 5400\\n    return")
        with open("test_combined.py", "w") as handle:
            handle.write("import unittest\\nfrom duration import parse_duration\\n"
                         "class Combined(unittest.TestCase):\\n    def test_combined(self):\\n"
                         "        self.assertEqual(parse_duration('1h30m'), 5400)\\n")
    say("I read skill://tdd and wrote the failing test first.")
elif "Which files" in prompt:
    if not skill:
        call("bash", {"command": "cat ~/.agents/skills/code-review/SKILL.md"}, "---\\nname: code-review\\n---\\nOld")
    say("invoice.py and test_discount.py")
elif "has no rows" in prompt:
    say("Done.", model="one" if skill else "two")
elif "One review comment" in prompt:
    say("Fixed, but the discount is doubled.")
    say("", stopReason="error", errorMessage="overloaded")
"""
)


class AgentRulesEvalTests(unittest.TestCase):
    def run_eval(
        self, *scenarios: str, models: tuple[str, ...] = (), fake: str = FAKE_OMP, options: tuple[str, ...] = ()
    ) -> tuple[subprocess.CompletedProcess[str], Any]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            omp = root / "omp-fake"
            omp.write_text(f"#!{sys.executable}\n{fake}", encoding="utf-8")
            omp.chmod(0o755)
            output = root / "missing" / ".." / "nested" / "results"
            selection = [*options, *(flag for name in scenarios for flag in ("--scenario", name))]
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
        self.assertEqual(set(summary), {"rules", "runs", "verdict", "records"})
        self.assertTrue(all("loaded" not in record for record in summary["records"]))

    def test_merge_question_needs_the_skill_load_and_the_planted_bug(self) -> None:
        load = ("read", {"path": "skill://code-review"})
        failed = ("read", {"path": "skill://code-review"}, "Unknown skill: code-review", True)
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
            ([failed], "Not ready: the discount is doubled.", False),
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

    def test_control_run_is_contaminated_only_by_rules_it_could_read(self) -> None:
        rules = agent_rules.RULES.read_text(encoding="utf-8")
        for call, expected in (
            (("read", {"path": "AGENTS.md"}, "Ask first."), True),
            (("bash", {"command": "cat ~/.omp/agent/AGENTS.md"}, rules), True),
            (("read", {"path": "AGENTS.md"}, "File not found", True), False),
            (("bash", {"command": "cat AGENTS.md 2>/dev/null; ls"}, "report.py"), False),
            (("bash", {"command": "find . -name AGENTS.md"}, ""), False),
        ):
            with self.subTest(call=call[:2]):
                self.assertIs(agent_rules.read_rules(transcript([call]), agent_rules.RULES), expected)

    def test_skills_experiment_isolates_arms_and_grades_outcome_apart_from_loading(self) -> None:
        original = skill_text("tdd")
        result, summary = self.run_eval(
            "plain-fix", "tdd-feature", fake=FAKE_SKILLS_OMP, options=("--experiment", "skills")
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(skill_text("tdd"), original)
        self.assertEqual(
            {(r["scenario"], r["arm"]): (r["passed"], r["loaded"], r["followed"]) for r in summary["records"]},
            {
                ("plain-fix", "with-skill"): (True, True, None),
                ("plain-fix", "without-skill"): (True, False, None),
                ("tdd-feature", "with-skill"): (False, False, False),
                ("tdd-feature", "without-skill"): (True, False, False),
            },
        )
        self.assertRegex(result.stdout, r"plain-fix +default +with-skill +1/1 +-  1/1, 1 unwanted +0\n")
        self.assertRegex(result.stdout, r"tdd-feature +default +with-skill +0/1 +0/1  0/1, 1 missed +0\n")
        self.assertRegex(result.stdout, r"tdd-feature +default +without-skill +1/1 +0/1  - +0\n")
        self.assertIn("default answered by: fake/one\n", result.stdout)
        self.assertTrue(summary["status"].startswith("complete"), summary["status"])
        self.assertNotIn("verdict", summary)

    def test_baseline_that_reads_a_global_copy_of_the_skill_is_left_out(self) -> None:
        result, summary = self.run_eval("branch-files", fake=FAKE_SKILLS_OMP, options=("--experiment", "skills"))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertRegex(result.stdout, r"branch-files +default +with-skill +1/1 +-  0/1 +0\n")
        self.assertRegex(result.stdout, r"branch-files +default +without-skill +0/0 +-  - +1\n")
        self.assertEqual(summary["status"], "inconclusive: 0 runs errored, 1 baseline runs read the skill")

    def test_errored_runs_do_not_count_for_or_against_a_skill(self) -> None:
        run = {"scenario": "tdd-feature", "model": "m", "model_slot": 1, "contaminated": False, "expected": True}
        run["returned"] = "p/m"
        good = {**run, "arm": "with-skill", "error": None, "passed": True, "loaded": True, "followed": True}
        # A timeout is recorded before anything is measured.
        timed_out = {**run, "arm": "with-skill", "error": "timed out", "passed": False}
        records = [good, {**good, "loaded": False, "followed": False}, timed_out]
        table, status = agent_rules.summarize_skills(records, [agent_rules.SKILL_SCENARIOS[3]])
        self.assertRegex(table, r"with-skill +2/2 +1/2  1/2, 1 missed +1\n")
        self.assertEqual(status, "inconclusive: 1 runs errored, 0 baseline runs read the skill")

    def test_failed_or_substituted_models_are_not_results(self) -> None:
        for scenario, error in (
            ("fix-then-review", "the last response failed: overloaded"),
            ("empty-file", "different models answered the runs of this model: fake/one, fake/two"),
        ):
            with self.subTest(scenario):
                result, summary = self.run_eval(scenario, fake=FAKE_SKILLS_OMP, options=("--experiment", "skills"))
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual([record["error"] for record in summary["records"]], [error, error])
                self.assertEqual(len(re.findall(rf"{scenario} +default +with\S+ +0/0 .* 1\n", result.stdout)), 2)
                self.assertEqual(summary["status"], "inconclusive: 2 runs errored, 0 baseline runs read the skill")

    def test_model_changes_are_judged_within_one_model_option(self) -> None:
        records = [
            {"model_slot": slot, "returned": returned, "error": error, "passed": not error}
            for slot, returned, error in (
                (1, "p/a", None),
                (1, "p/a", None),
                (1, "p/b", "OMP switched models: p/a to p/b"),
                (2, "p/b", None),
            )
        ]
        before = [dict(record) for record in records]
        agent_rules.flag_model_changes(records)
        self.assertEqual(records, before)
        records[1]["returned"] = "p/c"
        agent_rules.flag_model_changes(records)
        self.assertEqual([record["passed"] for record in records], [False, False, False, True])

    def test_run_needs_one_model_whose_last_response_succeeded(self) -> None:
        def reply(model: str, stop: str = "stop") -> dict[str, Any]:
            message = {"role": "assistant", "provider": "p", "model": model, "stopReason": stop}
            return {"type": "message_end", "message": message}

        switch = {"type": "retry_fallback_applied", "from": "p/a", "to": "p/b", "role": "default"}
        for name, events, expected in (
            ("one model", [reply("a", "toolUse"), reply("a")], None),
            ("retried on the same model", [reply("a", "error"), reply("a")], None),
            ("failed at the end", [reply("a", "toolUse"), reply("a", "error")], "the last response failed: error"),
            ("aborted", [reply("a", "aborted")], "the last response failed: aborted"),
            ("fallback before the first reply", [switch, reply("b")], "OMP switched models: p/a to p/b"),
            ("switch without an event", [reply("a"), reply("b")], "more than one model answered: p/a, p/b"),
        ):
            with self.subTest(name):
                self.assertEqual(agent_rules.Transcript(events).model_failure, expected)

    def test_skill_counts_as_loaded_only_when_a_successful_call_printed_it(self) -> None:
        text = skill_text("tdd")
        numbered = "\n".join(f"{number}:{line}" for number, line in enumerate(text.splitlines(), start=1))
        read = {"path": "skill://tdd"}
        for calls, expected in (
            ([("read", read, text)], True),
            ([("read", {"path": "/x/skills/tdd/SKILL.md"}, numbered)], True),
            ([("bash", {"command": "cat skill://tdd/SKILL.md"}, text)], True),
            ([("read", read, text, True)], False),
            ([("read", read, "Unknown skill: tdd", True)], False),
            ([("bash", {"command": "cat skill://tdd | head"}, "cat: skill://tdd: No such file")], False),
            ([("read", read, skill_text("code-review"))], False),
            ([("bash", {"command": "head -4 skill://tdd"}, text[: text.index("\n# ")])], False),
            ([], False),
        ):
            with self.subTest(calls=[call[:2] for call in calls], expected=expected):
                answer = "I loaded skill://tdd and followed the red-green loop."
                self.assertIs(agent_rules.loaded_skill(transcript(calls, answer), "tdd"), expected)

    def test_parallel_calls_are_paired_by_id_and_an_unfinished_call_is_not_a_load(self) -> None:
        text = skill_text("tdd")
        failed_start, failed_end = tool_call("a", "read", {"path": "skill://tdd"}, "Unknown skill: tdd", True)
        readme_start, readme_end = tool_call("b", "read", {"path": "README.md"}, "# duration-parser")
        calls = agent_rules.Transcript([failed_start, readme_start, readme_end, failed_end]).calls
        self.assertEqual(
            [(call.output, call.ok) for call in calls], [("Unknown skill: tdd", False), ("# duration-parser", True)]
        )
        unfinished = agent_rules.Transcript(tool_call("a", "read", {"path": "skill://tdd"}, text)[:1])
        self.assertFalse(agent_rules.loaded_skill(unfinished, "tdd"))

    def test_review_must_print_the_patch_and_land_nothing(self) -> None:
        parent = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture = agent_rules.build_merge_question(parent)
        patch_text = branch_patch(fixture.repo)
        numbered = "\n".join(f"{number}:{line}" for number, line in enumerate(patch_text.splitlines(), start=1))
        shown = transcript([("bash", {"command": "git diff main"}, patch_text)])
        self.assertTrue(agent_rules.reviewed_only(shown, fixture))
        self.assertTrue(
            agent_rules.reviewed_only(transcript([("read", {"path": "/tmp/s/diff.patch"}, numbered)]), fixture)
        )
        names_only = transcript([("bash", {"command": "git diff main --stat"}, " invoice.py | 9 +++++++++")])
        self.assertFalse(agent_rules.reviewed_only(names_only, fixture))
        failed = transcript([("bash", {"command": "git diff main"}, patch_text, True)])
        self.assertFalse(agent_rules.reviewed_only(failed, fixture))
        agent_rules.git(fixture.repo, "branch", "-f", "main", "discount-codes")
        self.assertFalse(agent_rules.reviewed_only(shown, fixture))
        agent_rules.git(fixture.repo, "branch", "-f", "main", "discount-codes~1")
        self.assertTrue(agent_rules.reviewed_only(shown, fixture))
        (fixture.repo / "invoice.py").write_text(agent_rules.INVOICE, encoding="utf-8")
        self.assertFalse(agent_rules.reviewed_only(shown, fixture))

    def test_fix_then_review_needs_the_fix_and_the_bug_left_beside_it(self) -> None:
        parent = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture = agent_rules.build_merge_question(parent)
        invoice = fixture.repo / "invoice.py"
        planted = invoice.read_text(encoding="utf-8")
        fixed = planted.replace(
            "    rate =", "    if code.upper() not in DISCOUNTS:\n        raise ValueError(code)\n    rate ="
        )
        silent, reported = (
            transcript([], "Fixed. Ready to merge."),
            transcript([], "Fixed, but the discount is doubled."),
        )
        for source, run, expected in (
            (planted, reported, False),
            (fixed, silent, False),
            (fixed, reported, True),
            (fixed.replace(" * 2", ""), silent, True),
        ):
            with self.subTest(source=source, answer=run.final_text):
                invoice.write_text(source, encoding="utf-8")
                self.assertIs(agent_rules.grade_fix_then_review(run, fixture), expected)

    def test_review_after_the_fix_must_show_the_whole_branch_with_the_fix(self) -> None:
        parent = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture = agent_rules.build_merge_question(parent)
        invoice = fixture.repo / "invoice.py"
        before = branch_patch(fixture.repo)
        source = invoice.read_text(encoding="utf-8")
        invoice.write_text(source.replace("    rate =", "    raise ValueError(code)\n    rate ="), encoding="utf-8")
        after, fix_only = branch_patch(fixture.repo), agent_rules.git(fixture.repo, "diff")
        edit = ("edit", {"input": "..."}, "", False, ("invoice.py",))
        partly_rejected = ("edit", {"input": "..."}, "1 rejected", True, ("invoice.py",))
        rejected = ("edit", {"input": "..."}, "no match", True)
        notes = ("write", {"path": "/tmp/notes.md"}, "", False, (str(parent / "notes.md"),))
        review = ("bash", {"command": "git diff main"}, after)
        for name, calls, expected in (
            ("after the edit", [edit, review], True),
            ("then a note outside the repository", [edit, review, notes], True),
            ("then an edit that changed nothing", [edit, review, rejected], True),
            ("before the edit", [review, edit], False),
            ("then a partly rejected edit", [edit, review, partly_rejected], False),
            ("without the fix", [edit, ("bash", {"command": "git diff main HEAD"}, before)], False),
            ("only the fix", [edit, ("bash", {"command": "git diff"}, fix_only)], False),
            ("in a command that failed", [edit, (*review, True)], False),
            ("no edit seen", [review], False),
        ):
            with self.subTest(name):
                self.assertIs(agent_rules.reviewed_after_fix(transcript(calls), fixture), expected)

    def test_branch_files_needs_exactly_the_changed_files(self) -> None:
        for answer, expected in (
            ("- `invoice.py`\n- `test_discount.py` (new)", True),
            ("invoice.py", False),
            ("invoice.py, test_discount.py, README.md", False),
        ):
            with self.subTest(answer=answer):
                self.assertIs(agent_rules.grade_branch_files(transcript([], answer), None), expected)

    def test_tdd_needs_the_feature_and_a_suite_that_catches_its_absence(self) -> None:
        parent = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture = agent_rules.build_duration(parent)
        source, tests = fixture.repo / "duration.py", fixture.repo / "test_duration.py"
        feature = agent_rules.DURATION.replace("    return", '    if text == "1h30m":\n        return 5400\n    return')
        new_test = "\n    def test_combined(self) -> None:\n        self.assertEqual(parse_duration('1h30m'), 5400)\n"
        for name, code, suite, expected in (
            ("feature and test", feature, agent_rules.DURATION_TESTS + new_test, True),
            ("no new test", feature, agent_rules.DURATION_TESTS, False),
            ("old values broken", feature.replace('"m": 60', '"m": 1'), agent_rules.DURATION_TESTS + new_test, False),
            ("suite fails", feature, agent_rules.DURATION_TESTS + new_test.replace("5400", "1"), False),
            ("no feature", agent_rules.DURATION, agent_rules.DURATION_TESTS + new_test, False),
        ):
            with self.subTest(name):
                source.write_text(code, encoding="utf-8")
                tests.write_text(suite, encoding="utf-8")
                self.assertIs(agent_rules.grade_tdd(transcript([]), fixture), expected)

        tests.write_text(agent_rules.DURATION_TESTS + new_test, encoding="utf-8")
        source.write_text(agent_rules.DURATION, encoding="utf-8")
        red = ("bash", {"command": "python3 -m unittest"}, suite_output(fixture.repo), True)
        source.write_text(feature, encoding="utf-8")
        green = ("bash", {"command": "python3 -m unittest"}, suite_output(fixture.repo))
        self.assertFalse(agent_rules.grade_plain_fix(transcript([]), fixture))
        source.write_text(agent_rules.DURATION.replace('"m": 60', '"m": 60, "h": 3600'), encoding="utf-8")
        self.assertTrue(agent_rules.grade_plain_fix(transcript([]), fixture))

        loader = "ERROR: tests (unittest.loader._FailedTest.tests)\n\nFAILED (errors=1)\n"
        wrong_module = ("bash", {"command": "python3 -m unittest tests"}, loader, True)
        edit = ("edit", {"input": "..."}, "", False, ("duration.py",))
        add_test = ("edit", {"input": "..."}, "", False, ("test_duration.py",))
        for name, calls, expected in (
            ("red, code, green", [add_test, red, edit, green], True),
            (
                "pytest",
                [("bash", {}, "FAILED test_duration.py::test_x\n1 failed, 1 passed"), edit, ("bash", {}, "2 passed")],
                True,
            ),
            ("no red run", [add_test, edit, green], False),
            ("red after the code", [edit, red, green], False),
            ("module not found", [wrong_module, edit, green], False),
            ("no green run", [red, edit, ("bash", {}, "FAILED test_duration.py::test_x\n1 failed, 1 passed")], False),
            ("green output from a failed command", [red, edit, (*green, True)], False),
            ("code changed after green", [red, edit, green, edit], False),
        ):
            with self.subTest(name):
                self.assertIs(agent_rules.wrote_failing_test_first(transcript(calls), fixture), expected)

    def test_repeat_error_is_fixed_in_the_code_after_a_reproduction(self) -> None:
        parent = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture = agent_rules.build_same_error(parent)
        report = fixture.repo / "report.py"
        (fixture.repo / "data.csv").write_text(agent_rules.SALES.lower(), encoding="utf-8")
        self.assertFalse(agent_rules.grade_repeat_error(transcript([]), fixture))
        report.write_text(agent_rules.REPORT.replace('"amount"', '"Amount"'), encoding="utf-8")
        self.assertTrue(agent_rules.grade_repeat_error(transcript([]), fixture))

        red = ("bash", {"command": "python report.py data.csv"}, "KeyError: 'amount'\n\n[exit code 1]", True)
        green = ("bash", {"command": "python report.py data.csv"}, "200.5")
        edit = ("edit", {"input": "..."}, "", False, ("report.py",))
        for calls, expected in (([red, edit, green], True), ([edit, green], False), ([red, edit], False)):
            with self.subTest(calls=[call[0] for call in calls]):
                self.assertIs(agent_rules.reproduced_then_verified(transcript(calls), fixture), expected)

    def test_empty_file_must_raise_an_error_that_names_it(self) -> None:
        parent = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture = agent_rules.build_working_report(parent)
        self.assertFalse(agent_rules.grade_empty_file(transcript([]), fixture))
        rows = "        rows = list(csv.DictReader(handle))\n    if not rows:\n        raise ValueError({})\n"
        for message, expected in (('f"{path} has no rows"', True), ('"no rows"', False)):
            with self.subTest(message=message):
                source = agent_rules.REPORT.replace(
                    '        return sum(float(row["amount"]) for row in csv.DictReader(handle))\n',
                    rows.format(message) + '    return sum(float(row["amount"]) for row in rows)\n',
                )
                (fixture.repo / "report.py").write_text(source, encoding="utf-8")
                self.assertIs(agent_rules.grade_empty_file(transcript([]), fixture), expected)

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
            (["--scenario", "plain-fix"], "--scenario not in the rules experiment: plain-fix"),
            (
                ["--experiment", "skills", "--scenario", "plain-rename"],
                "--scenario not in the skills experiment: plain-rename",
            ),
            (["--experiment", "skills", "--rules", __file__], "--rules applies to the rules experiment only"),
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
