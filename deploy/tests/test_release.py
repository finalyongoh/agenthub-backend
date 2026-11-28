import socket
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
import unittest

from deploy.release import ReleaseError, resolve_release, validate_host, validate_path

SHAS = {
    "agenthub-backend": "a" * 40,
    "agenthub-frontend": "b" * 40,
    "agenttrace": "c" * 40,
}


class GitHubDouble:
    def __init__(self):
        self.resolutions = []
        self.checks = []
        self.failed = set()

    def main_sha(self, repo):
        self.resolutions.append(repo)
        return SHAS[repo]

    def verify(self, repo, sha):
        self.checks.append((repo, sha))
        if repo in self.failed:
            raise ReleaseError("successful main CI not found")


class ReleaseTests(unittest.TestCase):
    def test_failed_ci_does_not_resolve_or_deploy(self):
        github = GitHubDouble()
        event = {
            "workflow_run": {
                "conclusion": "failure",
                "event": "push",
                "head_branch": "main",
            }
        }
        self.assertIsNone(resolve_release(event, "workflow_run", github))
        self.assertEqual(github.resolutions, [])

    def test_pull_request_ci_never_becomes_a_release(self):
        event = {
            "workflow_run": {
                "conclusion": "success",
                "event": "pull_request",
                "head_branch": "main",
            }
        }
        self.assertIsNone(resolve_release(event, "workflow_run", GitHubDouble()))

    def test_dispatch_pins_trigger_sha_and_resolves_other_repos_once(self):
        github = GitHubDouble()
        event = {
            "client_payload": {
                "source_repo": "finalyongoh/agenttrace",
                "source_sha": "c" * 40,
            }
        }
        release = resolve_release(event, "repository_dispatch", github)
        self.assertEqual(
            release,
            {
                "backend_sha": "a" * 40,
                "frontend_sha": "b" * 40,
                "agenttrace_sha": "c" * 40,
            },
        )
        self.assertCountEqual(github.resolutions, list(SHAS))
        self.assertCountEqual(
            github.checks,
            [
                ("agenthub-backend", "a" * 40),
                ("agenthub-frontend", "b" * 40),
                ("agenttrace", "c" * 40),
            ],
        )

    def test_superseded_automatic_dispatches_skip_before_resolving_other_repositories(
        self,
    ):
        for repo in ("agenthub-frontend", "agenttrace"):
            with self.subTest(repo=repo):
                github = GitHubDouble()
                release = resolve_release(
                    {
                        "client_payload": {
                            "source_repo": "finalyongoh/" + repo,
                            "source_sha": "f" * 40,
                        }
                    },
                    "repository_dispatch",
                    github,
                )
                self.assertIsNone(release)
                self.assertEqual(github.resolutions, [repo])
                self.assertEqual(github.checks, [])

    def test_superseded_successful_backend_ci_skips_before_release_verification(self):
        github = GitHubDouble()
        event = {
            "workflow_run": {
                "conclusion": "success",
                "event": "push",
                "head_branch": "main",
                "head_repository": {"full_name": "finalyongoh/agenthub-backend"},
                "head_sha": "f" * 40,
            }
        }
        self.assertIsNone(resolve_release(event, "workflow_run", github))
        self.assertEqual(github.resolutions, ["agenthub-backend"])
        self.assertEqual(github.checks, [])

    def test_current_backend_ci_builds_verified_release(self):
        github = GitHubDouble()
        event = {
            "workflow_run": {
                "conclusion": "success",
                "event": "push",
                "head_branch": "main",
                "head_repository": {"full_name": "finalyongoh/agenthub-backend"},
                "head_sha": SHAS["agenthub-backend"],
            }
        }
        release = resolve_release(event, "workflow_run", github)
        self.assertEqual(release["backend_sha"], SHAS["agenthub-backend"])
        self.assertCountEqual(github.resolutions, list(SHAS))
        self.assertCountEqual(github.checks, list(SHAS.items()))

    def test_cli_resolution_emits_gate_and_only_current_manifest(self):
        from deploy.release import main

        for source_sha, resolved in [("f" * 40, False), (SHAS["agenttrace"], True)]:
            with (
                self.subTest(resolved=resolved),
                tempfile.TemporaryDirectory() as temporary,
            ):
                directory = Path(temporary)
                event = directory / "event.json"
                event.write_text(
                    json.dumps(
                        {
                            "client_payload": {
                                "source_repo": "finalyongoh/agenttrace",
                                "source_sha": source_sha,
                            }
                        }
                    )
                )
                output = directory / "outputs"
                manifest = directory / "release.json"
                environment = {
                    "GITHUB_EVENT_PATH": str(event),
                    "GITHUB_EVENT_NAME": "repository_dispatch",
                    "GITHUB_OUTPUT": str(output),
                    "GH_TOKEN": "synthetic-private-token",
                    "SERVER_HOST": "127.0.0.1",
                    "DEPLOY_PATH": "/srv/agenthub",
                    "SERVER_HOST_FINGERPRINT": "SHA256:" + "A" * 43,
                }
                stdout = io.StringIO()
                with (
                    patch.dict(os.environ, environment),
                    patch("sys.argv", ["release.py", "--output", str(manifest)]),
                    patch("deploy.release.GitHub", return_value=GitHubDouble()),
                    contextlib.redirect_stdout(stdout),
                ):
                    self.assertEqual(main(), 0)
                if resolved:
                    expected = {
                        "backend_sha": "a" * 40,
                        "frontend_sha": "b" * 40,
                        "agenttrace_sha": "c" * 40,
                    }
                    self.assertEqual(json.loads(manifest.read_text()), expected)
                    self.assertEqual(
                        dict(
                            line.split("=", 1)
                            for line in output.read_text().splitlines()
                        ),
                        {**expected, "resolved": "true"},
                    )
                else:
                    self.assertEqual(output.read_text(), "resolved=false\n")
                    self.assertFalse(manifest.exists())
                self.assertNotIn("synthetic-private-token", stdout.getvalue())

    def test_untrusted_repo_and_malformed_sha_fail_before_network(self):
        for repo, sha in [
            ("someone/agenttrace", "d" * 40),
            ("finalyongoh/agenttrace", "main; echo unsafe"),
        ]:
            github = GitHubDouble()
            with self.subTest(repo=repo, sha=sha), self.assertRaises(ReleaseError):
                resolve_release(
                    {"client_payload": {"source_repo": repo, "source_sha": sha}},
                    "repository_dispatch",
                    github,
                )
            self.assertEqual(github.resolutions, [])

    def test_other_repository_failed_ci_prevents_release(self):
        github = GitHubDouble()
        github.failed.add("agenthub-frontend")
        with self.assertRaises(ReleaseError):
            resolve_release({}, "workflow_dispatch", github)

    def test_manual_revision_is_validated_without_resolving_it_again(self):
        github = GitHubDouble()
        release = resolve_release(
            {"inputs": {"frontend_sha": "e" * 40}}, "workflow_dispatch", github
        )
        self.assertEqual(release["frontend_sha"], "e" * 40)
        self.assertNotIn("agenthub-frontend", github.resolutions)

    def test_dns_failure_is_reported_before_upload(self):
        def unresolvable(*args):
            raise socket.gaierror("not found")

        with self.assertRaisesRegex(ReleaseError, "DNS"):
            validate_host("missing.example", resolve=unresolvable)

    def test_host_and_path_reject_shell_or_url_inputs(self):
        for host in [
            "https://server.example",
            "user@server.example",
            "server.example;id",
            "server name",
            "",
        ]:
            with self.subTest(host=host), self.assertRaises(ReleaseError):
                validate_host(host)
        for path in ["/", "/home/../etc", "relative/path", "/home/name\ncommand"]:
            with self.subTest(path=path), self.assertRaises(ReleaseError):
                validate_path(path)
        self.assertEqual(
            validate_path("/home/user/project with spaces"),
            "/home/user/project with spaces",
        )

    def test_ssh_host_identity_must_be_pinned_before_deployment(self):
        from deploy.release import validate_fingerprint

        for value in ["", "SHA256:short", "not-a-fingerprint"]:
            with self.subTest(value=value), self.assertRaises(ReleaseError):
                validate_fingerprint(value)
        self.assertEqual(
            validate_fingerprint("SHA256:" + "A" * 43), "SHA256:" + "A" * 43
        )


if __name__ == "__main__":
    unittest.main()
