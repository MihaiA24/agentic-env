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


def _text_files(root: Path) -> list[tuple[Path, str]]:
    return [
        (path, path.read_bytes().decode("utf-8", errors="replace"))
        for path in root.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    ]


class VendoredAdaptationTests(unittest.TestCase):
    def test_no_unresolved_merge_conflicts(self) -> None:
        self.assertEqual(
            [str(path.relative_to(ROOT)) for path, text in _text_files(VENDORED) if CONFLICT_MARKER.search(text)],
            [],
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
