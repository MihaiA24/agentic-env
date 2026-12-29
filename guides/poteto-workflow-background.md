# About the pstack workflow

This page is background for [Apply the pstack workflow to a repository](poteto-workflow.md). It summarises the ideas behind that guide's steps, lists what this stack uses in place of pstack's own tools, and gives the reasons behind steps 1–4 and 6. It also holds two [occasional procedures](#occasional-procedures). Nothing here is a required step, and the step numbers refer to the guide.

Lauren Tan (@poteto) explains how she works with pstack in two articles, a talk, and a post:

- [Part 1: Verification is all you need](https://x.com/poteto/status/2094457600259842065) ([local copy](../poteto/pstack-part-1.md))
- [Part 2: The art of supervising someone smarter than you](https://x.com/poteto/article/2097732320606507506) ([local copy](../poteto/pstack-part-2.md))
- [All Code Is Slop (Except Mine)](https://www.youtube.com/watch?v=O_zcc6Xl12g), a talk
- [The techniques behind the talk](https://x.com/poteto/status/2130046873268334977), a post

[What the articles say](#what-the-articles-say), [what the talk adds](#what-the-talk-adds) and [what the post adds](#what-the-post-adds) summarise each idea and link the step that applies it. Her example verifier for a fictional app is [poteto/verification-skill-example](https://github.com/poteto/verification-skill-example). Steps 2, 5 and 6 adopt its checkout isolation, proof rules, cross-feature journeys and map layout. It has no licence and omits its driver script, so this repository links to it instead of copying it.

## What the articles say

### Part 1: verification is the foundation

- **Verification closes the loop.** An agent that can drive the app and see the result keeps working until the task succeeds, without you as the bottleneck. Treat the verification skill as critical infrastructure. → [Steps 2–6](poteto-workflow.md#2-create-the-verifier-and-its-cli)
- **Choose a controllable runtime.** Use the richest control your stack offers: Chrome DevTools Protocol for web and Electron, the simulator for iOS, lldb or a dev-only sidecar when nothing else exists. The harder the app is to control and debug, the less agents can do with it. → [Steps 1–2](poteto-workflow.md#1-get-one-user-path-running)
- **Build the lever.** Give agents a tool, not only markdown: a small CLI that drives and debugs the app (navigate, interact, snapshot, screenshot, trace, console and network logs, doctor, cleanup). Agents run one command instead of writing a throwaway script, which saves tokens and makes verification reproducible. Make the CLI good and error-free before anything more advanced. → [Step 2](poteto-workflow.md#2-create-the-verifier-and-its-cli)
- **Make the dev environment reproducible.** Seed data, test users and auth, test or staging APIs, and one consistent way to bring the app up. → [Step 2](poteto-workflow.md#2-create-the-verifier-and-its-cli)
- **Map the features.** The feature map has one markdown file per feature: what it does, how a user reaches it, how to drive it, and its gotchas. It is a compact "materialized memory" of the codebase that every contributor's agent shares. → [Step 2](poteto-workflow.md#2-create-the-verifier-and-its-cli)
- **Ask for proof in every prompt.** "Build X. Use /control-app to verify your changes and show me a video and screenshots as proof." For performance, trace the status quo first, make a targeted fix, and confirm the win over repeated runs. For user reports, reproduce first, then fix. → [Step 5](poteto-workflow.md#5-build-with-the-verifier)
- **Parallelize in isolated environments.** She runs agents in the cloud, each on its own machine, rather than many local worktrees. → [Step 5](poteto-workflow.md#5-build-with-the-verifier)
- **Maintain it daily.** Agents update the map as they work; `/maintain-verification-skill` catches what they miss. → [Step 6](poteto-workflow.md#6-keep-the-verifier-sharp)
- **Garden the codebase.** "Every weed you pull becomes a rule": a lint, a type, a check. Constraints in code guide agents better than instruction files. → [Step 6](poteto-workflow.md#6-keep-the-verifier-sharp)

### Part 2: understand the problem, then plan with code

- **Two failure modes.** Agents fail when the intent is under-specified or when they lack context. The fix is better context, not more detailed orders. → [Step 7](poteto-workflow.md#7-resolve-unclear-problems-and-designs)
- **Let the agent restate the problem.** Ask it to explain the report in its own words before anything else. You catch misreadings early, and you avoid steering it with your own hypothesis. → [Step 7](poteto-workflow.md#7-resolve-unclear-problems-and-designs)
- **Build a mental model you can check.** `/how` traces the mechanism, `/why` finds the historical intent, `/teach` explains both to you, and `/recall` restores context from earlier sessions. Use `/teach` after implementation too: "why this way and not the other?" → [Steps 5](poteto-workflow.md#5-build-with-the-verifier) and [7](poteto-workflow.md#7-resolve-unclear-problems-and-designs)
- **Work backwards for shared code.** Write the caller's tutorial first with `/technical-writing` and `/unslop`. It shows what will be built and gives the agent a target to check its work against. → [Step 7](poteto-workflow.md#7-resolve-unclear-problems-and-designs)
- **Plan with code.** Don't accept the first design, and don't overcook an abstract plan. Prototype the alternatives, drive them with the verifier, and choose from the evidence. Adversarial review of an abstract plan produces imagined risks. → [Step 7](poteto-workflow.md#7-resolve-unclear-problems-and-designs)
- **Architect bigger changes.** Ground the problem, sketch competing interfaces as types and call sites, judge them, and implement against the chosen sketch. Scrap it when call sites repeat the same workaround or the types need escape hatches such as `any` or forced casts. → [Step 7](poteto-workflow.md#7-resolve-unclear-problems-and-designs)
- **Plan documents come last and stay short-lived.** Write an execution plan only after the design settles. Every task carries its own proof, because passing tests alone do not prove the code works. Keep each PR small, and delete the plan when the work lands. → [Step 7](poteto-workflow.md#7-resolve-unclear-problems-and-designs)

## What the talk adds

The talk reports the results on her team's agent app: 11,000 pull requests shipped last month, about 227 contributors in October, a stable release about once a day, and a revert rate steady at about 0.5%. Her pyramid orders where to spend time on the agent's environment, starting at the base. Only the first two layers are deterministic:

1. The code itself: API design, architecture, refactoring.
2. Lint rules, type systems, compilers and tests.
3. Runtime and formal verification.
4. Prose for what needs judgment: rules, skills and `AGENTS.md`.

- **Correct with code, not prose.** Each time you correct an agent, turn the correction into a deterministic check, or remove the problem with better API design. Agents copy workarounds, anti-patterns and deprecated code, because those look like the established pattern. → [Step 1](poteto-workflow.md#add-static-guardrails) and [step 6](poteto-workflow.md#6-keep-the-verifier-sharp)
- **Ban what needs nuance.** Her team bans `useEffect` in product code and allows it only inside its framework's APIs. Electron main-process and renderer code live in two top-level directories, and a dependency graph analyzer and lint rules forbid imports between them. Each ban is one less thing to catch in review. → [Step 1](poteto-workflow.md#add-static-guardrails)
- **Replace comments with lint errors.** Agents wrote comments to justify quick fixes such as imperative timers, and the timers spread. The team now bans about 99% of comments, and lint errors tell the agent to fix the root cause. → [Step 1](poteto-workflow.md#add-static-guardrails)
- **Block, then clean up.** "Start with a lint rule to prevent new occurrences of anti-patterns and then clean up those old patterns as well." → [Step 6](poteto-workflow.md#6-keep-the-verifier-sharp)
- **Review the artifacts.** Code review has shrunk to verification artifacts: videos, screenshots, diagrams and formal verification. Most of her tokens go to verification. The feature map gives you and the agent shared words, so "the thingy in the left sidebar" means one feature. → [Steps 2](poteto-workflow.md#2-create-the-verifier-and-its-cli) and [5](poteto-workflow.md#5-build-with-the-verifier)
- **Verify flows formally.** TLA+ model-checks user flows such as notifications across devices, and Lean proves an algorithm in a virtualization library. `/statechart` draws a flow as a state machine from the user's point of view, which she reviews next to videos and screenshots. Formal verification has already found bugs, but she is still experimenting with it and treats it as one more layer, not a guarantee. This stack does not install it.
- **Test UI properties.** [Bombadil](https://github.com/antithesishq/bombadil) runs property-based tests on UIs and has caught UI bugs for her team. This stack does not install it.
- **Foundations before factories.** Automating a loop that produces slop produces more slop. On each release her team runs an agent that fuzzes the app like a user and opens fix pull requests that merge automatically. That works because the codebase makes most pull requests good by default. This stack does not install that release agent.

## What the post adds

The post lists the techniques from the talk in seven layers: codebase shape, static analysis, testing, formal methods, runtime, the feedback loop, and agent judgment. Most of them turn agent judgment into deterministic checks. Rules, skills, prompts, and code review are left for what no tool can decide.

- **Evaluate the prose.** Rules and skills must be evaluated to show that they improve outcomes. This repository evaluates its agent rules file with [`evals/agent_rules.py`](../evals/agent_rules.py): each scenario runs with the file and without it, and deterministic checks grade the runs. With `--experiment skills`, the same script runs `code-review`, `tdd` and `diagnosing-bugs` with and without the skill, and reports the outcome apart from whether the skill loaded. No other skill has an eval. → [Evaluate rules and skills](#evaluate-rules-and-skills)
- **Make the right thing the easy thing.** Types that make illegal states unrepresentable turn a misuse into a compile error, and `/correct` prefers a type or an architecture change to a lint rule. Deep modules with clear boundaries leave an agent less to get wrong, and `/codebase-design` designs them. → [Step 1](poteto-workflow.md#add-static-guardrails), [step 6](poteto-workflow.md#6-keep-the-verifier-sharp), and [step 7](poteto-workflow.md#7-resolve-unclear-problems-and-designs)
- **Static analysis includes a formatter and dead-code detection.** Agents copy code that nothing calls as readily as live code. → [Step 1](poteto-workflow.md#add-static-guardrails)
- **Favour integration and end-to-end tests over unit tests.** Step 3's checks run a whole scenario and compare it with an approved expected result, as golden tests do. → [Step 3](poteto-workflow.md#3-add-checks-and-approve-them-with-a-fresh-agent)
- **Mutation testing shows whether a test catches a bug.** In step 3 the fresh agent does mutation testing by hand: it breaks the product code once for each check. → [Step 3](poteto-workflow.md#3-add-checks-and-approve-them-with-a-fresh-agent)
- **Codemods edit the syntax tree.** A repository-wide cleanup uses a tool such as ast-grep, not find-and-replace. → [Step 6](poteto-workflow.md#6-keep-the-verifier-sharp)
- **The feedback loop makes the checks usable by agents.** Step 1 runs every static check from one command, locally and in CI. For each environment the machine cannot provide, the verifier proposes a way to recreate it, such as a container image, a VM, or an emulator. Each parallel agent gets its own checkout, ports, profile, and data. → [Step 1](poteto-workflow.md#add-static-guardrails), [step 2](poteto-workflow.md#2-create-the-verifier-and-its-cli), and [step 5](poteto-workflow.md#5-build-with-the-verifier)
- **The rest stays out.** This stack does not install formal methods, fuzzing, or property-based, model-based, differential, or contract tests. It also leaves out deterministic simulation, record and replay, hermetic builds, and the runtime layer: assertions in production, observability, feature flags, and canary releases. Add the ones your product needs. [What the talk adds](#what-the-talk-adds) describes the ones from the talk.

## What this stack uses instead

| In the articles, talk, and post | In this stack |
|---|---|
| `/poteto-mode` and its playbooks | The prompt names the skill, and [skill routing](skill-routing.md) helps you pick it |
| `/control-app` | The `/verify-<app>` skill you generate in step 2. It stays model-invocable so that agents load it through the step 4 `AGENTS.md` rule. Her example verifier is manual-only. |
| A CLI of drive commands | The same CLI, plus checks with expected results you approve (steps 2–3) |
| `.cursor/skills/verify-<app>/references/features/` | `.agents/skills/verify-<app>/features/` |
| Cursor cloud agents and `/swarm` | Local agents, each with its own checkout, ports, profile and data. They run side by side only after the verifier has proved it ([step 5](poteto-workflow.md#5-build-with-the-verifier)). No cloud fan-out. |
| `/architect` with a cross-model judge | `/codebase-design` (Design It Twice) plus prototypes |
| Multi-phase plan playbook | `/to-spec` or `/to-tickets` |
| Dr Eggbot, routines and automations | Not included. Step 6 says how to schedule runs yourself. |
| Gardening by hand | `/correct` turns a mistake you name, or one made twice, into a lint, type or check |
| Lint bans and a dependency graph analyzer | Step 1's first prompt forbids imports between the layers you name. `/correct` adds each ban with the repository's own tools: step 1 covers the patterns you already know agents misuse, and step 6 turns each mistake made twice into a check. |
| Evals for rules and skills | [`evals/agent_rules.py`](../evals/agent_rules.py) for the agent rules file, `code-review`, `tdd` and `diagnosing-bugs`. No other skill has an eval. |
| A ban on about 99% of comments | Not adopted. `/correct` blocks disable comments on bans and proves the block, and it reads comments that justify a workaround as evidence of a mistake class. pstack's `/no-comments` needs Cursor-only agents. |

## Why the steps work this way

### Step 1: static checks run before the verifier

Types, lint rules, the formatter, dead-code detection and import boundaries fail a bad change on every run, before you or the verifier look at it. The verifier in step 2 then covers what they cannot express.

The first prompt turns on the checks the stack already ships and makes one command run them, locally and in CI. `/correct` then adds each ban that is specific to the repository, with the repository's own tools. It fixes the class at the highest level that works, from architecture down to a lint whose error names the replacement.

### Step 2: the CLI matters most

Every later step depends on the CLI. It holds deterministic commands, kept in the repository, that agents run instead of working out the steps each time. That saves time, context, and tokens. Its drive commands are single actions, such as click, fill, or press a key, and each feature recipe combines them. Its ports, profile, and data directory come from the checkout, and its doctor names the process holding its port or display and reports whether the build is current. The drive commands refuse to run against a stale build. With the CLI and the feature map, agents can already explore the app and prove their changes, before any check exists.

The debug tools in the inventory are the ones developers of that stack use by hand beyond logs, such as the Chrome DevTools Protocol, a simulator, a debugger, a profiler or a database's query plan.

The generated `SKILL.md` has CLI, launch, doctor, drive, debug, evidence, and cleanup sections. Each feature's recipe drives every variant the user docs promise for it, such as each documented shortcut, and the map names any variant, feature, or surface it leaves out.

### Step 3: a check replaces repeated verification

An agent trusts a check's answer instead of re-verifying the scenario in a loop. That trust is why you approve each check with a fresh agent first.

### Step 4: agents must not edit approved checks

The second `AGENTS.md` rule is what makes a check worth trusting. An agent that can rewrite a check's input, assertion, limit or expected result can make any check pass.

### Step 6: maintenance can change an expected result

Lauren runs `/maintain-verification-skill` daily. The skill may edit the verifier scripts that hold the checks, so it can change an expected result. The skill and the `AGENTS.md` rule tell it not to, but nothing enforces them. That is why the guide tells you to read the diff.

The guide treats the verifier as product code, because every later step depends on its CLI.

## Occasional procedures

### Upgrade an older verifier

A verifier from an older generator can lack parts that step 2 now requires, such as the smoke test or the proofs for failure output and parallel runs. If the verifier has a feature map, add this to the [step 6](poteto-workflow.md#6-keep-the-verifier-sharp) prompt: `Read the installed create-verification-skill, list what the verifier lacks, and wait for my answer before you edit. Then add the parts I approve and rerun the proofs that cover them.` Without a feature map, `/maintain-verification-skill` stops. Extend that verifier with the generator instead:

```text
/create-verification-skill for this repository. A verifier already
exists at .agents/skills/verify-<app>/. Extend it in place, and keep
its checks and expected results unchanged.
```

### Evaluate rules and skills

Evaluate the `AGENTS.md` rules that load in every session and the skills that agents load on their own. A manual skill runs only when you type it, so you see its result yourself. [`evals/agent_rules.py`](../evals/agent_rules.py) is the eval for this stack's agent rules file and, with `--experiment skills`, for three of its skills.

```text
Write an eval for [rule or skill]. Replay [past episodes it should
change] and one task it must not affect. Run each scenario [3] times
with the prose and [3] times without it, each in a fresh fixture
repository. Grade each run with a deterministic check on the
transcript or the repository. Write the verdict rule before the first
run.
```

Each run is a paid model session, so run the eval by hand, not in the gate. If the prose does not change the outcome, delete it or turn it into a check with `/correct`.
