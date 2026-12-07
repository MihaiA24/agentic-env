# ADR 0011: Plain text is the canonical project record

## Status
Accepted 2026-12-05. Replaces ADR-0002, which fixed the tool for each memory layer.

## Context
Agents draw project context from three kinds of store: plain-text records in the repository, generated structural indexes, and narrative retrieval memory. The tool behind each kind keeps changing. Since ADR-0002 (2026-06-21) named `lean-ctx`, `codebase-memory-mcp` and `agentmemory`, Mnemopi replaced `agentmemory` on OMP (ADR-0006), `lean-ctx` left the stack (ADR-0009), and `codebase-memory-mcp` left the OMP roots on 2026-11-16 (DECISIONS §5). The boundary between the kinds of store did not change.

## Decision
`CONTEXT.md` holds canonical project language and `docs/adr/*.md` holds accepted decisions. No generated store is the only record of project truth:

- A structural index is a rebuildable cache of the code.
- Narrative memory is recall. A decision found through recall that later work depends on is promoted into an ADR.

[`docs/project-memory-stack.md`](../project-memory-stack.md) names the tool for each layer and harness; this ADR does not.

## Considered options
1. **Name one tool per layer in the ADR (ADR-0002)** — taken 2026-06-21, dropped 2026-12-05. Each tool change since (ADR-0006, ADR-0009, the 2026-11-16 OMP roots change) left it partly replaced, and its rule that ADRs are append-only conflicts with the ADR rule this repo adopted on 2026-12-05.
2. **Keep all project knowledge in retrieval memory** — rejected. Recall helps, but it is not a plain-text record that future maintainers can audit in the repo.
3. **Use only `CONTEXT.md` and ADRs** — rejected. Plain text cannot replace structural queries or cross-session recall.
4. **Treat every store as interchangeable memory** — rejected. Mixing code facts with decision history sends agents to the wrong store and produces stale truth that cannot be rebuilt.

## Consequences
- `CONTEXT.md` stays a glossary, not an implementation spec or memory dump.
- During project work, a missing memory tool degrades with a warning; fresh agent-stack CI still fails on a broken installation contract.
