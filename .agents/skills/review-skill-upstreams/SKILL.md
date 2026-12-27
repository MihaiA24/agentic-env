---
name: review-skill-upstreams
description: "Manual only: carry upstream changes to the curated skill packs into agentic-env without losing local adaptations. Run when the user asks for a skills upstream review, a skills update, or a Matt, pstack, caveman, ponytail or Tstack bump."
disable-model-invocation: true
---

# Review skill upstreams

Manual only. If this skill loaded without the user asking for it, say so and stop.

An upstream review weighs every upstream change to the selected skills since each pack's pin, and keeps every local adaptation. Each upstream change gets one verdict:

- **take**: apply it as written.
- **translate**: apply its intent in our wording (native loading lines, `CONTEXT.md` names, effect gates).
- **covered**: a local adaptation already does it; record why.
- **reject**: it conflicts with a decision or touches only Cursor or Claude routing; record why.

Each pack's `UPSTREAM.md` lists its local adaptations; read it before judging that pack. The human runbook for this review is [`guides/review-skill-upstreams.md`](../../../guides/review-skill-upstreams.md).

Effects: edits land in a dedicated worktree. Creating its branch, commits, pushes, PRs, `./local-ci.sh` and roster changes in `agentic_env/skill-packs.json` each need the user's own request.

## Packs

| Pack | Pin | Upstream path → vendored path | Provenance |
|---|---|---|---|
| `mattpocock` | `upstream.ref` | `skills/{engineering,productivity}/<name>/` → `agentic_env/vendored/mattpocock/skills/<name>/`; `domain-modeling`'s `renames` maps `GLOSSARY-FORMAT.md` → `CONTEXT-FORMAT.md` | `agentic_env/vendored/mattpocock/UPSTREAM.md` |
| `pstack` | `upstream.ref` | `pstack/skills/<name>/` → `agentic_env/vendored/pstack/skills/<name>/` | `agentic_env/vendored/pstack/UPSTREAM.md` |
| `caveman`, `ponytail` | tag in `source` | installed from upstream, no vendored copy | DECISIONS §6 update paragraph |
| first-party (`./skills`) | none | none | none |

Two skills were ported by hand from packages outside their pack. Each skill's `derived_from` in `agentic_env/skill-packs.json` names the origin repo, the last reviewed ref and the origin paths, and drift's **Derived** column compares that ref with the origin's latest:

- `code-review/STANDARDS.md` condenses cursor/plugins `pstack/skills/principle-*`.
- `review-loop` adapts t3dotgg/tstack `skills/sol-loop` and `skills/council`.

`resolving-merge-conflicts` has no upstream since Matt's `daa01d8`.

## 1. Worktree

Skip this step when the session already runs in a worktree whose branch starts at the current `origin/main` and where `git status --short --untracked-files=all` prints nothing. Otherwise ask the user before you create the branch and worktree:

```bash
git fetch origin
git worktree add ../agentic-env-skills-review -b chore/skills-upstream-review-<yyyy-mm> origin/main
cd ../agentic-env-skills-review && uv sync --frozen
```

Run every later command from the worktree root. Done when `uv sync --frozen` exits 0.

## 2. Drift

```bash
uv run --frozen agentic-skill-drift --no-installed
uv run --frozen agentic-skill-drift --no-installed --pack <pack> --diff --json > <tmp>/<pack>.json
```

The JSON carries `pinned_ref`, `latest_ref` and, per skill, the pinned → latest diff and the `derived_diff` of its `derived_from` origins. Done when you hold a list of every skill with `changed` or `absent` under **Upstream** or **Derived**, and every pack whose `pinned_ref` differs from `latest_ref`. `Local/upstream different` alone is our adaptations, not work.

## 3. Read the changes

Clone each upstream once: `git clone --filter=blob:none https://github.com/<repo> <tmp>/<repo>`. Fix the target `<to>` once per upstream and use it in steps 3, 4 and 6: a pack's `latest_ref` from the step 2 JSON, or for a `derived_from` origin `git -C <clone> rev-parse origin/HEAD`. For each pack behind its latest ref, and for each `derived_from` origin with **Derived** `changed` or `absent` (`absent`: find where the ported paths went, or record that the origin is gone):

```bash
git -C <clone> log --format='%h %cs %s' <pin>..<to> -- <selected upstream paths>
git -C <clone> show <sha> -- <path>
```

