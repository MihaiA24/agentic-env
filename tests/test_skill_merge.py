from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentic_env import skill_merge

PINNED, LATEST = "a" * 40, "b" * 40
BODY = "".join(f"line {n}\n" for n in range(1, 9))


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_text(content, encoding="utf-8")


class MergeTests(unittest.TestCase):
    """Real `git merge-file` on package trees; only the remote lookup and download are replaced."""

    def _run(
        self,
        root: Path,
        pinned: dict[str, str],
        latest: dict[str, str],
        local: dict[str, str],
        source: str = "./vendored",
    ) -> int:
        _write(root / "pinned" / "skills", pinned)
        _write(root / "latest" / "skills", latest)
        _write(root / "vendored", local)
        config = root / "packs.json"
        config.write_text(
            json.dumps(
                {
                    "packs": [
                        {
                            "name": "pack",
                            "source": source,
                            "label": "pack",
                            "upstream": {"repo": "owner/repo", "ref": PINNED, "path": "skills"},
                            "skills": [
                                {"name": "alpha", "renames": {"GLOSSARY-FORMAT.md": "CONTEXT-FORMAT.md"}},
                                "local-only",
                            ],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        trees = {PINNED: root / "pinned", LATEST: root / "latest"}
        with (
            patch.object(skill_merge, "latest_ref", return_value=LATEST),
            patch.object(skill_merge, "fetch_tree", side_effect=lambda repo, ref, **_kwargs: trees[ref]),
        ):
            return skill_merge.main(["--skill-config", str(config), "--pack", "pack"])

    def test_clean_merge_keeps_local_lines_and_takes_upstream_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            code = self._run(
                root,
                pinned={"alpha/SKILL.md": BODY, "alpha/GLOSSARY-FORMAT.md": "term\n", "alpha/old.md": "gone\n"},
                latest={
                    "alpha/SKILL.md": BODY.replace("line 7", "line 7 upstream"),
                    "alpha/GLOSSARY-FORMAT.md": "term, bolded\n",
                    "alpha/references/new.md": "new\n",
                },
                local={
                    "alpha/SKILL.md": BODY.replace("line 2", "line 2 local"),
                    "alpha/CONTEXT-FORMAT.md": "term\n",
                    "alpha/old.md": "gone\n",
                    "local-only/SKILL.md": "ours\n",
                },
            )
            alpha = root / "vendored" / "alpha"
            self.assertEqual(code, 0)
            self.assertEqual(
                (alpha / "SKILL.md").read_text(encoding="utf-8"),
                BODY.replace("line 2", "line 2 local").replace("line 7", "line 7 upstream"),
            )
            self.assertEqual((alpha / "CONTEXT-FORMAT.md").read_text(encoding="utf-8"), "term, bolded\n")
            self.assertFalse((alpha / "GLOSSARY-FORMAT.md").exists())
            self.assertEqual((alpha / "references" / "new.md").read_text(encoding="utf-8"), "new\n")
            self.assertFalse((alpha / "old.md").exists())
            self.assertEqual((root / "vendored" / "local-only" / "SKILL.md").read_text(encoding="utf-8"), "ours\n")

    def test_clashes_leave_markers_and_fail(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            code = self._run(
                root,
                pinned={"alpha/SKILL.md": BODY, "alpha/kept.md": "base\n"},
                latest={"alpha/SKILL.md": BODY.replace("line 4", "line 4 upstream")},
                local={"alpha/SKILL.md": BODY.replace("line 4", "line 4 local"), "alpha/kept.md": "adapted\n"},
            )
            alpha = root / "vendored" / "alpha"
            self.assertEqual(code, 1)
            merged = (alpha / "SKILL.md").read_text(encoding="utf-8")
            for marker in (
                "<<<<<<< local",
                "line 4 local",
                "||||||| owner/repo@",
                "line 4 upstream",
                ">>>>>>> owner/repo@",
            ):
                self.assertIn(marker, merged)
            # Deleted upstream but adapted here: kept for a human to decide.
            self.assertEqual((alpha / "kept.md").read_text(encoding="utf-8"), "adapted\n")

    def test_symlinks_and_file_directory_clashes_are_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            outside = root / "outside.md"
            outside.write_text("base\n", encoding="utf-8")
            (root / "vendored" / "alpha").mkdir(parents=True)
            (root / "vendored" / "alpha" / "linked.md").symlink_to(outside)
            code = self._run(
                root,
                pinned={"alpha/SKILL.md": BODY, "alpha/linked.md": "base\n"},
                latest={"alpha/SKILL.md": BODY, "alpha/linked.md": "upstream\n", "alpha/refs": "now a file\n"},
                local={"alpha/SKILL.md": BODY, "alpha/refs/x.md": "ours\n"},
            )
            self.assertEqual(code, 1)
            self.assertEqual(outside.read_text(encoding="utf-8"), "base\n")
            refs = root / "vendored" / "alpha" / "refs"
            self.assertEqual([path.name for path in refs.iterdir()], ["x.md"])
            self.assertEqual((refs / "x.md").read_text(encoding="utf-8"), "ours\n")

    def test_symlinked_package_root_is_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            _write(root / "elsewhere", {"SKILL.md": BODY})
            (root / "vendored").mkdir()
            (root / "vendored" / "alpha").symlink_to(root / "elsewhere")
            code = self._run(
                root,
                pinned={"alpha/SKILL.md": BODY},
                latest={"alpha/SKILL.md": BODY.replace("line 7", "line 7 upstream")},
                local={},
            )
            self.assertEqual(code, 1)
            self.assertEqual((root / "elsewhere" / "SKILL.md").read_text(encoding="utf-8"), BODY)

    def test_symlinked_pack_folder_is_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "elsewhere").mkdir()
            (root / "vendored").symlink_to(root / "elsewhere")
            code = self._run(
                root,
                pinned={"alpha/SKILL.md": BODY},
                latest={"alpha/SKILL.md": BODY.replace("line 7", "line 7 upstream")},
                local={"alpha/SKILL.md": BODY},
            )
            self.assertEqual(code, 1)
            self.assertEqual((root / "elsewhere" / "alpha" / "SKILL.md").read_text(encoding="utf-8"), BODY)

    def test_pack_folder_outside_the_manifest_folder_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            outside = Path(temp_dir) / "outside" / "alpha" / "SKILL.md"
            _write(outside.parents[1], {"alpha/SKILL.md": BODY})
            for source in ("./../outside", f"./{outside.parents[1].resolve()}"):
                with self.subTest(source=source):
                    code = self._run(
                        Path(temp_dir) / "repo",
                        pinned={"alpha/SKILL.md": BODY},
                        latest={"alpha/SKILL.md": BODY.replace("line 7", "line 7 upstream")},
                        local={"alpha/SKILL.md": BODY},
                        source=source,
                    )
                    self.assertEqual(code, 1)
                    self.assertEqual(outside.read_text(encoding="utf-8"), BODY)

    def test_upstream_package_reached_through_a_symlink_is_left_alone(self) -> None:
        changed = BODY.replace("line 7", "line 7 upstream")
        # Files under `latest/`, then the symlink and its target.
        for files, link, target in (
            ({"skills/beta/SKILL.md": changed}, "skills/alpha", "beta"),
            ({"real/alpha/SKILL.md": changed}, "skills", "real"),
        ):
            with self.subTest(link=link), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                _write(root / "latest", files)
                (root / "latest" / link).symlink_to(target)
                code = self._run(root, pinned={"alpha/SKILL.md": BODY}, latest={}, local={"alpha/SKILL.md": BODY})
                self.assertEqual(code, 1)
                self.assertEqual((root / "vendored" / "alpha" / "SKILL.md").read_text(encoding="utf-8"), BODY)

    def test_skill_hidden_behind_a_folder_symlink_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for tree, body in (("pinned", BODY), ("latest", BODY.replace("line 7", "line 7 upstream"))):
                _write(root / tree / "shared", {"alpha/SKILL.md": body})
                (root / tree / "skills").mkdir()
                (root / tree / "skills" / "category").symlink_to("../shared")
            with patch.object(skill_merge, "warn") as warn:
                code = self._run(root, pinned={}, latest={}, local={"alpha/SKILL.md": BODY})
            self.assertEqual(code, 1)
            warn.assert_any_call("alpha: not found upstream, but a folder symlink there could hide it")

    def test_unchanged_upstream_symlink_still_leaves_the_package_alone(self) -> None:
        # Its target may have changed, and the merge cannot carry the link either way.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for tree in ("pinned", "latest"):
                (root / tree / "skills" / "alpha").mkdir(parents=True)
                (root / tree / "skills" / "alpha" / "link.md").symlink_to("SKILL.md")
            code = self._run(
                root,
                pinned={"alpha/SKILL.md": BODY},
                latest={"alpha/SKILL.md": BODY.replace("line 7", "line 7 upstream")},
                local={"alpha/SKILL.md": BODY},
            )
            self.assertEqual(code, 1)
            self.assertEqual((root / "vendored" / "alpha" / "SKILL.md").read_text(encoding="utf-8"), BODY)

    def test_package_missing_at_the_pin_is_left_alone(self) -> None:
        # A vendored package came from the pin, so its absence there means discovery missed it.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            code = self._run(
                root,
                pinned={"beta/SKILL.md": BODY},
                latest={"alpha/SKILL.md": BODY, "alpha/new.md": "new\n"},
                local={"alpha/SKILL.md": BODY},
            )
            self.assertEqual(code, 1)
            self.assertFalse((root / "vendored" / "alpha" / "new.md").exists())

    def test_upstream_symlink_changes_leave_the_package_alone(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            upstream = root / "latest" / "skills" / "alpha"
            upstream.mkdir(parents=True)
            (upstream / "refs").symlink_to("docs")  # a directory became a symlink
            (upstream / "link.md").symlink_to("SKILL.md")
            code = self._run(
                root,
                pinned={"alpha/SKILL.md": BODY, "alpha/refs/a.md": "a\n"},
                latest={"alpha/SKILL.md": BODY.replace("line 7", "line 7 upstream"), "alpha/docs/a.md": "a\n"},
                local={"alpha/SKILL.md": BODY, "alpha/refs/a.md": "a\n"},
            )
            self.assertEqual(code, 1)
            alpha = root / "vendored" / "alpha"
            self.assertEqual(
                sorted(p.relative_to(alpha).as_posix() for p in alpha.rglob("*")), ["SKILL.md", "refs", "refs/a.md"]
            )
            self.assertEqual((alpha / "SKILL.md").read_text(encoding="utf-8"), BODY)

    def test_upstream_executable_bit_change_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            script = root / "latest" / "skills" / "alpha" / "run.sh"
            script.parent.mkdir(parents=True)
            script.write_text("echo\n", encoding="utf-8")
            script.chmod(0o755)
            code = self._run(
                root,
                pinned={"alpha/SKILL.md": BODY, "alpha/run.sh": "echo\n"},
                latest={"alpha/SKILL.md": BODY, "alpha/run.sh": "echo\n"},
                local={"alpha/SKILL.md": BODY, "alpha/run.sh": "echo\n"},
            )
            self.assertEqual(code, 1)
            self.assertFalse((root / "vendored" / "alpha" / "run.sh").stat().st_mode & 0o111)


if __name__ == "__main__":
    unittest.main()
