# Agentic Environment Context

## Core terms

- **Agent stack**
  - The canonical local tooling set managed in this folder: `omp`, `codex`, `claude`, plus the opt-in `codebase-memory-mcp`, `hermes` and its `agentmemory` provider. `lean-ctx` was removed stack-wide on 2026-09-02 (ADR-0009).

- **Primary harness**
  - The agent the stack is chosen for and validated against: `omp`. Its wiring is mandatory: the installer enforces it, the smoke test verifies it, and the stack doctor fails without it. Every other agent is a supported agent or an installed agent; neither drives tool selection.
  - _Avoid_: Default agent, main CLI, preferred agent

- **Supported agent**
  - An agent for which `agentic-env` manages the CLI, global skills, project-memory MCP configuration, and health checks. The user owns authentication and credentials. The supported agents are OMP and Hermes; only OMP's wiring is mandatory (see Primary harness), and Hermes is opt-in: the default install leaves it out.
  - _Avoid_: Partially supported agent, authenticated agent

- **Installed agent**
  - An agent for which `agentic-env` installs the CLI (latest release, verified against its reviewed version floor) and the curated skills, and nothing more. `agentic-env` writes and diagnoses no MCP configuration for it, and the doctor only warns when the binary is missing. The installed agents are Claude Code and Codex (measured need for managed wiring: zero; `DECISIONS_AI_TOOLING.md` Harness → "Agent tiers").
  - _Avoid_: Supported agent, secondary agent (unqualified)

- **Clean host**
  - A supported host provisioned from scratch, with no prior agent-stack installation or agent-specific configuration. A fresh install targets it, independent of any existing workstation's installed tools or configuration.
  - _Avoid_: Fresh machine (unqualified), blank VM

- **Native host acceptance**
  - Verifying clean provisioning on the target host's own operating system and kernel, with acceptance state isolated from any existing agent stack. Distinct from distro-container evidence, which exercises a container's userland on its host's kernel.
  - _Avoid_: Container acceptance, existing-stack health check

- **Machine provisioning**
  - The managed-stack operation that installs, configures, updates, and diagnoses the user-level agent stack. Distinct from standalone skill copying. Repository initialization, indexing, project-memory maintenance, uninstall, and rollback are outside provisioning. Provisioning diagnoses agent hook files but does not write them.
  - _Avoid_: Project onboarding, project lifecycle management

- **Project memory stack**
  - The project context layer agents use. On the primary harness, OMP core owns context I/O and search, Mnemopi holds narrative memory, and the opt-in `codebase-memory-mcp` answers structural code-graph queries when its enable litmus fires. Hermes, when selected, gets `codebase-memory-mcp` and `agentmemory` wiring (unmeasured); installed agents get none.
  - _Avoid_: Memory MCP stack, AI context stack

## Stack lifecycle states

Every tracked tool or process is in exactly one state; the state names the bar for reopening its decision.

- **Adopted**
  - A component wired and on by default on the primary harness.
  - _Avoid_: Selected, installed (installation alone does not adopt)

- **Gated**
  - A component kept wired but off until a pre-registered trigger or litmus fires.
  - _Avoid_: Disabled, blocked

- **Parked**
  - A decision explicitly deferred with a named revisit condition or owner.
  - _Avoid_: Backlog, someday

- **Rejected**
  - A component evaluated and declined on graded evidence, including by its own pre-registered threshold. Reopening requires new external evidence.
  - _Avoid_: Discarded, deprecated

- **Dormant**
  - A component known or installed but never evaluated; reopening requires only a stated reason.
  - _Avoid_: Discarded, rejected

- **Retired**
  - A process or source no longer operated because its measured yield did not justify it. Applies to workflows, not components.
  - _Avoid_: Rejected, abandoned

- **Agentmemory integration**
  - The managed agentmemory CLI and MCP registration used for narrative memory. The interactive `iii-engine` runtime is outside machine provisioning because its upgrade can mutate the current repository.
  - _Avoid_: iii-engine lifecycle management

- **Structural memory**
  - The indexed code graph that answers questions about code shape, symbols, routes, callers, dependencies, and impact. On the primary harness it is enabled on demand for cross-repo, whole-graph, or architecture questions, not mounted by default.
  - _Avoid_: Narrative memory, decision memory

- **Narrative memory**
  - The durable project history that preserves decisions, rationale, domain discoveries, and working context across agent sessions.
  - _Avoid_: Structural memory, code graph

- **Domain glossary**
  - A plain-text `CONTEXT.md` vocabulary for canonical project terms used by `grill-with-docs` and related design sessions.
  - _Avoid_: Memory dump, implementation notes

- **Agent MCP configuration**
  - Global agent config that registers MCP servers for the supported agents, OMP and opt-in Hermes, before an agent session starts.
  - _Avoid_: Project memory, skill install

- **Managed MCP entry**
  - A user-level MCP entry whose expected definition `agentic-env` tracks. Missing entries are added; mismatched existing entries are reported for manual correction, never overwritten. Explicit primary-harness exclusion and gating policies still apply. Malformed configuration is rejected unmodified.
  - _Avoid_: Automatically repaired entry, any MCP entry

