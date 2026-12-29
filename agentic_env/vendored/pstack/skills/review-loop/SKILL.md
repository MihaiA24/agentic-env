---
name: review-loop
description: "Manual only: review a change in rounds with one or more models until a gate passes. Use for /review-loop, a review council, panel, or second-model review. Supports findings-only review; authorized fixes stay in the working tree."
disable-model-invocation: true
---

# Review loop

Other models review a frozen snapshot of the change. Check their findings yourself. In a fix loop, make the smallest in-scope fix and send it back until the gate passes or the budget ends. Reviewers are tool-less OMP processes: each reads one prompt file and reports.

Manual only. If this skill loaded without the user asking for it, say so and stop before spending reviewers. A user-invoked recipe that names `review-loop` is a real invocation.

Hold scope. Repeated review pulls a change wider: make the smallest fix that answers a finding, and decline the rest with a reason.

Requires the `omp` CLI on `PATH`, whichever harness drives, and the `code-review` skill for its snapshot helper.

## 1. Gate

Read the gate from the request. The user's numbers win.

If the request or calling recipe says findings only, report only, or no edits, keep the candidate unchanged. Run one review round. Validate each finding. Report the findings without applying fixes.

| The request says | Mode | Gate |
| --- | --- | --- |
| No model, or one | Single reviewer | `VERDICT: APPROVE` with no blocker or should open; 3 rounds |
| "council", "panel", several models | Panel, one model per provider | The same, from every reviewer |
| "until 9/10", "at least 8.5" | Either | Every reviewer's score at or above the number |
| "max 5 rounds" | Either | That round cap |
| "add X once Y reaches 8.5" | Staged panel | X joins the round after Y's score meets the number, and its first round is a full review |

A round is one full pass by that round's reviewers. A fresh review after fixes is the next round.

## 2. Brief

Run `git status --short`. The change under review is the paths this task touched; unrelated edits sharing the working tree stay out. Ask when ownership of a path is unclear.

Base: with a PR or MR, `gh pr view --json baseRefName` or `glab mr view`, then `git merge-base HEAD origin/<base>`. Without one, the merge-base with the default branch, or the ref the user names.

Run the covering checks in read-only mode before sending anything. Skip checks that would edit the candidate and name them. Record failures in the brief; preflight never fixes them. Then show the brief to the user:

- **Intent**: what the change is for, in one or two sentences.
- **Out of scope**: what reviewers leave alone (platforms, paths, follow-ups).
- **Checks**: what ran and the results; missing or already-failing checks named as such.

When intent or scope is your guess, ask before round 1. Every round grades against the brief, so a wrong one wastes them all.

## 3. Reviewers

1. Models the user named, resolved to exact selectors with the `selector` field of `omp models find <substring> --json`.
2. Otherwise, from `omp models --json`: for a single reviewer, the newest flagship of a provider other than the one driving this session; for a panel, the newest flagship from each of up to three providers.

A `:level` suffix sets reasoning effort (`<provider>/<model>:high`). Report a named model that is missing, or a panel that reaches one provider only, and wait for the user's choice of replacement.

## 4. Round

Freeze the change with the snapshot helper `code-review` owns (`skill://code-review/scripts/review_snapshot.py` in OMP, `skill_view` in Hermes):

```
python3 <helper> --base <base> --mode wip --path <path> [--path <path> ...] \
  --reviewer <selector> [--reviewer <selector> ...] --output <run>/round-N/snapshot
python3 <helper> --verify <run>/round-N/snapshot
```

Name every reviewer of the round with `--reviewer`, by its selector. If the user picks a replacement, freeze again with the new names into a new directory and use that snapshot from then on: `candidate`, the id of the exact base, scope and diff, stays the same, so finished reports still count.

`--mode wip` takes committed, staged, unstaged and untracked content under those paths without staging or committing; `--mode refs --head <ref>` reviews committed work only. `<run>` is a new directory outside the repository. An empty `diff.patch` means the scope is wrong: stop and resolve it.

