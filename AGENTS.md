# agentic-env

- Policy and wiring: `DECISIONS_AI_TOOLING.md`. Skill invocation and routing: its §6.
- Vendored skills: `agentic_env/vendored/<pack>/skills/<name>/SKILL.md`; local adaptations in each pack's `UPSTREAM.md`. Packs and profiles: `agentic_env/skill-packs.json`. Repo-owned skills: `agentic_env/skills/`.
- Upstream review of the curated packs: project skill `.agents/skills/review-skill-upstreams/`, runbook `guides/review-skill-upstreams.md`.
- After adding or changing a curated skill, run `uv run --frozen python -m agentic_env.skill_scan` and read every warning it prints in its file.
- Guides for applying the stack to other repositories: `guides/`.
- Local gate: run `./local-ci.sh` once when a branch's work is done, not per commit, then commit `local-ci.attestation` (README "Local gate"). While working, run `sh ./check.sh` for static checks and `uv run --frozen pytest -q` for Python tests.
- Python style: ruff owns formatting and lint (`[tool.ruff]` in `pyproject.toml`). Run `uv run --frozen ruff check --fix <files>`, then `uv run --frozen ruff format <files>`, then edit by hand only what they leave.