- **Read-interception policy**
  - A hook or instruction block that gates or redirects an agent's file reads and searches toward a query-first tool. Scoped per supported agent and counted across every configuration file that agent loads, not only the files in its own directory. At most one may be active per agent.
  - _Avoid_: Query-before-read hook, discovery gate, read redirect

- **Skill package**
  - A skill directory containing its `SKILL.md` and any supporting scripts or references; the unit copied by either installation route.
  - _Avoid_: Descriptor only, MCP server

- **Standalone skill copy**
  - A complete package copied into an explicitly chosen skills folder, outside managed-agent installation and its provenance, health checks and update lifecycle. Discovery and workflow compatibility belong to the destination harness.
  - _Avoid_: Managed installation, harness provisioning

- **Python-only skill copy**
  - The offline standalone-copy route for packages vendored in the checkout; remote-only packages are outside its scope. Windows copy acceptance applies to this operation, not to the agent stack.
  - _Avoid_: Full-stack Windows support, remote pack installation

- **Agent global skill**
  - A reusable `SKILL.md` installed in an agent's user-level skills directory so the agent knows when and how to use a tool.
  - _Avoid_: MCP server, project-local skill

- **Curated skill default**
  - The reviewed roster selected per pack in the skill-pack manifest, shared by managed installations and native-CLI standalone copying. The Python-only route copies only its vendored subset. Custom skill-pack configuration extends the native installer's selection without a separate prompt-exposure allowlist. Every skill in it is opt-in: the installed set is the selection, and no curated skill is a host requirement.
  - _Avoid_: Comprehensive skill catalog, skill marketplace

- **Checkout module command**
  - An installation, development or verification command run directly from the provisioner's checkout, without installing its command set into the user's environment.
  - _Avoid_: Root script wrapper, uv tool command, installed CLI

- **uv tool command**
  - A named CLI entry point installed by `uv tool install` and run from the user's PATH.
  - _Avoid_: Checkout module command

- **Fresh install**
  - A complete, non-interactive installation in a clean supported-host environment using:
    - `uv tool install --force .`
    - `agentic-bootstrap`
    - legacy split path:
      - `agentic-install-agents --all --yes`
      - `agentic-install-skills-mcps --skill-profile default --agent-rules --yes`
      - `agentic-configure-agent-mcps --yes`
  - _Avoid_: Deployment (unqualified; it can mean either fresh install or curated stack update)

- **Curated stack update**
  - An `agentic-bootstrap` run on a host that already has the stack. It reinstalls the agents and MCP tooling: floating components move to the current latest release and fixed-identity components stay at the reviewed artifact. Its skills phase is a _Skill converge_. The run fails if any result is below its reviewed version floor.
  - _Avoid_: Convergence to exact versions, mixed pinned/latest update, fresh install, deployment (unqualified)

- **Skill converge**
  - The `--converge` skills phase of `agentic-bootstrap`. It refreshes the roster skills the skills CLI lock records, offers each missing roster skill on a terminal until it is declined or installed, and removes verified _dropped_ installations. A missing lock or a valid lock with no roster skills and no offers takes the profile packs. An invalid lock stops the skills phase.
  - _Avoid_: Sync, reinstall-all

- **Reviewed version floor**
  - The minimum acceptable installed version of a stack binary, declared in `stack_metadata.STACK_VERSION_FLOORS` and set to the latest stable release at review time. A version at or above the floor is compliant; one below it fails install and the doctor. Distinct from _Compatibility floor_, which covers host prerequisites, not stack components.
  - _Avoid_: Version pin, exact-version match, tolerated drift

- **Fixed-identity artifact**
  - A stack component fetched by an identity that cannot float, because its fetch path is untrustworthy or its assets must be verified byte-for-byte. The identity is an installer commit (Hermes) or a per-architecture SHA256-pinned release archive (`codebase-memory-mcp`). It changes only when this repo's reviewed metadata changes. Independent of the version floor, which every component has.
  - _Avoid_: Pin (unqualified; ambiguous between the fetched artifact and the version floor)

- **Provisioner upgrade**
  - Replacing the installed `agentic-env` tool through `uv`. It stays separate from a curated stack update because `uv` owns the provisioner's installation source and lifecycle.
  - _Avoid_: Stack update, self-replacing updater

- **Setup runner**
  - The shared `run_cmd` wrapper in `setup_helpers.sh` that keeps shell scripts quiet by default, prints command progress, and dumps captured output only on failure.
  - _Avoid_: Per-script command wrapper copies

- **Smoke test**
  - An executable check with a declared operation and OS/architecture scope. Passing in one scope does not establish another. Full-stack acceptance follows the smoke contract; skill-copy acceptance checks only package copying.

- **Smoke contract**
  - The acceptance bar for a callable installed stack with valid primary-harness wiring, no opt-in Hermes or `agentmemory`, and curated installed skill packages matching their reviewed sources. It is distinct from a check for newly published upstream changes.

- **Provisioning verification**
  - Evidence that deterministic command and configuration contracts pass focused tests, and that the complete agent stack passes the fresh-install smoke contract.
  - _Avoid_: Line coverage, mocked installer success

