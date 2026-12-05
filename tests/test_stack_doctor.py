from __future__ import annotations

import contextlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentic_env import configure_agent_mcps, install_skills_mcps, stack_doctor
from agentic_env.common import console


# Bytes every configurator before 2026-11-20 wrote to ~/.omp/agent/skills/ponytail.
_PONYTAIL_STUB = """---
name: ponytail
description: Use for prompt composition, review framing, and concise implementation habits across languages.
---

# ponytail

Use `ponytail` as a language-agnostic code-quality and prompting companion.

- Apply for reviews, refactors, and implementation guidance with stable heuristics.
- Keep prompts short, concrete, and test-grounded.
- Pair with project-specific conventions in `CONTEXT.md` and ADRs.
"""


def _skill(root: Path, name: str) -> None:
    (root / name).mkdir(parents=True, exist_ok=True)
    (root / name / "SKILL.md").write_text(f"# {name}\n", encoding="utf-8")


class _Host:
    """Compliant fixture tree; tests break one thing at a time."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.mcp_paths = (root / "omp" / "mcp.json", root / "pi" / "mcp.json")
        self.skill_roots = (root / "omp" / "skills", root / "pi" / "skills")
        self.agent_config = root / "omp" / "config.yml"
        self.claude_json = root / ".claude.json"
        self.skill_store = root / "store"
        self.hermes_config = root / "hermes" / "config.yaml"
        self.hermes_skills = root / "hermes" / "skills"
        self.agent_rules = root / ".agents" / "AGENTS.md"
        self.agent_rules.parent.mkdir()
        self.agent_rules.write_bytes(install_skills_mcps.AGENT_RULES_SOURCE.read_bytes())
        hooks = root / "hooks"
        hooks.mkdir()
        for name in configure_agent_mcps.OMP_HOOK_FILES:
            (hooks / name).write_text("// hook\n", encoding="utf-8")
        for path in self.mcp_paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.write_mcp(path, gated=True)
        self.agent_config.write_text(
            configure_agent_mcps._omp_agent_config_text(hooks),
            encoding="utf-8",
        )
        self.claude_json.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
        self.hermes_config.parent.mkdir(parents=True)
        self.hermes_config.write_text(
            "mcp_servers:\n  codebase-memory-mcp:\n    command: codebase-memory-mcp\n"
            f"  agentmemory:\n    command: npx\n    args: {json.dumps(list(configure_agent_mcps.MCP_SERVERS['agentmemory'].args))}\n"
            "memory:\n  provider: agentmemory\n",
            encoding="utf-8",
        )
        for name in configure_agent_mcps.SKILLS:
            _skill(self.hermes_skills, name)

    @staticmethod
    def write_mcp(
        path: Path,
        *,
        gated: bool,
        extra: dict[str, object] | None = None,
        disabled: list[str] | None = None,
    ) -> None:
        if disabled is None:
            disabled = ["node_repl", *configure_agent_mcps.OMP_EXCLUDED_SERVERS] if gated else []
        data = {"mcpServers": extra or {}, "disabledServers": disabled}
        path.write_text(json.dumps(data), encoding="utf-8")

    def patched(
        self, *, missing_commands: tuple[str, ...] = (), legacy_omp: bool = False,
    ) -> contextlib.ExitStack:
        stack = contextlib.ExitStack()
        stack.enter_context(patch.object(Path, "home", return_value=self.root))
        stack.enter_context(patch.dict("os.environ", {"CLAUDE_CONFIG_DIR": ""}))
        for target, value in (
            ("agentic_env.configure_agent_mcps.OMP_MCP_PATHS", self.mcp_paths),
            ("agentic_env.configure_agent_mcps.OMP_SKILL_ROOTS", self.skill_roots),
            ("agentic_env.configure_agent_mcps.OMP_AGENT_CONFIG_PATH", self.agent_config),
            ("agentic_env.configure_agent_mcps.HERMES_CONFIG_PATH", self.hermes_config),
            ("agentic_env.configure_agent_mcps.HERMES_SKILL_ROOT", self.hermes_skills),
            ("agentic_env.configure_agent_mcps.CANONICAL_SKILL_ROOT", self.skill_store),
            ("agentic_env.install_skills_mcps.AGENT_RULES_PATH", self.agent_rules),
        ):
            stack.enter_context(patch(target, value))
        stack.enter_context(
            patch("agentic_env.stack_doctor.cmd_exists", lambda name: name not in missing_commands)
        )
        stack.enter_context(patch(
            "agentic_env.stack_doctor.cmd_version_at_least",
            lambda name, floor: not (legacy_omp and name == "omp" and floor == "19.3.0"),
        ))
        return stack


def _run(host: _Host, **kwargs: object) -> tuple[int, str]:
    with host.patched(**kwargs), console.capture() as capture:
        code = stack_doctor.main([])
    return code, capture.get()


class StackDoctorTests(unittest.TestCase):
    def test_compliant_host_passes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            with host.patched():
                checks = stack_doctor.run_checks()
                self.assertEqual(stack_doctor.report(checks), 0)
            self.assertEqual([check for check in checks if not check.ok], [])

    def test_ungated_server_fails_with_corrective_command(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            host.write_mcp(host.mcp_paths[0], gated=False)
            code, output = _run(host)
        self.assertEqual(code, 1)
        self.assertIn("not in disabledServers", output)
        self.assertIn(stack_doctor.FIX_CONFIGURE, output)

    def test_leftover_excluded_descriptor_fails_until_configure_removes_it(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir).resolve())
            leftover = host.skill_roots[0] / "codebase-memory-mcp"
            _skill(host.skill_roots[0], "codebase-memory-mcp")
            original = (leftover / "SKILL.md").read_bytes()
            with host.patched():
                self.assertTrue(configure_agent_mcps.remove_excluded_descriptors(dry_run=False))
            self.assertEqual((leftover / "SKILL.md").read_bytes(), original)
            code, output = _run(host)
            self.assertEqual(code, 1)
            self.assertIn("review any descriptor it keeps manually", " ".join(output.split()))

            descriptor = leftover / "SKILL.md"
            body = configure_agent_mcps.SKILLS["codebase-memory-mcp"].body
            descriptor.write_text(body.rstrip() + "\n", encoding="utf-8")
            code, output = _run(host)
            self.assertEqual(code, 1)
            self.assertIn(str(leftover), output.replace("\n", ""))
            self.assertIn(stack_doctor.FIX_CONFIGURE, " ".join(output.split()))

            with host.patched():
                self.assertTrue(configure_agent_mcps.remove_excluded_descriptors(dry_run=False))
            code, output = _run(host)
            self.assertEqual(code, 0)
            self.assertFalse(leftover.exists())

    def test_retired_ponytail_stub_fails_until_configure_removes_it(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir).resolve())
            stub, pack = (root / "ponytail" for root in host.skill_roots)
            stub.mkdir(parents=True)
            (stub / "SKILL.md").write_text(_PONYTAIL_STUB, encoding="utf-8")
            _skill(host.skill_roots[1], "ponytail")
            code, output = _run(host)
            self.assertEqual(code, 1)
            self.assertIn(str(stub), output.replace("\n", ""))
            self.assertNotIn(str(pack), output.replace("\n", ""))

            with host.patched():
                self.assertTrue(configure_agent_mcps.remove_retired_descriptors(["omp"], dry_run=False))
            code, output = _run(host)
            self.assertEqual(code, 0)
            self.assertFalse(stub.exists())
            self.assertEqual((pack / "SKILL.md").read_text(encoding="utf-8"), "# ponytail\n")

    def test_omp_copy_of_store_skill_requires_manual_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir).resolve())
            copy = host.skill_roots[0] / "tdd"
            _skill(host.skill_store, "tdd")
            _skill(host.skill_roots[0], "tdd")
            code, output = _run(host)
            self.assertEqual(code, 1)
            self.assertIn(str(copy), output.replace("\n", ""))
            self.assertIn("check store discovery", " ".join(output.split()))
            self.assertNotIn(stack_doctor.FIX_CONFIGURE, " ".join(output.split()))
            copy.rename(host.root / "backup")
            code, _ = _run(host)
            self.assertEqual(code, 0)
            self.assertFalse(copy.exists())

    def test_agent_rules_must_be_current_and_reach_omp(self) -> None:
        source = install_skills_mcps.AGENT_RULES_SOURCE.read_text(encoding="utf-8")
        for case, rules, native, want, legacy in (
            ("missing", None, "", "missing", False),
            ("stale", "# old rules\n", "", "differs from the shipped rules", False),
            ("hidden", source, "# mine\n", "hidden by", False),
            ("wrong suffix", source, "@~/.agents/AGENTS.md.old\n", "hidden by", False),
            ("email boundary", source, "mail@~/.agents/AGENTS.md\n", "hidden by", False),
            ("invalid path", source, "@~/.agents/AGENTS.md\0\n", "hidden by", False),
            ("fenced", source, "```text\n@~/.agents/AGENTS.md\n```\n", "hidden by", False),
            ("inline code", source, "Use `cat @~/.agents/AGENTS.md`.\n", "hidden by", False),
            ("imported", source, "# mine\nSee @~/.agents/AGENTS.md.\n", None, False),
            ("relative", source, "See @../.agents/AGENTS.md.\n", None, False),
            ("linked", source, "link", None, False),
            ("unreadable", source, b"\xff", "could not read", False),
            ("escaped space", source, "See @~/my\\ rules.md\n", None, False),
            # OMP before 19.3 ends the path at the backslash.
            ("escaped space on 18.x", source, "See @~/my\\ rules.md\n", "hidden by", True),
        ):
            with self.subTest(case), tempfile.TemporaryDirectory() as temp_dir:
                host = _Host(Path(temp_dir))
                (host.root / "my rules.md").symlink_to(host.agent_rules)
                if rules is None:
                    host.agent_rules.unlink()
                else:
                    host.agent_rules.write_text(rules, encoding="utf-8")
                native_path = host.agent_config.with_name("AGENTS.md")
                if native == "link":
                    native_path.symlink_to(host.agent_rules)
                elif native:
                    native_path.write_bytes(native.encode() if isinstance(native, str) else native)
                code, output = _run(host, legacy_omp=legacy)
                self.assertEqual(code, 1 if want else 0)
                if want:
                    self.assertIn(want, " ".join(output.split()))

    def test_claude_user_mcp_is_checked_only_on_legacy_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            host.claude_json.write_text(
                json.dumps({"mcpServers": {"lean-ctx": {"instructions": "shadow mode: ctx_read"}}}),
                encoding="utf-8",
            )
            self.assertEqual(_run(host, legacy_omp=True)[0], 0)
            with host.agent_config.open("a") as config:
                config.write("enabledProviders: [claude]\n")
            self.assertEqual(_run(host)[0], 0)
            code, output = _run(host, legacy_omp=True)
            self.assertEqual(code, 1)
            self.assertIn("lean-ctx", output)
            self.assertIn("excluded servers absent", output)

    def test_legacy_claude_mcp_uses_only_the_first_populated_source(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            directory = host.root / ".claude"
            directory.mkdir()
            (directory / "mcp.json").write_text('{"mcpServers":{"lean-ctx":{}}}', encoding="utf-8")
            with host.agent_config.open("a", encoding="utf-8") as config:
                config.write("enabledProviders: [claude]\n")
            code, output = _run(host, legacy_omp=True)
            self.assertEqual(code, 1)
            self.assertIn("~/.claude/mcp.json", output)
            host.claude_json.write_text('{"mcpServers":{"my-service":{}}}', encoding="utf-8")
            self.assertEqual(_run(host, legacy_omp=True)[0], 0)
            host.claude_json.write_text('{"mcpServers":{"lean-ctx":{}}}', encoding="utf-8")
            with host.agent_config.open("a", encoding="utf-8") as config:
                config.write("disabledProviders: [claude]\n")
            self.assertEqual(_run(host, legacy_omp=True)[0], 0)

    def test_legacy_path_scoped_providers_are_judged_for_every_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir).resolve())
            host.claude_json.write_text('{"mcpServers":{"lean-ctx":{}}}', encoding="utf-8")
            base = host.agent_config.read_text(encoding="utf-8")
            for case, settings, code in (
                # The doctor runs from anywhere; a session inside ~/work still imports.
                ("scoped enable", "enabledProviders:\n  - path: ~/work\n    providers: [claude]\n", 1),
                ("scoped enable, other keys", f"enabledProviders:\n  - pathPrefixes: [{host.root / 'other'}]\n"
                 "    values: [claude]\n", 1),
                ("scoped enable of another provider", "enabledProviders:\n  - path: ~/work\n    providers: [codex]\n", 0),
                ("scoped disable", "enabledProviders: [claude]\ndisabledProviders:\n"
                 f"  - paths: {host.root / 'work'}\n    items: [claude]\n", 1),
                ("plain disable", "enabledProviders:\n  - path: ~/work\n    providers: [claude]\n"
                 "disabledProviders: [claude]\n", 0),
            ):
                with self.subTest(case):
                    host.agent_config.write_text(base + settings, encoding="utf-8")
                    self.assertEqual(_run(host, legacy_omp=True)[0], code)

    def test_undecodable_claude_config_is_reported_not_raised(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            with host.agent_config.open("a", encoding="utf-8") as config:
                config.write("enabledProviders: [claude]\n")
            host.claude_json.write_bytes(b"\xff")
            code, output = _run(host, legacy_omp=True)
        self.assertEqual(code, 1)
        self.assertIn("unreadable JSON", output)

    def test_legacy_claude_config_override_enables_its_user_mcp(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            directory = host.root / "alternate-claude"
            directory.mkdir()
            (directory / ".claude.json").write_text('{"mcpServers":{"lean-ctx":{}}}', encoding="utf-8")
            with host.patched(legacy_omp=True), patch.dict("os.environ", {"CLAUDE_CONFIG_DIR": str(directory)}):
                failures = [check for check in stack_doctor.run_checks() if not check.ok]
                self.assertEqual([check.name for check in failures], [
                    "~/alternate-claude/.claude.json: excluded servers absent",
                ])

    def test_skill_toggle_does_not_import_claude_mcp(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            host.claude_json.write_text('{"mcpServers":{"agentmemory":{}}}', encoding="utf-8")
            config = host.agent_config.read_text()
            host.agent_config.write_text(config.replace("skills:\n", "skills:\n  enableClaudeUser: true\n"))
            _skill(host.root / ".claude" / "skills", "lean-ctx")
            self.assertEqual(_run(host)[0], 0)
            code, output = _run(host, legacy_omp=True)
            self.assertEqual(code, 1)
            self.assertIn("lean-ctx", output)
            self.assertNotIn(".claude.json", output)

    def test_legacy_pi_files_do_not_make_the_default_omp_root_fail(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            host.write_mcp(host.mcp_paths[1], gated=False)
            _skill(host.skill_roots[1], "lean-ctx")
            self.assertEqual(_run(host)[0], 0)

    def test_node_repl_builtin_must_be_gated(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            host.write_mcp(
                host.mcp_paths[0], gated=True,
                disabled=list(configure_agent_mcps.OMP_EXCLUDED_SERVERS),
            )
            code, output = _run(host)
        self.assertEqual(code, 1)
        self.assertIn("node_repl gated", output)

    def test_excluded_names_must_stay_disabled_even_when_absent(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            host.write_mcp(host.mcp_paths[0], gated=True, disabled=["node_repl"])
            original = host.mcp_paths[0].read_bytes()
            with host.patched():
                failures = [check for check in stack_doctor.run_checks() if not check.ok]
                self.assertEqual(stack_doctor.report(failures), 1)
            for name in configure_agent_mcps.OMP_EXCLUDED_SERVERS:
                self.assertTrue(any(name in check.detail and check.mandatory for check in failures))
            self.assertEqual(host.mcp_paths[0].read_bytes(), original)

    def test_leftover_code_graph_entry_names_the_configurator(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            path = host.mcp_paths[0]
            host.write_mcp(path, gated=True, extra={"codebase-memory-mcp": {"command": "codebase-memory-mcp"}})
            original = path.read_bytes()
            with host.patched():
                failures = [check for check in stack_doctor.run_checks() if not check.ok]
            self.assertEqual(
                [(check.detail, check.fix, check.mandatory) for check in failures],
                [("codebase-memory-mcp", stack_doctor.FIX_CONFIGURE, True)],
            )
            self.assertEqual(path.read_bytes(), original)

    def test_claude_code_keeps_its_own_code_graph_entry(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            host.claude_json.write_text(
                json.dumps({"mcpServers": {"codebase-memory-mcp": {"command": "codebase-memory-mcp"}}}),
                encoding="utf-8",
            )
            with host.agent_config.open("a", encoding="utf-8") as config:
                config.write("enabledProviders: [claude]\n")
            with host.patched(legacy_omp=True):
                self.assertEqual([check for check in stack_doctor.run_checks() if not check.ok], [])

    def test_method_order_requires_exact_sequence_but_accepts_yaml_forms(self) -> None:
        method_block = "  methodOrder:\n  - handoff\n  - remote\n  - soft\n"
        cases = (
            ("", False),
            ("  methodOrder: []\n", False),
            ("  methodOrder: [remote, handoff, soft]\n", False),
            ("  methodOrder: [handoff, remote]\n", False),
            ("  methodOrder: '[handoff, remote, soft]'\n", False),
            ("  methodOrder: [handoff, remote, soft] # ordered fallback\n", True),
            ("  'methodOrder': ['handoff', \"remote\", soft]\n", True),
            ("  methodOrder: # fallback order\n    - 'handoff' # primary\n    - \"remote\"\n    - soft # final\n", True),
            ("  methodOrder:\n    - handoff\n    - remote\n    - soft\n", True),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            template = host.agent_config.read_text(encoding="utf-8")
            # Unrelated user-owned YAML structures must be tolerated, not rejected.
            template += "custom:\n  jobs:\n    - name: user-owned\n      prompt: |\n        Keep my config\n"
            for replacement, compliant in cases:
                with self.subTest(replacement=replacement):
                    original = template.replace(method_block, replacement).encode()
                    host.agent_config.write_bytes(original)
                    code, _ = _run(host)
                    self.assertEqual(code, 0 if compliant else 1)
                    self.assertEqual(host.agent_config.read_bytes(), original)

    def test_skill_store_root_must_be_enabled_without_rewriting_config(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            original = host.agent_config.read_text(encoding="utf-8").replace(
                "  enableAgentsUser: true\n", ""
            )
            host.agent_config.write_text(original, encoding="utf-8")
            code, output = _run(host)
            self.assertEqual(code, 1)
            self.assertIn("skills.enableAgentsUser", output)
            self.assertEqual(host.agent_config.read_text(encoding="utf-8"), original)

            host.agent_config.write_text(
                original.replace("skills:\n", "skills:\n  enableAgentsUser: true\n"),
                encoding="utf-8",
            )
            code, _ = _run(host)
            self.assertEqual(code, 0)

    def test_agent_config_rejects_false_comment_and_nested_skill_root_without_rewriting(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            template = host.agent_config.read_text(encoding="utf-8")
            cases = (
                (
                    template.replace(
                        "  enableAgentsUser: true\n",
                        "  enableAgentsUser: false # enableAgentsUser: true\n",
                    ),
                    1,
                ),
                (
                    template.replace(
                        "  enableAgentsUser: true\n",
                        "  nested:\n    enableAgentsUser: true\n",
                    ),
                    1,
                ),
                (
                    template.replace(
                        "  enableAgentsUser: true\n",
                        "  enableAgentsUser: 1\n",
                    ),
                    1,
                ),
                (
                    template.replace(
                        "  backend: mnemopi\n",
                        '  backend: "mnemopi" # configured backend\n',
                    ),
                    0,
                ),
                (
                    template.replace(
                        "  enableAgentsUser: true\n",
                        "  enableAgentsUser: true # configured skill root\n",
                    ),
                    0,
                ),
            )
            for config, expected_code in cases:
                with self.subTest(config=config):
                    host.agent_config.write_text(config, encoding="utf-8")
                    original = host.agent_config.read_bytes()
                    code, _ = _run(host)
                    self.assertEqual(code, expected_code)
                    self.assertEqual(host.agent_config.read_bytes(), original)

    def test_hermes_lean_ctx_entry_only_warns(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            host.hermes_config.write_text(
                host.hermes_config.read_text(encoding="utf-8").replace(
                    "\nmemory:\n", "\n  lean-ctx:\n    command: lean-ctx\nmemory:\n"
                ),
                encoding="utf-8",
            )
            code, output = _run(host)
        self.assertEqual(code, 0)
        self.assertIn("TODO secondary", output)
        self.assertIn("no lean-ctx", output)

    def test_hermes_definition_and_provider_drift_only_warn_without_repair(self) -> None:
        cases = (
            ("    command: npx\n", "    command: wrong-binary\n", "mcp_servers.agentmemory"),
            (
                json.dumps(list(configure_agent_mcps.MCP_SERVERS["agentmemory"].args)),
                '["-y", "@agentmemory/mcp"]',
                "mcp_servers.agentmemory",
            ),
            ("  provider: agentmemory\n", "  provider: user-memory\n", "memory.provider"),
            ("  provider: agentmemory\n", "", "memory.provider"),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            template = host.hermes_config.read_text(encoding="utf-8")
            for old, new, entry in cases:
                with self.subTest(entry=entry, replacement=new):
                    original = template.replace(old, new).encode()
                    host.hermes_config.write_bytes(original)
                    with host.patched():
                        failures = [check for check in stack_doctor.run_checks() if not check.ok]
                        self.assertEqual(stack_doctor.report(failures), 0)
                    self.assertTrue(failures)
                    self.assertTrue(all(not check.mandatory for check in failures))
                    self.assertTrue(any(entry in check.detail or entry in check.name for check in failures))
                    if new:
                        self.assertTrue(any(entry in check.fix for check in failures))
                        self.assertTrue(all(stack_doctor.FIX_CONFIGURE not in check.fix for check in failures))
                    self.assertEqual(host.hermes_config.read_bytes(), original)

    def test_hermes_names_in_comments_or_non_mappings_are_not_wiring(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            original = b"""# mcp_servers: codebase-memory-mcp, agentmemory
# memory.provider: agentmemory
mcp_servers:
  codebase-memory-mcp: disabled
  agentmemory: false
memory:
  provider: agentmemory
"""
            host.hermes_config.write_bytes(original)
            with host.patched():
                failures = [check for check in stack_doctor.run_checks() if not check.ok]
                self.assertEqual(stack_doctor.report(failures), 0)
            self.assertTrue(all(not check.mandatory for check in failures))
            for name in configure_agent_mcps.MCP_SERVERS:
                self.assertTrue(any(name in check.name or name in check.detail for check in failures))
            self.assertEqual(host.hermes_config.read_bytes(), original)

    def test_missing_secondary_only_warns(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            host = _Host(Path(temp_dir))
            host.hermes_config.unlink()
            code, output = _run(host, missing_commands=("hermes", "codex"))
        self.assertEqual(code, 0)
        self.assertIn("TODO secondary", output)
        self.assertIn("hermes on PATH", output)


if __name__ == "__main__":
    unittest.main()