Write `<run>/round-N/prompt.md`. It is all a reviewer sees, so inline everything:

```
Review only. Report findings; you have no tools.
Intent: <intent>
Out of scope: <scope>
Checks: <results>

Find bugs, broken callers and mismatch with the intent. Skip style unless it
hides a bug. Hold to the smallest change: flag code, guards, or low-value or
redundant tests the intent does not need, and name the fix (delete, trim or
fold). Do not ask for permanent tests on rare cases, UI polish or nits, nor
lower a score for a missing test on a narrow fix that Checks prove; ask for a
test only when you name the realistic future regression and why existing
checks miss it. Other paths, rare cases, small perf, extra compat: nit.
blocker = the intended case is wrong. should = a real bug callers will hit,
inside the intent. nit = the rest.
If a file you need was not supplied, name it instead of guessing.

Reply:
VERDICT: APPROVE or CHANGES
SCORE: <n>/10    (include this line only when the gate is a score)
S1 [blocker|should|nit] <file>:<line> <claim>. Fix: <suggestion>
(one line per finding, stable ids)
COVERAGE: {"candidate": "<candidate>", "reviewed": ["M src/a.py", "D src/old.py"], "skipped": {"A data/big.json": "generated fixture"}}
(last; list every entry under Files once: reviewed if you read its whole diff,
else skipped with the concrete reason)

## Files
<each key of `changes` in manifest.json; a rename is a D and an A>

## Diff
<contents of diff.patch>

## Context
<each file under tree/ a reader needs, headed by its path>
```

From round 2, freeze with round 1's resolved `base` and the same scope, plus any path the fixes added. Then run the check below on the new snapshot with the earlier reports. For each reviewer it shows:

- **No `missing` and no `problems`**: it already reviewed this exact change, so don't ask again, whatever its score. If an id is still disputed, send only that id and your evidence, and ask for a new VERDICT without a COVERAGE line.
- **Otherwise**: under Files, list only its `missing` entries (none, when a fix only undid something or only the scope grew). Add above the diff: the ledger, the change since the previous round (`git diff --no-index <previous>/tree <current>/tree`), and "Review open ids and changed code only. Mark each old id `resolved` or `still open: <reason>`."

A reviewer joining late gets the full round 1 form instead, built on the current snapshot, in its own runner call with its own `--output` directory.

When the material is too large for one prompt, split it into named scopes, each entry in one scope only, and run every reviewer over each scope, with that scope's entries under Files. Apart from a late joiner, all reviewers in a round get the same bytes.

Dispatch as one background job:

```
python3 <this skill's directory>/scripts/run_reviewers.py \
  --prompt <run>/round-N/prompt.md --output <run>/round-N/reviews \
  --model <selector> [--model <selector> ...] [--attach <screenshot.png> ...]
```

It writes one `reviewer-N.review.md` per reviewer, and `reviewers.json` with each requested selector, the provider and model that answered, and any substitution. `--attach` sends images to every reviewer, for UI work; the runner copies them into the output directory before dispatch and records each copy's hash, so every reviewer sees the same bytes. Exit 2 means too few models answered in that call (one when the call names one model, two distinct when it names more); exit 3 means no `omp` CLI. Both block the round: report the failure. A timeout, an error or an empty reply is never an approval. The runner refuses an existing `--output` directory, so give each retry a new one.

The runner counts one call at a time. When a panel round takes several calls, such as a late joiner or a retry, count the distinct models across their `distinct_models` lists, which leave out reviewers that failed. Fewer than two blocks the round, even when every call exits 0.

Then check the round, before you edit anything:

```
python3 <helper> --check <run>/round-N/snapshot [--prior <run>/round-M/snapshot ...] \
  --report <selector>=<run>/round-N/reviews/reviewer-1.review.md [--report ...] \
  > <run>/round-N/record.json
```

Pass every COVERAGE report each reviewer gave, across split scopes and earlier rounds, with one `--prior` per earlier round. Pass a file only under the selector its first line names as `requested`: the helper refuses one file for two reviewers, but it cannot tell who wrote a copy. Files with the same bytes on both sides stay covered, but only on the same base and for a reviewer the earlier snapshot named.

