"""Merge upstream changes into a vendored pack, keeping its local adaptations.

For each roster skill and file, `git merge-file` applies the upstream change from
the pinned revision to the target revision onto the vendored copy. The pinned
file is the merge base, so a local adaptation survives wherever upstream left
its lines alone, and a clash leaves diff3 conflict markers. Maintainer tool: it
edits the vendored tree in place and leaves the manifest pin and the fingerprint
baseline for the human to update after review.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from .common import info, ok, warn
from .install_skills_mcps import SKILL_PACK_CONFIG_PATH, load_skill_manifest
from .skill_drift import _scoped, fetch_tree, latest_ref, locate_skill


def _files(root: Path) -> dict[str, Path]:
    return {path.relative_to(root).as_posix(): path for path in root.rglob("*") if path.is_file()}


def _linked(tree: Path, package: Path) -> bool:
    """A symlink in `package`, or between the archive root `tree` and it. `git merge-file`
    carries no symlink, and a directory that became one would read as deleted files."""
    return package.resolve() != tree.resolve() / package.relative_to(tree) or any(
        path.is_symlink() for path in package.rglob("*")
    )


def _executable(path: Path) -> bool:
    return bool(path.stat().st_mode & 0o111)


def merge_skill(local: Path, pinned: Path, latest: Path, renames: dict[str, str], labels: tuple[str, str]) -> list[str]:
    """Merge one package in place. `renames` maps upstream names to local ones.
    Returns what needs a human: conflicts and changes the merge cannot place."""
    # `git merge-file` carries no executable bit.
    findings: list[str] = []
    before, after = _files(pinned), _files(latest)
    for name in sorted(before.keys() | after.keys()):
        base, theirs = before.get(name), after.get(name)
        ours = local / renames.get(name, name)
        label = f"{local.name}/{renames.get(name, name)}"
        if base and theirs and _executable(base) != _executable(theirs):
            findings.append(f"{label}: its executable bit changed upstream; resolve by hand")
            continue
        base_bytes = base.read_bytes() if base else None
        theirs_bytes = theirs.read_bytes() if theirs else None
        if base_bytes == theirs_bytes:
            continue
        # Never write through a symlink (the package root included), over a directory, or under a file.
        if (
            ours.is_symlink()
            or (ours.exists() and not ours.is_file())
            or any(
                p.is_symlink() or (p.exists() and not p.is_dir())
                for p in ours.parents
                if p == local or local in p.parents
            )
        ):
            findings.append(f"{label}: collides with a local symlink, directory or file; resolve by hand")
            continue
        ours_bytes = ours.read_bytes() if ours.is_file() else None
        if ours_bytes == theirs_bytes:
            continue
        if theirs is None:
            if ours_bytes == base_bytes:
                ours.unlink()
                info(f"{label}: deleted upstream, deleted here")
            else:
                findings.append(f"{label}: deleted upstream but changed here")
        elif ours_bytes is None:
            if base is None:
                ours.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(theirs, ours)
                info(f"{label}: added")
            else:
                findings.append(f"{label}: changed upstream but removed here")
        elif ours_bytes == base_bytes:
            shutil.copy2(theirs, ours)
            info(f"{label}: taken")
        elif base is None:
            findings.append(f"{label}: added upstream but already exists here")
        else:
            # Writes the merge into `ours`; the exit code counts conflicts, >= 128 is an error.
            code = subprocess.run(
                [
                    "git",
                    "merge-file",
                    "--diff3",
                    "-L",
                    "local",
                    "-L",
                    labels[0],
                    "-L",
                    labels[1],
                    str(ours),
                    str(base),
                    str(theirs),
                ],
                capture_output=True,
                check=False,
            ).returncode
            if code == 0:
                info(f"{label}: merged")
            elif code < 128:
                findings.append(f"{label}: {code} conflict(s), markers left in the file")
            else:
                findings.append(f"{label}: git cannot merge it (binary?), resolve by hand")
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Merge upstream changes into a vendored skill pack, keeping local adaptations"
    )
    parser.add_argument("--pack", required=True, help="vendored pack to update")
    parser.add_argument("--skill", action="append", default=[], help="limit to this roster skill (repeatable)")
    parser.add_argument(
        "--from", dest="base", help="revision the vendored copy was taken at (default: the manifest pin)"
    )
    parser.add_argument("--to", dest="target", help="revision to merge (default: upstream today)")
    parser.add_argument("--skill-config", default=str(SKILL_PACK_CONFIG_PATH))
    args = parser.parse_args(argv)

    manifest = load_skill_manifest(Path(args.skill_config))
    if manifest is None:
        return 1
    pack = manifest.packs.get(args.pack.strip().lower())
    if pack is None or not pack.source.startswith("./") or pack.upstream is None:
        warn(f"{args.pack}: not a vendored pack with an upstream in {args.skill_config}")
        return 1
    unknown = sorted(set(args.skill) - set(pack.skills))
    if unknown:
        warn(f"Not in the {pack.name} roster: {', '.join(unknown)}")
        return 1
    config_dir = manifest.config_path.parent.resolve()
    local_root = Path(manifest.source(pack.name))
    # Resolving must not move the folder: a symlink or `..` on the way could lead out of the repository.
    if local_root != config_dir / pack.source[2:] or config_dir not in local_root.parents:
        warn(f"{pack.source}: the pack folder must sit inside {config_dir} with no symlink or `..` on the way")
        return 1

    upstream = pack.upstream
    base_ref = args.base or upstream.ref
    target_ref = args.target or latest_ref(upstream)
    if target_ref is None:
        return 2
    if target_ref == base_ref:
        ok(f"{pack.name}: already at {base_ref}")
        return 0
    pinned_tree = fetch_tree(upstream.repo, base_ref, offline=False)
    latest_tree = fetch_tree(upstream.repo, target_ref, offline=False)
    if pinned_tree is None or latest_tree is None:
        warn(f"{upstream.repo}: could not fetch {base_ref} and {target_ref}")
        return 2
    pinned, latest = _scoped(pinned_tree, upstream), _scoped(latest_tree, upstream)
    if pinned is None or latest is None:
        warn(f"{upstream.repo}: {upstream.path} is missing at {base_ref} or {target_ref}")
        return 2

    labels = (f"{upstream.repo}@{base_ref[:12]}", f"{upstream.repo}@{target_ref[:12]}")
    findings: list[str] = []
    for skill in args.skill or pack.skills:
        pinned_dir, latest_dir = locate_skill(pinned, skill), locate_skill(latest, skill)
        if pinned_dir is None and latest_dir is None:
            # Discovery does not follow folder symlinks, so one could hide an upstream skill.
            if any(path.is_symlink() and path.is_dir() for tree in (pinned, latest) for path in tree.rglob("*")):
                findings.append(f"{skill}: not found upstream, but a folder symlink there could hide it")
            continue  # Maintained here; drift reports it as `local`.
        if latest_dir is None:
            findings.append(f"{skill}: removed upstream at {target_ref}")
        elif not (local_root / skill / "SKILL.md").is_file():
            findings.append(f"{skill}: in the roster but not vendored")
        elif pinned_dir is None:
            # It was vendored from the pin, so a miss there means a symlink or move hid it.
            findings.append(f"{skill}: not found at {base_ref}; merge it by hand")
        elif _linked(pinned_tree, pinned_dir) or _linked(latest_tree, latest_dir):
            findings.append(f"{skill}: an upstream symlink sits in or above it; merge it by hand")
        else:
            findings.extend(
                merge_skill(local_root / skill, pinned_dir, latest_dir, pack.renames.get(skill, {}), labels)
            )

    for finding in findings:
        warn(finding)
    info(
        f"Review the vendored diff, set {pack.name}'s upstream ref to {target_ref} in "
        f"{args.skill_config}, then re-record the fingerprint baseline."
    )
    if findings:
        warn(f"{len(findings)} item(s) need a human")
        return 1
    ok(f"{pack.name}: merged {base_ref} -> {target_ref} cleanly")
    return 0


if __name__ == "__main__":
    sys.exit(main())
