"""Compare the curated skill roster against its sources. Read-only.

Four questions per skill in the manifest:

* `upstream` — did the pack's upstream change since the pinned revision?
* `derived`  — did the upstream directories a local skill was derived from by
  hand (`derived_from` in the manifest) change since the reviewed revision?
* `source`   — does the pack source still hash to the reviewed fingerprint?
* `install`  — does the installed copy match that source, and, for a remote
  pack, did the skills CLI install it from that repo?

Vendored packs carry documented local adaptations. Upstream drift compares the
pinned upstream revision with upstream today; local/upstream differences are
reported separately and do not count as drift. Optional diffs expose both.
"""

from __future__ import annotations

import argparse
import contextlib
import difflib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from rich.table import Table

from . import common
from .common import fetch_url, info, ok, skip, warn
from .install_skills_mcps import (
    SKILL_PACK_CONFIG_PATH,
    SkillManifest,
    SkillOrigin,
    SkillUpstream,
    load_skill_manifest,
)
from .skill_lock import CANONICAL_SKILL_ROOT, InvalidLock, digest_tree, load_lock

BASELINE_PATH = Path(__file__).with_name("skill-fingerprints.json")
CACHE_ROOT = (
    Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    / "agentic-env"
    / "skill-sources"
)

GITHUB_API = "https://api.github.com"
CODELOAD = "https://codeload.github.com"
_TIMEOUT_SEC = 60
_BASELINE_VERSION = 1
_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")

UNKNOWN = "unknown"
# Curated skills are opt-in: an absent one was not selected, unless a profile was required.
NOT_INSTALLED = "not installed"


def _fix(manifest: SkillManifest, row: SkillStatus) -> str:
    """Reinstall just this skill from the manifest that was checked."""
    command = ["agentic-install-skills-mcps"]
    if manifest.config_path != SKILL_PACK_CONFIG_PATH:
        command.extend(["--skill-config", str(manifest.config_path.resolve())])
    command.extend(["--skill-pack", row.pack, "--skill", row.skill])
    return shlex.join([*command, "--yes"])


@dataclass
class SkillStatus:
    """One row: `skill` as the manifest wants it versus as the world has it."""

    pack: str
    skill: str
    source: str
    install: str
    upstream: str
    digest: str | None = None
    local_upstream: str = "skipped"
    pinned_ref: str | None = None
    latest_ref: str | None = None
    upstream_diff: str | None = None
    local_diff: str | None = None
    derived: str = "skipped"
    derived_diff: str | None = None

    def drifted(self) -> bool:
        return any(
            value not in ("ok", UNKNOWN, "new", "skipped", "local", NOT_INSTALLED)
            for value in (self.source, self.install, self.upstream, self.derived)
        )

    def incomplete(self) -> bool:
        return UNKNOWN in (self.source, self.install, self.upstream, self.derived)


def diff_skill(before: Path | None, after: Path | None, before_label: str, after_label: str) -> str:
    """Unified diff of whole packages, including added/deleted and binary files."""
    old_files = {p.relative_to(before).as_posix(): p for p in before.rglob("*") if p.is_file()} if before else {}
    new_files = {p.relative_to(after).as_posix(): p for p in after.rglob("*") if p.is_file()} if after else {}
    output: list[str] = []
    for name in sorted(old_files.keys() | new_files.keys()):
        old = old_files[name].read_bytes() if name in old_files else None
        new = new_files[name].read_bytes() if name in new_files else None
        if old == new:
            continue
        old_label = f"{before_label}/{name}" if old is not None else "/dev/null"
        new_label = f"{after_label}/{name}" if new is not None else "/dev/null"
        try:
            old_text = (old or b"").decode("utf-8")
            new_text = (new or b"").decode("utf-8")
        except UnicodeDecodeError:
            output.append(f"Binary files {old_label} and {new_label} differ\n")
            continue
        if "\0" in old_text or "\0" in new_text:
            output.append(f"Binary files {old_label} and {new_label} differ\n")
            continue
        lines = list(difflib.unified_diff(
            old_text.splitlines(keepends=True), new_text.splitlines(keepends=True),
            fromfile=old_label, tofile=new_label,
        ))
        if not lines:  # An empty file was added or deleted.
            output.append(f"--- {old_label}\n+++ {new_label}\n")
        for line in lines:
            output.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(output)


