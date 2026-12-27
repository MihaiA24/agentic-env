"""Show the security warnings that changes to the curated skills introduce. Read-only.

SkillSpector (https://github.com/NVIDIA/SkillSpector) scans both versions of every
roster skill that differs from a git revision, with its static rules only. The
reviewed text already sets off false alarms, so only warnings the old version did
not have are printed, and SkillSpector's own score and exit status are ignored. A
new skill has no old version, so all its warnings are printed. Maintainer tool: it
needs this checkout and `uvx`.
"""

from __future__ import annotations

import argparse
import io
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from .common import cmd_exists, info, ok, warn
from .install_skills_mcps import SKILL_PACK_CONFIG_PATH, SkillManifest, load_skill_manifest
from .skill_drift import locate_skill, source_root
from .skill_lock import digest_tree

# shortcut: 2.14.0 reports only the first upload (rule E1) written as inline code in a Markdown file,
# so a later one stays hidden behind it; retest when this version moves.
SKILLSPECTOR = "skillspector==2.14.0"

# Skill, file, rule, severity, matched text, and the whole source line: the match alone
# is the same for two uploads that differ only in their destination.
Finding = tuple[str, str, str, str, str, str]


def _packages(manifest: SkillManifest) -> dict[str, Path] | None:
    """Every roster skill's directory as the installer reads it; None when one is missing."""
    packages: dict[str, Path] = {}
    for name, pack in manifest.packs.items():
        root = source_root(manifest, name, pack.upstream, offline=False)
        for skill in pack.skills:
            package = locate_skill(root, skill)
            if package is None:
                warn(f"{skill}: not found in {pack.source}")
                return None
            packages[skill] = package
    return packages


def _source_line(path: Path, number: int) -> str:
    lines = path.read_text(encoding="utf-8", errors="replace").split("\n") if path.is_file() else []
    return lines[number - 1].strip() if 0 < number <= len(lines) else ""


def _scan(packages: dict[str, Path], target: Path) -> dict[Finding, list[int]] | None:
    """Line numbers of each finding, or None when SkillSpector did not read everything."""
    if not packages:
        return {}
    for skill, package in packages.items():
        shutil.copytree(package, target / skill, symlinks=True)
    report = target.with_suffix(".json")
    command = ["uvx", "--from", SKILLSPECTOR, "skillspector", "scan", str(target), "--recursive"]
    command += ["--max-skills", str(len(packages)), "--no-llm", "--format", "json", "--output", str(report)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if not report.is_file():
        print(result.stderr, file=sys.stderr)
        warn("SkillSpector wrote no report")
        return None
    payload = json.loads(report.read_text(encoding="utf-8"))
    if (
        not payload["analysis_completeness"]["is_complete"]
        or payload["skills_scanned"] != len(packages)
        or payload["skills_output_omitted"]
    ):
        partial = [entry["path"] for entry in payload["skills"] if not entry["analysis_completeness"]["is_complete"]]
        warn(f"SkillSpector did not read everything: {', '.join(partial) or 'skills are missing from its report'}")
        return None
    findings: dict[Finding, list[int]] = {}
    for entry in payload["skills"]:
        skill = entry["path"]
        for issue in entry["issues"]:
            for place in issue["occurrences"] or [issue["location"]]:
                file, line = place["file"], place["start_line"] or 0
                text = _source_line(target / skill / file, line)
                key = (skill, file, issue["id"], issue["severity"], issue["finding"] or issue["pattern"], text)
                findings.setdefault(key, []).append(line)
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Show the SkillSpector warnings that changes to the curated skills introduce"
    )
    parser.add_argument("--base", default="origin/main", help="git revision to compare with (default: %(default)s)")
    args = parser.parse_args(argv)
    if not cmd_exists("uvx"):
        warn("uvx is not on PATH; install uv")
        return 2

    with tempfile.TemporaryDirectory(prefix="agentic-skill-scan-") as temp_dir:
        scratch = Path(temp_dir)
        # From a subdirectory, `git archive` packs only that directory, with paths relative to it.
        archive = subprocess.run(
            ["git", "-C", str(SKILL_PACK_CONFIG_PATH.parent), "archive", "--format=tar", args.base],
            capture_output=True,
            check=False,
        )
        if archive.returncode != 0:
            warn(archive.stderr.decode(errors="replace").strip())
            return 2
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(scratch / "base", filter="data")
        new_manifest = load_skill_manifest(SKILL_PACK_CONFIG_PATH)
        old_manifest = load_skill_manifest(scratch / "base" / SKILL_PACK_CONFIG_PATH.name)
        if new_manifest is None or old_manifest is None:
            return 2
        new, old = _packages(new_manifest), _packages(old_manifest)
        if new is None or old is None:
            return 2

        changed = {skill: path for skill, path in new.items() if digest_tree(path) != digest_tree(old.get(skill))}
        if not changed:
            ok(f"No curated skill differs from {args.base}")
            return 0
        info(f"Scanning {', '.join(changed)}")
        before = _scan({skill: old[skill] for skill in changed if skill in old}, scratch / "old")
        after = _scan(changed, scratch / "new")
        if before is None or after is None:
            return 2

    count = 0
    for key, lines in after.items():
        skill, file, rule, severity, match, _text = key
        for line in lines[len(before.get(key, [])) :]:
            count += 1
            # The text is untrusted: `print` skips Rich markup, and repr escapes terminal and invisible characters.
            print(f"{changed[skill] / file}:{line} {severity} {rule} {match[:160]!r}")
    if count:
        warn(f"{count} new warning(s). Read each line in its file before you accept the change")
        return 1
    ok(f"No new warnings in {len(changed)} changed skill(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
