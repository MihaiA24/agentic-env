"""Invariants of the vendored packs that an upstream merge or re-copy could break:
the local adaptations each pack's UPSTREAM.md records, and the baseline's copy of
the manifest pins."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from agentic_env.install_skills_mcps import SKILL_PACK_CONFIG_PATH, load_skill_manifest

ROOT = Path(__file__).resolve().parents[1]
VENDORED = ROOT / "agentic_env" / "vendored"
MATT = VENDORED / "mattpocock" / "skills"
PSTACK = VENDORED / "pstack" / "skills"
# Manual-only description plus body guard, added here; upstream ships neither.
# pstack: every package but `technical-writing` (DECISIONS §6, 2026-11-16).
GUARDED = [MATT / "retro", MATT / "wizard"] + [
    path for path in PSTACK.iterdir() if path.is_dir() and path.name != "technical-writing"
]
CONFLICT_MARKER = re.compile(r"^(<{7}|\|{7}|>{7})( |$)", re.MULTILINE)
# Lines that prove a local adaptation each UPSTREAM.md records, by path under
# VENDORED: native loading lines (OMP and Hermes halves), gates on effects
# (commits, pushes, PRs, tracker writes), CONTEXT.md names and tracker
# references. Local wording only.
LOAD_GRILLING = "(OMP: `read skill://grilling` and `read skill://domain-modeling`; Hermes: `skill_view` for each)"
LOAD_CODEBASE_DESIGN = "(OMP: `read skill://codebase-design`; Hermes: `skill_view codebase-design`)"
KEPT: dict[str, tuple[str, ...]] = {
    "mattpocock/skills/code-review/SKILL.md": (
        "Read-only brief: report findings, change nothing.",
        "If a dispatch fails (an error, a quota or rate limit, a timeout, or an axis that returns no report), stop.",
        "If they didn't name one, take the base branch of the branch's open PR/MR",
        "the review runs without a spec",
        "(d) defects, whether or not the spec mentions them",
        (
            "Fetch them by the workflow in `docs/agents/issue-tracker.md` if the repo documents one;"
            " otherwise ask the user how issues are tracked here."
        ),
    ),
    "mattpocock/skills/codebase-design/DESIGN-IT-TWICE.md": ("CONTEXT.md",),
    "mattpocock/skills/diagnosing-bugs/SKILL.md": ("CONTEXT.md",),
    "mattpocock/skills/domain-modeling/CONTEXT-FORMAT.md": ("CONTEXT.md",),
    "mattpocock/skills/domain-modeling/SKILL.md": ("CONTEXT.md", "CONTEXT-FORMAT.md", "CONTEXT-MAP.md"),
    "mattpocock/skills/grill-with-docs/SKILL.md": (LOAD_GRILLING,),
    "mattpocock/skills/improve-codebase-architecture/SKILL.md": (
        LOAD_CODEBASE_DESIGN,
        LOAD_GRILLING,
        "This skill surveys and reports; it never refactors.",
        "CONTEXT.md",
    ),
    "mattpocock/skills/pr/SKILL.md": (
        "Pushing, opening or editing a PR is a separate effect: do it only when the user authorises it.",
        "CONTEXT.md",
    ),
    "mattpocock/skills/prototype/LOGIC.md": ("once the user agrees to that branch",),
    "mattpocock/skills/prototype/SKILL.md": (
        "Creating branches, committing and writing to the tracker are effects the user authorises",
    ),
    "mattpocock/skills/prototype/UI.md": ("create that branch only once the user agrees",),
    "mattpocock/skills/research/SKILL.md": ("Save a single Markdown note only when the user requests a file",),
    "mattpocock/skills/resolving-merge-conflicts/SKILL.md": (
        "If the user asks to abort",
        "Only when the user asked for the merge/rebase to be finished",
        "Never push.",
    ),
    "mattpocock/skills/retro/SKILL.md": (
        "(OMP: `read skill://writing-for-agents`; Hermes: `skill_view writing-for-agents`)",
        "A retro reports; it lands nothing.",
        "Read a named past session with `archive.transcript(<id>)`",
    ),
    "mattpocock/skills/tdd/SKILL.md": (
        LOAD_CODEBASE_DESIGN,
        "Use when the user asks for test-first work by name",
        "CONTEXT.md",
    ),
    "mattpocock/skills/to-spec/SKILL.md": (
        "Publish it to the project issue tracker once they approve",
        "Publication is a separate effect from writing: never publish an unapproved spec.",
        (
            "`docs/agents/issue-tracker.md` records where this repo tracks work and how to write to it."
            " If it is missing, ask the user where the spec should be published"
        ),
    ),
    "mattpocock/skills/to-tickets/SKILL.md": (
        "Iterate until the user approves the breakdown",
        (
            "`docs/agents/issue-tracker.md` records where this repo tracks work and how to write to it."
            " If it is missing, ask the user where tickets should go"
        ),
        "**How** depends on the tracker `docs/agents/issue-tracker.md` configures",
        (
            "make each ticket its sub-issue with the operation `docs/agents/issue-tracker.md` names;"
            " if it names none, the **Parent** section alone carries the link."
        ),
    ),
    "mattpocock/skills/wayfinder/SKILL.md": (
        LOAD_GRILLING,
        "(OMP: `read skill://prototype`; Hermes: `skill_view prototype`)",
        "(OMP: `read skill://research`; Hermes: `skill_view research`)",
        "write nothing to the tracker until they approve",
        "Wait for explicit authorization to assign it; naming a ticket is not approval to write.",
        "write nothing until they approve",
        "create them only once they approve",
        "only when the user has authorised it",
        "Never open a PR for it",
        (
            "`docs/agents/issue-tracker.md` records where this repo tracks work and how to read and write it."
            ' Consult its "Wayfinding operations" section for how _this_ repo expresses them.'
        ),
    ),
    "mattpocock/skills/wizard/SKILL.md": ("Committing it to the repo is a separate act the user asks for",),
    "pstack/skills/benchmark-checklist/SKILL.md": (
        "(OMP: `read skill://pr`; Hermes: `skill_view pr`)",
        "Don't stop a process you didn't start unless the user says to.",
    ),
    "pstack/skills/blast-radius/SKILL.md": (
        "resolve by name through `skill://<name>`",
        "`skill_view` to load a sibling skill",
        "Out of scope without a separate, explicit authorization",
    ),
    "pstack/skills/correct/SKILL.md": (
        "When the user names a mistake, that class is the whole scope.",
        "This pass is read-only",
        "commit it only when the user approves",
        "show the table you would add, and add it only when the user agrees",
    ),
    "pstack/skills/create-verification-skill/SKILL.md": (
        "The CLI redacts passwords, tokens and keys before it prints a result or writes an artifact.",
        "Run state and evidence live where git and the repo's linter, formatter and type checker do not read them",
        "directly as a file, because `skill_view` refuses an untrusted path",
    ),
    "pstack/skills/create-verification-skill/references/feature-map-example/README.md": (
        "drive it at the URL that `control-notes doctor` reports",
        "writes each `artifacts/` path inside the evidence directory that `control-notes doctor` reports",
    ),
    "pstack/skills/how/SKILL.md": ("`how` is read-only by purpose.",),
    "pstack/skills/maintain-verification-skill/SKILL.md": (
        "A feature-map recipe is not a check",
        "Leave each check's input, assertion, limit and expected result as they are",
        "Before the first command that can run app code, read the verifier's launch path.",
        "Creating a branch, committing, pushing and opening a PR are four separate effects",
        "With any outcome, name the open check mismatches and product regressions beside it.",
    ),
    "pstack/skills/recall/SKILL.md": ("Read each matching session with `archive.transcript(<id>)`",),
    "pstack/skills/review-loop/SKILL.md": (
        "(`skill://code-review/scripts/review_snapshot.py` in OMP, `skill_view` in Hermes)",
        "Apart from a late joiner, all reviewers in a round get the same bytes.",
        "The runner refuses an existing `--output` directory, so give each retry a new one.",
        "Fewer than two blocks the round, even when every call exits 0.",
        "Commit per round, push, or edit a PR description only when the request names that step.",
        "stop and ask the user before another fix or round",
    ),
    "pstack/skills/show-me-your-work/SKILL.md": (
        "(`skill://show-me-your-work/scripts/log.sh` in OMP, the path `skill_view` reports in Hermes)",
        "(`skill://review-loop/scripts/run_reviewers.py`)",
        "Hermes runs the same runner",
        "The runner refuses an existing `--output` directory, so give each later call a new one",
        "only with the user's go-ahead for that commit",
    ),
    "pstack/skills/technical-writing/SKILL.md": ("The `pr` skill decides what it contains.",),
    "pstack/skills/teach/SKILL.md": (
        "(`skill://how` and `skill://why` in OMP, `skill_view` in Hermes)",
        "it edits no code and writes no lesson files",
    ),
    "pstack/skills/unslop/SKILL.md": ("Make one pass over the finished draft",),
    "pstack/skills/why/SKILL.md": ("`why` is read-only.",),
}


def _text_files(root: Path) -> list[tuple[Path, str]]:
    return [
        (path, path.read_bytes().decode("utf-8", errors="replace"))
        for path in root.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    ]


class VendoredAdaptationTests(unittest.TestCase):
    def test_no_unresolved_merge_conflicts(self) -> None:
        self.assertEqual(
            [str(path.relative_to(ROOT)) for path, text in _text_files(VENDORED) if CONFLICT_MARKER.search(text)], []
        )

    def test_upstream_conventions_stay_translated(self) -> None:
        banned = [
            # Native loading lines replace the Claude Code `Skill` tool.
            (VENDORED, "Skill tool"),
            # The user's repos keep CONTEXT.md, not upstream's GLOSSARY.md.
            (MATT, "GLOSSARY"),
            # docs/agents/issue-tracker.md replaces the excluded setup skill.
            (MATT, "setup-matt-pocock-skills"),
        ]
        for root, phrase in banned:
            with self.subTest(phrase=phrase):
                self.assertEqual(
                    [str(path.relative_to(ROOT)) for path, text in _text_files(root) if phrase in text], []
                )

    def test_manual_only_skills_keep_metadata_description_and_body_guard(self) -> None:
        for package in GUARDED:
            with self.subTest(skill=package.name):
                _, frontmatter, body = (package / "SKILL.md").read_text(encoding="utf-8").split("---", 2)
                self.assertRegex(frontmatter, r"(?m)^disable-model-invocation:\s*true\s*$")
                self.assertRegex(frontmatter, r"(?m)^description:\s*[\"']?Manual only:")
                self.assertRegex(body, r"(?mi)^\**Manual (only|skill|invocation only)\b[^\n]*\bstop\b")

    def test_code_review_keeps_its_snapshot_helper_and_standards(self) -> None:
        package = MATT / "code-review"
        self.assertIn("scripts/review_snapshot.py", (package / "SKILL.md").read_text(encoding="utf-8"))
        self.assertTrue((package / "scripts" / "review_snapshot.py").is_file())
        self.assertTrue((package / "STANDARDS.md").is_file())

    def test_recorded_adaptations_keep_their_lines(self) -> None:
        for relative, phrases in KEPT.items():
            with self.subTest(file=relative):
                path = VENDORED / relative
                self.assertTrue(path.is_file(), "file gone")
                text = path.read_text(encoding="utf-8")
                self.assertEqual([phrase for phrase in phrases if phrase not in text], [])

    def test_baseline_records_the_manifest_pins(self) -> None:
        """The manifest holds each pin; a bump without a re-recorded baseline fails here."""
        manifest = load_skill_manifest(SKILL_PACK_CONFIG_PATH)
        assert manifest is not None
        baseline = json.loads(SKILL_PACK_CONFIG_PATH.with_name("skill-fingerprints.json").read_text(encoding="utf-8"))
        for name, pack in manifest.packs.items():
            with self.subTest(pack=name):
                pin = f"{pack.upstream.repo}@{pack.upstream.ref}" if pack.upstream else None
                self.assertEqual(baseline["packs"][name]["upstream"], pin)


if __name__ == "__main__":
    unittest.main()
