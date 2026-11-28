"""Resolve and verify an immutable three-repository release before uploading it."""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

REPOSITORIES = {
    "agenthub-backend": "backend_sha",
    "agenthub-frontend": "frontend_sha",
    "agenttrace": "agenttrace_sha",
}


class ReleaseError(ValueError):
    pass


def valid_sha(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ReleaseError(
            "Release revisions must be full lowercase 40-character commit SHAs"
        )
    return value


def validate_host(host: str, *, resolve=socket.getaddrinfo) -> str:
    if not host or len(host) > 253:
        raise ReleaseError("SERVER_HOST must contain a hostname or IP address")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", host):
            raise ReleaseError(
                "SERVER_HOST must be a hostname, without a URL, username or shell characters"
            )
        if any(
            not label or len(label) > 63 or label.startswith("-") or label.endswith("-")
            for label in host.split(".")
        ):
            raise ReleaseError("SERVER_HOST contains an invalid DNS label")
    try:
        resolve(host, None)
    except OSError as error:
        raise ReleaseError(
            "SERVER_HOST DNS lookup failed; correct the deployment host before uploading"
        ) from error
    return host


def validate_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not path.is_absolute()
        or str(path) == "/"
        or ".." in path.parts
        or any(ord(c) < 32 for c in value)
    ):
        raise ReleaseError(
            "DEPLOY_PATH must be an absolute non-root directory without traversal or control characters"
        )
    return value


def validate_fingerprint(value: str) -> str:
    if not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", value):
        raise ReleaseError(
            "SERVER_HOST_FINGERPRINT must be the independently verified SHA256 SSH host fingerprint"
        )
    return value


class GitHub:
    def __init__(self, token: str):
        self.token = token

    def get(self, repo: str, resource: str) -> dict:
        request = urllib.request.Request(
            f"https://api.github.com/repos/finalyongoh/{repo}/{resource}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self.token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except (urllib.error.URLError, json.JSONDecodeError) as error:
            raise ReleaseError(
                f"Could not verify GitHub release metadata for {repo}"
            ) from error

    def main_sha(self, repo: str) -> str:
        return valid_sha(self.get(repo, "git/ref/heads/main")["object"]["sha"])

    def verify(self, repo: str, sha: str) -> None:
        comparison = self.get(repo, f"compare/{sha}...main")
        if comparison.get("status") not in {"ahead", "identical"}:
            raise ReleaseError(f"{repo}: requested revision is not on main")
        query = urllib.parse.urlencode(
            {
                "head_sha": sha,
                "status": "success",
                "event": "push",
                "branch": "main",
                "per_page": 100,
            }
        )
        runs = self.get(repo, f"actions/workflows/ci.yml/runs?{query}").get(
            "workflow_runs", []
        )
        if not any(
            run.get("head_sha") == sha
            and run.get("event") == "push"
            and run.get("head_branch") == "main"
            and run.get("status") == "completed"
            and run.get("conclusion") == "success"
            for run in runs
        ):
            raise ReleaseError(
                f"{repo}: successful main CI not found for the requested revision"
            )


def resolve_release(
    event: dict, event_name: str, github: GitHub
) -> dict[str, str] | None:
    revisions: dict[str, str] = {}
    automatic_source = None
    if event_name == "workflow_run":
        run = event.get("workflow_run", {})
        if (
            run.get("conclusion") != "success"
            or run.get("event") != "push"
            or run.get("head_branch") != "main"
        ):
            return None
        if (
            run.get("head_repository", {}).get("full_name")
            != "finalyongoh/agenthub-backend"
        ):
            raise ReleaseError("Untrusted CI repository")
        revisions["agenthub-backend"] = valid_sha(run.get("head_sha"))
        automatic_source = "agenthub-backend"
    elif event_name == "repository_dispatch":
        payload = event.get("client_payload", {})
        source = payload.get("source_repo")
        if source not in {"finalyongoh/agenthub-frontend", "finalyongoh/agenttrace"}:
            raise ReleaseError("Untrusted source repository")
        automatic_source = source.split("/", 1)[1]
        revisions[automatic_source] = valid_sha(payload.get("source_sha"))
    elif event_name == "workflow_dispatch":
        for repo, key in REPOSITORIES.items():
            if value := event.get("inputs", {}).get(key):
                revisions[repo] = valid_sha(value)
    else:
        raise ReleaseError("Unsupported deployment trigger")
    if automatic_source and revisions[automatic_source] != valid_sha(
        github.main_sha(automatic_source)
    ):
        return None
    for repo in REPOSITORIES:
        if repo not in revisions:
            revisions[repo] = valid_sha(github.main_sha(repo))
    for repo, sha in revisions.items():
        github.verify(repo, sha)
    return {key: revisions[repo] for repo, key in REPOSITORIES.items()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        validate_host(os.getenv("SERVER_HOST", ""))
        validate_path(os.getenv("DEPLOY_PATH", ""))
        validate_fingerprint(os.getenv("SERVER_HOST_FINGERPRINT", ""))
        if args.preflight:
            print("Deployment host and destination passed preflight")
            return 0
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        release = resolve_release(
            event, os.environ["GITHUB_EVENT_NAME"], GitHub(os.environ["GH_TOKEN"])
        )
        if release is None:
            if output := os.getenv("GITHUB_OUTPUT"):
                with open(output, "a") as stream:
                    stream.write("resolved=false\n")
            print("No current successful trusted main CI to deploy")
            return 0
        if args.output:
            args.output.write_text(json.dumps(release, indent=2) + "\n")
        if output := os.getenv("GITHUB_OUTPUT"):
            with open(output, "a") as stream:
                stream.writelines(f"{key}={sha}\n" for key, sha in release.items())
                stream.write("resolved=true\n")
        print(json.dumps(release))
        return 0
    except (ReleaseError, KeyError, json.JSONDecodeError, OSError) as error:
        print(f"Deployment preflight failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
