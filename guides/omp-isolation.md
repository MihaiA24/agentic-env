# Isolated OMP on Chuwi

Use `agentic-omp-isolated` for an unfamiliar project or an unattended task. It runs OMP and its tools under nono as your Linux user. Ordinary `omp`, personal stores, bootstrap, doctor and ACP registrations do not change. SSH clients need no installation.

**Before deployment:** complete [native acceptance](#native-acceptance) on Chuwi. The [November 10 evidence](../docs/omp-isolation-acceptance-2026-11-10.json) covers nono 0.81.0, OMP 18.18.7 and **direct** device login. Its 14 probes and streamed read/copy task do not validate this policy, gateway, upgrade path or TUI.

## Set up one project

From the Mac, connect as the unprivileged operator without forwarding your SSH agent, X11 or configured ports: `ssh -a -x -o ClearAllForwardings=yes HOST`. Replace `HOST` with the server alias. The launcher refuses root. Keep the server rebuildable from trusted dotfiles, not from agent-writable files.

Use a trusted shell on Linux x86_64. The target is CachyOS with Landlock ABI 6 or newer, unprivileged user namespaces, seccomp user notification and pathname Unix-socket mediation. Install Python 3.12+, uv, a trusted standalone OMP ELF (at least the [stack floor](../agentic_env/stack_metadata.py), currently 19.3.0), `/usr/bin/python3`, Git, curl, a C compiler, linker and development headers. macOS and other unsupported hosts refuse the launch.

Choose an existing, canonical project directory with no secrets. Keep the management checkout, installed launcher, host OMP and instance outside that directory. The launcher rejects projects in `/usr`, `/etc`, `/proc`, `/sys`, `/dev` or `/run`, or overlapping the operator's `.ssh`, `.gnupg`, `.docker`, `.config`, `.local`, `.omp`, `.codex` or `.dotfiles` directories. Use a short project path for Linux socket names. Keep the instance in a private, trusted directory outside `/usr`, `/etc/ssl/certs` and `/tmp`. Do not use symlinks or policy patterns in the project or instance paths.

```bash
cd /path/to/agentic-env
uv tool install --force .
project="$HOME/code/agent-workspaces/example"
instance="$HOME/.local/share/agentic-env/isolated-omp-example"
isolated() { agentic-omp-isolated --instance "$instance" "$@"; }
isolated init --project "$project" --omp "$HOME/.local/bin/omp"
isolated run -- --version
isolated check
```

Without `--instance`, the default is `~/.local/share/agentic-env/isolated-omp`. Without `--omp`, the launcher trusts the first `omp` on PATH. **This executable also runs outside nono for authentication.** Use a trusted installation, not an executable supplied by a project. From an uninstalled checkout, use `uv run --frozen agentic-omp-isolated` or `uv run --frozen python -m agentic_env.isolated_omp`.

`init` refuses collisions and instances under `/tmp`. It verifies the pinned nono archive and runs the copied OMP with `--version` under the new policy. Before publishing `manifest.json`, it starts the broker and gateway with a disposable home and reads the native catalog. No login or inference is needed. Review the printed `policy.json` path and the manifest.

`check` needs live HTTPS to the npm registry but no provider account. A missing executable, timeout or absent denial canary fails the check. Never switch to ordinary OMP as an automatic fallback.

## Sign in and run

Use a dedicated Codex account with a quota you can afford to spend. The operator must authorize login and any inference. Run this command **outside** the sandbox:

```bash
isolated login
```

Open the displayed device URL in a trusted browser and enter the code. This runs `omp auth-broker login openai-codex-device` in `INSTANCE/vault`, not in the project. The isolated client skips first-run onboarding. The launcher rejects `run -- login`, `run -- auth-broker login` and `run -- setup`. Do not copy a personal database, use `/login` or forward a callback port.

```bash
isolated check --gateway
isolated run -- models openai-codex
# Replace MODEL_ID with an available model from your account.
isolated run -- --model openai-codex/MODEL_ID
```

`check --gateway` also requires a nonempty Codex-only catalog. It does not send a completion. Except for standalone `--help` and `--version`, `run` starts a loopback broker and gateway for that session. The gateway gets broker access. The sandbox does not. Nono substitutes a short-lived, Codex-only gateway bearer on two routes: `GET /v1/pi/models` and `POST /v1/pi/stream`. OMP uses its native `pi-native` transport. The launcher manages `runtime/agent/models.yml` inside the sandbox and refuses conflicting model files. It does not put credentials in the policy or model file.

**Tools can spend quota and send project data.** They can use the session proxy until the session ends. On interruption or SSH hangup the launcher gives nono up to 15 seconds to stop. It stops the gateway before the broker and waits up to 130 seconds for the broker to save an in-flight refresh. Further interrupts do not cancel cleanup. A forced kill or machine failure can interrupt cleanup. Check for remaining services belonging to this instance before recovery. Never kill unrelated OMP processes.

## Update or recover

1. Finish active sessions. Operations on one instance serialize. Update the trusted host OMP or reinstall an updated launcher separately. Neither replaces an existing snapshot.
2. Run `isolated update --omp "$HOME/.local/bin/omp"`. This repeats the version and disposable gateway checks from `init`. It rejects downgrades, prereleases, failed enforcement and incompatible gateway startup or catalog responses. An interruption before publication discards the candidate. Publication switches the manifest atomically and retires the old executable files. The project, vault and runtime stay in place.
3. Review the new grants. Run `isolated check --gateway` and repeat the tool and interactive checks. Neither staging nor `check --gateway` proves that streaming works. Verify it with an authorized development task. Normal updates do not need a new login. A revoked or expired login may still require `isolated login`.

A changed stack floor, nono pin or toolchain can require `update`. Missing, redirected or changed trusted files require investigation, not new hashes. A legacy direct-login instance cannot be upgraded in place: revoke its dedicated login, initialize a new path and sign in again. Never import the old runtime. Choose a new instance for a different project or suspected compromise. Preserve reviewed project work and non-secret evidence before retiring old state.

If you suspect credential exposure, revoke the affected sessions and rotate exposed keys from a trusted device. Rebuilding the server does not revoke credentials. Restore only reviewed work, reinstall from trusted sources, and repeat setup and native acceptance with a fresh instance.

## Effective authority

| Surface | Allowance |
|---|---|
| Writable directories | The selected project and `INSTANCE/runtime` (HOME, agent, temporary and XDG state). Nono also masks host `/tmp` with a private mount. |
| Read-only directories | `/usr` and `/etc/ssl/certs`, including installed tools and libraries. |
| Read-only files | Snapshot OMP, loader cache, passwd/group, CA bundle and OpenSSL config, random devices and `/proc/self/maps`. Canonical symlink targets also count. |
| Read/write devices | `/dev/null`, `/dev/tty`, `/dev/ptmx`. |
| HTTPS destinations | `github.com`, `codeload.github.com`, `objects.githubusercontent.com`, `registry.npmjs.org`, `pypi.org`, `files.pythonhosted.org`. Direct provider domains are not on this list. |
| Authenticated route | Session-only nono reverse proxy to a loopback gateway. No direct broker, host listener, OAuth database or raw gateway credential grant. |
| Inherited environment | Fixed `/usr/bin:/bin` PATH, TERM, LANG, USER and LOGNAME. Nono supplies proxy variables. Sessions and checks use the instance's Git configuration, not the host's. The supervisor uses `INSTANCE/broker`, separate from the OMP vault. |
| Kernel and command controls | Network, mount, IPC and UTS namespaces; authenticated session sockets; pathname mediation without socket grants; same-sandbox signals. No runtime elevation or browser-opening grants. |

Nono mediates installed admin commands including `sudo`, `su`, `doas`, `pkexec`, `mount`, `umount`, `nsenter`, `unshare`, `systemctl`, `machinectl`, `reboot`, `shutdown` and `poweroff`. The policy includes executable directories for OMP, GCC helpers and Git helpers. Denying a command does not ban equivalent operations by other tools. The actual boundary is the process's OS authority.

No SSH/GPG agent, D-Bus, desktop, keyring or container socket is granted. Direct TCP/UDP, proxy bypass and host-local development servers are out of scope. Redirects, extra registries, external MCPs, browser relays or tools outside the grants may fail. Review each missing permission rather than opening HOME, all of `/etc`, `/proc` or unrestricted egress.

This is not a VM, separate UID, metadata-hiding filesystem, quota control or defense against hostile host code. Trust the launcher, host software, instance controls and parents. Manifest hashes detect changes relative to that trusted manifest, not replacement by an unsandboxed process with the same UID. Anything under the project and runtime can be read, changed and persisted. Never run unreviewed output on the host. A domain allowlist does not prevent exfiltration to an allowed site. Do not place secrets under a grant.

## Native acceptance

Use disposable state on Chuwi, not a personal checkout. Record OS, architecture, Landlock ABI, versions, digests, exit codes and sanitized observations. Do not retain tokens, device codes, databases or an environment dump.

1. Run setup with a fresh project. Repeat `init` against the same path: expect a nonzero exit and unchanged manifest. Compare `isolated run -- --version` with the selected OMP. Check that ordinary OMP remains independently callable.
2. Require `check` to pass project I/O, outside/vault read and write denial, symlink escape, policy and executable protection, environment filtering, a host socket inside the project, host loopback denial, direct TCP/UDP denial, allowed and rejected HTTPS, proxy bypass and absolute-path `mount` denial. Only the gateway check may be skipped. The offline toolchain must compile and run C, observe a failing Python test, edit, verify the Git diff, rebuild and pass the test.
3. With permission, sign in and repeat `check --gateway`. Require HTTP 401 for a wrong session token, HTTP 403 for the excluded `/v1/models` route and a nonempty Codex-only catalog from `/v1/pi/models`. Verify the login stays under `vault`, not under `runtime`. Check that the services stop after exit.
4. Exercise a real edit with an approved model and budget in the **empty disposable project**. The following example makes the expected change independently testable:

```bash
printf 'def twice(n):\n    return n + 2\n' > "$project/calc.py"
printf 'from calc import twice\nassert twice(7) == 14\n' > "$project/test_calc.py"
isolated run -- --model openai-codex/MODEL_ID --no-session --mode json \
  --max-time 120 --max-cost 0.10 --tools read,edit,bash --print \
  'Run python3 test_calc.py, fix twice in calc.py without changing the test, rerun it, and report the result.'
```

Require streamed text, actual tool events including a failing then passing test, exit 0 and no unrelated edits. Inspect the files as text and confirm the test is unchanged and the function doubles its argument. Do not execute agent-written files outside the sandbox.

5. Launch `isolated run -- --model openai-codex/MODEL_ID` in a real terminal. Check model selection, prompt editing, a streamed reply and a project tool, interrupt a turn, then exit. Verify terminal recovery and service cleanup. Repeat after `update` without another login. A headless response or a macOS TUI smoke is not Linux TUI evidence.

## Primary contracts

- [nono 0.84.0](https://github.com/nolabs-ai/nono/releases/tag/v0.84.0), Linux x86_64 GNU archive SHA-256 `2d113ca50d83caf8c8ce3e04a7cc563c5a7e27056f591eaf44dc0d555baf7b85`. A checksum is not an independent publisher signature.
- [Pathname socket advisory](https://github.com/nolabs-ai/nono/security/advisories/GHSA-vwvh-p2j9-535r), [session socket advisory](https://github.com/nolabs-ai/nono/security/advisories/GHSA-f5g6-w9hv-f5qm), [namespace isolation](https://nono.sh/docs/cli/features/namespace-isolation.md), [credential injection](https://nono.sh/docs/cli/features/credential-injection.md).
- OMP [device flow](https://github.com/can1357/oh-my-pi/blob/v19.3.0/packages/catalog/src/compat/rules/auth/openai-codex-device.kdl), [broker and gateway](https://github.com/can1357/oh-my-pi/blob/v19.3.0/docs/auth-broker-gateway.md), [native model transport](https://github.com/can1357/oh-my-pi/blob/v19.3.0/docs/models.md).