Matt's `.changeset/*.md` entries state each change's intent. List the packages that appeared upstream since the pin too: `git -C <clone> diff --name-only --diff-filter=A <pin>..<to> -- '*/SKILL.md'`.

Done when every commit touching a selected package or a `derived_from` path has a verdict with a one-line reason, and every new upstream package is listed.

## 4. Merge

Merge each vendored pack that is behind its latest ref:

```bash
uv run --frozen python -m agentic_env.skill_merge --pack <pack> --to <to> [--skill <name> ...]
```

For each roster skill it three-way merges every file changed between the pin and the latest ref into the vendored copy, with the pinned file as the base. It applies the skill's `renames`, copies files new upstream, deletes files upstream deleted that carry no local change, and lists what needs a hand: conflicts, which it leaves as diff3 markers, and changes it cannot place. Exit 0 means a clean merge. It never edits the manifest.

Resolve each conflict with the upstream intent in the local form: upstream "call the Skill tool with X" becomes ours "load the `X` skill (OMP: `read skill://X`; Hermes: `skill_view X`)"; upstream `GLOSSARY` names stay `CONTEXT`; `setup-matt-pocock-skills` stays `docs/agents/issue-tracker.md`. A **covered** or **reject** verdict undoes only that change's hunks. Restore a whole file with `git checkout -- <path>` only when every change to it is covered or rejected.

Port `derived_from` changes by hand: a `principle-*` rule change into `STANDARDS.md`, a `sol-loop` or `council` change into `review-loop/SKILL.md`.

Done when `uv run --frozen pytest -q tests/test_vendored_packs.py` passes and every hunk of `git diff agentic_env/vendored` traces to a verdict. Those tests catch conflict markers, untranslated upstream wording, missing manual-only guards, and any line the `KEPT` table records that a merge dropped.

## 5. Decisions for the user

Ask the user about each of these, with options and one recommendation, and wait for the answers before step 6:

- a new upstream package: adopt it only when a job in the DECISIONS §6 routing table lacks a method, otherwise leave it out with a reason;
- an upstream change that contradicts this repo's own practice or a DECISIONS entry.

Do not edit `skill-packs.json` rosters or `dropped` for them. Done when the user has answered each item and each answer is written down for the final reply.

## 6. Pins and baseline

Set each pack's pin in `agentic_env/skill-packs.json`, and each reviewed `derived_from` ref, to its `<to>`. Then record the reviewed state:

```bash
uv run --frozen python -m agentic_env.skill_drift --pack <pack> [--pack <pack> ...] \
  --no-installed --no-upstream --update-baseline
```

Use this checkout's module, never the installed `agentic-skill-drift`. Done when it exits 0 and `uv run --frozen pytest -q tests/test_vendored_packs.py` passes.

## 7. Records

- Each vendored pack's `UPSTREAM.md`: one dated paragraph or bullet naming each change with its verdict, the new packages left out and why, and any adaptation bullet the merge changed. The pin itself lives only in the manifest.
- `KEPT` in `tests/test_vendored_packs.py`: a line that proves each adaptation the merge added or changed.
- `DECISIONS_AI_TOOLING.md` §6: an `**Update of <date>:**` paragraph after the last one, with the new refs and what changed for users.
- `guides/skill-routing.md` and `guides/poteto-workflow.md`: only where a skill's trigger, invocation or effects changed.

Done when `rg -n '<old ref>'` across the repo hits only historical paragraphs.

## 8. Checks and report

```bash
uv run --frozen pytest -q
uv run --frozen agentic-skill-drift --no-installed
uv run --frozen python -m agentic_env.skill_scan
```

`skill_scan` runs SkillSpector on each roster skill that differs from `origin/main` and prints the warnings the change introduced, or every warning for a new skill. Exit 1 means there are warnings to read. Read each one in its file and give it a verdict: **harmless**, with the reason, or **risk**, which the user decides on. Exit 2 means the scan is incomplete and proves nothing: fix the cause and rerun it.

Done when pytest passes, drift exits 0, and every `skill_scan` warning has a verdict. Fix failures and rerun all three.

Report per pack: old → new ref and the verdict list; the step 5 decisions; the checks and their results, with each scan warning and its verdict. Then offer `./local-ci.sh` with its `local-ci.attestation` commit and a commit or PR, and run none of them unasked.