Exit 0 means every entry is accounted for: each named reviewer read it or skipped it with a reason, and the source still matches. It is not an approval: the verdicts and the gate decide that, and a skipped entry was not reviewed. Exit 1 means the snapshot changed or the check could not run. Exit 3 blocks the round, and the record says why: `missing` or `problems` for a reviewer that did not finish, `stale` for files that changed since the freeze.

A report with a problem counts for nothing, so leave it out and run the check again without it. Then, within the user's budget, send that reviewer exactly the `missing` entries it now prints, once, in a new runner call, and check again with the reply added. Never write or correct a COVERAGE line yourself. If it is still incomplete, report the round as blocked.

## 5. Answer findings

Check each finding against the code yourself and set its severity yourself. A caller that cannot pass the bad input, another path, a rare case, a preference, or a bare "add a test" that does not clear the repo's testing bar is a nit, whatever label it arrived with.

Findings-only runs stop at a validated ledger. Report in-scope findings as open, with the suggested fix and its evidence. The fix steps below apply only to a fix loop.

- **Agree**: the smallest fix. Prefer deleting or narrowing over a new helper, option, lock or cache. Prove the fix with a repro, a throwaway test or a runtime check. Commit a permanent test only when it clears the repo's testing bar, and delete throwaway repro tests after verifying. Never add a test to satisfy a nit.
- **Disagree**: say why with evidence (`file:line`, a test, output).
- **Out of scope or nit**: decline in one line and list it as a follow-up.

Keep a ledger across rounds: id, reviewer, severity, outcome (`fixed`, `disagree`, `declined`) and evidence. Re-run the checks, freeze the change again as in step 4 (the next round reuses this snapshot), and compare `git apply --stat` on its `diff.patch` with round 1's, from the repository root: the snapshot counts new files and leaves out unrelated edits. If review grew the diff, first cut what the intent does not need; if it is still meaningfully larger than before the review, stop and ask the user before another fix or round. Agree because the finding is right, never to end the loop, and never add tests or extract helpers only to raise a score once the real bugs are fixed.

## 6. Next round or stop

Start another round while budget remains and the gate is unmet: a blocker or should is open, behaviour changed since the last verdict, or a score is under the number. Declined nits, comment-, doc- or format-only fixes, and deleting or trimming low-value tests need no new round.

Stop on the first of:

- **Gate met**: every reviewer meets it, the round's `--check`, run again now, exits 0, and you hold no concern of your own.
- **Edited after the approval**, only in ways that need no new round: the gate is not met for the current code. Report the approval for the reviewed `candidate`, and list the later edits as unreviewed.
- **Stuck**: an item is still disputed after two replies. Show both sides in two or three lines each; the user decides.
- **Diff grew**: still meaningfully larger than before the review after cutting. Show what grew and why; the user decides.
- **Budget ended**: report what is open. A spent budget, a blocked round or a stale record is not an approval.

## Effects

In a fix loop, fixes go to the working tree after findings. In findings-only mode, checks, scope discovery, and the review itself leave the candidate unchanged. Write prompts and reports outside the checkout. Commit per round, push, or edit a PR description only when the request names that step.

## Report

One row per reviewer, named by the model that answered, then the ledger, the diff size before and after, and what stays open:

```
| Reviewer | Round 1 | Round 2 |
| --- | --- | --- |
| <provider>/<model> | CHANGES 7/10 | APPROVE 9/10 |
```

Write `no score` where a reviewer gave none. Call the review multi-model only when the `distinct_models` lists of a round name two or more models between them.

Below the table, give the last round's record: its path, the `candidate`, complete or not, each stale entry, and, under "Not reviewed", each skipped entry with its reviewer and reason. Never call a stale or skipped path clean. Without a complete record, say the review is incomplete, whatever the verdicts say.

Adapted from Tstack's `sol-loop` and `council` (MIT, see `LICENSE`).
