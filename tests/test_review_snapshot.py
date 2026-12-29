from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "agentic_env/vendored/mattpocock/skills/code-review/scripts/review_snapshot.py"
)


class ReviewSnapshotTests(unittest.TestCase):
    def test_frozen_wip_includes_selected_changes_without_staging_user_work(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()

            def git(*args: str) -> bytes:
                return subprocess.check_output(
                    [
                        "git",
                        "-C",
                        str(repo),
                        "-c",
                        "user.name=Snapshot Test",
                        "-c",
                        "user.email=snapshot@example.invalid",
                        "-c",
                        "commit.gpgsign=false",
                        "-c",
                        "core.hooksPath=/dev/null",
                        *args,
                    ],
                    stderr=subprocess.PIPE,
                )

            def snapshot(destination: Path, *args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, str(SCRIPT), *args, "--output", str(destination)],
                    cwd=repo,
                    capture_output=True,
                    text=True,
                    check=False,
                )

            git("init", "-q")
            for name in ("tracked.txt", "deleted.txt", "unrelated.txt"):
                (repo / name).write_text("original\n")
            (repo / ".gitignore").write_text("ignored.txt\n")
            (repo / ".gitattributes").write_text("tracked.txt export-ignore\n")
            git("add", ".")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD").decode().strip()
            (repo / "committed.txt").write_text("committed change\n")
            git("add", "committed.txt")
            git("commit", "-qm", "intended committed change")
            (repo / "staged.txt").write_text("staged change\n")
            git("add", "staged.txt")
            (repo / "tracked.txt").write_text("unstaged change\n")
            (repo / "deleted.txt").unlink()
            (repo / "untracked.txt").write_text("new change\n")
            (repo / "ignored.txt").write_text("private ignored content\n")
            (repo / "unrelated.txt").write_text("unrelated user work\n")
            before = git("status", "--porcelain=v1", "-z")
            index = (repo / ".git/index").read_bytes()
            output = root / "wip"
            selected = ("committed.txt", "staged.txt", "tracked.txt", "deleted.txt", "untracked.txt")
            args = ["--base", base, "--mode", "wip"]
            for path in selected:
                args.extend(["--path", path])
            result = snapshot(output, *args)
            self.assertEqual(result.returncode, 0, result.stderr)
            patch = (output / "diff.patch").read_text()
            for path in selected:
                self.assertIn(path, patch)
            self.assertNotIn("unrelated.txt", patch)
            self.assertEqual((output / "tree/unrelated.txt").read_text(), "original\n")
            self.assertEqual((output / "tree/tracked.txt").read_text(), "unstaged change\n")
            self.assertFalse((output / "tree/deleted.txt").exists())
            self.assertFalse((output / "tree/ignored.txt").exists())
            self.assertEqual(git("status", "--porcelain=v1", "-z"), before)
            self.assertEqual((repo / ".git/index").read_bytes(), index)
            (repo / "tracked.txt").write_text("later edit\n")
            self.assertEqual((output / "tree/tracked.txt").read_text(), "unstaged change\n")
            manifest = json.loads(result.stdout)
            self.assertEqual(manifest["scope"], list(selected))
            checked = subprocess.run(
                [sys.executable, str(SCRIPT), "--verify", str(output)], capture_output=True, check=False
            )
            self.assertEqual(checked.returncode, 0, checked.stderr)
            (output / "tree/tracked.txt").write_text("tampered snapshot\n")
            checked = subprocess.run(
                [sys.executable, str(SCRIPT), "--verify", str(output)], capture_output=True, check=False
            )
            self.assertNotEqual(checked.returncode, 0)
            ref_output = root / "refs"
            result = snapshot(ref_output, "--base", base, "--mode", "refs")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("committed.txt", (ref_output / "diff.patch").read_text())
            self.assertNotIn("staged.txt", (ref_output / "diff.patch").read_text())
            self.assertEqual((ref_output / "tree/tracked.txt").read_text(), "original\n")
            result = snapshot(root / "unscoped", "--base", base)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((root / "unscoped").exists())
            result = snapshot(root / "escape", "--base", base, "--path", "../outside")
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((root / "escape").exists())


class ReviewRecordTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        for key, value in (
            ("user.name", "Snapshot Test"),
            ("user.email", "snapshot@example.invalid"),
            ("commit.gpgsign", "false"),
            ("core.hooksPath", "/dev/null"),
        ):
            self.git("config", key, value)
        for name in ("src/edited.txt", "src/removed.txt", "src/kept.txt", "unrelated.txt"):
            path = self.repo / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(f"original {name}\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        (self.repo / "src/edited.txt").write_text("edited\n")
        (self.repo / "src/removed.txt").unlink()
        (self.repo / "src/new file.txt").write_text("new\n")
        self.entries = ["M src/edited.txt", "A src/new file.txt", "D src/removed.txt"]

    def git(self, *args: str) -> str:
        return subprocess.check_output(["git", "-C", str(self.repo), *args], stderr=subprocess.PIPE, text=True).strip()

    def run_helper(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args], cwd=cwd or self.repo, capture_output=True, text=True, check=False
        )

    def freeze(self, name: str, *args: str, reviewers: tuple[str, ...] = ("standards", "spec")) -> dict[str, Any]:
        if not args:
            args = ("--mode", "wip", "--path", "src")
        names = [arg for reviewer in reviewers for arg in ("--reviewer", reviewer)]
        result = self.run_helper("--base", self.base, *args, *names, "--output", str(self.root / name))
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest: dict[str, Any] = json.loads(result.stdout)
        return manifest

    def report(self, name: str, candidate: str, reviewed: object, skipped: object = None) -> str:
        path = self.root / f"{name}.md"
        skipped = {} if skipped is None else skipped
        claim = json.dumps({"candidate": candidate, "reviewed": reviewed, "skipped": skipped}, indent=1)
        path.write_text(f"# {name}\n\nNo findings.\n\n**COVERAGE:**\n```json\n{claim}\n```\n")
        return str(path)

    def check(self, snapshot: str, *args: str) -> tuple[int, dict[str, Any]]:
        # The record names its own checkout, so the caller's directory must not matter.
        result = self.run_helper("--check", str(self.root / snapshot), *args, cwd=self.root)
        self.assertIn(result.returncode, (0, 3), result.stderr)
        record: dict[str, Any] = json.loads(result.stdout)
        self.assertEqual(record["complete"], result.returncode == 0)
        return result.returncode, record

    def test_record_outlives_unrelated_work_and_the_commit_but_not_an_edit_in_scope(self) -> None:
        manifest = self.freeze("wip")
        self.assertEqual(sorted(manifest["changes"]), sorted(self.entries))
        skipped = {"A src/new file.txt": "generated fixture"}
        standards = self.report("standards", manifest["candidate"], self.entries)
        spec = self.report("spec", manifest["candidate"], [self.entries[0], self.entries[2]], skipped)
        reports = ("--report", f"standards={standards}", "--report", f"spec={spec}")

        code, record = self.check("wip", *reports)
        self.assertEqual(code, 0, record)
        self.assertEqual((record["candidate"], record["base"]), (manifest["candidate"], self.base))
        self.assertEqual(sorted(record["reviewers"]["standards"]["reviewed"]), sorted(self.entries))
        self.assertEqual(record["reviewers"]["spec"]["skipped"], skipped)

        (self.repo / "unrelated.txt").write_text("someone else's edit\n")
        self.git("add", ".")
        self.git("commit", "-qm", "reviewed change and unrelated work")
        code, record = self.check("wip", *reports)
        self.assertEqual(code, 0, record)

        (self.repo / "src/edited.txt").write_text("edited after the review\n")
        (self.repo / "src/late.txt").write_text("added after the review\n")
        (self.repo / "src/removed.txt").write_text("restored after the review\n")
        code, record = self.check("wip", *reports)
        self.assertEqual(code, 3)
        self.assertEqual(
            record["stale"], ["A src/late.txt", "D src/removed.txt", "M src/edited.txt", "M src/removed.txt"]
        )
        self.assertEqual([r["missing"] + r["problems"] for r in record["reviewers"].values()], [[], []])
        # Stale evidence is not a damaged snapshot, and a damaged snapshot yields no record.
        self.assertEqual(self.run_helper("--verify", str(self.root / "wip")).returncode, 0)
        (self.root / "wip/diff.patch").write_text("tampered\n")
        result = self.run_helper("--check", str(self.root / "wip"), *reports)
        self.assertEqual((result.returncode, result.stdout), (1, ""))

    def test_reports_that_do_not_cover_the_candidate_are_not_complete(self) -> None:
        candidate = self.freeze("wip")["candidate"]
        good = self.report("standards", candidate, self.entries)
        first, *rest = self.entries
        cases = {
            "missing deletion": self.report("missing", candidate, self.entries[:2]),
            "duplicate": self.report("duplicate", candidate, [*self.entries, first]),
            "reviewed and skipped": self.report("both", candidate, self.entries, {first: "too large"}),
            "foreign path": self.report("foreign", candidate, [*self.entries, "M unrelated.txt"]),
            "wrong status": self.report("status", candidate, ["A src/edited.txt", *rest]),
            "blank skip reason": self.report("blank", candidate, rest, {first: " "}),
            "null skip reason": self.report("null", candidate, rest, {first: None}),
            "nothing reviewed": self.report("nothing", candidate, [], dict.fromkeys(self.entries, "no time")),
            "another candidate": self.report("candidate", "0" * 16, self.entries),
            "reviewed is an object": self.report("object", candidate, dict.fromkeys(self.entries, "read")),
            "skipped is a list": self.report("list", candidate, self.entries, []),
            "the other reviewer's report": good,
            "failed dispatch": str(self.root / "never-written.md"),
        }
        cut_short = self.root / "cut.md"
        cut_short.write_text(Path(cases["duplicate"]).read_text()[:-60])
        cases["cut short"] = str(cut_short)
        repeated_skip = self.root / "repeated.md"
        skip = json.dumps(first)
        repeated_skip.write_text(
            f'COVERAGE: {{"candidate": "{candidate}", "reviewed": {json.dumps(rest)}, '
            f'"skipped": {{{skip}: "too large", {skip}: "generated"}}}}\n'
        )
        cases["skipped twice"] = str(repeated_skip)
        # A bad report counts for nothing, so `missing` is what its replacement has to cover.
        gaps = {"missing deletion": self.entries[2:], "nothing reviewed": []}
        for case, report in cases.items():
            with self.subTest(case=case):
                code, record = self.check("wip", "--report", f"standards={good}", "--report", f"spec={report}")
                self.assertEqual(code, 3)
                spec = record["reviewers"]["spec"]
                self.assertEqual(sorted(spec["missing"]), sorted(gaps.get(case, self.entries)))
                self.assertEqual(bool(spec["problems"]), case != "missing deletion")
                self.assertEqual(record["reviewers"]["standards"]["problems"], [])
                self.assertEqual(record["stale"], [])
        with self.subTest(case="reviewer left out"):
            code, record = self.check("wip", "--report", f"standards={good}")
            self.assertEqual(code, 3)
            self.assertEqual(record["reviewers"]["spec"]["missing"], record["reviewers"]["standards"]["reviewed"])
        with self.subTest(case="split over two reports"):
            parts = [self.report(f"part-{i}", candidate, part) for i, part in enumerate((self.entries[:1], rest))]
            args = [arg for part in parts for arg in ("--report", f"spec={part}")]
            code, record = self.check("wip", "--report", f"standards={good}", *args)
            self.assertEqual(code, 0, record)
        with self.subTest(case="skipped in one part and reviewed in the other"):
            skipping = self.report("skipping", candidate, rest, {first: "too large"})
            for order in ((skipping, parts[0]), (parts[0], skipping)):
                args = [arg for part in order for arg in ("--report", f"spec={part}")]
                code, record = self.check("wip", "--report", f"standards={good}", *args)
                self.assertEqual(code, 3)
                self.assertIn("listed twice", record["reviewers"]["spec"]["problems"][0])
        with self.subTest(case="two reviewers answer in the same words"):
            twin = self.root / "twin.md"
            twin.write_bytes(Path(good).read_bytes())
            code, record = self.check("wip", "--report", f"standards={good}", "--report", f"spec={twin}")
            self.assertEqual(code, 0, record)
        with self.subTest(case="unexpected reviewer"):
            result = self.run_helper("--check", str(self.root / "wip"), "--report", f"other={good}")
            self.assertEqual((result.returncode, result.stdout), (1, ""))

    def test_rereview_needs_only_what_changed_since_the_earlier_reports(self) -> None:
        first = self.freeze("first")
        earlier = []
        for name in ("standards", "spec"):
            earlier += ["--report", f"{name}={self.report(name, first['candidate'], self.entries)}"]

        self.assertEqual(self.freeze("unchanged")["candidate"], first["candidate"])
        self.assertEqual(self.check("unchanged", *earlier)[0], 0)

        (self.repo / "src/edited.txt").write_text("fixed\n")
        (self.repo / "src/kept.txt").write_text("fixed too\n")
        second = self.freeze("second")
        self.assertEqual(self.check("second", *earlier)[0], 3)
        code, record = self.check("second", "--prior", str(self.root / "first"), *earlier)
        self.assertEqual(code, 3)
        fixed = ["M src/edited.txt", "M src/kept.txt"]
        for reviewer in record["reviewers"].values():
            self.assertEqual((reviewer["missing"], reviewer["problems"]), (fixed, []))

        later = []
        for name in ("standards", "spec"):
            later += ["--report", f"{name}={self.report(f'{name}-2', second['candidate'], fixed)}"]
        code, record = self.check("second", "--prior", str(self.root / "first"), *earlier, *later)
        self.assertEqual(code, 0, record)

        # Undoing one change leaves no entry to review, but nobody saw the rest without it.
        (self.repo / "src/new file.txt").unlink()
        third = self.freeze("third")
        priors = ("--prior", str(self.root / "first"), "--prior", str(self.root / "second"))
        code, record = self.check("third", *priors, *earlier, *later)
        self.assertEqual(code, 3)
        for reviewer in record["reviewers"].values():
            self.assertEqual((reviewer["missing"], reviewer["problems"]), ([], ["no report on this exact candidate"]))
        last = []
        for name in ("standards", "spec"):
            last += ["--report", f"{name}={self.report(f'{name}-3', third['candidate'], [])}"]
        code, record = self.check("third", *priors, *earlier, *later, *last)
        self.assertEqual(code, 0, record)

    def test_earlier_reports_do_not_carry_to_another_scope_base_or_reviewer(self) -> None:
        candidate = self.freeze("first")["candidate"]
        reports = {name: self.report(name, candidate, self.entries) for name in ("standards", "spec")}
        earlier = ["--prior", str(self.root / "first")]
        for name, path in reports.items():
            earlier += ["--report", f"{name}={path}"]

        self.freeze("wider", "--mode", "wip", "--path", "src", "--path", "unrelated.txt")
        code, record = self.check("wider", *earlier)
        self.assertEqual(code, 3)
        for reviewer in record["reviewers"].values():
            self.assertEqual((reviewer["missing"], reviewer["problems"]), ([], ["no report on this exact candidate"]))

        (self.repo / "src/kept.txt").write_text("fixed\n")
        self.freeze("joined", reviewers=("standards", "late"))
        relabelled = ("--report", f"standards={reports['standards']}", "--report", f"late={reports['spec']}")
        code, record = self.check("joined", "--prior", str(self.root / "first"), *relabelled)
        self.assertEqual(code, 3)
        self.assertEqual(record["reviewers"]["standards"]["missing"], ["M src/kept.txt"])
        self.assertEqual(len(record["reviewers"]["late"]["missing"]), 4)
        self.assertIn("expects late", record["reviewers"]["late"]["problems"][0])

        self.git("checkout", "-q", "src/kept.txt")
        (self.repo / "unrelated.txt").write_text("the base moved\n")
        self.git("commit", "-qm", "new base", "unrelated.txt")
        self.base = self.git("rev-parse", "HEAD")
        self.freeze("rebased")
        code, record = self.check("rebased", *earlier)
        self.assertEqual(code, 3)
        for reviewer in record["reviewers"].values():
            self.assertEqual(sorted(reviewer["missing"]), sorted(self.entries))

    def test_refs_record_is_stale_only_when_the_ref_moves_the_scoped_content(self) -> None:
        self.git("checkout", "-qb", "feature")
        self.git("add", "src")
        self.git("commit", "-qm", "feature")
        manifest = self.freeze("refs", "--mode", "refs", "--head", "feature", "--path", "src")
        reports = []
        for name in ("standards", "spec"):
            reports += ["--report", f"{name}={self.report(name, manifest['candidate'], self.entries)}"]
        (self.repo / "unrelated.txt").write_text("unrelated\n")
        self.git("commit", "-qam", "unrelated commit")
        self.git("checkout", "-q", "main")
        self.assertEqual(self.check("refs", *reports)[0], 0)

        self.git("checkout", "-q", "feature")
        (self.repo / "src/edited.txt").write_text("edited again\n")
        self.git("commit", "-qam", "late commit")
        self.git("checkout", "-q", "main")
        code, record = self.check("refs", *reports)
        self.assertEqual((code, record["stale"]), (3, ["M src/edited.txt"]))

    def test_a_snapshot_without_reviewers_or_changes_cannot_pass(self) -> None:
        scope = ("--base", self.base, "--mode", "wip", "--path")
        for name, args in (("anonymous", (*scope, "src")), ("empty", (*scope, "unrelated.txt", "--reviewer", "spec"))):
            with self.subTest(snapshot=name):
                output = str(self.root / name)
                self.assertEqual(self.run_helper(*args, "--output", output).returncode, 0)
                self.assertEqual(self.run_helper("--check", output).returncode, 1)

    def test_a_malformed_manifest_is_refused_without_a_traceback(self) -> None:
        manifest = self.freeze("wip")
        cases = {
            "not JSON": "{",
            "not an object": "[]",
            "older helper": json.dumps({key: value for key, value in manifest.items() if key != "candidate"}),
            "reviewers is a string": json.dumps({**manifest, "reviewers": "spec"}),
            "scope holds a null": json.dumps({**manifest, "scope": [None]}),
            "changes is a list": json.dumps({**manifest, "changes": self.entries}),
            "files is a list": json.dumps({**manifest, "files": list(manifest["files"])}),
            "unknown mode": json.dumps({**manifest, "mode": "other"}),
        }
        for case, text in cases.items():
            (self.root / "wip/manifest.json").write_text(text)
            for flag in ("--verify", "--check"):
                with self.subTest(case=case, flag=flag):
                    result = self.run_helper(flag, str(self.root / "wip"))
                    self.assertEqual((result.returncode, result.stdout), (1, ""))
                    self.assertTrue(result.stderr.startswith("Snapshot failed: "), result.stderr)
