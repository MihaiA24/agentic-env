#!/usr/bin/env sh
# Local stand-in for the GitHub workflow, which runs only on manual dispatch since
# 2026-10-25. Like the workflow it tests the committed HEAD, never uncommitted edits:
# unit suites first, then Debian and Arch acceptance in containers, plus native macOS
# acceptance on an Apple Silicon Mac, in parallel. Runs on Linux or macOS with Docker.
# On success it writes local-ci.attestation; commit that file with the change.
#   ./local-ci.sh                 run every check, write the attestation
#   ./local-ci.sh --verify [REF]  pass only if REF (default HEAD) carries a matching attestation
set -eu

ATTESTATION=local-ci.attestation
ROOT="$(CDPATH= cd "$(dirname "$0")" && pwd -P)"
cd "$ROOT"

# Every tracked file except the attestation: committing it keeps it valid,
# any other change invalidates it.
tree_hash() {
  git ls-tree -r "$1" | awk -F '\t' -v skip="$ATTESTATION" '$2 != skip' | git hash-object --stdin
}

if [ "${1:-}" = --verify ]; then
  ref=${2:-HEAD}
  want=$(tree_hash "$ref")
  have=$(git show "$ref:$ATTESTATION" 2>/dev/null | sed -n 's/^tree //p')
  if [ "$have" = "$want" ]; then
    echo "$ref: attested (tree $want)"
    exit 0
  fi
  echo "$ref: not attested (tree $want, recorded ${have:-none}); run ./local-ci.sh and commit $ATTESTATION" >&2
  exit 1
fi
[ "$#" -eq 0 ] || { echo "Usage: $0 [--verify [REF]]" >&2; exit 2; }
docker info >/dev/null 2>&1 || { echo "Start Docker first" >&2; exit 1; }
legs="debian arch"
if [ "$(uname -s)/$(uname -m)" = Darwin/arm64 ]; then
  legs="$legs macos"
  host="macOS $(sw_vers -productVersion) arm64"
  if [ -z "${AGENTIC_PREREQ_PATH:-}" ]; then
    brew list --versions uv python@3.12 node@24 xz >/dev/null 2>&1 || {
      echo "Native acceptance needs: brew install uv python@3.12 node@24 xz ca-certificates (or set AGENTIC_PREREQ_PATH)" >&2
      exit 1
    }
    AGENTIC_PREREQ_PATH="$(brew --prefix uv)/bin:$(brew --prefix python@3.12)/libexec/bin:$(brew --prefix node@24)/bin:$(brew --prefix xz)/bin:/usr/bin:/bin:/usr/sbin:/sbin"
  fi
  export AGENTIC_PREREQ_PATH
else
  host="$(uname -s) $(uname -r) $(uname -m)"
  echo "Not an Apple Silicon Mac: skipping native macOS acceptance (dispatch the workflow to cover it)"
fi

sha=$(git rev-parse HEAD)
. "$ROOT/acceptance-cache.sh"
cache_root=${AGENTIC_CI_CACHE_ROOT:-${XDG_CACHE_HOME:-$HOME/.cache}/agentic-env/local-ci}
real_home="$(CDPATH= cd "$HOME" && pwd -P)"
cache_root=$(resolve_cache_root AGENTIC_CI_CACHE_ROOT "$cache_root" "$real_home" "$ROOT")
host_cache="$cache_root/host-$(uname -s)-$(uname -m)"
host_uv="$host_cache/uv"
validate_cache_dirs "$cache_root" "$host_cache" "$host_uv" "$host_cache/python-downloads"
validate_acceptance_cache "$cache_root/debian-amd64"
validate_acceptance_cache "$cache_root/arch-amd64"
case $legs in *macos) validate_acceptance_cache "$cache_root/macos-arm64" ;; esac
export AGENTIC_CI_CACHE_ROOT="$cache_root"

