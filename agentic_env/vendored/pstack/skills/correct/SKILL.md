---
name: correct
description: "Manual only: find the mistakes agents keep repeating in this repo and make each one impossible. Try architecture first, then types, then a lint whose error names the fix, then a test, and write docs last. Prove each check fails on a real past mistake. Run when the user asks: /correct, including after they correct a repeated mistake. Never start it on your own."
disable-model-invocation: true
---

# Correct

Manual only. If this skill loaded without the user asking for it, stop and say so rather than mining history or editing the repo; a runtime that ignores `disable-model-invocation` is not an invocation. A user-invoked recipe that calls it by name is a real invocation and proceeds normally.

The operator keeps correcting agents in this repo for the same mistakes. Change the repo so the next agent can't make them.

Invocation authorizes working-tree edits for the guards this skill designs. Each commit, each push of a CI workflow change, and each exception approval needs its own go-ahead from the user.

Assume every contributor is an agent that sees only the files it opened, copies the nearest example, and takes the shortest path that compiles. Design the repo so a change that looks right from one file is right for the whole repo.

## Find the mistake classes

When the user names a mistake, that class is the whole scope. Start from the commit or file they point to, look up only what the guard and its proof need, and skip the history search and the twice rule below.

Otherwise, read recent commits, reverts, review comments, agent instruction files, and comments that explain workarounds. This pass is read-only: don't reply to, resolve, or label review threads, and don't file anything. Group the mistakes into classes. A class counts once it has happened twice.

## Fix each class at the highest level that works

1. **Eliminate it with architecture.** Give each piece of state one owner and each task one supported way. Hide internals so the wrong import fails. Replace hand-synced lists with one source of truth. Delete old ways and dead code an agent would copy.
2. **Enforce it with types so the bad state can't be written.** If bad code still compiles, add a lint or CI check whose error names the file, type, or function to use instead. If the pattern is already common, fail only when a change adds more.
3. **Test the behavior.** Fix or delete any test that still passes when the behavior it checks breaks, or that fails when only the internals change.
4. **Write docs or agent rules last, only for judgment calls.** Nothing fails when an agent skips them.

## Fix and prove

Then fix the named class, or else the most frequent ones, now, one commit each: prepare each class as one commit-sized change, say what would be committed (files and message), and commit it only when the user approves that commit. Prove each new check fails on a real past mistake. Run the same command locally and in CI; the CI step goes in the working tree with its check, and pushing it is a separate ask. An exception to a rule that bans a pattern goes in the check's configuration, scoped to its file; block disable comments for that rule, so no comment in the code can argue past it. Prove the block: the check still fails on that past mistake with a disable comment on its line, and again with a file-level one. Other exceptions go on the offending line. Each exception carries a reason, an expiry date, and a human's approval. Propose each exception and ask for that approval; never record it yourself.

## Keep the rule table

The rule table sits in the agent instruction file and pairs each rule with what enforces it. If the file has one, add the rule for each mistake you fixed. If it has none, show the table you would add, and add it only when the user agrees. A rule that was already there with nothing enforcing it is a repeat: fix it at the highest level in the same change. Drop a rule once its mistake can't happen.

**Reply:** each class with its evidence, the level you picked, and why a higher level didn't work. Then list what waits on the user: each prepared commit, any CI change to push, any exception to approve, and the rule table if you offered one.