def locate_skill(root: Path | None, name: str) -> Path | None:
    """A skill package inside a source tree. Upstream nests skills under category
    directories, vendored packs flatten them, so fall back to the shallowest
    non-hidden `<name>/SKILL.md`."""
    if root is None or not root.is_dir():
        return None
    if (root / name / "SKILL.md").is_file():
        return root / name
    matches = sorted(
        (
            match.parent
            for match in root.rglob(f"{name}/SKILL.md")
            if not any(part.startswith(".") for part in match.relative_to(root).parts)
        ),
        key=lambda path: (len(path.parts), path.as_posix()),
    )
    return matches[0] if matches else None


def _api(route: str) -> object | None:
    try:
        return json.loads(fetch_url(f"{GITHUB_API}{route}", _TIMEOUT_SEC))
    except Exception as exc:  # network, rate limit, malformed payload
        warn(f"github api {route}: {exc}")
        return None


def latest_ref(upstream: SkillUpstream) -> str | None:
    """Default-branch HEAD for commit pins; newest release tag otherwise."""
    if _COMMIT_PATTERN.fullmatch(upstream.ref):
        # Git refs avoid GitHub's anonymous REST rate limit. The package comparison
        # below still ignores unrelated commits elsewhere in a monorepo.
        try:
            result = subprocess.run(
                ["git", "ls-remote", f"https://github.com/{upstream.repo}.git", "HEAD"],
                capture_output=True, text=True, check=True, timeout=_TIMEOUT_SEC,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            )
            fields = result.stdout.split()
            if len(fields) == 2 and _COMMIT_PATTERN.fullmatch(fields[0]) and fields[1] == "HEAD":
                return fields[0]
            warn(f"{upstream.repo}: could not resolve remote HEAD")
        except (OSError, subprocess.SubprocessError) as exc:
            warn(f"{upstream.repo}: remote HEAD lookup failed ({exc})")
        return None

    release = _api(f"/repos/{upstream.repo}/releases/latest")
    if isinstance(release, dict) and isinstance(release.get("tag_name"), str):
        return release["tag_name"]
    tags = _api(f"/repos/{upstream.repo}/tags?per_page=1")
    if isinstance(tags, list) and tags and isinstance(tags[0], dict):
        name = tags[0].get("name")
        return name if isinstance(name, str) else None
    return None


def fetch_tree(repo: str, ref: str, *, offline: bool) -> Path | None:
    """Extracted source tree for `repo` at `ref`, cached under `CACHE_ROOT`."""
    target = CACHE_ROOT / f"{repo.replace('/', '+')}@{ref}"
    complete = target / ".agentic-complete"
    if complete.is_file():
        return target
    if offline:
        return None

    url = f"{CODELOAD}/{repo}/tar.gz/{ref}"
    try:
        payload = fetch_url(url, _TIMEOUT_SEC)
    except Exception as exc:
        warn(f"{repo}@{ref}: download failed ({exc})")
        return None

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".agentic-skill-src-", dir=target.parent) as scratch:
            staging = Path(scratch)
            with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
                archive.extractall(staging, filter="data")
            roots = [path for path in staging.iterdir() if path.is_dir()]
            extracted = roots[0] if len(roots) == 1 else staging
            (extracted / complete.name).write_text(f"{repo}@{ref}\n", encoding="utf-8")
            try:
                # An existing complete tree is nonempty, so rename cannot replace it.
                extracted.rename(target)
            except OSError:
                if complete.is_file():
                    return target
                # An interrupted writer left a partial tree: one writer at a time moves it aside.
                # shortcut: Windows has no fcntl, so racing writers there are unserialized; add a lock if that matters.
                lock = target.with_name(f".{target.name}.lock")
                with common.exclusive_file_lock(lock) if os.name != "nt" else contextlib.nullcontext():
                    if complete.is_file():
                        return target
                    stale = Path(tempfile.mkdtemp(prefix=".agentic-skill-stale-", dir=target.parent))
                    try:
                        target.rename(stale / target.name)
                        extracted.rename(target)
                    except OSError:
                        if not complete.is_file():
                            raise
                    finally:
                        shutil.rmtree(stale, ignore_errors=True)
    except Exception as exc:
        warn(f"{repo}@{ref}: extraction failed ({exc})")
        return None
    return target


