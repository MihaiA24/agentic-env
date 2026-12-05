# ADR 0009: lean-ctx removed from the stack

## Status
Accepted 2026-09-02. Closes parked Q-F(a): `lean-ctx` leaves the managed stack on every harness, not only OMP.

## Context
The semantic-search gate (option 1 below) dropped `lean-ctx` from OMP on 2026-08-11 but kept it installed, pinned, checksummed, smoke-tested, and updated for the secondary agents. Containment failed twice on this host:
- 2026-08-11: the `mcpServers.lean-ctx` entry was removed from `~/.omp/agent/mcp.json`, but OMP's claude-import kept re-reading `~/.claude.json`. That file's `lean-ctx` entry carries the "shadow mode: native file/search/shell calls auto-route to ctx_*" `instructions` prose. Adding the name to `disabledServers` stopped the mount but not the prose. On 2026-09-02 the system prompt of a live OMP instance still carried the shadow-mode block (Rule 5: wiring routes, prose doesn't; here the prose routed the wrong way).
- The 3.9.x line ships lossy read mode as its default. ADR-0007 measured lossy reads on the read→edit path cutting patch success from 27/40 to 15/40. Reinstalling the pinned version would bring back the hazard the earlier decisions removed.

Measured benefit on the secondary agents: none recorded. They are unmeasured harnesses, and the one capability without a native substitute (semantic search) fired once in two weeks on the primary.

## Decision
Remove `lean-ctx` from the stack: installer, pin/checksum table, update step, skill descriptor, smoke, and every host config (`~/.claude.json`, `~/.hermes/config.yaml`, `~/.codex/config.toml`, the three skill roots, the binary). Two things stay:
- `OMP_EXCLUDED_SERVERS` keeps the name so `agentic-configure-agent-mcps` purges any re-imported entry and keeps it in `disabledServers` on both OMP roots.
- A reinstall pointer in `stack_metadata.py`: if a need arises, reinstall at **3.10.0 or newer** (lossless-read default), never 3.9.x.

`agentic-stack-doctor` checks the invariant: no `lean-ctx` in `mcpServers`, no read-interception prose in any config OMP loads (including `~/.claude.json`), no `lean-ctx` skill in an OMP-loaded skill root.

## Considered options
1. **Gate `lean-ctx` to semantic search on OMP and keep full wiring on the secondary agents** — taken 2026-08-05, dropped 2026-08-11. ADR-0007 had kept `ctx_shell`, `ctx_read`, `ctx_search` and `ctx_execute` by call share, but call share is usage, not benefit. Every tool except semantic search (`ctx_search(action=semantic)`) has an OMP-native equivalent that is prompt-cache-stable and feeds OMP's anchor store, and compression gave OMP nothing: payload reduction does not predict billed cost (r = 0.15 over 2,848 runs, arXiv:2607.12161), a compressor reaches at most the ~11.2% new-input slice of the bill, and Headroom measured +48.4%. OMP's `mcp.json` has no per-tool filter, so the gate was server-side: an OMP-native entry shadowing the `~/.claude.json` import, launched with `LEAN_CTX_TOOL_PROFILE=minimal` and `LEAN_CTX_DISABLED_TOOLS=ctx_read,ctx_shell,ctx_glob,ctx_tree,ctx_call` (`ctx_call` is the any-tool gateway), so `tools/list` returned only `ctx_search`. A prose mandate was not used: repeated 3×, it measured 15.6% adherence. The fallback, fixed before data existed, fired on 2026-08-11: 1 semantic call since 2026-07-28 against a threshold of 5. `lean-ctx` left OMP, `"lean-ctx"` went into `disabledServers`, and exploratory search fell back to `grep`, LSP and scout subagents. The secondary agents kept full wiring, which is what failed twice above.
2. **Keep installed but unwired ("mark unused")** — rejected. It keeps pin, checksum, archive matrix, smoke, and update code for zero measured benefit, and every re-import path stays live.
3. **Keep on secondaries, remove on OMP only (status quo)** — rejected; this is what failed twice. The secondaries are unmeasured, so keeping `lean-ctx` there is drift, not a decision.
4. **Remove now, reinstall pointer** — taken. Reinstalling is one line; the pointer records the version floor so the lossy default cannot return by accident.

## Consequences
- Secondary agents lose their context-routing layer. Accepted: `DECISIONS_AI_TOOLING.md` documents them under Harness → "Secondary agents TODO", and by Rule 5 the routing they lose was only prose anyway.
- The `<generic-rules>` shadow-mode block leaves OMP system prompts once the host `~/.claude.json` entry is gone and instances restart.
- If semantic search is needed again, reinstall `lean-ctx >= 3.10.0` with an OMP-native gated entry like option 1's server-side gate, not through the claude-import path.
