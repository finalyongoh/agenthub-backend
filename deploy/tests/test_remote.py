import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REMOTE = Path(__file__).parents[1] / "remote.sh"


class RemoteTests(unittest.TestCase):
    def run_remote(self, *, fail=False):
        with tempfile.TemporaryDirectory(
            prefix="agenthub deploy with spaces "
        ) as directory:
            root = Path(directory)
            release = root / "releases/123-1"
            release.mkdir(parents=True)
            (release / "release.json").write_text("{}")
            envfile = root / ".env"
            envfile.write_text("POSTGRES_PASSWORD=synthetic-private-sentinel\n")
            old = root / "releases/old"
            old.mkdir()
            (root / "current").symlink_to(old)
            bindir = root / "bin"
            bindir.mkdir()
            docker = bindir / "docker"
            docker.write_text(
                "#!/usr/bin/env python3\nimport sys,os,json\nfrom pathlib import Path\nwith Path(os.environ['COMMAND_LOG']).open('a') as out: out.write(json.dumps(sys.argv[1:])+'\\n')\nif os.environ.get('FAIL_APPS') == '1' and 'up' in sys.argv and 'agenttrace-worker' in sys.argv: sys.exit(23)\n"
            )
            docker.chmod(0o755)
            env = dict(
                os.environ,
                PATH=str(bindir) + os.pathsep + os.environ["PATH"],
                DEPLOY_ROOT=str(root),
                RELEASE_ID="123-1",
                COMMAND_LOG=str(root / "calls.jsonl"),
                FAIL_APPS="1" if fail else "0",
            )
            result = subprocess.run(
                ["bash", str(REMOTE)], env=env, text=True, capture_output=True
            )
            calls = [
                json.loads(line)
                for line in (root / "calls.jsonl").read_text().splitlines()
            ]
            current = (root / "current").resolve()
            self.assertEqual(
                envfile.read_text(), "POSTGRES_PASSWORD=synthetic-private-sentinel\n"
            )
            self.assertEqual(envfile.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(
                "synthetic-private-sentinel", result.stdout + result.stderr
            )
            return result, calls, current.name

    def test_failed_health_wait_keeps_current_release_and_returns_failure(self):
        result, calls, current = self.run_remote(fail=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(current, "old")

    def test_success_waits_for_every_app_including_worker_and_switches_marker(self):
        result, calls, current = self.run_remote()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(current, "123-1")
        apps = [call for call in calls if "up" in call and "agenttrace-worker" in call]
        self.assertEqual(len(apps), 1)
        self.assertIn("--wait", apps[0])
        for service in [
            "agenthub-backend",
            "agenttrace",
            "agenttrace-worker",
            "agenthub-frontend",
        ]:
            self.assertIn(service, apps[0])
        for call in calls:
            index = call.index("--env-file")
            self.assertIn(" with spaces ", call[index + 1])


if __name__ == "__main__":
    unittest.main()
