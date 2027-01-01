# Agentic environment tools

OMP is the only required agent CLI. Codex, Claude Code and [Hermes](#opt-in-hermes) are optional.

- [Decisions](DECISIONS_AI_TOOLING.md): operative policy and wiring.
- [Stack overview](docs/stack-overview.md): architecture and research index.
- [Project memory](docs/project-memory-stack.md): per-repo setup.
- [pstack workflow](guides/poteto-workflow.md): set up a project verifier and use it to prove changes, step by step. [About the pstack workflow](guides/poteto-workflow-background.md) summarises Lauren Tan's pstack articles and talk.
- [Skill routing](guides/skill-routing.md): choose a skill for the task; every curated skill, when it runs, and who starts it.
- [Review skill upstreams](guides/review-skill-upstreams.md): bring upstream changes to the curated skill packs into this repository and keep the local adaptations.
- [OMP in T3 Code and PyCharm](guides/omp-acp.md): install optional desktop clients, register native ACP, and select OpenAI Fast with `/fast`.

## Quick usage

The full stack targets macOS/Linux and requires Python 3.12+, Node.js 20+/npm, uv, curl, git, CA certificates, shell/archive utilities, C/C++ build tools and this repository's checkout. Use a supported Node LTS; acceptance uses Node 24 on Debian and macOS (Node 20 is end-of-life). To copy skills on Windows, the [custom-directory route](#install-into-another-harnesss-directory) needs Python and uv; offline, the [Python-only copier](#python-only-copy-on-windows) needs only Python and the checkout.

```bash
git clone https://github.com/MihaiA24/agentic-env.git
cd agentic-env
uv tool install --force .
agentic-bootstrap
```

| Command | Purpose |
|---|---|
| `agentic-bootstrap` | Install or update agents and skills, configure, then run doctor |
| `agentic-install-agents` | Install OMP. Opt into Codex, Claude Code, Hermes, Hunk, web tools or, on macOS, T3 Code and PyCharm. |
| `agentic-install-skills-mcps` | Install selected skills and MCP tooling |
| `agentic-configure-agent-mcps` | Add missing managed entries; report existing drift |
| `agentic-configure-acp` | Copy ACP JSON or add OMP to PyCharm/T3 Code without replacing existing settings |
| `agentic-stack-doctor` | Read-only diagnosis; OMP failures exit 1, secondary failures warn; Hermes is checked only when installed |
| `agentic-skill-drift` | Read-only: compare curated skills against their pack sources and upstreams |

Use each command's `--help` for options. To update a host, pull the checkout, reinstall this package, then converge: `git pull && uv tool install --force . && agentic-bootstrap`. Bootstrap does not update this package itself.

Run on a terminal without selection flags, `agentic-install-agents` and `agentic-install-skills-mcps` open checkbox pickers. Space toggles a row, `a` toggles all, `i` inverts, enter confirms. The skills run asks for skills, then a destination: supported harnesses or **Other / custom directory**. Supported harnesses lead to the agent and MCP pickers; a custom directory asks for the exact skills-folder path and skips MCP installation. Both paths print the selection and replay command, then ask for confirmation.

`--yes` uses the flags as given without prompting. Without a terminal no picker can open, so pass flags.

`agentic-bootstrap` installs only OMP on a new host. To add another CLI, select it in `agentic-install-agents`. For automation, `agentic-install-agents --defaults --yes` installs OMP alone. `--all --yes` installs OMP, Codex and Claude Code. The `claude,codex` skill targets do not install either CLI.

Bootstrap updates OMP. It updates Codex and Claude Code only if their commands are on `PATH`. OMP and Claude Code use their own `update` commands. Claude follows its configured release channel. Codex reinstalls unless it is at or above both npm's latest release and the reviewed version. An updater that cannot update its install, such as a Nix-managed OMP, may leave it in place. The run fails when the updater fails or the install ends below the reviewed version. It also fails when a freshly installed OMP or Codex is not the `omp` or `codex` that `PATH` runs. It never removes the other one.

Bootstrap then converges the skills using the [skills lock](#refresh-skills-on-an-existing-omp-host). It updates a global `skills` binary and the [agent rules](#agent-rules), removes unchanged OMP-excluded and retired descriptors that `agentic-env` installed (the old `ponytail` stub that shadowed the pack skill), and ends with the doctor. It neither installs nor updates [Hermes and its `agentmemory` provider](#opt-in-hermes) or [`codebase-memory-mcp`](#opt-in-code-graph). Use `--configure-no-skills` to skip both adding and removing descriptors. `agentic-bootstrap --yes` never prompts, so missing roster skills stay unoffered. `agentic-bootstrap --interactive` lets its two install phases open their pickers instead of converging.

Optional desktop clients: `agentic-install-agents --client t3code --client pycharm --yes` uses existing Homebrew on macOS. Desktop picker rows start unchecked and `--all` alone excludes them. Then run `agentic-configure-acp --client t3code --client pycharm` separately; see the [ACP guide](guides/omp-acp.md) for other platforms and prerequisites.

For automation, completed `agentic-bootstrap --summary-format json` runs emit one JSON document on stdout and send progress, including child-process output, to stderr. Add `--dry-run` to report the plan without executing it. Each phase records its arguments, requested/executed/skipped state, skip reason, error and duration; an install phase's error names the agents, skill packs or tools that failed. Status is `failed` (exit 1) after any returned or raised phase failure, `partial` (exit 0) when some phases were skipped, or `ok` (exit 0); an all-skipped run is `ok`. Ctrl-C stops the workflow and still prints the report: the current phase is `interrupted`, later ones are `not run`, and the exit code is 130. Argument errors may exit without a JSON report.

### Optional web tools

Install either command for your user account, or repeat `--tool` to install both:

```bash
agentic-install-agents --tool obscura --tool scrapling --yes
```

Both picker rows start unchecked. `--defaults`, `--all` and unattended bootstrap leave these tools alone. Neither tool changes project dependencies, registers an MCP server or replaces OMP's browser.

- [Obscura](https://github.com/h4ckf0r0day/obscura) runs JavaScript. The installer verifies the release checksum and installs `obscura` and `obscura-worker` together in `~/.local/bin` on macOS and Linux (arm64 or x86-64). Put that directory on `PATH`. Try `obscura fetch https://docs.python.org/3/library/abc.html --dump markdown --quiet`.
- [Scrapling](https://github.com/D4Vinci/Scrapling) extracts selected HTML into Markdown. The installer uses `uv tool install` with the `rag` extra, without downloading a browser. Put the directory printed by `uv tool dir --bin` on `PATH`. Try `scrapling extract get https://docs.python.org/3/library/abc.html abc.md --css-selector h1`.

### Optional diff viewer

Install [Hunk](https://hunk.dev/docs/start/install/) to review changes in a terminal:

```bash
agentic-install-agents --tool hunk --yes
hunk diff --exclude-untracked
```

The installer uses Homebrew on macOS and the `hunkdiff` npm package on Linux (Node.js 22+). It keeps an existing `hunk` on `PATH`. If it's older than 0.27.0, upgrade it with its package manager.

Hunk starts unchecked. `--defaults`, `--all` and unattended bootstrap skip it. The installer leaves your Git pager, agent skills and MCP settings alone. Run `hunk diff` without `--exclude-untracked` to include untracked files.

### Skills

#### Choose an installation path

| Need | Route | Requirements and scope |
|---|---|---|
| Provision the full agent stack | [Quick usage](#quick-usage) | macOS/Linux prerequisites above; installs agents and manages configuration |
| Refresh managed OMP/Claude/Codex skills, and Hermes when named | [Managed refresh](#refresh-skills-on-an-existing-omp-host) | Management CLI and native skills CLI/npm; selected agent directories |
| Copy any curated pack into another harness's folder | [Custom directory](#install-into-another-harnesss-directory) | Python 3.12+ and uv on macOS, Linux or Windows; network for remote packs |
| Copy vendored skills on Windows or offline | [Python-only copy](#python-only-copy-on-windows) | Python 3.12+ and a complete checkout; no other runtime dependencies |

Windows acceptance covers only the Python-only copier, not full-stack provisioning or the native skills CLI path. Copying leaves skill bodies unchanged: scripts and OMP/Hermes-specific tool and delegation instructions may need adapting for another harness or OS.

To install the complete curated selection into the managed skill store:

```bash
agentic-install-skills-mcps --skill-profile default --yes
```

[The manifest](agentic_env/skill-packs.json) contains 37 skills: the 35-skill `default` profile plus two opt-in Apache Spark skills. Every skill is opt-in: the `default` profile is only what a non-interactive install selects, and neither the doctor nor drift requires a skill you left out ([Decisions §6](DECISIONS_AI_TOOLING.md#6-skills)). Use `--skill-pack` to select packs, `--skill` to filter their selected names, and `--skill-agent` to override the default `claude,codex` targets. `--skill-config` supplies a manifest with the same shape; a pack without a `skills` list installs all its contents.

In flag-driven runs, every explicit `--skill` name must match the selected packs' rosters. A partially invalid selection fails before any installation. Custom packs without a roster delegate name validation to the native skills CLI. When managed destinations already exist, the installer resolves whole packs and wildcards in a temporary project first. This can fetch a remote pack twice. If discovery fails, the installer skips that pack and reports failure. With `--skills-dir`, a pack without a roster needs explicit `--skill` names. Explicit `--skill` or `--skills-dir` selections that resolve to no packages also fail. An intentionally empty interactive selection remains a successful no-op.

The skills picker lists one row per skill under its pack heading, plus an `All of <pack>` row that takes the whole roster. The `default` profile pre-checks the pack rows; `--skill NAME` pre-checks those skill rows instead. A manifest `skills` entry is either a name or `{"name": ..., "description": ...}`; the description shows under the list while that row is highlighted. `--mcp` installs a single MCP server (`codebase-memory-mcp`, or `agentmemory`, which only Hermes uses); `--all-mcps` installs both. Both are opt-in, so their picker rows start unchecked. `--agent-rules` installs the optional [agent rules](#agent-rules).

[Decisions §6](DECISIONS_AI_TOOLING.md#6-skills) owns routing, invocation, review scope and Hermes limitations. Complete Matt/pstack packages are vendored; their `UPSTREAM.md` files record sources and adaptations.

#### Agent rules

[`agentic_env/rules/AGENTS.md`](agentic_env/rules/AGENTS.md) is a short rules file that applies in every repository. It holds what we kept typing by hand: answer a question before building anything, give options and wait when the choice is the user's, run only the outward steps (commit, push, merge) that the current message names, say "done" only after running the path, propose and never apply anything that weakens a check, and record a correction as a rule only when asked. It also names the skill for four recurring moments: `code-review` before answering "ready to merge?", a second review after fixing review findings, `diagnosing-bugs` when the same error comes back, and an offer of `/correct` when you correct a mistake a second time. It is standard on every host: `agentic-bootstrap` installs it. To install or refresh it alone:

```bash
agentic-install-skills-mcps --agent-rules --yes
```

This writes `~/.agents/AGENTS.md`. The installer saves your first personal file as `AGENTS.md.agentic-env.bak`, beside the link target when the path is a symlink. It never replaces that backup. If you later put a different personal file at the rules path, the installer leaves both files alone until you move the existing backup aside. Identical rules are left alone, and an updated managed file does not need another backup. The doctor fails if the rules are missing, differ from the shipped rules, or are hidden by your own `~/.omp/agent/AGENTS.md` (see the table).

Each harness finds the file differently:

| Harness | What to do |
|---|---|
| OMP | Nothing. It loads `~/.agents/AGENTS.md` by default. It keeps only one user-level file, so if you have your own `~/.omp/agent/AGENTS.md`, add the line `@~/.agents/AGENTS.md` to it. |
| Claude Code | Add the line `@~/.agents/AGENTS.md` to `~/.claude/CLAUDE.md`. |
| Codex | Copy the rules into `~/.codex/AGENTS.md`. Codex has no import syntax. |
| Hermes | Not covered. Its only user-level file is `~/.hermes/SOUL.md`, which the installer leaves alone. |

OMP task subagents receive no `AGENTS.md`, so the rules reach the main session only. The rules are instructions, not enforcement; [Decisions §6](DECISIONS_AI_TOOLING.md#6-skills) records that tradeoff and when the file is reviewed.

#### Apache Spark: optimize existing jobs

Two first-party, model-discoverable skills in the opt-in `agentic-env` pack cover existing Spark jobs (SQL, DataFrame or RDD, in any language):

- [`apache-spark-static`](agentic_env/skills/apache-spark-static/SKILL.md): review code and initial plans without executing the workload. Input volume may be known, estimated, or unknown; performance findings remain hypotheses.
- [`apache-spark-runtime`](agentic_env/skills/apache-spark-runtime/SKILL.md): diagnose live or completed cluster executions and verify targeted optimizations. Live findings remain provisional; final-plan and end-to-end conclusions require action completion.

From this directory, select one installation route. These commands install both skills; pass just one name to select only that workflow:

```bash
# Managed harness targets; this does not change the default profile.
uv run agentic-install-skills-mcps --skill-pack agentic-env --skill apache-spark-static,apache-spark-runtime --yes

# Or Python-only copy into a fresh exact skills directory.
python3 agentic_env/copy_skills.py --skills-dir "/path/to/project/.agents/skills" --skill apache-spark-static,apache-spark-runtime
```

Use the harness's skill invocation syntax and supply sanitized artifacts. An analysis-only request does not authorize edits or cluster runs. Neither skill is a mandatory prerequisite for the other. For example:

```text
/apache-spark-static Review jobs/daily_orders.py without running it.
Input volume is unknown; identify code-level risks and conditional changes.
```

```text
/apache-spark-runtime Diagnose app-42 using the UI/history exports in
artifacts/spark-run/. Rank observations and hypotheses; if the job is still
running, keep conclusions provisional. Do not edit or rerun.
```

Each skill is a single `SKILL.md`; detailed Apache findings and version-pinned citations live in [research and design](docs/apache-spark-optimization-research.md) for maintainers, not in the agent's instructions. Existing profiles remain unchanged; `--all-skills` includes both packages. Their reviewed fingerprints are recorded in the baseline. First-party upstream comparisons are automatically skipped; check the pack's sources with `--pack agentic-env --no-installed`.

#### Install into another harness's directory

`--skills-dir PATH` copies complete selected packages into `PATH/<skill>/SKILL.md`, including their scripts and references. `PATH` is the skills folder, not the project root. This route needs no OMP/Hermes, skills CLI, npm or git, on any OS. Vendored packs come from the checkout; remote packs (caveman, ponytail) download as GitHub tarballs at the manifest's pinned tag, cached under `~/.cache/agentic-env/skill-sources` (shared with `agentic-skill-drift`). Offline, use the Python-only route below for the vendored skills.

For the guided flow, run `uv run agentic-install-skills-mcps` from this checkout: choose skills, select **Other / custom directory**, enter the path, then review and confirm. Choose **Supported harnesses** instead to keep the existing managed-agent installation. Ctrl-C at either destination prompt cancels without installing anything.

From this checkout, without replacing the host's installed management CLI:

```bash
cd /path/to/agentic-env

# Skip the destination prompts; still choose skills interactively.
uv run agentic-install-skills-mcps --skills-dir "/path/to/project/.devin/skills"

# Default profile: 35 skills, without prompts.
uv run agentic-install-skills-mcps \
  --skills-dir "/path/to/project/.devin/skills" --skill-profile default --yes

# Or a subset, in any directory you choose.
uv run agentic-install-skills-mcps \
  --skills-dir "/path/to/custom skills" --skill-pack mattpocock --skill tdd,code-review --yes
```

On Windows, from the checkout root (a clone or an extracted repository ZIP) in PowerShell:

```powershell
uv run agentic-install-skills-mcps --skills-dir "C:\work\project\.devin\skills" --skill-profile default --yes
```

Run **one** of the commands above. The `--skill-pack`, `--skill-profile`, `--skill`, and `--skill-config` selectors still apply. Directory mode writes only the given destination, plus the remote-pack download cache: it selects no agent roots, installs no MCPs and registers no global provenance. Combining it with `--skill-agent`, `--mcp`, `--all-mcps`, or `--agent-rules` is an error.

The result is standalone copies, not links or managed installations. After copying, follow the shared [verification and refresh procedure](#verify-and-refresh-standalone-copies).

The example uses Devin for Terminal's `.devin/skills` layout. Set the directory your harness actually discovers.

#### Python-only copy on Windows

This fallback needs only Python 3.12+ and the checkout. It downloads nothing, installs no agents, configures no MCPs and runs without prompts.

Use a complete checkout or an extracted repository ZIP. The copier needs `skill-packs.json` and the vendored directories beside it, so the Python file alone is not enough. Git is not required once you have the files.

From the checkout root, confirm the interpreter is 3.12 or newer:

```powershell
py -3 --version
```

Without the `py` launcher, use `python` after checking `python --version`. Choose the exact folder your harness discovers, outside the source skill packages, then run one of these commands:

```powershell
# From the checkout root; choose ONE command.
py -3 agentic_env\copy_skills.py --skills-dir "C:\work\project\.devin\skills"

# Or copy only these vendored skills.
py -3 agentic_env\copy_skills.py --skills-dir "C:\work\project\.devin\skills" --skill "tdd,code-review"
```

On macOS/Linux, the equivalent command from the checkout root is:

```bash
python3 agentic_env/copy_skills.py --skills-dir "/path/to/project/.devin/skills"
```

By default it copies the **33 locally packaged skills** (31 vendored Matt/pstack skills plus the two first-party Spark skills), including scripts and references, and lists the **4 remote-only caveman/ponytail skills it did not copy**; the [custom-directory route](#install-into-another-harnesss-directory) installs them. Unlike the managed installer, this copier does not use the `default` profile; it copies every local manifest package. The manifest owns this roster. `--skill` accepts comma-separated or repeated names. An unavailable name or an empty `--skill` is an error; the copier never substitutes a different selection.

The copier accepts only `--skills-dir`, `--skill` and `--help`. Pack, profile and custom-manifest selectors, `--yes`, agent targets and MCP flags belong to `agentic-install-skills-mcps`. Success is the copy message plus exit status 0; in PowerShell, check `$LASTEXITCODE` immediately after the command.

The copier only copies files. It does not convert Bash assets or OMP/Hermes-specific instructions into Windows workflows. Verify and refresh the destination with the procedure below.

#### Verify and refresh standalone copies

This procedure covers both custom-directory routes, not the managed-agent refresh below.

1. **Check the result.** Require exit status 0. Confirm each selected skill has `PATH/<skill>/SKILL.md` and its scripts/references. A default Python-only copy leaves out the four remote-only skills by design; an explicitly requested unavailable skill fails before copying.
2. **Check harness discovery separately.** Confirm the destination is the harness's documented skills folder, then load one selected skill by name without executing its recipe. Copying files proves neither discovery nor workflow compatibility. Doctor and `agentic-skill-drift` inspect the managed stack, not an arbitrary destination.
3. **Refresh.** Get the reviewed checkout or manifest version you want, and record its revision or archive identity and your selection. Preserve local edits and back up the existing selected packages first. On a terminal without `--yes`, rerun the custom-directory route on the same destination: it lists the skills already there and asks before overwriting them; declining installs nothing. The Python-only copier never overwrites, so rerun it into a new destination and compare whole package directories. To switch to that copy, move each old package to a backup outside every folder the harness loads. Move the new package to the active path. Then repeat step 2. Reinstalling `agentic-env` and `agentic-bootstrap` do not refresh standalone copies.
4. **Handle errors.** The Python-only copier and `--yes` runs refuse existing skill names, including dangling symlinks, before writing anything. Every route leaves unrelated files alone. A confirmed overwrite keeps each old package aside until its replacement is in place, so a failed replacement keeps the old package. Otherwise a filesystem failure mid-copy can leave incomplete new packages, because failure does not roll back. Inspect the failed destination, fix the error, and retry.

There is no automatic merge, uninstall or rollback command for standalone copies. To remove one, preserve local changes, then delete only the package directories you copied.

#### Refresh skills on an existing OMP host

Use this runbook when OMP already runs on the host. `agentic-bootstrap` converges the whole stack: agents, skills, MCP tooling, and configuration. It refreshes held roster skills and reports any edited copies it keeps, even when an agent links to them. To refresh an edited package, move it to a backup outside every folder the harness loads. Then rerun bootstrap.

1. **Refresh the management CLI from the checkout.** This picks up the checkout's manifest, vendored adaptations and converge logic; bootstrap does not update itself.

   ```bash
   cd /path/to/agentic-env
   git pull --ff-only
   uv tool install --force .
   ```

2. **Check OMP discovery.** `~/.omp/agent/config.yml` should contain these settings. Merge missing fields into the existing `skills` mapping; do not replace the whole configuration. The configurator reports drift in existing settings but does not repair them.

   ```yaml
   skills:
     enableAgentsUser: true
   ```

   OMP reads the canonical `~/.agents/skills` store directly. If the mapping still has `enableAgentsUser: false` from an earlier version of this runbook, change it to `true`. Since OMP 19.3, OMP no longer reads `~/.claude/skills`, so you can delete `enableClaudeUser`. There is no `--skill-agent omp`. Keep the default `claude,codex` targets, or include `codex`: Codex populates the store that OMP reads. A Claude-only install writes copies under `~/.claude/skills` instead, and OMP does not see them. Claude Code does not need to run.

   On first launch, OMP 19.3 offers to migrate previously inherited settings. If you accept, it can copy Claude skills into `~/.omp/agent/skills`, which takes precedence over the canonical store. Make that choice before refreshing the store, so you can still compare unchanged copies against their original packages. On a host below OMP 19.3, step 3 updates OMP and refreshes the store in one run, so the offer comes after the refresh. If you accept it then, repeat the listing check below.

   Run `omp skill list --json` in a project without its own copy of the skill. Find the skill by `name` in `skills`. Its `filePath` is the path OMP loads. If that path points to `~/.omp/agent/skills` instead of `~/.agents/skills`, compare the whole package, not just `SKILL.md`. If you want the store version, move the native package to a backup outside the loaded roots. Rerun the listing. Confirm that `filePath` now points to the store. Restore the backup if the listing does not resolve the store copy. Bootstrap and configure do not remove these packages.

3. **Converge the host.**

   ```bash
   agentic-bootstrap
   ```

   The skills lock is `$XDG_STATE_HOME/skills/.skill-lock.json`, else `~/.agents/.skill-lock.json`. Convergence stops before updating skills or their CLI if the lock is unreadable, malformed, or unsupported. Restore or repair the lock at the reported path. Bootstrap keeps untracked packages and any package whose contents it cannot verify against the lock. It skips only the affected target for a selected skill. A skill with no safe target is skipped and reported, the other skills still install, and the run exits 1. For example, with `--skill-agent hermes,claude,codex`, a bundled Hermes category named `research` stays in place while the curated `research` skill goes to the canonical store and Claude. On a terminal, bootstrap offers missing roster skills with `default` choices checked. It leaves out skills no target can take. Declined choices are not offered again. Selected skills that did not install can be retried. With `--yes` or no terminal, nothing is offered or recorded. A missing lock, or a valid lock with no roster skills and no previous offers, takes the `--skill-profile` packs (`default` unless overridden).

   Skills that left the roster are listed under `dropped` in [the manifest](agentic_env/skill-packs.json). [Decisions §6](DECISIONS_AI_TOOLING.md#6-skills) gives each drop's date and reason. Bootstrap removes an unchanged canonical package and verified links to it only when the lock identifies a configured curated source. Older vendored paths that no longer match, edited or untracked packages, and independent copies are kept and reported. Review the reported installation before removing anything by hand.

   To pick skills by hand instead, run `agentic-install-skills-mcps` on a terminal. Select skills or pack rows, choose **Supported harnesses**, keep the targets described above, and **clear every MCP row** for a skills-only refresh. The next question offers the [agent rules](#agent-rules). **Other / custom directory** makes standalone copies and does not refresh the managed OMP layout. Review the printed selection and replay command before confirming; declining the final confirmation installs nothing. This path removes no dropped skill.

4. **Check installation and configuration.** Bootstrap ends with the doctor; check the skills against their sources:

   ```bash
   agentic-skill-drift
   ```

   Doctor checks stack wiring and requires no curated skill. Drift checks the curated skills you installed; one you left out shows `not installed` and is not drift. Add `--skill-profile <name>` to require every skill of that profile, so a skipped one reports `missing`. For remote packs, `foreign:<source>` concerns recorded provenance, not necessarily different file contents. Vendored packs are judged by their reviewed source bytes; stale native-CLI lock origins do not override matching content. An upstream `unknown` is unverified, not a pass. If the upstream lookup is unavailable, use `--no-upstream` for a separate source/install check. Do not use `--update-baseline` just to clear warnings.

5. **Check discovery after refresh.** Run `omp skill list --json` again from the target project. Check the resolved path of one selected skill from each installed pack. A matching name is not enough: a project skill or native copy can hide the store's version. Manual-only skills can still be loaded by name.

6. **Test workflows separately.** Installation and named loading do not prove end-to-end behavior. Exercise the chosen methods on bounded tasks and keep the evidence. Doctor and drift checks are not proof of a bug fix, downstream safety, or verifier coverage. See the [recorded verification scope](docs/skills-workflow-recheck-2026-09-21.md). To start work in a repository, follow the [pstack workflow](guides/poteto-workflow.md) and [skill routing](guides/skill-routing.md) guides.

#### Source drift

```bash
agentic-skill-drift                 # every pack and canonical installation
agentic-skill-drift --pack ponytail --offline --no-upstream
```

This is a deterministic, on-demand CLI: no agent is needed to fetch or compare skills. It checks complete packages (including scripts and references), limited to the manifest's curated roster—not newly published, unselected skills. It does not execute upstream skills, merge updates, change pins, or overwrite installed skills; `python -m agentic_env.skill_merge` merges updates (below).

Recovery commands preserve a custom `--skill-config` and reinstall only the affected skill (`--skill-pack <pack> --skill <name>`), never a whole profile. Pack names are valid selectors without repeating them in `aliases`.

To check **Matt Pocock and pstack from this checkout**, run from the repository root:

```bash
uv run --frozen agentic-skill-drift \
  --pack mattpocock --pack pstack --no-installed
```

Add `--diff` for unified diffs; add `--json` for machine-readable results. `--diff` requires an online upstream check and cannot be combined with `--offline`, `--no-upstream`, or `--update-baseline`.

| Column | Comparison |
|---|---|
| **Source** | Pack source against the reviewed fingerprint in [`skill-fingerprints.json`](agentic_env/skill-fingerprints.json). Unreviewed vendored edits show as `changed`. |
| **Installed** | `~/.agents/skills/<skill>` against the pack source; `missing` or `modified`. Remote packs also report `foreign:<source>` from the skills CLI lockfile; vendored packs use content rather than stale lock origins. `--no-installed` skips this and the unmanaged-skill scan. |
| **Upstream** | Pinned upstream package against the latest upstream package. Local adaptations do not affect this column. `absent` means the package exists at only one of the two revisions; `local` means it exists at neither, so the skill is maintained here and is not drift. |
| **Derived** | For a skill whose manifest entry has `derived_from` (a list of `{"repo", "ref", "paths"}`, paths as globs from the repository root), each origin directory at the reviewed `ref` against the origin's latest. It watches upstreams a skill was ported from by hand, such as `review-loop` from Tstack. `absent` means the globs match nothing at one or both revisions; `skipped` means no `derived_from` or `--no-upstream`. |
| **Local/upstream** | Latest upstream package against our pack source. `different` exposes local deviations, including deliberate adaptations; it does **not** count as drift by itself. |

`--diff` shows **pinned → latest** changes for update review, **latest → local** differences to identify adaptations, and **reviewed → latest** changes of each `derived_from` origin. JSON includes the three diffs and the pinned/latest refs per skill; a null diff means it was not computed, while an empty string means no differences.

Exit status: **0** no drift in requested checks; **1** drift detected (or invalid manifest/pack); **2** an incomplete check or invalid CLI usage. Unknown results take precedence over drift: a failed lookup/download is not a pass. `skipped` means explicitly disabled or not applicable because the pack has no comparable upstream metadata, not unknown.

This command has no `--skills-dir` override; the Installed column always checks the canonical managed store. Check standalone copies with [destination verification](#verify-and-refresh-standalone-copies) instead.

Pinned revisions come from the pack `source` for remote packs, the `upstream` block for vendored ones, and each skill's `derived_from` refs. Commit-pinned packs use `git ls-remote` to resolve default-branch HEAD, avoiding GitHub's anonymous REST API rate limit; Git must be on `PATH`. Tag-pinned packs use GitHub's latest release/tag API. Archives are cached under `${XDG_CACHE_HOME:-~/.cache}/agentic-env/skill-sources`. `--offline` uses cached trees but cannot establish today's upstream revision; use `--offline --no-upstream` for source/install checks only.

**Accepting an update remains a human/agent review step.** Review the upstream diff against each pack's `UPSTREAM.md`, then merge it into a vendored pack from the repository root:

```bash
uv run --frozen python -m agentic_env.skill_merge --pack mattpocock [--skill <name>] [--from <ref>] [--to <ref>]
```

It three-way merges each changed upstream file into the vendored copy, with the pinned revision (`--from`) as the base and the latest (`--to`) as the change, through the same archive cache. A skill entry's `renames` maps upstream file names to local ones (`{"GLOSSARY-FORMAT.md": "CONTEXT-FORMAT.md"}`). It copies new upstream files, deletes files upstream deleted that carry no local change, and leaves conflicts as diff3 markers. Exit **0** is a clean merge, **1** lists the files that need a hand, **2** means a revision could not be fetched. It never edits the manifest. After the merge, resolve the conflicts and check the adaptations that `tests/test_vendored_packs.py` guards. Then move the pin and any reviewed `derived_from` ref, and update `UPSTREAM.md`. [Review skill upstreams](guides/review-skill-upstreams.md) gives the whole procedure. [Scan the changed skills](#scan-changed-skills). Then record the reviewed state **from the repository root**, for example:

```bash
uv run --frozen agentic-skill-drift \
  --pack pstack --no-installed --no-upstream --update-baseline
```

Do not use the installed `agentic-skill-drift --update-baseline` for repository maintenance: it writes the installed tool's package data, not this checkout, and reinstalling the tool discards that change. Do not record a baseline just to clear a finding. The CLI runs when invoked; no scheduler is installed.

`--pack NAME --update-baseline` preserves every unselected pack, including entries outside a custom manifest. A pack with any unresolved source fingerprint keeps its entire previous entry, including source and revision; fully resolved selected packs can still update. Exit status is **0** when all selected packs were recorded, **2** when any fingerprint is unresolved, and **1** when the baseline cannot be parsed or written. If no pack can be recorded, the file is not rewritten.

#### Scan changed skills

```bash
uv run --frozen python -m agentic_env.skill_scan [--base <revision>]
```

Run it from this checkout after you add or update a curated skill. It downloads a fixed version of [SkillSpector](https://github.com/NVIDIA/SkillSpector) through `uvx`, scans the old and the new version of every roster skill that differs from `--base` (default `origin/main`), and prints the warnings only the new version has. Remote packs are compared at their old and new pins. A new skill prints all its warnings.

Exit **0** means no new warnings, **1** means there are warnings to read, and **2** means the scan is incomplete. Most warnings are false alarms, so read each line in its file. A clean scan does not replace reading the diff: only fixed rules run, without a model. The scan needs no API key, but it can send the names and versions of a skill's dependencies to OSV.dev.

## Configuration and updates

- The configurator validates existing managed MCP definitions and OMP settings but does not repair them; drift returns exit 1. Correct reported fields manually. Existing OMP settings YAML stays untouched; fresh settings are generated from the same contract the doctor checks.
- Configuration writes preserve symlinks and atomically update their resolved target, keeping a `.agentic-env.bak` beside that target. Dangling or looping links are refused. Hermes YAML writes may drop comments and formatting. The configurator fails on Hermes drift; doctor only warns.
- OMP keeps `node_repl` disabled and registers none of `agentmemory`, `lean-ctx` and `codebase-memory-mcp`: the configurator removes their entries from both OMP roots and keeps the names in `disabledServers`. To use the code graph in one project, see [Opt-in code graph](#opt-in-code-graph). The configurator seeds missing OMP settings only when the required checkout hooks exist. See [the contract](DECISIONS_AI_TOOLING.md).
- Reviewed versions in [stack metadata](agentic_env/stack_metadata.py) are floors. Install/update fetch the latest floating components and reject versions below the floor. Claude uses its `latest` channel.
- OMP downloads are streamed, checksum-verified and version-checked before replacement. Installation fails if `omp` on `PATH` does not identify the installed file, even when another executable meets the version floor; a symlink to the installed file is accepted. Put `${PI_INSTALL_DIR:-$HOME/.local/bin}` first on `PATH` and rerun. The verified download remains installed; any shadowing executable is left untouched.
- Hermes (its release and its installer script) and the `codebase-memory-mcp` archives stay at reviewed identities; remote scripts stay checksum-pinned.
- Do not substitute `agentmemory upgrade`: it can invoke the `iii-engine` installer and modify the current workspace.
- Expected Codex/skills subprocess failures return nonzero without aborting unrelated selected steps: Claude still runs after a failed Codex install, and MCP installation still runs after a failed skill-pack phase.

### Opt-in Hermes

The default install leaves out Hermes and `agentmemory`, the memory provider only Hermes uses. An existing Hermes install keeps working, but bootstrap no longer updates it or links new skills into it. To add Hermes, check its row in the `agentic-install-agents` picker, then run the commands below. `--all-mcps` installs both servers Hermes gets wired to.

```bash
agentic-install-skills-mcps --all-mcps --yes
agentic-install-skills-mcps --skill-profile default --skill-agent hermes,claude,codex --yes
hermes config set memory.provider agentmemory
agentic-configure-agent-mcps --yes --agent hermes
```

Check the wiring with `hermes mcp list` and `hermes mcp test <server>`. Expected definitions are in [the configurator](agentic_env/configure_agent_mcps.py).

### Opt-in code graph

The default install leaves out `codebase-memory-mcp`, a binary of about 270 MB. An installed copy keeps working, but bootstrap no longer updates it. To use it in one project:

1. Install the binary: `agentic-install-skills-mcps --mcp codebase-memory-mcp --yes`.
2. Add it to that project's `.omp/mcp.json` under another name, for example `{"mcpServers": {"code-graph": {"command": "codebase-memory-mcp"}}}`. OMP hides the original name.

## Development

```bash
uv run --frozen python -m agentic_env.stack_doctor
uv run --frozen pytest -q
```

From the checkout, run other management commands as `uv run --frozen python -m agentic_env.<module>`; installed commands are `agentic-*`. The exception is the dependency-free copier, which you run directly with Python as shown above.

For live CLI behavior proof, use the project-local [verify-agentic-env skill](.agents/skills/verify-agentic-env/SKILL.md) and its feature maps; it isolates checkout state and retains evidence through cleanup.

The full suite requires Git. Its commit-pin regression uses local repositories and Git URL rewriting with network transports disabled; that check needs no GitHub access.

To measure whether the [agent rules file](agentic_env/rules/AGENTS.md) changes what an OMP agent does, run the eval by hand:

```bash
uv run --frozen python evals/agent_rules.py [--model SEL] [--runs 3] [--output DIR]
```

It calls real models through `omp`, with approval set to yolo, inside throwaway Git repositories. The agent runs as your user: only its starting folder is temporary, and it can reach your home folder and your stored Git and `gh` logins. One pass is six scenarios, each with the file and without it, three runs each: about 36 runs, each capped by `--max-cost`. Transcripts and `summary.json`, with the verdict, go to `--output`, or to a new temporary directory that the script prints. It is not part of the local gate. [Agent rules](DECISIONS_AI_TOOLING.md) in the decisions file records what the verdict decides.

To run the portable copier checks without installing dependencies, from `agentic-env`:

```powershell
py -3 -S -m unittest discover -s tests -p test_copy_skills.py -v
```

Use `python3 -S -m unittest discover -s tests -p test_copy_skills.py -v` on macOS/Linux. These checks launch the real copier with site packages disabled and an empty `PATH`, using temporary destinations. The full suite includes Unix PTY tests, so it is not the Windows check.

## Clean-platform acceptance

Full-stack acceptance uses [the smoke script](docker-smoke-test.sh). [The isolation wrapper](clean-acceptance.sh) rejects root, the real HOME and nonempty fresh environments, clears inherited credentials/configuration, and uses checkout hooks. No provider credentials are required. Smoke verifies doctor wiring, that the default bootstrap leaves no Hermes, `agentmemory` or `codebase-memory-mcp`, and the bootstrap-installed `default` profile's package content with `agentic-skill-drift --no-upstream --skill-profile default`; opt-in packs and tools are not installed there, and today's upstream revision need not match. Windows gets only the copier check under [Development](#development), not this provisioning contract.

Smoke checks both Python-module entry points and installed command callability. Checks-only skips installation and bootstrap, not these checks.

### Containers

Requires Docker/Compose with amd64 support. Run from this directory:

```bash
# Debian bookworm x86_64
docker compose up --build --force-recreate --exit-code-from fresh-install fresh-install
# Arch rolling x86_64
docker compose --profile arch up --build --force-recreate --exit-code-from fresh-install-arch fresh-install-arch
```

`--force-recreate` stops Compose from reusing a previous installation. To inspect and recheck one retained installation:

```bash
docker compose run --rm fresh-install sh
# Inside that container:
sh ./clean-acceptance.sh
sh ./clean-acceptance.sh --update  # Explicitly update only this acceptance HOME.
SKIP_INSTALL=1 sh ./clean-acceptance.sh
```

Checks-only requires the same provisioned HOME; a newly recreated container is not valid checks-only evidence. Exiting the `--rm` container discards it. `SKIP_INSTALL=1` does not install or update stack components, but verification can populate uv/npm/source-download caches. `clean-acceptance.sh --update` explicitly reruns `agentic-bootstrap` under the same isolation and requires an existing acceptance HOME. On your daily host, prefer the read-only `agentic-stack-doctor`.

`VERBOSE=1` streams each command's output instead of capturing it. Without it, `run_cmd` prints output only when a command fails, so use it to watch the skills phase.

#### Driving the install by hand

To run the phases yourself rather than the scripted contract, keep a container alive and exec into it:

```bash
docker compose run -d --name agentic-manual --entrypoint sleep fresh-install infinity
docker exec -it agentic-manual bash
# inside:
export UV_PROJECT_ENVIRONMENT=$HOME/.venv
export PATH="$HOME/.local/bin:$PATH"
uv tool install --force --python "$(uv python find 3.12)" .
agentic-install-skills-mcps --skill-profile default --yes
agentic-skill-drift --no-upstream --skill-profile default
docker rm -f agentic-manual   # from the host, when finished
```

Three things differ from the scripted run, which provides them through `env -i`:

- **`UV_PROJECT_ENVIRONMENT` is required.** The repo mounts read-only, so `uv run` fails trying to write `.venv` inside it. Your host's `.venv` is also visible through the mount and points at an interpreter the container does not have.
- **Skill targets decide where skills land.** `--skill-agent claude` writes real directories under `~/.claude/skills` and never creates `~/.agents/skills`, so `agentic-skill-drift` reports the whole roster as `missing` and OMP sees none of it. Omit the flag, or include `codex`, to populate the canonical store.
- **A public clone can fail with a misleading auth error.** `Failed to clone … Authentication failed` accompanied by `expected flush after ref listing` can mean Git/libcurl corrupted the HTTP/2 ref advertisement. Remote packs still need Git. `clean-acceptance.sh` supplies `http.version=HTTP/1.1` through command-scope environment config, which survives its global/system config isolation. For a manual run, export `GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.version GIT_CONFIG_VALUE_0=HTTP/1.1`.

### Native Apple Silicon

With Homebrew and working Command Line Tools:

```bash
test "$(uname -m)" = arm64
brew install uv python@3.12 node@24 xz ca-certificates
export AGENTIC_PREREQ_PATH="$(brew --prefix uv)/bin:$(brew --prefix python@3.12)/libexec/bin:$(brew --prefix node@24)/bin:$(brew --prefix xz)/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export AGENTIC_SMOKE_HOME="$(mktemp -d "${TMPDIR:-/tmp}/agentic-env-acceptance.XXXXXX")"
sh ./clean-acceptance.sh
sh ./clean-acceptance.sh --update
SKIP_INSTALL=1 sh ./clean-acceptance.sh
```

Keep that HOME for inspection/rechecks; use a new empty directory for another fresh run. Intel macOS is out of scope. Arch is proxy evidence, not direct CachyOS verification.

### Local gate

Run `sh ./check.sh` to check Python lint, formatting, types, and dead code in your working tree. It stops at the first failed check.

GitHub runs this repository's workflow only on manual dispatch (since 2026-10-25). Run the gate once, when a branch's work is done, on Linux or macOS with Docker running, then commit its record. On an Apple Silicon Mac with the [Native Apple Silicon](#native-apple-silicon) prerequisites it also runs native macOS acceptance; elsewhere it skips that leg and the record says so. A pull-request check warns, without blocking, while the head has no matching record.

```bash
./local-ci.sh
git add local-ci.attestation && git commit -m "chore: attest local checks"
./local-ci.sh --verify            # or --verify <ref>, e.g. a fetched PR head
```

The gate exports the committed HEAD with `git archive`, so uncommitted and untracked files are never tested. It runs `sh ./check.sh`, the Python suite, the [verifier smoke test](.agents/skills/verify-agentic-env/SKILL.md#smoke-test), and both Bun hook suites first. It also runs the smoke test under Python 3.9, because the verifier runs on the host's `python3` and macOS ships 3.9. Then it runs Debian, Arch, and (on Apple Silicon) native macOS acceptance in parallel. Each leg runs a fresh installation, an explicit isolated update, and checks-only mode. On Apple Silicon the amd64 containers run under emulation. Failures keep their logs in the printed temporary directory. Just before publishing, the gate rechecks HEAD: if it advanced to a different tree, the completed run exits 1 and keeps its logs and attestation there instead of replacing the checkout's attestation. A commit that lands after that recheck goes unnoticed, so run `./local-ci.sh --verify` after committing the record: it fails when the record does not match HEAD's tree.

#### Host-wide artifact cache

The gate defaults to `${XDG_CACHE_HOME:-$HOME/.cache}/agentic-env/local-ci`,
outside the exported tree and temporary acceptance directories. Set
`AGENTIC_CI_CACHE_ROOT` only to a dedicated, absolute cache path. Neither it
nor any cache directory the gate writes or mounts can be inside a Git checkout.
Derived cache directories must not be symlinks.
There are no branch/PR keys or automatic pruning. Older pinned artifacts remain
available to other branches. Targets use separate `debian-amd64`, `arch-amd64`,
and `macos-arm64` directories. Host unit tests use a separate uv cache for their platform.

Each run still creates fresh HOME/configuration, installed binaries, Python
installations, virtual environments, tool environments, npm prefixes and npx
execution environments. Only these artifact stores persist:

| Store | Reused bytes | Installation remains fresh |
|---|---|---|
| `uv` | uv's package, source and build cache | `UV_TOOL_DIR` and virtual environments stay in acceptance HOME |
| `python-downloads` | uv's managed-Python archives (`UV_PYTHON_CACHE_DIR`) | `UV_PYTHON_INSTALL_DIR` stays in acceptance HOME; archives are extracted again |
| `npm/_cacache` | npm's content-addressed HTTP/package cache | HOME-local npm cache symlinks only `_cacache`; `_npx`, `_logs`, `_tuf` and prefixes stay disposable |
| `artifacts` | OMP binaries by resolved release URL/checksum; pinned codebase-memory archives and the commit-pinned Hermes installer when selected | Copies/extraction/execution and existing version-floor checks run again |

Direct artifacts use per-URL/checksum file locks, streaming SHA256 checks and
atomic publication. Hits are checksum-checked again; corrupt entries are
discarded and fetched again. Failure/interruption cannot publish partial bytes;
the next miss overwrites a killed writer's partial file. Different artifacts
and different gates do not share a global lock. uv/npm retain their supported
concurrency/integrity behavior, not a custom resolver. Native cache misses can
still duplicate transfers; uv's Python archive cache can report corrupt-archive
errors rather than repair them. Cache contents are reusable artifacts, not
guaranteed offline availability ([uv](https://docs.astral.sh/uv/concepts/cache/#cache-safety),
[Python archives](https://docs.astral.sh/uv/reference/environment/#uv_python_cache_dir),
[npm](https://docs.npmjs.com/cli/v11/commands/npm-cache/#details)).

Cache leaves are sticky shared-writable (`1777`) to accommodate the containers'
UID 1000 without changing host ownership. Use a trusted host/cache root, not a
hostile multi-user cache. Normal completion removes only the gate's uniquely
named containers, network and image tags; interruption can leave those owned
resources behind.

For an empty-cache run, select a new host directory; the command still tests
committed HEAD:

```bash
AGENTIC_CI_CACHE_ROOT="$HOME/.cache/agentic-env/local-ci-empty-$(date +%s)" ./local-ci.sh
```

A warm-cache pass is **not** proof of cold-network availability. OMP's latest
redirect/checksum metadata and npm floating selectors still resolve normally.
The hash-pinned Claude installer runs only on opt-in. Standalone `clean-acceptance.sh`
keeps disposable caches unless `AGENTIC_ACCEPTANCE_CACHE` explicitly names a
target directory.

**Coverage gaps, traced rather than intercepted:** the
[pinned Hermes installer](https://github.com/NousResearch/hermes-agent/blob/95d42656021a22f20201c618a67da07a618d16f3/scripts/install.sh)
clones Git content and bootstraps its own uv using curl; optional Node, browser
and computer-use-driver downloads use upstream downloaders too. The
[Claude bootstrap](https://downloads.claude.ai/claude-code-releases/bootstrap.sh)
downloads a native binary, then delegates installation to it; neither path uses
our uv/npm caches. Skills CLI repository/direct-source acquisition and Docker
build-time prerequisites also bypass these stores. Pinned upstream installers
are unchanged; there is no proxy/daemon or universal download-once guarantee.

Observed native arm64 path timings on 2026-11-02, one cold/warm pair each using
an initially empty dedicated host cache and different fresh installations:

| Path | Cold | Warm | Checked result |
|---|---:|---:|---|
| OMP release installation | 49.533s | 3.759s | `omp/18.15.0`, identical SHA256 |
| uv install `pyyaml==6.0.3` | 0.443s | 0.050s | Imported 6.0.3 and parsed YAML in each fresh venv |
| uv managed Python 3.11 | 3.251s | 0.680s | Fresh Python 3.11.18 executable; warm log reports archive extraction |
| npm exec `semver@7.7.2` | 1.541s | 1.032s | `1.2.3` from each newly created `_npx` environment |

These are bounded path observations, not benchmark medians or an end-to-end
gate speedup estimate. uv venv setup and post-install observations were outside
the timed install command; OMP includes current release resolution. The host
was busy (load average 11.51 on 10 logical CPUs). No earlier 27-minute gate
was rerun to establish a baseline.
Measurement tools: uv 0.13.6, npm 11.20.0/Node 26.13.0, Python 3.13.11 for
the package-install driver (the acceptance prerequisites remain unchanged).
Bounded HTTP/subprocess checks exercised cold/warm reuse, version changes,
corrupt entries, killed writers and independent artifact locks. Two real
Debian amd64 Compose projects shared a cold artifact with exactly one HTTP
request; removing the first project's resources left the second usable.

`local-ci.attestation` records the tree hash: `git ls-tree -r` of the tested commit without the attestation line, hashed by `git hash-object`. Committing the attestation leaves it valid; any other change, including a rebase onto a newer `main`, makes `--verify` fail until the gate runs again. Rebase onto `main` before running it, so the squash-merged tree is the attested one. The record is self-attested evidence that the checks passed on this tree, not tamper-proof proof.

### CI and recorded evidence

The [workflow](.github/workflows/smoke-test.yml) runs native macOS arm64, Debian x86_64 and Arch x86_64 acceptance only after `sh ./check.sh`, the Python suite, and both mandatory Bun hook suites pass. Each acceptance job runs fresh installation, an explicit isolated update, then non-updating checks-only. A fresh OMP install resolves the latest stable GitHub release redirect and verifies its release asset against `SHA256SUMS.txt`, without the rate-limited REST release lookup or credentials; the update pass runs the installed `omp update`. [Run it manually](https://github.com/MihaiA24/agentic-env/actions/workflows/smoke-test.yml) for the Windows copier job, which the local gate cannot cover, for macOS coverage when the gate ran on Linux, or for a hosted rerun.

Linux acceptance uses a non-fail-fast Debian/Arch matrix; each leg retains the same container for all three passes. The Compose services share common settings, with separate Dockerfiles and an opt-in Arch profile.

The independent **Windows Python-only skill copy** job uses `windows-latest` and Python 3.12 to run the dependency-free checks above. It covers complete vendored copies, reported remote exclusions, selection errors, collision preflight and refusal to copy into a source package. It does not install agents or MCPs or validate skill workflows.

On 2026-09-22, that [Windows job passed](https://github.com/MihaiA24/.dotfiles/actions/runs/35761661410/job/106860923046) at [`d9bff13`](https://github.com/MihaiA24/.dotfiles/commit/d9bff133715b6b3e063b705381c682bc52934d8e). This is copier acceptance, separate from the historical full-stack evidence below.

Historical [run 34526778331](https://github.com/MihaiA24/.dotfiles/actions/runs/34526778331), at [`2cb1f08`](https://github.com/MihaiA24/.dotfiles/commit/2cb1f08f9d0a7538ecef12e7532dfaee554a6400) on 2026-09-10, passed fresh and checks-only on:

| Environment | Architecture |
|---|---|
| Native macOS 15.7.9, build 24G830 | arm64 |
| Arch container, `VERSION_ID=20260906.0.587075` | x86_64 |
| Debian 12 bookworm container | x86_64 |

Linux used the Ubuntu host's `6.17.0-1022-azure` kernel: container-userland, not native distro-boot evidence. This historical run does not validate later changes. [Skill integration evidence](docs/skills-workflow-recheck-2026-09-21.md) is recorded separately.
