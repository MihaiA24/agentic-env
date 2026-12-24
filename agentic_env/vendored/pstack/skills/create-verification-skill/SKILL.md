---
name: create-verification-skill
description: "Manual only: generate a project-local verification skill and driver CLI that drive your app the way a user does — any language, framework, or platform. Run when the user asks: /create-verification-skill, \"make a control skill for this repo\", or when a project has no scripted way to prove UI/CLI/service behavior. Never start this on your own."
disable-model-invocation: true
---

# Create a verification skill

Manual skill. Run it when the user asks for it, or when a recipe the user invoked composes it by name. If it loads without either, say so and stop instead of generating anything.

This skill generates a project-local skill (`.agents/skills/verify-<app>/`), tailored to the repo, that launches the real app, exercises a feature the way a user would, and captures evidence. Agents run its driver CLI instead of writing throwaway scripts. You write the generator's output for the next agent, not for a human: it will be read cold, mid-task, by an agent that has never seen the app.

## 1. Interview the repo, not the user

Answer these from the codebase and only ask the user what you cannot observe:

- **Stack:** languages, frameworks and versions from the manifests and lockfiles; the test runner, the type checker, the linter and the command CI runs. They decide the CLI's language, the harness it reuses and the smoke test's runner.
- **Surface:** what does a user actually touch? A web UI, a CLI/TUI, a desktop app, an API, a mobile app, a library? A repo can have several; pick the primary one and note the rest.
- **Run:** how does the app start locally? Prefer the repo's own documented dev command (package scripts, Makefile, README quickstart). Note ports, env vars, seed data, auth.
- **Drive:** how can an agent interact with it programmatically? Existing harnesses first — Playwright/Cypress specs, expect scripts, PTY helpers, curl-able endpoints, a debug port. Only then pick a generic recipe: browser/CDP for web and Electron, a tmux/PTY harness for CLI/TUI, plain HTTP for services. Reuse the repo's driver library, locators and documented commands, called from the CLI so each drive acts on one live session instead of one fresh test run per feature. A second test framework standing beside the existing one is a maintenance burden the repo did not ask for.
- **Observe:** what evidence can be captured? Videos, screenshots, accessibility snapshots, terminal transcripts, response bodies, logs, exit codes, DB state. Then the tools developers of this stack inspect a running app with, beyond its logs (DevTools protocol, simulator or emulator, debugger, profiler or tracer, framework devtools, a datastore's query log or plan, feature flags), looked up for the versions in use. When the stack offers none for a surface, propose a dev-only sidecar or debugger bridge.
- **Isolate:** what must differ so that two checkouts run side by side?
  - Derive ports, browser profile and data dir from the checkout path. Keep directories that hold Unix sockets short and under `/tmp`, as socket paths cap near 100 bytes.
  - A derived port can collide with another checkout's. Let the OS assign a free port where the app accepts one. Otherwise probe and pick the next free port under a lock every checkout shares (a file under `/tmp`), held until the app has bound it.
  - A resource that checkouts share (one simulator or device, a sibling checkout's server, a fixed cache path) gets one lock, held from launch until cleanup rather than per command. It refuses a second run with JSON naming the holder.
  - If the app cannot run twice, say so in the generated skill: refusing to double-drive a shared instance beats corrupting the user's session.

Then show the user a short inventory: the stack; each surface with its user-facing features; the driver and debug tools you propose for each surface (the repo's harness, a generic recipe or a sidecar, and what each needs); and the 3-5 features you will map first (step 3). Ask what is missing or wrong, such as a service, tool or internal library the repo doesn't declare, a feature, or a better driver. Add what they name before generating.

**Startup preflight is report-only.** Before the first build, init or start command that can run app code, prepare the same isolation the generated launch will use:

- Build an environment from a safe allowlist; set disposable HOME, working directory, data, caches, endpoints and credentials.
- Check what the app, framework and launch scripts auto-load. Disable dotenv discovery, or run from a disposable checkout and working directory where the loader can see only reviewed fixture files, including parent-directory lookups. Removing inherited variables alone does not protect an auto-loaded `.env`.
- Point external calls at local stand-ins and prepare isolated seed inputs before startup. For a separately authorized live service, inject only its scoped credentials and endpoint.
- If you cannot establish safe startup, report the blocker without starting it. If isolated startup fails, report the command, exit and product or prerequisite blocker. Stop instead of editing product files or installing tools.
- A missing optional asset may be supplied only in the disposable environment, as named scaffolding removed by cleanup.
- However preflight ends, stop the processes, containers and listeners it started, remove its disposable state, and confirm none remain.

## 2. Generate the skill

Write `.agents/skills/verify-<app>/SKILL.md` with YAML frontmatter (`name: verify-<app>` and a `description` that names the app, the surface, and when to reach for it — without frontmatter the skill never registers) and these sections, each grounded in what the interview actually found (no placeholders left):

- **CLI:** one executable driver command in the skill directory that every other section calls. Its subcommands are doctor, launch, the drive primitives, the debug commands and cleanup.
  - A drive primitive is one kind of user action (open, click, fill, press a key, type a command, send a request) on the live session, or on a fresh isolated one for a short-lived CLI. It returns what it observed; feature recipes compose primitives.
  - Every subcommand has `--help`, which prints usage with a real example from this repo. Every other invocation prints JSON on stdout and turns each error into the command to run next. Destructive ones take `--dry-run`.
  - The skill body shows each invocation, and every helper script is executable.
  - [poteto/verification-skill-example](https://github.com/poteto/verification-skill-example) shows a full command surface. It has no licence, so read it for ideas and write the code yourself.
- **Launch:** the exact command that starts the app for verification, and the prompt, log line or observable state that says it is usable. Use the same isolation and seed inputs as the startup preflight before any app code runs. From empty storage, run any migrations and apply seeds in the isolated environment; a health check alone does not prove initialization finished. Include teardown. For a short-lived CLI or TUI, build or install dependencies once, then start each drive as its own isolated process: in a PTY or tmux when it needs a terminal, otherwise capture stdin, stdout and stderr separately.
- **Doctor:** one read-only check that answers "is this instance worth driving?" — process up, the running build matching the checkout's source, every resource it needs (port, display, socket, lock file) held by this run and not by another checkout's instance, auth valid; it names the PID of any other holder. A stale build is not evidence: every drive primitive repeats the build check and refuses on a mismatch rather than rebuilding mid-session. An agent runs doctor first whenever anything looks off.
- **Drive:** the harness recipe with real selectors/commands from this repo, not examples. Prefer stable handles (ARIA labels, data attributes, prompt strings, route paths) over coordinates and tab order. A target without one, such as a shape drawn on a canvas, gets a primitive that clicks at its position, read from the live render.
- **Debug:** commands that read the live session in its current state, leaving it unchanged, through the tools the interview found: a screenshot, the accessibility tree, console and network for a UI; the terminal transcript and exit code for a CLI or TUI; the request, response, logs and stored state for a service; a trace or profile where the stack offers one. Each writes its artifact to the evidence location and prints the path.
- **Evidence:** what to capture for a proof and where it goes. State the proof standards:
  - Exercise the real user path, not internal setters or test-only endpoints. Use `eval` only to read state, never to call the app's own handlers.
  - Capture the action and the resulting state, not just the final screen. For a UI, screenshots before the trigger and of the end state are the default proof; add a video when the states in between matter.
  - Verify side effects (files written, rows inserted, messages sent) alongside what's visible. Use mocks only where a production boundary already isolates the external system.
  - When the safe path is a dry-run or test mode, verify what it actually skips by observing (files, network, git refs) rather than trusting its name: some dry-runs still touch the network or open a browser.
  - A change's proof covers every entry point, mode and flag variant it affects, through its success, cancel, error, empty and persistence paths. A path this machine cannot reach is named with what blocks it (an account, the OS, an entitlement, input the driver lacks), and the closest real path that remains is driven instead.
  - Each step waits for an observable end state, never a fixed sleep.
  - A report gives each step's command, exit code, expected and observed result and evidence path; a step without them was not run.
  - The CLI redacts passwords, tokens and keys before it prints a result or writes an artifact.
  - Run state and evidence live where git and the repo's linter, formatter and type checker do not read them: outside the checkout, or in a directory they all already ignore.
- **Cleanup:** how to tear down instances the run created. Never kill by process name; kill what you started. Cleanup removes instances and scratch state, never the evidence: proof artifacts survive the teardown, in a location the skill names.
- **Smoke test:** one test in the skill directory, run by the repo's own test runner: launch, doctor, one drive on seed data, cleanup. Cleanup runs even when an earlier step fails, in a `finally` block or the runner's teardown hook, and stops only the run the test started. The skill body shows the exact command with the test's path, because runners often skip hidden directories such as `.agents/`; the runner's output lists it as run.

## 3. Seed the feature map

Create `.agents/skills/verify-<app>/features/README.md` plus one file per user-facing feature, starting with the 3-5 that users reach most on the primary surface (from routes, commands, menus, or docs). Follow the shape in `references/feature-map-example/`, read as `skill://create-verification-skill/references/feature-map-example/README.md` in OMP or through `skill_view` in Hermes: a README index that gives each feature the words users call it, and one file per feature. Each file answers, from the user's point of view: what the feature is, how to reach it, how to drive it with the harness, and what observable end state proves it works. The four H2s are `Sub-features`, `How to get to it (user POV)`, `Driving it with <harness>`, and `Gotchas`, verbatim.

`Sub-features` lists every variant the user docs and help text promise (each documented shortcut, option, mode or command form). The recipe drives each one, or the README's `Not yet mapped` list names it; that list also names each surface and feature left out. One line may name several, while a group such as "more options" names none. When this machine cannot run an entry (another OS, a desktop session, several displays, a device, an external service), the entry proposes a way to recreate it that you checked exists: a container image, a VM, an emulator, a nested display server, or a local stand-in for the service. Install nothing: the user picks.

If the seed data lacks a precondition that a journey needs, the journey reports a failure and the reason goes in that feature's `Gotchas`. Never weaken the journey to make it pass. The map is the repo's maintained verification source; a proof that drives one convenient entry point is incomplete when the map lists others.

## 4. Prove the generated skill before handing it over

1. Run launch, doctor, one mapped feature with full evidence, and cleanup. Check that the evidence survives at the named path, holds no password, token or key, and adds nothing to `git status` or to the repo's static checks. Run every other recipe from its stated preconditions, every debug command against the live session, and the smoke test by its explicit path. Make each failure kind happen (no arguments, bad argument, refused drive, a step that throws mid-recipe) and require JSON on stdout with non-zero exit. Make one smoke step fail and verify that teardown still stops only its run.
2. Prove ownership and overlap with the exact candidate. In a disposable second checkout (for Git, a detached worktree plus the candidate changes), reproduce the intended source, verifier, fixtures and launch/build inputs, including staged, unstaged and untracked files. Carry across deletions and executable modes. Exclude credentials and generated workspace state. Compare candidate inputs and record both doctors' checkout identities and build fingerprints before counting results.
3. Overlap real launches or drives and record both outcomes:
   - With independent profiles, both runs must work at the same time, with distinct mutable state.
   - Start a same-profile contender while the owner is active and require non-zero refusal JSON naming the holder. A shared-resource contender from another checkout is also refused.
   - For a persistent instance or shared-resource lock, synchronize at least one acquisition attempt with the owner's `doctor` and repeat after `doctor` returns; no attempt may take the lock before cleanup.
   - For a short-lived CLI with no persistent lease, prove the refusal during the actual overlapping mutable command instead.
   - Check that the first run still works. After its cleanup, require the previously refused contender to acquire the resource and drive successfully.
   - Keep the transcripts and clean up both runs and the disposable checkout.
4. Repair verifier failures and clean up after every failed iteration. Report product bugs instead of editing around them. For a blocked prerequisite, put the failing command in the entry's `Gotchas`, mark it unproven and propose a recreation route from step 3. Report each recipe, debug command, failure and overlap outcome and the runner's passing smoke test. Name any setup the stand-in supplied that remains unverified on the real target. End with the `Not yet mapped` entries and ask which to map next. A verifier that was never executed is a draft, not a deliverable.

## 5. Offer the maintenance loop

Point the user at `/maintain-verification-skill` for keeping the map honest as the app changes. Suggest a cadence only if they ask.

## 6. Register it on the runtime that will use it

A generated skill nobody loads is a file. OMP discovers project-local skills under the repo's `.agents/skills/`; confirm it from the repo root with `omp read skill://verify-<app>`, which prints the generated SKILL.md when discovery works.

Hermes discovers them only after the human runs `hermes skills trust` for that directory. Ask them to run it. Never run it for them and never edit their global Hermes configuration. Until they do, the next agent reads `.agents/skills/verify-<app>/SKILL.md` directly as a file, because `skill_view` refuses an untrusted path. Say in the hand-off whether the directory is trusted or the next agent must read the file.