def _scoped(tree: Path | None, upstream: SkillUpstream) -> Path | None:
    if tree is None or not upstream.path:
        return tree
    scoped = tree / upstream.path
    return scoped if scoped.is_dir() else None


def source_root(
    manifest: SkillManifest, pack: str, upstream: SkillUpstream | None, *, offline: bool
) -> Path | None:
    """What the installer reads: the vendored directory, or the pinned tarball."""
    if manifest.packs[pack].source.startswith("./"):
        root = Path(manifest.source(pack))
        return root if root.is_dir() else None
    if upstream is None:
        return None
    return _scoped(fetch_tree(upstream.repo, upstream.ref, offline=offline), upstream)


def _origin_packages(tree: Path, patterns: tuple[str, ...]) -> dict[str, Path]:
    return {
        match.relative_to(tree).as_posix(): match
        for pattern in patterns
        for match in tree.glob(pattern)
        if match.is_dir()
    }


def derived_status(
    origins: tuple[SkillOrigin, ...], *, offline: bool, show_diff: bool
) -> tuple[str, str | None]:
    """Compare each origin's directories at the reviewed ref with upstream today.
    A missing origin at either revision is `absent`; any failed lookup is unknown."""
    statuses: set[str] = set()
    diffs: list[str] = []
    for origin in origins:
        newest = None if offline else latest_ref(SkillUpstream(repo=origin.repo, ref=origin.ref))
        reviewed = fetch_tree(origin.repo, origin.ref, offline=offline) if newest else None
        latest = fetch_tree(origin.repo, newest, offline=offline) if newest else None
        if reviewed is None or latest is None:
            return UNKNOWN, None
        before = _origin_packages(reviewed, origin.paths)
        after = _origin_packages(latest, origin.paths)
        if not before or not after:
            statuses.add("absent")
        elif {name: digest_tree(path) for name, path in before.items()} != {
            name: digest_tree(path) for name, path in after.items()
        }:
            statuses.add("changed")
        if show_diff:
            diffs.extend(
                diff_skill(
                    before.get(name), after.get(name),
                    f"{origin.repo}@{origin.ref}/{name}", f"{origin.repo}@{newest}/{name}",
                )
                for name in sorted(before.keys() | after.keys())
            )
    status = next((value for value in ("absent", "changed") if value in statuses), "ok")
    return status, "".join(diffs) if show_diff else None


