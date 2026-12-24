# Notes verification map

This directory is the maintained source for verifying the user-facing behavior of Notes. Read the index before driving the app, then use the matching feature file as the recipe.

## Baseline preconditions

- Launch Notes with a disposable data directory, and drive it at the URL that `control-notes doctor` reports: each checkout gets its own port.
- Set `NOTES_DATA_DIR=/tmp/notes-verify-$RUN_ID` so concurrent runs do not share state.
- Seed notes titled `Quarterly plan` and `Grocery list`.
- Put `control-notes` and the `notes` CLI on `PATH`.
- Run `control-notes doctor` and require this run's URL, data directory, evidence directory, and build revision.
- Never drive an instance that was not started by this verification run.

## Driving conventions

- Start every recipe from the baseline state unless its preconditions say otherwise.
- Prefer ARIA roles and accessible names over CSS selectors or DOM position.
- Treat every command as literal. Keep quoted names and flags unchanged.
- Run browser actions through `control-notes browser`.
- Run terminal actions through `control-notes cli -- <command>`.
- `control-notes` writes each `artifacts/` path inside the evidence directory that `control-notes doctor` reports, which is outside the checkout.
- Restore seeded data after a mutation. Do not remove proof artifacts during cleanup.

## Proof and skip reporting

- Capture the user action and the resulting state, not only the final screen.
- UI proof includes an ARIA snapshot and a screenshot with the app identity visible.
- CLI proof includes the command, stdout, stderr, and exit code.
- Mutation proof includes a read-only second view of the stored value.
- Record the feature ID and entry point used with every artifact.
- Report an unreachable path with the attempted command and the unmet precondition, then drive the closest real path that remains.
- Do not report a skipped entry point as verified through a different path.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. It then uses exactly four H2 sections in this order, with these headings verbatim.

1. `Sub-features` lists short IDs with one line for each behavior, covering every variant the user docs promise for the feature (each documented shortcut, option, mode or command form). The recipe drives each one; a variant it leaves out is named in `Not yet mapped`.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with <harness>` starts with `Preconditions:` and uses labeled bullets that pair each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

Keep implementation details out of the map. Name only user paths, stable handles, required state, commands, and observable proof.

## Features

Each entry gives, in quotes, the words users call the feature, so a request in their words resolves to one file.

- [Create a note](./create-note.md) ("new note", "add a note") covers browser and CLI creation, cancellation, persistence, and cleanup.
- [Search notes](./search.md) ("find", "the search box", "slash search") covers toolbar, keyboard, and CLI search with matching, empty, and clear states.

## Not yet mapped

- Settings has no recipe yet. Map it before verifying a change there.
- Export as PDF, as Markdown and as HTML: no recipe drives them.
- Search by tag (the documented `tag:` query prefix) is not driven by `search.md`.
- Share by email needs an SMTP server this machine lacks. To recreate it: the Mailpit container image (`axllent/mailpit`), which receives the mail on a local port and shows it over HTTP. Not installed; the user decides.