prepare_cache() {
  target=$1
  mkdir -p "$target/artifacts" "$target/uv" "$target/python-downloads" "$target/npm/_cacache"
  chmod 755 "$target" "$target/npm"
  # Only artifact leaves are shared-writable: node is uid 1000, not the host UID.
  chmod 1777 "$target/artifacts" "$target/uv" "$target/python-downloads" "$target/npm/_cacache"
}
prepare_cache "$cache_root/debian-amd64"
prepare_cache "$cache_root/arch-amd64"
case $legs in *macos) prepare_cache "$cache_root/macos-arm64" ;; esac
mkdir -p "$host_uv" "$host_cache/python-downloads"
work=$(mktemp -d "${TMPDIR:-/tmp}/agentic-env-local-ci.XXXXXX")
work="$(CDPATH= cd "$work" && pwd -P)"
project="agentic-env-$(printf '%s' "${work##*.}" | tr '[:upper:]' '[:lower:]')-$$"
mkdir "$work/tree"
git archive "$sha" | tar -x -C "$work/tree"
cd "$work/tree"
echo "Testing commit $sha (uncommitted changes are not part of it) in $work"

# clean-acceptance.sh reads the revision from GITHUB_SHA: the export has no .git.
export GITHUB_SHA="$sha" COMPOSE_PROJECT_NAME="$project" SKIP_INSTALL=0
UV_CACHE_DIR="$host_uv" UV_PYTHON_CACHE_DIR="$host_cache/python-downloads" \
  UV_PROJECT_ENVIRONMENT="$work/venv" uv run --frozen pytest -q -p no:cacheprovider \
  tests .agents/skills/verify-agentic-env/test_smoke.py
bun test omp/hooks/

linux_leg() {  # service target [compose flags]: one container through all three passes
  service=$1
  target=$2
  shift 2
  container=$COMPOSE_PROJECT_NAME-$service
  validate_cache_dirs "$cache_root" || return $?
  validate_acceptance_cache "$cache_root/$target" || return $?
  docker compose --env-file /dev/null --file "$work/tree/docker-compose.yml" \
    --project-name "$COMPOSE_PROJECT_NAME" "$@" run --build -d --name "$container" \
    --volume "$cache_root/$target:/var/cache/agentic-env" \
    --env AGENTIC_ACCEPTANCE_CACHE=/var/cache/agentic-env "$service" sleep infinity || return $?
  # Explicit cleanup: an EXIT trap in this backgrounded function does not fire under macOS /bin/sh.
  rc=0
  docker exec "$container" /bin/sh ./clean-acceptance.sh \
    && docker exec "$container" /bin/sh ./clean-acceptance.sh --update \
    && docker exec -e SKIP_INSTALL=1 "$container" /bin/sh ./clean-acceptance.sh \
    || rc=$?
  docker rm -f "$container" >/dev/null || rc=$?
  return "$rc"
}

macos_leg() {  # native, in a fresh acceptance HOME inside $work
  export AGENTIC_SMOKE_HOME="$work/macos-home"
  export AGENTIC_ACCEPTANCE_CACHE="$cache_root/macos-arm64"
  sh ./clean-acceptance.sh
  sh ./clean-acceptance.sh --update
  SKIP_INSTALL=1 sh ./clean-acceptance.sh
}

linux_leg fresh-install debian-amd64 >"$work/debian.log" 2>&1 &
debian=$!
linux_leg fresh-install-arch arch-amd64 --profile arch >"$work/arch.log" 2>&1 &
arch=$!
macos=
case $legs in *macos) macos_leg >"$work/macos.log" 2>&1 & macos=$! ;; esac
echo "Acceptance legs running ($legs); logs in $work"

failed=
collect() {  # leg pid
  if wait "$2"; then
    echo "pass $1"
  else
    failed="$failed $1"
    echo "FAIL $1, last lines of $work/$1.log:"
    tail -n 30 "$work/$1.log"
  fi
}
collect debian "$debian"
collect arch "$arch"
[ -z "$macos" ] || collect macos "$macos"
# Remove only this run's network and exact image tags, never shared build/cache layers.
docker compose --env-file /dev/null --file "$work/tree/docker-compose.yml" \
  --project-name "$COMPOSE_PROJECT_NAME" --profile arch down \
  || echo "Warning: could not remove this gate's Compose network" >&2
docker image rm "$COMPOSE_PROJECT_NAME-debian-amd64" "$COMPOSE_PROJECT_NAME-arch-amd64" \
  || echo "Warning: could not remove this gate's image tags" >&2
[ -z "$failed" ] || { echo "Failed:$failed. Logs kept in $work" >&2; exit 1; }

cd "$ROOT"
printf 'tree %s\ncommit %s\ndate %s\nhost %s\npassed pytest bun-hooks %s\n' \
  "$(tree_hash "$sha")" "$sha" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$host" "$legs" >"$work/$ATTESTATION"
"$work/venv/bin/python" - "$(git rev-parse --absolute-git-dir)" "$sha" "$work/$ATTESTATION" "$ATTESTATION" <<'PY'
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import tempfile

git_dir, tested, evidence, destination = sys.argv[1:]
evidence, destination = Path(evidence), Path(destination)
fd, temporary = tempfile.mkstemp(dir=destination.parent, prefix=f".{destination.name}.")
staged = Path(temporary)
try:
    with os.fdopen(fd, "wb") as stream:
        stream.write(evidence.read_bytes())
    # Leave the inode in place so all publishers for this worktree use the same lock.
    with (Path(git_dir) / f"{destination.name}.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        delta = subprocess.run([
            "git", "diff", "--quiet", "--no-ext-diff", "--ignore-submodules=none",
            tested, "HEAD", "--", ".", f":(top,exclude){destination.name}",
        ])
        if delta.returncode == 1:
            sys.exit(f"Checks passed for {tested}, but HEAD changed. Attestation and logs kept in {evidence.parent}")
        delta.check_returncode()
        os.replace(staged, destination)
finally:
    staged.unlink(missing_ok=True)
PY
chmod -R u+w "$work" && rm -rf "$work"
echo "All checks passed. Commit it: git add $ATTESTATION && git commit -m 'chore: attest local checks'"
