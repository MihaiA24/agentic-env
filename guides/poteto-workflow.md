# Apply the pstack workflow to a repository

This guide sets up one repository so that agents can prove their own changes. You add static guardrails, generate a `/verify-<app>` skill whose CLI launches, drives, and checks the app, and point every agent at it.

Do step 0 once per host and steps 1–4 once per repository. Step 5 is the daily loop and step 6 is the upkeep. Step 7 applies only when the problem or design is unclear.

[About the pstack workflow](poteto-workflow-background.md) summarises Lauren Tan's articles, talk and post, lists what this stack uses in place of her tools, and gives the reasons behind steps 1–4 and 6. You can follow the steps without it.

## The short path

For an app that already runs, this is the minimum. Each linked section has the prompt and what to check.

1. Refresh the host once: [step 0](#0-prepare-the-host).
2. Make one command run every static check: the first prompt in [Add static guardrails](#add-static-guardrails).
3. Create the verifier, correct its inventory, and read its hand-off: [step 2](#2-create-the-verifier-and-its-cli).
4. Add one to three checks for the behavior you most need to keep. Approve them in a new session, then commit them: [step 3](#3-add-checks-and-approve-them-with-a-fresh-agent).
5. Paste the rules from [step 4](#4-point-every-agent-at-the-verifier) into `AGENTS.md`, then merge the verifier, its checks and the rules.

Then work from the prompts in [step 5](#5-build-with-the-verifier).

## 0. Prepare the host

Set up the host once with the [README runbook](../README.md#refresh-skills-on-an-existing-omp-host), or the [copy route](../README.md#python-only-copy-on-windows) on Windows. The runbook's `agentic-bootstrap` updates the agents and refreshes the skills, and its final doctor flags anything left. An older Claude Code can ignore the `AGENTS.md` rules from [step 4](#4-point-every-agent-at-the-verifier). Start your agent in the project's root.

Before step 2, make sure the runtime loads the current `create-verification-skill`:

- **Managed install:** If you declined the generator in the converge picker, bootstrap does not offer it again. From a refreshed management CLI, select it explicitly: `agentic-install-skills-mcps --skill-pack pstack --skill create-verification-skill --yes`. Keep the default targets so OMP can read the canonical `~/.agents/skills` store.
- **Standalone copy:** Use the [standalone refresh procedure](../README.md#verify-and-refresh-standalone-copies). Bootstrap does not refresh these copies, and the Python-only copier refuses to overwrite one.
- **Check discovery:** In a fresh project session, load the skill by name without running its recipe. Check the exact `SKILL.md` path and compare it with the reviewed source. In OMP, `omp skill list --json` shows the source path and `omp read skill://create-verification-skill` shows the text. If OMP loads an older copy from `~/.omp/agent/skills`, resolve the shadowing using the [OMP runbook](../README.md#refresh-skills-on-an-existing-omp-host). OMP 19.3 does not read `~/.claude/skills`.

### Invoke skills in your harness

The prompts below write `/name`. Use your harness's form:

| Harness | Invoke | Project skills |
|---|---|---|
| OMP | `/skill:<name>` | `.agents/skills/` |
| Claude Code | `/<name>` | `.claude/skills/`. The step 4 `AGENTS.md` lines point the agent at `.agents/skills/`; to type `/verify-<app>`, link `.claude/skills/verify-<app>` to `../../.agents/skills/verify-<app>` |
| Codex | `$<name>` | `.agents/skills/` |
| Hermes | `/<name>`; `/skill <name>` when a Hermes command has the same name | `.agents/skills/`, after you run `hermes skills trust` for the repository yourself |

pstack skills are manual-only, except `/technical-writing`, which the agent also loads when a document is the deliverable. Some load others by name: `/teach` loads `/how`, `/why` and `/unslop`; `/recall` loads `/unslop`; `/blast-radius` loads `/unslop`, plus `/review-loop` for a big change; `/technical-writing` loads `/unslop`. OMP, Codex and Hermes let the skill you invoked load them. [Claude Code loads a manual skill only when your message names it](https://code.claude.com/docs/en/skills#control-who-invokes-a-skill), even when another skill asks for it. In Claude Code, name every skill the recipe loads in the same message, each as a separate word with no punctuation attached: `/teach me how sessions expire. Run /how /why and /unslop as needed`.

## 1. Get one user path running

The verifier needs a working app to drive. For an existing app, go to [Add static guardrails](#add-static-guardrails). Before generating files, step 2 checks startup in isolation and reports any blocker without fixing product code.

For an empty repository, pick a stack you can control well and one useful outcome. For what makes a stack controllable, see [Part 1: verification is the foundation](poteto-workflow-background.md#part-1-verification-is-the-foundation). Then build the smallest working path:

```text
Build the smallest working path for [user outcome] with [stack].
Before starting it, set up disposable data and a safe environment.
Prevent the app from loading my .env or credentials. Prove the outcome
through the real UI or public API and document how to launch it.
```

Commit this first version before step 2, because the two-checkout proof there starts from a commit.

### Add static guardrails

Set up types, lint rules, a formatter, dead-code detection and import boundaries before agents write much code in the repository. This section has two prompts. Send the ones that apply, in this order.

1. One command may already run every check locally and in CI: the compiler's strict mode, the linter and the formatter as errors, a check for dead code, and a check that forbids imports between your layers. If it does, and you have seen each check fail on a violation and pass without it, skip this prompt. Otherwise, turn on what the stack already ships:

   ```text
   Turn on [compiler]'s strict mode, [linter], [formatter] and a check for
   dead code and unused exports in this repository, as errors. Forbid
   imports between [layers]. Fix the violations if there are few;
   otherwise fail only on new ones. Make one command run every check, and
   point CI at it. Ask before adding a dev dependency. Show me each check
   failing on a scratch violation, then passing after the revert.
   ```

   Name the layers that must not import each other, such as Electron's main-process and renderer directories, or delete that sentence.

2. For each misuse that you have already corrected agents on here, and that `/correct` has not banned yet, run `/correct`. If you have none, skip this prompt. [Step 6](#6-keep-the-verifier-sharp) covers the mistakes that agents make later.

   ```text
   /correct I have corrected agents for [pattern] here, as in [commit or
   file]; use [replacement] instead. Ban it in [directories].
   ```

`/correct` is in the `default` profile. It adds each ban with the repository's own tools and proves that each new check fails on that past mistake. No disable comment can turn a ban off. The agent can propose an exception scoped to one file in the lint configuration. You decide whether to apply it yourself.

## 2. Create the verifier and its CLI

```text
/create-verification-skill for this repository. Show me the evidence
for the feature you prove. Start the hand-off with a short summary in
plain language: the stack and surfaces you identified, what the CLI
can do, which features are mapped, and what is unproven or unmapped.
```

The skill needs your input at these points:

1. **Review the inventory.** The skill reads the repository and shows the stack, each surface with its features, the proposed driver and debug tools, and the features it will map first. Tell it what is missing or wrong. If it proposes a dev-only sidecar or debugger bridge, agree to it before generation. The startup preflight uses disposable state, not your `.env` or credentials. If the agent starts writing project files before showing the inventory, stop and check the loaded generator using [step 0](#0-prepare-the-host).
2. **Read the hand-off.** The skill has written `.agents/skills/verify-<app>/`: a `SKILL.md`, the driver CLI, a smoke test, and a map of the three to five features users reach most. It has proved one feature end to end, run every other recipe and debug command once, and run the smoke test by explicit path. It has observed the failure JSON and cleanup after a failed smoke step. It has tested the same candidate in two checkouts, including uncommitted inputs, and shown the overlap, refusal, and reacquisition results its isolation rules promise. Read the evidence for the proved feature. The hand-off also lists:
   - Recipes marked unproven. A recipe that fails for a reason outside the repository, such as a missing system tool, comes with the command that failed.
   - Environments this machine cannot provide, such as another OS, a desktop session, or an external service. For each one the hand-off proposes a way to recreate it, such as a container image, a VM, or an emulator. The skill installs nothing, and you choose which proposal to use.
   - Every variant, feature, and surface that the map leaves out, including each documented variant that no recipe drives. The hand-off asks which to map next.

When the evidence is right, commit the verifier.

Spend time on this step. [The CLI matters most](poteto-workflow-background.md#step-2-the-cli-matters-most) says why, and describes what the CLI and the feature map contain.

## 3. Add checks and approve them with a fresh agent

A check pins a scenario you will maintain: a concrete behavior, an end-to-end use case or a performance measurement. Add checks only for the scenarios you want locked down; the drive commands and the feature map cover the rest.

```text
Add a check to the /verify-<app> CLI for each scenario below. A check
uses fixed input, seeds and clock, compares the result with an
expected result, exits non-zero on a mismatch, and prints JSON with
the difference and the evidence path. `check all` runs every check,
prints one JSON summary with each check's result, and exits non-zero
if any check fails. A performance check takes a baseline ref,
alternates at least five runs of each side, confirms the work ran,
reports median and spread, and exits non-zero when the slowdown is
above its limit. Propose that limit; I approve it later. List each
check in the verifier's SKILL.md with its command, what it covers and,
for a performance check, its limit. Reuse the repository's own runner
and tests. Show me the evidence for each check.
Scenarios: [behaviors, end-to-end use cases, performance measurements]
```

Without a scenario list, ask it to propose scenarios from the feature map and pick the ones you will maintain. For a batch job such as Spark, a check runs the job on fixture input and compares its output, ignoring row order unless order is part of the contract.

Trust a check once you have seen it pass on the right result and fail on a wrong one, run by an agent that knows only the skill. For a performance check, first make sure the machine is otherwise idle: in one trial on a busy machine, identical code measured 16% slower. Stop the app instances the check author started, open a new session in the same checkout, and run:

```text
If this session wrote or edited any check or expected result, stop and
tell me to open a new session. Otherwise, use /verify-<app> to run every
check from a clean start, following the skill as written. Then, for each
behavior and end-to-end check, break the product code once in a scratch
change so the user gets a wrong result, not only a different message.
Leave checks, expected results and tests unchanged. Show me the check
failing on the wrong result, not on a stale-build refusal, and revert.
For each performance check, run it three times with identical code on
both sides and report the largest change in either direction. If a run
fails for any reason other than its limit, report that failure and go
to the next check. If that change reaches the proposed limit, report
that the limit is within the noise and go to the next check. Otherwise,
add a deliberate slowdown larger than the limit plus that change, show
the check failing because of the slowdown, and revert.
Report each missing command, prerequisite or step instead of working
around it.
```

Read the evidence and every expected result yourself. For a performance check, approve a limit only above the largest change, in either direction, measured on identical code, because that change is noise.

When everything is right, commit the checks: they are now the approved behavior. Otherwise, send the report back to the session that wrote the checks, fix the verifier, and run this step again. Do the same when you change a limit, because the slowdown proof covers only the limit it ran against.

## 4. Point every agent at the verifier

Add this to the repository's `AGENTS.md`, which OMP, Codex, Hermes and Claude Code read. Claude Code reads it in every session from v2.1.281 (the stack's floor is newer), but only when no `CLAUDE.md`, `.claude/CLAUDE.md` or `CLAUDE.local.md` exists in the working directory or above it. If one does, import `AGENTS.md` from it: `@AGENTS.md` in a root file, `@../AGENTS.md` in `.claude/CLAUDE.md`.

```markdown
## Verification

- `/verify-<app>` (`.agents/skills/verify-<app>/`) launches, drives and checks this app. Run the checks that cover your change and trust their result. Prove new behavior on the real user path, and show the evidence.
- Never change an approved check's input, assertion, limit or expected result yourself. When behavior changes on purpose, show me the old and new result and wait for my approval.
- When you change a feature on purpose, update its file in `.agents/skills/verify-<app>/features/` in the same change.
- Ask before committing, pushing, opening a PR, or touching production, credentials or infrastructure.
```

Keep it this short. Launch, isolation, evidence and cleanup rules live in the verifier, where agents read them when they drive the app. Keep `/verify-<app>` model-invocable, so that agents load it through the first rule.

Commit the rules. Before step 5, merge the verifier, its approved checks and the rules, so that every new branch and checkout starts with them.

## 5. Build with the verifier

Each prompt states the outcome and asks for proof. The verifier and `AGENTS.md` carry the rest.

| Job | Prompt |
|---|---|
| Feature | `Build [outcome]. Run the /verify-<app> checks that cover it, propose a check for the new behavior, and show me the evidence.` For a nontrivial change, run `/how [subsystem]` first. |
| Reported bug | `Reproduce [report] with /verify-<app> and propose a check that fails on it. Then fix the cause and show the check passing.` If the cause is unclear, use `/diagnosing-bugs`. |
| Performance | `Run the /verify-<app> performance check for [scenario] against [baseline ref]. Trace it to find what limits it, make one targeted fix, and run it again.` If no check covers the path, ask the agent to trace it and propose one first. Run `/benchmark-checklist` before you report the number. |
| Check the agent's reasoning | `/teach me why you implemented it this way and not [alternative].` |
| Review | `/code-review [paths] in WIP mode against [baseline commit]. Use [ticket or brief] as the spec.` Without a baseline it uses the PR's base or the default branch. Without a spec it still reviews for standards and bugs. |
| Pull request | `/pr for this branch. As evidence, show the before and after that best prove the change, with the command that reproduces them, and screenshots for a UI. Link longer output, and say what is unverified.` |
| Ticket to PR/MR | `Take [ticket] to an open PR/MR, on a new branch from [base]. Implement it and prove it with /verify-<app>. Run /code-review against [base] with the ticket as the spec, fix what it finds, and review the fixes. Then commit, push and open the PR/MR with a /pr body. Watch CI and report the result. Stop before merging.` |
| Review comments | `List every unresolved comment on [PR/MR]: threads, review bodies and plain comments. Mark each one as a fix, a false positive (with the code that shows it) or intended, and wait for my pick. Then fix, re-verify, review the fixes, and show me the replies before you post them. Leave the threads of rejected human comments open.` |
| Ready to merge? | `Is [branch] ready to merge into [base]? Run /code-review before you answer.` |

Sending the ticket prompt approves that branch, commit, push and PR/MR, and nothing after them.

Proof shows the action and its result. For a UI that is screenshots before the action and of the end state, with a video when the states in between matter. For a CLI it is the command, output and exit status, and for a service the requests, responses and stored state.

A proposed check is trusted only after you approve it as in step 3.

`/code-review` freezes a snapshot that includes uncommitted and untracked files, so you do not need to commit first. A repository with no commits has no baseline; ask for a direct read-only review of the files instead.

Only one agent drives an app instance at a time. Before working in parallel, check the verifier's two-checkout proof for the same candidate. Give each agent its own checkout when the proof shows independent ports, profiles, and data. A verifier that shares a resource across checkouts, such as an iOS simulator or a sibling server, holds its lock from launch through cleanup, including during `doctor`. Its proof shows the second run refused with the holder named, then successful after cleanup. Agents take turns on that resource.

## 6. Keep the verifier sharp

```text
/maintain-verification-skill for .agents/skills/verify-<app>.
```

The skill checks every mapped feature against the source and confirms that the verifier launches the app in isolation. Then it runs the smoke test and every check, drives each feature live, and fixes drift inside the verifier. It reports check mismatches, each with its old and new result, and product regressions separately. It ends by offering to map the unmapped entries this machine can drive.

Read the diff afterwards. The skill edits the scripts that hold the checks. The skill and the `AGENTS.md` rule tell it to leave approved checks unchanged, but nothing enforces that. A changed expected result is a change for you to approve, not drift.

A verifier from an older generator can lack parts that step 2 now requires. To add them, see [Upgrade an older verifier](poteto-workflow-background.md#upgrade-an-older-verifier).

Run the skill at least after large changes. To schedule it with cron or CI (`omp -p`, `claude -p`, `codex exec`, or `hermes -z`), first prove that one unattended run loads the skill, keeps its evidence, and stops cleanly. `hermes -z` turns approval prompts off, so run it only in a disposable environment without production credentials.

As the map grows, keep it sweepable. Group the README index by area and order it as a top-to-bottom regression pass. Describe flows that cross features, such as two sessions at once, a global shortcut or state shared between views, in `features/journeys.md` and list it last, so a full sweep ends with them. Maintenance drives it like any other feature file. Split a feature file once one of its sections needs its own preconditions, and keep every entry runnable without reading source.

Treat the verifier as product code. When the CLI breaks or slows agents down, fix it before other work.

When agents make the same class of mistake twice, run `/correct`. It turns the class into an architecture change, a type, a lint or a test that fails on the old mistake, and documentation comes last. Prefer this to another `AGENTS.md` line. When the pattern is already common, a new lint first blocks only new occurrences. Then clean up the old ones in their own commits. Use a codemod that edits the syntax tree, such as ast-grep, not find-and-replace. Delete deprecated code too, because the next agent copies whatever it finds.

A rule or a skill is prose, and an agent may not follow it. To measure whether one changes what agents do, see [Evaluate rules and skills](poteto-workflow-background.md#evaluate-rules-and-skills).

## 7. Resolve unclear problems and designs

Use only the parts the task needs. A small change you already understand goes straight to step 5. [Skill routing](skill-routing.md) has a prompt for each skill.

1. **Restate.** Give the agent the report, not your theory:

   ```text
   Read [report or thread]. Restate in your own words and in plain
   English what you think the underlying issue is. Separate what was
   observed from what is assumed. Do not propose a fix yet.
   ```

2. **Build the model.** Use `/how` for what runs and in what order, `/why` for the history and constraints behind it, and `/recall` for what earlier sessions tried. These explain code and history. Use the verifier to check claims about runtime behavior.
3. **Settle the choices only you can make.** With the model built, run `/grill-with-docs` on the plan. It asks the open decisions in rounds, each with a recommended answer, records resolved terms in `CONTEXT.md` and offers an ADR only for a decision that is hard to reverse. Use `/grilling` when nothing should be written down. Send measurable questions to a prototype instead.
4. **Write the caller's tutorial** for shared code: `/technical-writing`, then `/unslop`. Keep it as documentation if the module ships.
5. **Prototype the open questions.** `/prototype` builds throwaway UI variants behind a switcher, or a standalone page for a state model. Drive each UI variant with `/verify-<app>` and choose from the captured evidence. Open the standalone page yourself. For a consequential interface, compare at least three sketches with `/codebase-design` (Design It Twice). Remove the prototype code once the decision is folded into the real code.
6. **Plan only when the work spans sessions or people.** After the design settles, use `/to-spec` or `/to-tickets`, and ask for the proof in the prompt: `/to-tickets for the settled [design]. In each ticket, name the /verify-<app> action and the observable result that proves it.` Delete temporary plans when the work lands.

You can combine the parts in one prompt:

```text
/recall my work on [area] from the past 7 days. Use /how and /why to
explain how [area] works today. Then use /technical-writing to write a
tutorial for a new [module] that removes [problem class], from the
caller's side. /prototype the open questions, drive each UI variant with
/verify-<app>, and /teach me why the chosen design beats the current one.
```

In Claude Code, send it as one message and add `/unslop` to it as a separate word: `/recall`, `/technical-writing` and `/teach` load it.
