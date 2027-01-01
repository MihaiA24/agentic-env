#!/usr/bin/env sh
set -eu

SKIP_INSTALL=${SKIP_INSTALL:-0}
_SCRIPT_DIR="$(CDPATH= cd "$(dirname "$0")" && pwd)"
. "$_SCRIPT_DIR/setup_helpers.sh"

echo "[1/5] Recording host and prerequisite evidence"
date -u '+UTC: %Y-%m-%dT%H:%M:%SZ'
uname -srm
id
if [ -f /etc/os-release ]; then cat /etc/os-release; fi
if [ "$(uname -s)" = Darwin ]; then sw_vers; fi
printf 'Run: %s\nRevision: %s\nHOME: %s\n' \
  "${AGENTIC_SMOKE_RUN_ID:-local}" "${AGENTIC_SMOKE_REVISION:-unknown}" "$HOME"
for prerequisite in uv python3 node npm npx curl git bash tar gzip xz unzip ps make cc c++; do
  command -v "$prerequisite" || { echo "Missing prerequisite: $prerequisite" >&2; exit 1; }
done
# Use the checked interpreter throughout: uv may prefer a managed Python.
_python="$(command -v python3)"
"$_python" -c 'import sys; assert sys.version_info >= (3, 12), "Python 3.12+ required"; print(sys.version)'
node -e 'if (Number(process.versions.node.split(".")[0]) < 20) throw new Error("Node.js 20+ required"); console.log(process.version)'
uv --version
npm --version
git --version
curl --version

if [ "$SKIP_INSTALL" != "1" ]; then
  for command in hermes omp codex claude codebase-memory-mcp agentmemory skills \
    agentic-bootstrap agentic-install-agents agentic-install-skills-mcps \
    agentic-configure-agent-mcps agentic-stack-doctor \
    agentic-skill-drift; do
    if command -v "$command" >/dev/null 2>&1; then
      echo "Clean-host precondition failed: $command is already on PATH" >&2
      exit 1
    fi
  done
  for path in .hermes .omp .claude .claude.json .codex .agents .config/hermes .config/omp; do
    if [ -e "$HOME/$path" ] || [ -L "$HOME/$path" ]; then
      echo "Clean-host precondition failed: $HOME/$path already exists" >&2
      exit 1
    fi
  done
  echo "Clean-host preconditions passed: no agent binaries or configuration"
fi

_python_script="$(mktemp "${TMPDIR:-/tmp}/agentic-env-smoke-check.XXXXXX")"
cleanup() {
  cleanup_run_log
  rm -f "$_python_script"
}
trap cleanup EXIT

cat >"$_python_script" <<'PY'
import subprocess

from agentic_env.common import version_at_least
from agentic_env.stack_metadata import SKILLS_CLI_PACKAGE, STACK_VERSION_FLOORS

version = subprocess.check_output(
    ["npx", "--yes", SKILLS_CLI_PACKAGE, "--version"], text=True,
).strip()
floor = STACK_VERSION_FLOORS["skills"]
assert version_at_least(version, floor), (
    f"skills CLI below the reviewed floor {floor}: {version}"
)
print(f"skills CLI: {version}")
PY

if [ "$SKIP_INSTALL" != "1" ]; then
  echo "[2/5] Installing agentic-env CLI"
  run_cmd "uv tool install --force --python \"$_python\" ."
  echo "[3/5] Running one-shot bootstrap"
  run_cmd "agentic-bootstrap"
  # Skill destinations do not require the corresponding agent CLIs.
  for command in codex claude hermes agentmemory codebase-memory-mcp; do
    if command -v "$command" >/dev/null 2>&1; then
      echo "Default bootstrap installed the opt-in $command" >&2
      exit 1
    fi
  done
  if [ -e "$HOME/.hermes" ]; then
    echo "Default bootstrap created $HOME/.hermes" >&2
    exit 1
  fi
fi

echo "[4/5] Verifying package module entry points and installed binaries"
for module in bootstrap install_agents install_skills_mcps configure_agent_mcps \
  stack_doctor skill_drift; do
  run_cmd "uv run --frozen --python \"$_python\" python -m agentic_env.$module --help"
done

failures=0

require_command() {
  cmd="$1"
  if command -v "$cmd" >/dev/null 2>&1; then
    echo "✓ command exists: $cmd"
    if "$cmd" --help >/dev/null 2>&1 || "$cmd" -h >/dev/null 2>&1 || "$cmd" --version >/dev/null 2>&1 || "$cmd" -V >/dev/null 2>&1 || "$cmd" version >/dev/null 2>&1; then
      echo "✓ smoke callable: $cmd"
    else
      echo "✗ smoke callable failed: $cmd"
      failures=$((failures + 1))
    fi
  else
    echo "✗ missing command: $cmd"
    failures=$((failures + 1))
  fi
}

set -- omp
for command in codex claude; do
  if command -v "$command" >/dev/null 2>&1; then
    set -- "$@" "$command"
  fi
done
for command in agentic-bootstrap agentic-install-agents agentic-install-skills-mcps \
  agentic-configure-agent-mcps agentic-stack-doctor \
  agentic-skill-drift "$@"; do
  require_command "$command"
done

for command in "$@"; do
  echo "Version evidence: $command"
  "$command" --version
done

echo "[5/5] Verifying stack wiring (agentic-stack-doctor) and installed skills"
run_cmd "agentic-stack-doctor"
run_cmd "agentic-skill-drift --no-upstream --skill-profile default"
run_cmd "uv run --frozen --python \"$_python\" python \"$_python_script\""

if [ "$failures" -ne 0 ]; then
  echo "Failed checks: $failures"
  exit 1
fi

echo "Smoke test complete"
exit 0
