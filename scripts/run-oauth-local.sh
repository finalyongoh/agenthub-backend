#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 - "${ROOT_DIR}" <<'PY'
import os
from pathlib import Path
import sys

root = Path(sys.argv[1])
sys.path.insert(0, str(root / "dev"))
from manage import read_env

env_file = root / ".env.local"
# Spring properties and secret values are configuration literals, never shell code.
environment = {**os.environ, **read_env(env_file)}
required = (
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
    "GITHUB_CLIENT_ID",
    "GITHUB_CLIENT_SECRET",
)
missing = [name for name in required if not environment.get(name)]
if missing:
    print(f"Missing OAuth env values in {env_file}: {' '.join(missing)}", file=sys.stderr)
    print("Fill them after creating Google/GitHub OAuth apps, then run this script again.", file=sys.stderr)
    raise SystemExit(1)

environment["SPRING_PROFILES_ACTIVE"] = environment.get("SPRING_PROFILES_ACTIVE") or "oauth"
environment["AGENTHUB_FRONTEND_BASE_URL"] = environment.get("AGENTHUB_FRONTEND_BASE_URL") or "http://localhost:5173"
os.chdir(root)
os.execve(root / "gradlew", [str(root / "gradlew"), "bootRun"], environment)
PY
