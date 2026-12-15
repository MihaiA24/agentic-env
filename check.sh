#!/usr/bin/env sh
set -eu
CDPATH= cd -P -- "$(dirname "$0")"

set -- agentic_env tests omp/acp_smoke.py evals .agents/skills/verify-agentic-env/verifier \
  .agents/skills/verify-agentic-env/test_smoke.py

uv run --frozen ruff check "$@"
uv run --frozen ruff format --check "$@"
uv run --frozen mypy "$@"
uv run --frozen vulture "$@" vulture_whitelist.py
