# Review skill upstreams

Use this guide to bring upstream changes to the curated skill packs into this repository without losing its local adaptations. The agent merges the changes through the project skill `review-skill-upstreams`. You start the review, make the choices it raises, and check the result.

## Check whether a review is due

From the repository root, run:

```bash
uv run --frozen agentic-skill-drift --no-installed
```

- If it exits 1 and the **Upstream** or **Derived** column shows `changed` or `absent`, run the review.
- If it prints `<pack>: pinned <ref>, upstream at <ref>`, run the review even when it exits 0: upstream moved past the pin and may have added a skill or changed a file's executable bit. The agent lists each new upstream skill for you to decide on.

The **Derived** column covers the skills ported by hand from another repository: `review-loop` from Tstack's `sol-loop` and `council`, and `code-review/STANDARDS.md` from pstack's `principle-*` skills.

## Run the review

1. Create a worktree from the current `main`:

   ```bash
   git fetch origin
   git worktree add ../agentic-env-skills-review -b chore/skills-upstream-review-<yyyy-mm> origin/main
   cd ../agentic-env-skills-review
   uv sync --frozen
   ```

2. Start OMP in the worktree and run `/skill:review-skill-upstreams`. The skill lives in `.agents/skills/`. For other harnesses, see [Invoke skills in your harness](poteto-workflow.md#invoke-skills-in-your-harness).
3. Answer the choices the agent raises. Each comes with options and a recommendation. Expect two kinds:
   - a new upstream skill, which joins the roster only when a job in [Decisions §6](../DECISIONS_AI_TOOLING.md#6-skills) lacks a method
   - an upstream change that contradicts this repository's own practice

The agent edits the worktree only. It does not commit, push, open a PR, run `./local-ci.sh` or change the roster unless you ask.

## Check the result

1. Read `git diff agentic_env/vendored`. Every hunk matches a change named in the new dated paragraph of that pack's `UPSTREAM.md`. The agent produced most hunks with `python -m agentic_env.skill_merge`. It three-way merges each upstream change into the vendored file and leaves conflict markers where the change and a local adaptation edit the same lines.
2. Check that the local adaptations listed in each `UPSTREAM.md` survived. `tests/test_vendored_packs.py` fails on conflict markers, on upstream's `Skill tool`, `GLOSSARY` or `setup-matt-pocock-skills` wording, on a manual-only skill without its `Manual only:` guard, and on a file that lost a line its `KEPT` table records: a native loading line, a gate on commits, pushes, PRs or tracker writes, a `CONTEXT.md` name or a tracker reference. Check any adaptation the table does not list yourself.
3. Run the checks:

   ```bash
   uv run --frozen pytest -q
   uv run --frozen agentic-skill-drift --no-installed
   uv run --frozen python -m agentic_env.skill_scan
   ```

   Drift exits 0 when no selected skill and no `derived_from` origin changed upstream after its recorded ref, and no source differs from its recorded fingerprint. A skill without a recorded fingerprint shows `new` and does not fail the check.

   `skill_scan` looks for dangerous content in the skills you changed or added, and prints only the warnings that `origin/main` does not have. It exits 0 when there are none and 1 when there are warnings to read. Most are false alarms, so read each line in its file. Exit 2 means the scan is incomplete.

## Finish the branch

1. Commit the review. The gate tests the committed `HEAD` only.
2. Run `./local-ci.sh` and commit `local-ci.attestation`, as [Local gate](../README.md#local-gate) describes.
3. Push the branch and open a PR.
4. After the merge, remove the worktree with `git worktree remove ../agentic-env-skills-review`.

## Review by hand

The [skill file](../.agents/skills/review-skill-upstreams/SKILL.md) lists the commands for each step, the path map for each pack, and the check that ends each step. Follow it in order when no agent is available.
