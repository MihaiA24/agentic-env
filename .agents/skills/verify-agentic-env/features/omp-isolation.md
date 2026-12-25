# Native opt-in OMP isolation

Use the [runbook](../../../../guides/omp-isolation.md#native-acceptance). The verifier's disposable HOME is not a kernel sandbox.

## Sub-features

- `isolation-init`: fresh instance, checksum-verified nono, enforced stable OMP floor, safe collision handling.
- `isolation-run`: console and module launch in the selected project, separate runtime, independent normal OMP.
- `isolation-security`: filesystem, vault, environment, pathname socket, network and command denials; permitted project I/O and HTTPS.
- `isolation-toolchain`: compile, run, test, edit, inspect the Git diff and retest a disposable project.
- `isolation-provider`: host-only dedicated login, session-scoped Codex catalog, streamed development task and independently inspected edits.
- `isolation-tui`: terminal interaction, cancellation, exit and service cleanup.
- `isolation-update`: explicit verified snapshot switch, retained login and runtime, previous snapshot on failure.
- `isolation-reject`: unsupported hosts, root, protected project paths, legacy instances, untrusted executables and altered controls never fall back.

## How to get to it (user POV)

Use `agentic-omp-isolated` or `uv run --frozen python -m agentic_env.isolated_omp` in a trusted checkout outside the project. Global `--instance PATH` precedes `init --project PATH [--omp PATH]`, `check [--gateway]`, `login`, `run -- [OMP_ARGS]` or `update [--omp PATH]`. The runbook gives defaults and commands.

## Driving it with the verifier CLI

There is no helper drive for native isolation. Use the real entry points. Keep sanitized evidence outside owned disposable state. Record command, exit, OS, architecture, ABI, versions and manifest digests. Never save a device code, bearer, database or environment dump.

1. On unsupported hosts, require nonzero for every action and no instance creation. Exercise both entry points. Run `uv run --frozen pytest -q tests/test_isolated_omp.py tests/test_isolation_gateway.py tests/test_isolation_probe.py` for portable regressions. Real OMP with a private HOME and no credentials can test service lifetime. These do not prove Linux isolation.
2. On native Linux, follow the runbook. Initialize once via PATH and once with an explicit trusted binary in separate disposable instances. Inspect policy and manifest. Repeat `init` and require refusal with unchanged files. Compare ordinary and isolated `--version` output. Exercise console and module routes.
3. Require `check` to pass every enforcement and build scenario. Without `--gateway`, only the gateway probes are skipped. A timeout, missing binary or missing canary is not a denial.
4. Obtain explicit operator approval for a dedicated login and quota use. Run the launcher's `login` from the host, then `check --gateway`. Require rejection of a wrong token and an excluded route, a nonempty Codex-only catalog and no raw credential environment in the workload. Run the documented development task and interactive terminal steps. Inspect edits without running project code on the host.
5. Update to a compatible snapshot. Check that the manifest switches and the project, login and runtime remain. Repeat gateway and TUI acceptance without a new login. Try an incompatible update in disposable state: require nonzero, unchanged manifest and a still-usable prior snapshot.
6. Confirm the gateway and broker stop after normal exit, cancellation and hangup. Preserve evidence and remove only owned disposable state. Provider-side revocation is a separate operator action.

## Gotchas

- An SSH client or macOS shell cannot establish Linux enforcement. A catalog check does not prove streaming, tool use or an interactive TUI.
- Reject legacy direct-login state. Never copy a personal store, sign in from inside the sandbox or forward a host socket to make a probe pass.
- The historical November proof predates the gateway and new policy. The committed-HEAD local gate and native acceptance are separate checks.
