#!/usr/bin/env python3
"""Freeze an explicitly scoped Git review without staging or committing user work, and
check that the reviewers' reports cover it.

Exit codes of --check: 0 every entry is accounted for (read, or skipped with a reason) and the
source still matches, which is not an approval; 3 a reviewer is incomplete or the source moved;
1 the check could not run or the snapshot itself changed.
"""
from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterator
import contextlib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile


def git(root: Path, *args: str, env: dict[str, str] | None = None, data: bytes | None = None) -> bytes:
    return subprocess.run(
        ["git", "-C", str(root), *args], input=data, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
    ).stdout


def commit(root: Path, ref: str) -> str:
    return git(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").decode().strip()


def relative_path(value: str) -> str:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or ".git" in path.parts or value.startswith(":"):
        raise ValueError(f"Expected a literal repository-relative path: {value!r}")
    return str(path)


def digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def candidate_id(manifest: dict) -> str:
    """Name the exact base, scope and diff, whatever else shares the checkout."""
    identity = [manifest["base"], sorted(set(manifest["scope"])), manifest["changes"]]
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:16]


MANIFEST_FIELDS = {"candidate": str, "mode": str, "root": str, "base": str, "head": str, "head_ref": str,
                   "scope": list, "reviewers": list, "changes": dict, "files": dict}


def verify(output: Path) -> dict:
    manifest = json.loads((output / "manifest.json").read_text())
    if (not isinstance(manifest, dict)
            or any(not isinstance(manifest.get(key), kind) for key, kind in MANIFEST_FIELDS.items())
            or any(not isinstance(item, str) for item in manifest["scope"] + manifest["reviewers"])
            or manifest["mode"] not in ("wip", "refs")):
        raise ValueError("manifest.json is malformed or from an older version of this helper; freeze again")
    expected = manifest["files"]
    actual = {p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()}
    if actual != set(expected) | {"manifest.json"}:
        raise ValueError("Snapshot file set changed")
    for name, sha in expected.items():
        path = output / relative_path(name)
        if path.is_symlink() or any(parent.is_symlink() for parent in path.parents if parent != output.parent):
            raise ValueError(f"Snapshot contains a filesystem symlink: {name}")
        if digest(path) != sha:
            raise ValueError(f"Snapshot content changed: {name}")
    if candidate_id(manifest) != manifest["candidate"]:
        raise ValueError("Snapshot manifest changed")
    return manifest


def working_files(root: Path, head: str, paths: list[str]) -> dict[str, tuple[str, bytes] | None]:
    # Include HEAD deletions, index additions and scoped untracked files; ignored
    # untracked files are deliberately excluded. Git pathspec magic is disabled.
    tracked = git(root, "--literal-pathspecs", "ls-tree", "-r", "--name-only", "-z", head, "--", *paths)
    current = git(root, "--literal-pathspecs", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *paths)
    names = sorted({os.fsdecode(p) for p in (tracked + current).split(b"\0") if p})
    files = {}
    for name in names:
        path = root / relative_path(name)
        parent = path.parent
        while parent != root:
            if parent.is_symlink():
                raise ValueError(f"Refusing to follow symlink parent: {name}")
            parent = parent.parent
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            files[name] = None
            continue
        if stat.S_ISLNK(mode):
            files[name] = ("120000", os.fsencode(os.readlink(path)))
        elif stat.S_ISREG(mode):
            files[name] = ("100755" if mode & 0o111 else "100644", path.read_bytes())
        else:
            raise ValueError(f"Cannot freeze non-file or submodule: {name}")
    return files


@contextlib.contextmanager
def scoped_tree(root: Path, mode: str, head: str, paths: list[str]) -> Iterator[tuple[str, dict[str, str]]]:
    """Yield the tree under review and the environment that can read its objects."""
    before = working_files(root, head, paths) if mode == "wip" else {}
    with tempfile.TemporaryDirectory(prefix="review-index-") as temporary:
        scratch = Path(temporary)
        objects = scratch / "objects"
        objects.mkdir()
        original_objects = Path(os.fsdecode(git(root, "rev-parse", "--git-path", "objects")).strip())
        if not original_objects.is_absolute():
            original_objects = root / original_objects
        # Temporary index AND object database: the real checkout is read-only.
        env = dict(os.environ, GIT_INDEX_FILE=str(scratch / "index"),
                   GIT_OBJECT_DIRECTORY=str(objects),
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=str(original_objects.resolve()))
        git(root, "read-tree", head, env=env)
        for name, entry in before.items():
            git(root, "update-index", "--force-remove", "--", name, env=env)
        for name, entry in before.items():
            if entry is not None:
                file_mode, content = entry
                blob = git(root, "hash-object", "--no-filters", "-w", "--stdin", env=env, data=content).decode().strip()
                git(root, "update-index", "--add", "--cacheinfo", file_mode, blob, name, env=env)
        tree = git(root, "write-tree", env=env).decode().strip()
        if mode == "wip" and (working_files(root, head, paths) != before or commit(root, "HEAD") != head):
            raise ValueError("Source changed during capture; freeze again after edits stop")
        yield tree, env