def _baseline_packs(path: Path) -> dict[str, object] | None:
    """Raw `packs` of the baseline file: `{}` when absent, None when unreadable."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    packs = payload.get("packs") if isinstance(payload, dict) else None
    return packs if isinstance(packs, dict) else None


def _skill_digests(entry: object) -> dict[str, str] | None:
    digests = entry.get("skills") if isinstance(entry, dict) else None
    if not isinstance(digests, dict):
        return None
    return {name: value for name, value in digests.items() if isinstance(value, str)}


def load_baseline(path: Path = BASELINE_PATH) -> dict[str, dict[str, str]]:
    """Reviewed fingerprints: pack -> skill -> digest."""
    return {
        pack: digests
        for pack, entry in (_baseline_packs(path) or {}).items()
        if (digests := _skill_digests(entry)) is not None
    }


def _origin_status(
    manifest: SkillManifest, pack: str, skill: str, lock: dict[str, dict]
) -> str | None:
    """`foreign:<source>` when the skills CLI recorded another repo as the origin
    of a remote pack's skill. Vendored installs are judged by content alone: the
    skills CLI keeps a stale remote source in the lock after a local install."""
    source = manifest.packs[pack].source
    if source.startswith("./"):
        return None
    recorded = str(lock.get(skill, {}).get("source", "")).strip()
    if not recorded:
        return None
    expected = source.partition("#")[0]
    return None if recorded.lower() == expected.lower() else f"foreign:{recorded}"


def inspect_pack(
    manifest: SkillManifest,
    pack: str,
    *,
    baseline: dict[str, dict[str, str]],
    lock: dict[str, dict],
    offline: bool,
    check_upstream: bool,
    check_installed: bool = True,
    require_installed: bool = True,
    show_diff: bool = False,
) -> list[SkillStatus]:
    upstream = manifest.packs[pack].upstream
    derived_from = manifest.packs[pack].derived_from if check_upstream else {}
    check_upstream = check_upstream and upstream is not None
    pinned_source = source_root(manifest, pack, upstream, offline=offline)

    upstream_pinned: Path | None = None
    upstream_latest: Path | None = None
    newest: str | None = None
    if check_upstream and upstream is not None:
        newest = latest_ref(upstream) if not offline else None
        if newest is not None:
            upstream_pinned = _scoped(
                fetch_tree(upstream.repo, upstream.ref, offline=offline), upstream
            )
            upstream_latest = _scoped(
                fetch_tree(upstream.repo, newest, offline=offline), upstream
            )

    rows: list[SkillStatus] = []
    for skill in manifest.packs[pack].skills:
        source_dir = locate_skill(pinned_source, skill)
        source_digest = digest_tree(source_dir)

        if source_digest is None:
            source_status = "absent" if pinned_source is not None else UNKNOWN
        else:
            recorded = baseline.get(pack, {}).get(skill)
            source_status = (
                "new" if recorded is None else "ok" if recorded == source_digest else "changed"
            )

        install_status = "skipped"
        if check_installed:
            installed_digest = digest_tree(CANONICAL_SKILL_ROOT / skill)
            if installed_digest is None:
                install_status = "missing" if require_installed else NOT_INSTALLED
            elif source_digest is None:
                install_status = UNKNOWN
            elif installed_digest != source_digest:
                install_status = "modified"
            else:
                install_status = "ok"
            if install_status in ("ok", "modified"):
                install_status = _origin_status(manifest, pack, skill, lock) or install_status

        pinned_dir = locate_skill(upstream_pinned, skill)
        latest_dir = locate_skill(upstream_latest, skill)
        pinned_digest = digest_tree(pinned_dir)
        latest_digest = digest_tree(latest_dir)
        upstream_diff = local_diff = None
        local_status = "skipped" if not check_upstream else UNKNOWN
        if not check_upstream:
            upstream_status = "skipped"
        elif upstream_pinned is None or upstream_latest is None:
            upstream_status = UNKNOWN
        else:
            if pinned_digest is None and latest_digest is None:
                # No upstream package at either revision: maintained locally, nothing to track.
                upstream_status = "local"
            elif pinned_digest is None or latest_digest is None:
                upstream_status = "absent"
            else:
                upstream_status = "ok" if pinned_digest == latest_digest else "changed"
            if show_diff:
                upstream_diff = diff_skill(
                    pinned_dir, latest_dir,
                    f"{pack}@{upstream.ref}/{skill}", f"{pack}@{newest}/{skill}",
                )

        if check_upstream and upstream_latest is not None and pinned_source is not None:
            if source_digest is None or latest_digest is None:
                local_status = "local" if upstream_status == "local" else "absent"
            else:
                local_status = "ok" if source_digest == latest_digest else "different"
            if show_diff:
                local_diff = diff_skill(
                    latest_dir, source_dir,
                    f"{pack}@{newest}/{skill}", f"local/{pack}/{skill}",
                )

        derived, derived_diff = (
            derived_status(derived_from[skill], offline=offline, show_diff=show_diff)
            if skill in derived_from else ("skipped", None)
        )

        rows.append(
            SkillStatus(
                pack=pack,
                skill=skill,
                source=source_status,
                install=install_status,
                upstream=upstream_status,
                digest=source_digest,
                local_upstream=local_status,
                pinned_ref=upstream.ref if upstream else None,
                latest_ref=newest,
                upstream_diff=upstream_diff,
                local_diff=local_diff,
                derived=derived,
                derived_diff=derived_diff,
            )
        )

    if check_upstream and upstream is not None and newest is not None and newest != upstream.ref:
        info(f"{pack}: pinned {upstream.ref}, upstream at {newest}")
    return rows


def unmanaged_skills(manifest: SkillManifest) -> list[str]:
    """Installed skills no pack in the manifest claims, whatever `--pack` selected."""
    roster = {skill for pack in manifest.packs.values() for skill in pack.skills}
    if not CANONICAL_SKILL_ROOT.is_dir():
        return []
    return sorted(
        path.name
        for path in CANONICAL_SKILL_ROOT.iterdir()
        if (path / "SKILL.md").is_file() and path.name not in roster
    )


def write_baseline(
    manifest: SkillManifest, rows: list[SkillStatus], path: Path = BASELINE_PATH
) -> bool:
    """Record current source digests for the packs in `rows`, preserving every
    unselected entry. A pack with any unresolved skill keeps its whole previous
    entry: without its source, a new reviewed identity cannot be asserted."""
    previous = _baseline_packs(path)
    if previous is None:
        warn(f"{path}: unreadable baseline; fix or remove it before recording")
        return False

    packs: dict[str, object] = dict(previous)
    recorded = 0
    for pack in dict.fromkeys(row.pack for row in rows):
        pack_rows = [row for row in rows if row.pack == pack]
        unresolved = [row.skill for row in pack_rows if row.digest is None]
        if unresolved:
            warn(f"{pack}: not recorded, unresolved: {', '.join(unresolved)}")
            continue
        upstream = manifest.packs[pack].upstream
        packs[pack] = {
            "source": manifest.packs[pack].source,
            "upstream": f"{upstream.repo}@{upstream.ref}" if upstream else None,
            "skills": dict(sorted((row.skill, row.digest) for row in pack_rows)),
        }
        recorded += 1
    if not recorded:
        return True

    payload = {"version": _BASELINE_VERSION, "packs": packs}
    try:
        path.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    except OSError as exc:
        warn(f"{path}: could not write baseline ({exc})")
        return False
    ok(f"{path}: fingerprints recorded for {recorded} packs")
    return True


_STYLES = {
    "ok": "green",
    "new": "cyan",
    UNKNOWN: "yellow",
    "skipped": "dim",
    "local": "dim",
    NOT_INSTALLED: "dim",
    "different": "cyan",
    "changed": "red",
    "modified": "red",
    "missing": "red",
    "absent": "red",
}


def _cell(value: str) -> str:
    style = _STYLES.get(value.split(":", 1)[0], "red")
    return f"[{style}]{value}[/]"


def report(manifest: SkillManifest, rows: list[SkillStatus], extra: list[str]) -> None:
    table = Table(title="agentic-skill-drift", show_lines=False)
    for column in ("Pack", "Skill", "Source", "Installed", "Upstream", "Derived", "Local/upstream"):
        table.add_column(column, overflow="fold")
    for row in rows:
        table.add_row(
            row.pack, row.skill, _cell(row.source), _cell(row.install), _cell(row.upstream),
            _cell(row.derived), _cell(row.local_upstream),
        )
    common.console.print(table)

    drifted = [row for row in rows if row.drifted()]
    if drifted:
        warn(f"{len(drifted)} of {len(rows)} curated skills drifted")
        for row in drifted:
            if row.install in ("missing", "modified") or row.install.startswith("foreign:"):
                warn(f"{row.skill}: install {row.install} — fix with `{_fix(manifest, row)}`")
    elif not any(row.incomplete() for row in rows):
        absent = sum(row.install == NOT_INSTALLED for row in rows)
        note = f"; {absent} not installed" if absent else ""
        ok(f"{len(rows)} curated skills: no drift (local adaptations excluded{note})")

    if any(row.incomplete() for row in rows):
        warn("Check incomplete: unknown is not a pass")
    for row in rows:
        for label, diff in (("Upstream changes (pinned -> latest)", row.upstream_diff),
                            ("Derived-from changes (reviewed -> latest)", row.derived_diff),
                            ("Local differences (latest -> local)", row.local_diff)):
            if diff:
                common.console.print(f"\n{row.pack}/{row.skill}: {label}", markup=False)
                common.console.print(diff, markup=False, highlight=False, end="")

    if extra:
        skip(f"{len(extra)} installed skills outside the manifest: {', '.join(extra)}")


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compare installed skills against their pack sources and upstreams",
    )
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument(
        "--pack",
        action="append",
        metavar="NAME",
        help="Restrict to this pack (repeatable). Default: every pack in the manifest.",
    )
    scope.add_argument(
        "--skill-profile",
        metavar="NAME",
        help=(
            "Restrict to the packs of this manifest profile and require all their skills "
            "installed, e.g. what bootstrap installed. Otherwise an absent skill is not drift."
        ),
    )
    parser.add_argument(
        "--skill-config",
        metavar="PATH",
        default=str(SKILL_PACK_CONFIG_PATH),
        help="Path to JSON skill pack config (packs + profiles).",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Never reach the network; use cached source trees only.",
    )
    parser.add_argument(
        "--no-upstream",
        action="store_true",
        help="Skip the upstream comparison (no GitHub API calls).",
    )
    parser.add_argument(
        "--no-installed",
        action="store_true",
        help="Check repository sources/upstreams only; ignore host installations.",
    )
    parser.add_argument(
        "--diff",
        action="store_true",
        help="Include whole-package diffs: pinned upstream -> latest, latest -> local source.",
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="Record current source fingerprints as reviewed, then exit.",
    )
    parser.add_argument("--json", action="store_true", help="Emit findings as JSON.")
    args = parser.parse_args(argv)
    if args.diff and (args.no_upstream or args.offline or args.update_baseline):
        parser.error("--diff requires an online upstream check, without --update-baseline")
    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv if argv is not None else sys.argv[1:])

    document = sys.stdout
    # Progress and warnings print through the shared console to stdout; divert
    # them for this call only so `--json` emits one parseable document.
    diverted = contextlib.redirect_stdout(sys.stderr) if args.json else contextlib.nullcontext()
    with diverted:
        manifest = load_skill_manifest(Path(args.skill_config))
        if manifest is None:
            return 1

        if args.skill_profile is not None:
            packs = manifest.profiles.get(args.skill_profile.strip())
            if packs is None:
                warn(f"Unknown skill profile: {args.skill_profile}")
                return 1
        elif args.pack:
            packs = [name.strip().lower() for name in args.pack]
            unknown = [name for name in packs if name not in manifest.packs]
            if unknown:
                warn(f"Unknown pack(s): {', '.join(unknown)}")
                return 1
        else:
            packs = list(manifest.packs)

        baseline = load_baseline(BASELINE_PATH)
        try:
            lock = {} if args.no_installed else load_lock().skills
        except InvalidLock as exc:
            warn(str(exc))
            return 2
        rows: list[SkillStatus] = []
        for pack in packs:
            rows.extend(
                inspect_pack(
                    manifest,
                    pack,
                    baseline=baseline,
                    lock=lock,
                    offline=args.offline,
                    check_upstream=not args.no_upstream,
                    check_installed=not args.no_installed,
                    require_installed=args.skill_profile is not None,
                    show_diff=args.diff,
                )
            )

        if args.update_baseline:
            if not write_baseline(manifest, rows, BASELINE_PATH):
                return 1
            return 2 if any(row.digest is None for row in rows) else 0

        extra = [] if args.no_installed else unmanaged_skills(manifest)
        if args.json:
            findings = {"skills": [asdict(row) for row in rows], "unmanaged": extra}
            print(json.dumps(findings, indent=2), file=document)
        else:
            report(manifest, rows, extra)

        if any(row.incomplete() for row in rows):
            return 2
        return 1 if any(row.drifted() for row in rows) else 0


if __name__ == "__main__":
    raise SystemExit(main())
