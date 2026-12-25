from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def test_verifier_copies_skill_and_keeps_evidence(tmp_path: Path) -> None:
    skill = Path(__file__).resolve().parent
    source = skill.parents[2]
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    for name in ("README.md", "pyproject.toml", "uv.lock"):
        shutil.copy2(source / name, checkout / name)
    shutil.copytree(
        source / "agentic_env", checkout / "agentic_env", ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
    )
    driver = checkout / skill.relative_to(source) / "verifier/control.py"
    driver.parent.mkdir(parents=True)
    shutil.copy2(skill / "verifier/control.py", driver)

    def control(*arguments: str, exit_code: int = 0) -> str:
        result = subprocess.run(
            [sys.executable, "-I", str(driver), "--timeout", "60", *arguments],
            check=False,
            cwd=checkout,
            env={"PATH": os.environ.get("PATH", os.defpath), "HOME": str(tmp_path), "TMPDIR": str(tmp_path)},
            capture_output=True,
            text=True,
            timeout=75,
        )
        assert result.returncode == exit_code, f"{result.args}\n{result.stdout}\n{result.stderr}"
        return result.stdout

    try:
        control("launch")
        ready = json.loads(control("doctor"))
        assert ready["ready"] and ready["build"] == "current"
        assert ready["fingerprint"] == ready["built_fingerprint"]
        assert ready["checkout"] == str(checkout.resolve())
        workspace = Path(ready["data_directory"])
        assert workspace.is_relative_to(checkout.resolve() / ".verifier")

        for entry in ("module", "console"):
            assert "--instance INSTANCE" in control("drive", "help", "omp-isolated", "--entry", entry)
        # Help is the only isolation route: the helper must not initialize, sign in to or launch an instance.
        assert "omp-isolated" not in control("drive", "--help")
        control("drive", "omp-isolated", exit_code=2)

        name = "writing-for-agents"
        stdout = control("drive", "copy", "--entry", "script", "--skill", name)
        assert "Copied 1 vendored skills" in stdout
        package = checkout / "agentic_env/vendored/mattpocock/skills" / name
        installed = workspace / "skills" / name
        assert {p.name for p in installed.parent.iterdir()} == {name}
        expected = {p.relative_to(package): p.read_bytes() for p in package.rglob("*") if p.is_file()}
        assert Path("SKILL.md") in expected
        assert {p.relative_to(installed): p.read_bytes() for p in installed.rglob("*") if p.is_file()} == expected
        after = json.loads(control("doctor"))
        assert after["ready"] and after["built_fingerprint"] == ready["fingerprint"]
        evidence = Path(stdout.rsplit("\nEvidence: ", 1)[1].strip())
        assert evidence.parent == Path(ready["evidence_directory"])
    finally:
        control("cleanup")

    assert not workspace.exists()
    record = json.loads((evidence / "result.json").read_text(encoding="utf-8"))
    assert record["kind"] == "user-path" and record["exit_code"] == 0 and record["valid_evidence"]
    stopped = json.loads(control("doctor", exit_code=1))
    assert stopped["ready"] is False and stopped["build"] == "not-launched"
