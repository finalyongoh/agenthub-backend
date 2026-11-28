import socket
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
                "source_sha": "d" * 40,
            }
        }
        release = resolve_release(event, "repository_dispatch", github)
        self.assertEqual(
            release,
            {
                "backend_sha": "a" * 40,
                "frontend_sha": "b" * 40,
                "agenttrace_sha": "d" * 40,
            },
        )
        self.assertCountEqual(
            github.resolutions, ["agenthub-backend", "agenthub-frontend"]
        )
        self.assertCountEqual(
            github.checks,
            [
                ("agenthub-backend", "a" * 40),
                ("agenthub-frontend", "b" * 40),
                ("agenttrace", "d" * 40),
            ],
        )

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
