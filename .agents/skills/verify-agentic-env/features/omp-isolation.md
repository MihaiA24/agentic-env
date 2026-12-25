# Native opt-in OMP isolation

Use the [runbook](../../../../guides/omp-isolation.md#native-acceptance). The verifier's disposable HOME is not a kernel sandbox.

## Sub-features

- `isolation-help`: console and module help on any host.
- `isolation-init`: fresh instance, checksum-verified nono, enforced stable OMP floor, credential-free broker and gateway staging, safe collision and interruption handling.
- `isolation-run`: console and module launch in the selected project, separate runtime, independent normal OMP.
- `isolation-security`: filesystem, vault, environment canary, pathname socket, host loopback, network and command denials; permitted project I/O and HTTPS.
- `isolation-toolchain`: compile, run, test, edit, inspect the Git diff and retest a disposable project.
- `isolation-provider`: host-only dedicated login, session-scoped Codex catalog, streamed development task and independently inspected edits.
- `isolation-tui`: terminal interaction, turn cancellation, exit and terminal recovery.
- `isolation-shutdown`: the workload, gateway and broker stop in order after exit, cancellation, hangup and repeated signals.
- `isolation-update`: explicit verified snapshot switch, retained login and runtime, previous snapshot on failure or interruption.
- `isolation-reject`: unsupported hosts, root, protected projects, `/tmp` instances, legacy instances, untrusted executables, altered controls, sandboxed sign-in and incompatible upgrades never fall back.

## How to get to it (user POV)

Use `agentic-omp-isolated` or `uv run --frozen python -m agentic_env.isolated_omp` in a trusted checkout outside the project. Global `--instance PATH` precedes `init --project PATH [--omp PATH]`, `check [--gateway]`, `login`, `run -- [OMP_ARGS]` or `update [--omp PATH]`. The runbook gives defaults and commands.

## Driving it with the verifier CLI

The helper drives only this command's help. It passes through no `init`, `check`, `login`, `run` or `update`: use the real entry points for those. Keep sanitized evidence outside owned disposable state. Record command, exit, OS, architecture, ABI, versions and manifest digests. Never save a device code, bearer, database or environment dump.

On any host:

- **Help (`isolation-help`)**: `python3 "$V" drive help omp-isolated --entry module`, then `--entry console`. Require exit 0, `--instance`, all five subcommands and identical before/after file hashes. Help exits before the host check, so it proves no isolation.
- **Unsupported host (`isolation-reject`)**: on macOS or another unsupported host, run `init`, `check`, `login`, `run -- --version` and `update` through both entry points with an unused `--instance` path. Require exit 1, the unsupported-host message and a still-absent instance.
- **Portable regressions**: `uv run --frozen pytest -q tests/test_isolated_omp.py tests/test_isolation_gateway.py tests/test_isolation_probe.py`. They use stand-ins and do not prove Linux isolation. They are the only root check: never elevate the launcher on a host. Real OMP with a private HOME and no credentials can also test service lifetime.

The rest needs the native Linux host, an installed launcher and the runbook's `isolated` function. Create one private directory `R` outside `/tmp` and the protected home directories. Put the projects, instances and stand-ins in it. Only the provider and TUI steps need a login.

`init` and `update` stage a temporary broker and gateway without credentials. `check --gateway` and `run` use the instance's login, except for standalone `run -- --help` and `run -- --version`. Those two commands and plain `check` start neither service.

- **Initialize (`isolation-init`, `isolation-run`)**: initialize once via PATH and once with an explicit trusted binary in separate instances. Staging starts a broker and gateway with a disposable HOME: require success without a login, no database under `vault`, and neither the staging HOME nor a service left behind. Inspect policy and manifest. Repeat `init` and require refusal with unchanged files. Compare ordinary and isolated `--version` output. Exercise console and module routes.
- **Interrupted `init` (`isolation-init`)**: signal the launcher itself, not a wrapping `uv run`, once the instance directory exists. Cover SIGTERM, SIGHUP and Ctrl-C. Require nonzero, no instance, no remaining child process, and success when the same `init` is repeated.
- **Enforcement (`isolation-security`, `isolation-toolchain`)**: require `check` to pass every enforcement and build scenario. It seeds every name in `isolation_probe.FORBIDDEN_ENVIRONMENT` and keeps a host listener on `127.0.0.1`: require `PASS inherited environment filtering` and `PASS host loopback TCP`. With `--gateway` the real session bearer replaces one dummy value. Without it, only the gateway probes are skipped. A timeout, missing binary, unseeded variable or closed host port is not a denial.
- **Provider and terminal (`isolation-provider`, `isolation-tui`)**: obtain explicit operator approval for a dedicated login and quota use; without it, report these paths as blocked. Run the launcher's `login` from the host, then `check --gateway`. Require rejection of a wrong token and an excluded route, a nonempty Codex-only catalog and no raw credential environment in the workload. Run the documented development task and interactive terminal steps. Inspect edits without running project code on the host.
- **Shutdown (`isolation-shutdown`)**: during a session, record from a second shell the PIDs of this instance's nono, workload, `auth-gateway serve` and `auth-broker serve` processes. End separate sessions by normal exit, Ctrl-C, SIGTERM to the launcher and SSH hangup. In one, repeat the signal while the broker stops. Require the launcher to wait for the gateway, then the broker (up to 130 seconds), while a concurrent `isolated run -- --version` stays blocked. No recorded PID may survive the launcher. Also start `check` under `nohup`, send SIGHUP to the launcher and require a normal finish.
- **Update (`isolation-update`)**: update to a compatible snapshot. Check that the manifest switches and the project, login and runtime remain. With an approved login, repeat gateway and TUI acceptance without signing in again.
- **Interrupted `update` (`isolation-update`)**: signal the launcher once a second `release-*` directory exists. Require nonzero and exactly one remaining release, the one named in the manifest. It is the previous release, or the new one if the signal arrived during publication. `isolated run -- --version` must still work.

For every rejection below, require exit 1 and the named reason. Rejected `init` must create no instance. After a rejected `update`, require the manifest and release files to match their previous bytes. Restore any deliberately altered controls before checking usability. Leave rejected host `login` calls to the portable regressions: a broken guard could start a device flow.

- **Protected project (`isolation-reject`)**: set `HOME="$R/home"` for the command, so that no personal store is at risk. Try `init --project` with that HOME, each store named in the runbook, a directory that `$R/home/.dotfiles` links to, the instance's parent, a symlinked project and `/etc`. Create each disposable directory first: a missing path is a different error. With the module entry point, also reject the checkout containing the running launcher.
- **Instance paths (`isolation-reject`)**: run `init` with an unused path under `/tmp`, then below a symlink to a disposable directory. Try literal `$`, `*`, `?`, `[` and `]` in both project and instance paths. Quote each path to prevent shell expansion. Require refusal before creation. Leave `/usr` and `/etc/ssl/certs` to portable guard tests; never write to system directories.
- **Untrusted OMP (`isolation-reject`)**: copy a trusted OMP into the project. Pass it to `init` and `update` by path, through a symlink outside the project, and as the first `omp` on PATH. Also pass a shell wrapper from outside the project.
- **Legacy instance (`isolation-reject`)**: create a directory whose `manifest.json` has only `project` and `nono_version`. Run `init`, `check`, `run -- --version` and `update`. Require unchanged manifest bytes and no new `vault`.
- **Altered controls (`isolation-reject`)**: in an initialized instance, separately edit `policy.json`, `nono` and `omp` (make the binaries writable first), then replace `manifest.json` and `vault` with symlinks to copies. After each change run `check`, `run -- --version` and `update`, then restore the original and require `run -- --version` to pass. An unmanaged `runtime/agent/models.yml` must stop `run -- models openai-codex` and stay unchanged.
- **Sandboxed sign-in (`isolation-reject`)**: run `run -- login`, `run -- setup` and `run -- auth-broker login`. Require the message that names the launcher's own `login`, with no service started.
- **Incompatible upgrade (`isolation-reject`, `isolation-update`)**: build stand-ins that answer only `--version`, then pass each to `update --omp`. `incompatible` must fail at broker startup, the others at the version check.

  ```sh
  stand_in() {
    printf '#include <stdio.h>\n#include <string.h>\nint main(int c, char **v) { return c == 2 && !strcmp(v[1], "--version") ? puts("%s") < 0 : 1; }\n' "$2" |
      cc -x c -o "$R/$1" -
  }
  stand_in incompatible omp/99.0.0
  stand_in downgrade omp/0.0.1
  stand_in prerelease omp/99.0.0-rc.1
  ```

Afterward, preserve the evidence and remove only owned disposable state. Provider-side revocation is a separate operator action.

## Gotchas

- An SSH client or macOS shell cannot establish Linux enforcement. A catalog check does not prove streaming, tool use or an interactive TUI.
- Reject legacy direct-login state. Never copy a personal store, sign in from inside the sandbox or forward a host socket to make a probe pass.
- The historical November proof predates the gateway and new policy. The committed-HEAD local gate and native acceptance are separate checks.
