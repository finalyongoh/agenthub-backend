"""Run the real OAuth launcher against an isolated checkout and fake Gradle."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPOSITORY = Path(__file__).resolve().parents[2]
REQUIRED = (
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
    "GITHUB_CLIENT_ID",
    "GITHUB_CLIENT_SECRET",
)


class OAuthLocalLauncherTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="agenthub-oauth-launcher-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "checkout with spaces"
        (self.root / "scripts").mkdir(parents=True)
        (self.root / "dev").mkdir()
        shutil.copy2(
            REPOSITORY / "scripts/run-oauth-local.sh",
            self.root / "scripts/run-oauth-local.sh",
        )
        shutil.copy2(REPOSITORY / "dev/manage.py", self.root / "dev/manage.py")
        self.capture = self.root / "gradle-environment.json"
        self.marker = self.root / "unexpected-command-execution"
        self.environment = dict(os.environ)
        for key in (*REQUIRED, "SPRING_PROFILES_ACTIVE", "AGENTHUB_FRONTEND_BASE_URL"):
            self.environment.pop(key, None)
        self.environment["LAUNCH_CAPTURE"] = str(self.capture)
        fake = self.root / "gradlew"
        fake.write_text(
            "#!/usr/bin/env python3\nimport json, os, pathlib, sys\npathlib.Path(os.environ['LAUNCH_CAPTURE']).write_text(json.dumps({'args': sys.argv[1:], 'cwd': os.getcwd(), 'env': dict(os.environ)}))\n"
        )
        fake.chmod(0o755)

    def run_launcher(self):
        return subprocess.run(
            [str(self.root / "scripts/run-oauth-local.sh")],
            cwd=self.root.parent,
            env=self.environment,
            capture_output=True,
            text=True,
        )

    def write_credentials(self, missing=None, overrides=""):
        values = {key: "synthetic-" + key.lower() for key in REQUIRED if key != missing}
        token = "literal$(touch '" + str(self.marker) + "')token"
        lines = [
            "GITHUB_TOKEN=" + token,
            "server.address=127.0.0.1",
            "github.sync.enabled=false",
        ]
        lines.extend(key + "=" + value for key, value in values.items())
        (self.root / ".env.local").write_text("\n".join(lines) + "\n" + overrides)
        return values, token

    def test_literal_properties_reach_boot_run_without_shell_execution_or_secret_output(
        self,
    ):
        values, token = self.write_credentials(overrides="SPRING_PROFILES_ACTIVE=\n")
        result = self.run_launcher()
        self.assertFalse(
            self.marker.exists(), "Configuration was executed as shell commands"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        captured = json.loads(self.capture.read_text())
        self.assertEqual(captured["args"], ["bootRun"])
        self.assertEqual(captured["cwd"], str(self.root))
        self.assertEqual(captured["env"]["GITHUB_TOKEN"], token)
        self.assertEqual(captured["env"]["server.address"], "127.0.0.1")
        self.assertEqual(captured["env"]["github.sync.enabled"], "false")
        self.assertEqual(captured["env"]["SPRING_PROFILES_ACTIVE"], "oauth")
        self.assertEqual(
            captured["env"]["AGENTHUB_FRONTEND_BASE_URL"], "http://localhost:5173"
        )
        for key, value in values.items():
            self.assertEqual(captured["env"][key], value)
            self.assertNotIn(value, result.stdout + result.stderr)
        self.assertNotIn(token, result.stdout + result.stderr)

    def test_missing_client_stops_before_gradle_without_exposing_credentials(self):
        values, token = self.write_credentials(missing="GOOGLE_CLIENT_SECRET")
        result = self.run_launcher()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GOOGLE_CLIENT_SECRET", result.stderr)
        self.assertFalse(self.capture.exists())
        self.assertFalse(self.marker.exists())
        for value in [*values.values(), token]:
            self.assertNotIn(value, result.stdout + result.stderr)

    def test_existing_environment_and_explicit_profile_are_preserved_without_env_file(
        self,
    ):
        self.environment.update({key: "inherited-" + key.lower() for key in REQUIRED})
        self.environment.update(
            SPRING_PROFILES_ACTIVE="custom,oauth",
            AGENTHUB_FRONTEND_BASE_URL="http://localhost:5174",
        )
        result = self.run_launcher()
        self.assertEqual(result.returncode, 0, result.stderr)
        captured = json.loads(self.capture.read_text())
        self.assertEqual(captured["env"]["SPRING_PROFILES_ACTIVE"], "custom,oauth")
        self.assertEqual(
            captured["env"]["AGENTHUB_FRONTEND_BASE_URL"], "http://localhost:5174"
        )
        for key in REQUIRED:
            self.assertEqual(captured["env"][key], self.environment[key])


if __name__ == "__main__":
    unittest.main()