- **Stack doctor**
  - Read-only diagnosis of the primary-harness wiring contract. OMP failures are mandatory; secondary-agent binaries only warn, and so does Hermes wiring, which is checked only when Hermes is installed. It runs at the end of bootstrap, exits non-zero only for mandatory failures, and gives corrective guidance without repairing configurations.
  - _Avoid_: Smoke test, automatic repair

- **Supported host**
  - An OS/architecture target with successful clean-host provisioning evidence; a compatible release asset is not enough. The intended targets are Apple Silicon macOS and Arch Linux x86_64. Direct CachyOS verification is deferred, and Intel macOS is outside acceptance scope. Windows skill-copy evidence does not establish a supported provisioning host.
  - _Avoid_: Any Unix-like host, unverified compatible host

- **Compatibility floor**
  - The prerequisites needed before machine provisioning: Python 3.12+, Node.js 20+ with npm, uv, curl, git, trusted CA certificates, and writable user-level installation paths. The Python-only copy route has a separate, smaller prerequisite set. Platform-specific requirements and acceptance evidence belong in the runbook.

- **Documentation scope**
  - `README.md`: runbook and operating instructions.
  - `DECISIONS_AI_TOOLING.md`: operative agent-stack decisions, one section per layer (harness, context I/O, compaction, memory, code graph, skills, hooks), each Decided → Why → Rejected → Revisit → Wiring.
  - `CONTEXT.md`: canonical vocabulary and invariants.
  - `docs/adr/*.md`: irreversible design decisions.
  - `guides/*.md`: task-level workflow guides that apply DECISIONS §6 to host setup, project verification, skill choice, and [the upstream review of curated skills](guides/review-skill-upstreams.md). They never override DECISIONS.
  - `agentic_env/vendored/*/UPSTREAM.md`: provenance for each vendored pack, covering the source revision, licence, local adaptations, and update procedure.

## Skill lifecycle

Skill-specific states, distinct from the component lifecycle states above. A component is adopted when wired on by default; a skill is adopted on fit.

- **Installed (skill)**
  - Present in some skill store on this machine. It says nothing about whether the skill can fire or ever has.
  - _Avoid_: Available, active

- **Wired (skill)**
  - Has a mechanical trigger (forced injection, hook, or model-invocable frontmatter) that fires without relying on the user to invoke it.
  - _Avoid_: Enabled, configured

- **Adopted (skill)**
  - Kept in the curated skill default because it fits the user's workflows. The user judges fit; a usage-count threshold never decides it. Usage audits are diagnostic and only flag stale or duplicate skills for re-review.
  - _Avoid_: Proven, validated

- **Core (skill)**
  - An adopted skill named in a recipe's default step for its job. Whether the model or the user invokes it is a separate property, _Wired_.
  - _Avoid_: Default, primary, spine

- **Escalation (skill)**
  - An adopted skill outside every recipe's default step. It runs only when its named trigger fires and produces a stated work product. Distinct from _Gated_, which is wired but off; an escalation skill is on but not routed.
  - _Avoid_: Optional, conditional, gated

- **Excluded (skill)**
  - A skill deliberately not installed, with the reason and the condition that reopens it.
  - _Avoid_: Rejected (that is the component state), removed, pruned

- **Dropped (skill)**
  - A skill that left the curated roster, named in the manifest's `dropped` list. Converge removes only a verified, unchanged installation from a configured curated source. If ownership is unclear, it keeps the installation and reports why. Distinct from _Excluded_, which was never installed.
  - _Avoid_: Excluded, deprecated

- **Skill store**
  - `~/.agents/skills`, the canonical copy of every installed skill. `skills add` writes here and symlinks `~/.claude/skills/<name>`, and `~/.hermes/skills/<name>` when Hermes is a target, into it. Codex and OMP read it directly, OMP through `enableAgentsUser`.
  - _Avoid_: Recovery store, backup, archive

- **Vendored pack**
  - A skill pack whose installed source is a copy kept in this repository, carrying the upstream commit it was taken from and the upstream licence. The copy is the pin, not an upstream ref; a bump is a deliberate re-copy. An upstream-pinned pack, by contrast, installs from the author's repository at a tag.
  - _Avoid_: Fork, mirror, local pack

- **Recipe**
  - The per-job routing of skills for one kind of development task: which core skill runs, which escalations exist, and what triggers them. It is routing guidance, never a mandatory command chain.
  - _Avoid_: Pipeline, workflow chain, mode

## Skill usage measurement

- **User-invoked**
  - A skill activation explicitly requested by the user (slash command or named request), counted per top-level session.
  - _Avoid_: Explicit use, activation (unqualified)

- **Model-invoked**
  - A skill the model loads on its own judgment (registry `use_count`). It answers whether the model reaches for the skill, a different question from user-invoked.
  - _Avoid_: Registry use, load count

- **String-scan count**
  - Transcript matches on a skill name. It overstates use because it counts injected skill bodies, tool results, and discussion. Never a verdict input.
  - _Avoid_: Usage count (unqualified)
