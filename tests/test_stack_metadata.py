from __future__ import annotations

import hashlib
import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentic_env import configure_agent_mcps, install_agents, install_skills_mcps, stack_metadata
from agentic_env.common import install_pinned_binary_archive
from agentic_env.remote_install_contract import validate_remote_contract


class StackMetadataTests(unittest.TestCase):
    def test_remote_contracts_are_canonical(self) -> None:
        assert validate_remote_contract(stack_metadata.AGENTS_INSTALL_REMOTE_CONTRACT, scope="agentic-install-agents")
        assert validate_remote_contract(
            stack_metadata.SKILLS_INSTALL_REMOTE_CONTRACT, scope="agentic-install-skills-mcps"
        )

    def test_install_modules_reference_canonical_metadata(self) -> None:
        assert install_agents._REMOTE_INSTALL_CONTRACT is stack_metadata.AGENTS_INSTALL_REMOTE_CONTRACT
        assert install_skills_mcps._REMOTE_INSTALL_CONTRACT is stack_metadata.SKILLS_INSTALL_REMOTE_CONTRACT

        # Inspect the values the installers imported, not their public API.
        assert install_agents.HERMES_INSTALL_URL == stack_metadata.HERMES_INSTALL_URL  # type: ignore[attr-defined]
        assert install_agents.OPENAI_CODEX_PACKAGE == stack_metadata.OPENAI_CODEX_PACKAGE  # type: ignore[attr-defined]
        assert install_agents.CLAUDE_INSTALL_URL == stack_metadata.CLAUDE_INSTALL_URL  # type: ignore[attr-defined]
        assert install_skills_mcps.SKILL_AGENT_LOOKUP == stack_metadata.SKILL_AGENT_LOOKUP  # type: ignore[attr-defined]
        assert install_skills_mcps.SKILL_AGENT_CLI_NAMES == stack_metadata.SKILL_AGENT_CLI_NAMES  # type: ignore[attr-defined]
        assert install_skills_mcps.SKILL_AGENTS == stack_metadata.SKILL_AGENTS  # type: ignore[attr-defined]
        assert install_skills_mcps.SKILLS_CLI_PACKAGE == stack_metadata.SKILLS_CLI_PACKAGE  # type: ignore[attr-defined]
        assert install_skills_mcps.AGENTMEMORY_NPM_PACKAGE == stack_metadata.AGENTMEMORY_NPM_PACKAGE  # type: ignore[attr-defined]
        assert install_skills_mcps.CODEBASE_MEMORY_ARCHIVES is stack_metadata.CODEBASE_MEMORY_ARCHIVES  # type: ignore[attr-defined]

        assert configure_agent_mcps.AGENT_CHOICES == stack_metadata.CONFIGURE_AGENT_CHOICES

    def test_all_reaches_latest_agents_but_leaves_hermes_opt_in(self) -> None:
        for argv, update in ((["--all", "--yes"], False), (["--all", "--update", "--yes"], True)):
            with (
                patch("agentic_env.install_agents._validate_remote_contract", return_value=True),
                patch("agentic_env.install_agents._install_hermes", return_value=True) as hermes,
                patch("agentic_env.install_agents._install_omp", return_value=True) as omp,
                patch("agentic_env.install_agents._install_codex", return_value=True) as codex,
                patch("agentic_env.install_agents._install_claude", return_value=True) as claude,
            ):
                assert install_agents.main(argv) == 0
            hermes.assert_not_called()
            for install in (omp, codex, claude):
                install.assert_called_once_with(True, update=update)

    def test_agent_installers_fetch_latest_except_pinned_hermes(self) -> None:
        for checkout_exists, branch in ((False, ["--branch", stack_metadata.HERMES_TAG]), (True, [])):
            with (
                patch("agentic_env.install_agents.cmd_version_at_least", side_effect=[False, True]),
                patch("agentic_env.install_agents.cmd_exists", return_value=False),
                patch("agentic_env.install_agents._hermes_checkout_exists", return_value=checkout_exists),
                patch("agentic_env.install_agents.run_remote_script", return_value=True) as remote,
            ):
                assert install_agents._install_hermes(True) is True
                assert remote.call_args.kwargs["interpreter_args"] == [
                    "--skip-setup",
                    *branch,
                    "--commit",
                    stack_metadata.HERMES_COMMIT,
                ]

    def test_release_archive_contract_covers_supported_hosts(self) -> None:
        platforms = {("darwin", "amd64"), ("darwin", "arm64"), ("linux", "amd64"), ("linux", "arm64")}
        assert {key[:2] for key in stack_metadata.CODEBASE_MEMORY_ARCHIVES} == platforms
        assert {key[2] for key in stack_metadata.CODEBASE_MEMORY_ARCHIVES} == {False, True}
        for _, checksum in stack_metadata.CODEBASE_MEMORY_ARCHIVES.values():
            assert len(checksum) == 64
            int(checksum, 16)

    def test_pinned_archive_installs_only_verified_binary(self) -> None:
        archive_data = io.BytesIO()
        binary_data = b"curated binary"
        with tarfile.open(fileobj=archive_data, mode="w:gz") as archive:
            member = tarfile.TarInfo("release/tool")
            member.size = len(binary_data)
            archive.addfile(member, io.BytesIO(binary_data))
        payload = archive_data.getvalue()

        with (
            tempfile.TemporaryDirectory() as home,
            patch.object(Path, "home", return_value=Path(home)),
            patch("agentic_env.common.urllib.request.urlopen", return_value=io.BytesIO(payload)),
        ):
            assert install_pinned_binary_archive(
                label="tool",
                binaries=("tool",),
                url="https://example.invalid/tool.tar.gz",
                expected_sha256=hashlib.sha256(payload).hexdigest(),
            )
            installed = Path(home) / ".local" / "bin" / "tool"
            assert installed.read_bytes() == binary_data
            assert installed.stat().st_mode & 0o111

    def test_incomplete_or_duplicate_archive_does_not_replace_either_executable(self) -> None:
        with tempfile.TemporaryDirectory() as home, patch.object(Path, "home", return_value=Path(home)):
            directory = Path(home) / ".local" / "bin"
            directory.mkdir(parents=True)
            (directory / "worker").write_bytes(b"keep")
            for members in (("worker",), ("worker", "cli", "other/cli")):
                archive_data = io.BytesIO()
                with tarfile.open(fileobj=archive_data, mode="w:gz") as archive:
                    for member in members:
                        archive.addfile(tarfile.TarInfo(member))
                payload = archive_data.getvalue()
                with (
                    self.subTest(members=members),
                    patch("agentic_env.common.urllib.request.urlopen", return_value=io.BytesIO(payload)),
                ):
                    assert not install_pinned_binary_archive(
                        label="tool",
                        binaries=("worker", "cli"),
                        url="https://example.invalid/tool.tar.gz",
                        expected_sha256=hashlib.sha256(payload).hexdigest(),
                    )
                    assert (directory / "worker").read_bytes() == b"keep"
                    assert not (directory / "cli").exists()


if __name__ == "__main__":
    unittest.main()
