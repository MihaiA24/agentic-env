"""Run inside nono after it assigns the session's loopback proxy port."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path


def _configure() -> None:
    url = os.environ.get("ISOLATED_BASE_URL", "")
    token = os.environ.get("NONO_PROXY_TOKEN")
    if (
        not re.fullmatch(r"http://127\.0\.0\.1:[1-9]\d{0,4}/isolated", url)
        or not token
        or os.environ.get("ISOLATED_API_KEY") != token
    ):
        raise SystemExit("Missing isolated gateway route; refusing direct provider access")
    if any(key in os.environ for key in ("AGENTIC_GATEWAY_CLIENT", "OMP_AUTH_BROKER_TOKEN", "OMP_AUTH_BROKER_URL")):
        raise SystemExit("Unexpected host credential environment in sandbox")

    agent = Path(os.environ["PI_CODING_AGENT_DIR"])
    models = agent / "models.yml"
    marker = "# Managed by agentic-omp-isolated\n"
    if models.is_symlink() or any((agent / name).exists() for name in ("models.yaml", "models.json")):
        raise SystemExit("Refusing conflicting isolated model configuration")
    if models.exists():
        with models.open() as current:
            if current.readline() != marker:
                raise SystemExit("Refusing to overwrite unmanaged models.yml")
    provider = {"transport": "pi-native", "baseUrl": url, "apiKey": "ISOLATED_API_KEY"}
    with tempfile.TemporaryDirectory(dir=agent) as stage:
        config = Path(stage) / "models.yml"
        config.write_text(marker + json.dumps({"providers": {"openai-codex": provider}}) + "\n")
        config.replace(models)


if __name__ == "__main__":
    _configure()
    # First-run onboarding would invite the operator to sign in inside the sandbox.
    os.environ["OMP_SKIP_SETUP"] = "1"
    os.execv(sys.argv[1], sys.argv[1:])