def changed_files(root: Path, base: str, tree: str, paths: list[str], env: dict[str, str]) -> dict[str, str]:
    """Map "<status> <path>" to the modes and blobs on both sides; a rename is a D and an A."""
    fields = git(root, "--literal-pathspecs", "diff-tree", "-r", "-z", "--no-renames", base, tree, "--", *paths, env=env).split(b"\0")
    changes = {}
    for metadata, name in zip(fields[::2], fields[1::2]):
        *sides, status = metadata.decode().lstrip(":").split()
        changes[f"{status} {os.fsdecode(name)}"] = " ".join(sides)
    return changes


def freeze(base: str, mode: str, head_ref: str, paths: list[str], reviewers: list[str], output: Path) -> dict:
    root = Path(os.fsdecode(git(Path.cwd(), "rev-parse", "--show-toplevel")).strip()).resolve()
    output = output.resolve()
    if output == root or root in output.parents:
        raise ValueError("Snapshot output must be outside the source checkout")
    if output.exists():
        raise ValueError("Snapshot output must not already exist")
    if mode == "wip" and not paths:
        raise ValueError("WIP requires explicit --path selections; do not include unrelated user work")
    paths = [relative_path(p) for p in paths]
    if len(set(reviewers)) != len(reviewers):
        raise ValueError("Give each expected reviewer a distinct name")
    base_commit = commit(root, base)
    head = commit(root, head_ref)
    if mode == "wip" and head_ref != "HEAD":
        raise ValueError("WIP overlays the current HEAD; use --mode refs for another head")
    output.mkdir(parents=True)
    try:
        with scoped_tree(root, mode, head, paths) as (tree, env):
            patch = git(root, "--literal-pathspecs", "diff", "--binary", "--no-ext-diff", "--no-textconv", base_commit, tree, "--", *paths, env=env)
            (output / "diff.patch").write_bytes(patch)
            (output / "commits.txt").write_bytes(git(root, "--literal-pathspecs", "log", "--format=%H %s", f"{base_commit}..{head}", "--", *paths))
            tree_dir = output / "tree"
            tree_dir.mkdir()
            symlinks = {}
            # Export blobs directly: git archive can apply export-ignore and
            # export-subst attributes, silently changing the code being reviewed.
            entries = git(root, "ls-tree", "-r", "-z", tree, env=env).split(b"\0")
            for entry in entries:
                if not entry:
                    continue
                metadata, raw_name = entry.split(b"\t", 1)
                file_mode, kind, object_id = metadata.decode().split()
                name = os.fsdecode(raw_name)
                if kind != "blob":
                    raise ValueError(f"Submodule context needs a separate explicit review: {name}")
                destination = tree_dir / relative_path(name)
                destination.parent.mkdir(parents=True, exist_ok=True)
                content = git(root, "cat-file", "blob", object_id, env=env)
                destination.write_bytes(content)
                if file_mode == "120000":
                    # Preserve link targets as text, never create links that
                    # could let a reviewer escape the frozen tree.
                    symlinks[name] = os.fsdecode(content)
            files = {p.relative_to(output).as_posix(): digest(p) for p in sorted(output.rglob("*")) if p.is_file()}
            manifest = {"mode": mode, "root": str(root), "base": base_commit, "head": head, "head_ref": head_ref,
                        "scope": paths, "reviewers": reviewers,
                        "changes": changed_files(root, base_commit, tree, paths, env),
                        "tree": tree, "symlinks_as_text": symlinks, "files": files}
            manifest = {"candidate": candidate_id(manifest), **manifest}
            (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        verify(output)
        return manifest
    except BaseException:
        shutil.rmtree(output)
        raise


def unique_keys(pairs: list[tuple[str, object]]) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate key in COVERAGE")
    return data


def coverage(report: Path) -> tuple[str, list[str], dict[str, str]]:
    """Read the reviewer's own closing COVERAGE object; a report cut short has none."""
    text = report.read_text(encoding="utf-8")
    markers = list(re.finditer(r"^\W*COVERAGE\b[^{]*(?=\{)", text, re.MULTILINE))
    if not markers:
        raise ValueError("no COVERAGE line")
    claim = json.JSONDecoder(object_pairs_hook=unique_keys).raw_decode(text, markers[-1].end())[0]
    reviewed, skipped = claim["reviewed"], claim.get("skipped", {})
    if not isinstance(reviewed, list) or not isinstance(skipped, dict):
        raise ValueError("reviewed must be a list and skipped an object")
    unexplained = [entry for entry, reason in skipped.items() if not isinstance(reason, str) or not reason.strip()]
    if unexplained:
        raise ValueError(f"skipped without a reason: {unexplained}")
    return claim["candidate"], reviewed, skipped


def check(output: Path, reports: list[tuple[str, Path]], priors: list[Path]) -> dict:
    manifest = verify(output)
    changes = manifest["changes"]
    if not changes or not manifest["reviewers"]:
        raise ValueError("Nothing to check: the diff is empty, or no --reviewer was named when it was frozen")
    unexpected = {name for name, _ in reports} - set(manifest["reviewers"])
    if unexpected:
        raise ValueError(f"Not an expected reviewer of this snapshot: {sorted(unexpected)}")
    # The base stays the reviewed commit. The head side is read again from the source
    # checkout: the scoped working files, or wherever the head ref points now.
    root = Path(manifest["root"])
    with scoped_tree(root, manifest["mode"], commit(root, manifest["head_ref"]), manifest["scope"]) as (tree, env):
        live = changed_files(root, manifest["base"], tree, manifest["scope"], env)
    stale = sorted(entry for entry in {**changes, **live} if changes.get(entry) != live.get(entry))

    snapshots = [manifest, *map(verify, priors)]
    owners: dict[tuple[int, int], str] = {}
    reviewers = {}
    for name in manifest["reviewers"]:
        covered: dict[str, str | None] = {}  # entry -> skip reason, None once reviewed
        listed: dict[str, list[str]] = {}  # candidate -> entries this reviewer's reports list for it
        problems = []
        read = {}
        for report in (path for owner, path in reports if owner == name):
            # A report with a problem covers nothing: its entries stay missing.
            try:
                read[str(report)] = digest(report)
                file = report.stat()
                # Two reviewers may answer in the same words, but not with the same file.
                owner = owners.setdefault((file.st_dev, file.st_ino), name)
                if owner != name:
                    raise ValueError(f"already passed as the report of {owner}")
                candidate, reviewed, skipped = coverage(report)
                frozen = next((m for m in snapshots if m["candidate"] == candidate and name in m["reviewers"]), None)
                if frozen is None:
                    raise ValueError(f"no given snapshot of candidate {candidate} expects {name}")
                entries = [*listed.get(candidate, []), *reviewed, *skipped]
                foreign = [entry for entry in entries if entry not in frozen["changes"]]
                repeated = [entry for entry, count in Counter(entries).items() if count > 1]
                if foreign or repeated:
                    raise ValueError(f"not in the candidate: {foreign}; listed twice: {repeated}")
                listed[candidate] = entries
                # An earlier entry still counts on the same base while both its sides are the same bytes.
                if frozen["base"] == manifest["base"]:
                    same = {entry for entry, sides in frozen["changes"].items() if changes.get(entry) == sides}
                    covered.update(dict.fromkeys(entry for entry in reviewed if entry in same))
                    for entry, reason in skipped.items():
                        if entry in same:
                            covered.setdefault(entry, reason)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                problems.append(f"{report}: {type(exc).__name__}: {exc}")
        missing = [entry for entry in changes if entry not in covered]
        if not missing and None not in covered.values():
            problems.append("skipped every entry")
        # Entries carried from earlier reports were never seen together, in this scope.
        elif not missing and manifest["candidate"] not in listed:
            problems.append("no report on this exact candidate")
        reviewers[name] = {
            "reports": read, "problems": problems,
            "missing": missing,
            "skipped": {entry: reason for entry, reason in covered.items() if reason is not None},
            "reviewed": [entry for entry, reason in covered.items() if reason is None],
        }
    complete = not stale and not any(r["problems"] or r["missing"] for r in reviewers.values())
    return {"complete": complete, "candidate": manifest["candidate"], "snapshot": str(output),
            "base": manifest["base"], "head": manifest["head"], "scope": manifest["scope"],
            "stale": stale, "reviewers": reviewers}


def named_report(value: str) -> tuple[str, Path]:
    name, path = value.split("=", 1)
    return name, Path(path).resolve()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base")
    parser.add_argument("--mode", choices=("wip", "refs"), default="wip")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--path", action="append", default=[])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--reviewer", action="append", default=[], help="name one expected reviewer when freezing")
    parser.add_argument("--verify", type=Path, help="check that a snapshot is still the bytes that were frozen")
    parser.add_argument("--check", type=Path, help="print the review record of a snapshot as JSON")
    parser.add_argument("--report", action="append", default=[], type=named_report, metavar="NAME=FILE",
                        help="a report by an expected reviewer, for --check; repeat a NAME to add a report")
    parser.add_argument("--prior", action="append", default=[], type=Path,
                        help="an earlier snapshot whose reports still count for unchanged files")
    args = parser.parse_args()
    try:
        if args.check:
            record = check(args.check.resolve(), args.report, [prior.resolve() for prior in args.prior])
            print(json.dumps(record, indent=2))
            verdict = "Every entry is accounted for; this is not an approval." if record["complete"] else "Not a complete review."
            lines = [f"{verdict} Stale entries: {len(record['stale'])}"]
            lines += [f"{name}: {len(r['missing'])} missing, {len(r['problems'])} problems, {len(r['skipped'])} skipped (not reviewed)"
                      for name, r in record["reviewers"].items()]
            parser.exit(0 if record["complete"] else 3, "\n".join(lines) + "\n")
        if args.verify:
            manifest = verify(args.verify.resolve())
        elif args.base and args.output:
            manifest = freeze(args.base, args.mode, args.head, args.path, args.reviewer, args.output)
        else:
            parser.error("supply --base and --output, --verify, or --check")
        print(json.dumps(manifest, sort_keys=True))
        return 0
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Snapshot failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
