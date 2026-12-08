#!/usr/bin/env sh
set -eu
CDPATH= cd -P -- "$(dirname "$0")"

set -- agentic_env tests omp/acp_smoke.py
[ ! -d evals ] || set -- "$@" evals

uv run --frozen ruff check "$@"
uv run --frozen ruff format --check "$@"
uv run --frozen mypy "$@"
uv run --frozen vulture "$@" vulture_whitelist.py
