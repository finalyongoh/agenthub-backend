#!/usr/bin/env python3
"""Portable local AgentHub installer and lifecycle commands (Python stdlib only)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.parse import quote, unquote, urlparse
from urllib.request import urlopen

NODE_VERSION = "24.22.3"
SERVICES = ("backend", "api", "worker", "frontend")
UNITS = {
    "backend": "agenthub-backend.service",
    "api": "agenthub-trace-api.service",
    "worker": "agenthub-trace-worker.service",
    "frontend": "agenthub-frontend.service",
}
HEALTH = {
    "backend": "http://127.0.0.1:8080/api/health",
    "api": "http://127.0.0.1:8000/health",
    "frontend": "http://127.0.0.1:5173/",
}


class DevError(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def read_env(path):
    """Read literals, never source a shell file or expand secrets into commands."""
    result = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip().removeprefix("export ")
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            result[key.strip()] = value
    return result


def write_new_private(path, content):
    """O_EXCL preserves existing bytes and modes, even during concurrent installs."""
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    with os.fdopen(descriptor, "w") as output:
        output.write(content)


def read_properties(path):
    """Decode Java property separators/continuations for connection override checks."""
    if not path.exists():
        return {}
    logical, pending = [], ""
    for line in path.read_text().splitlines():
        line = pending + line.lstrip() if pending else line.lstrip()
        trailing = len(line) - len(line.rstrip("\\"))
        if trailing % 2:
            pending = line[:-1]
            continue
        logical.append(line)
        pending = ""
    if pending:
        raise DevError(
            "Unterminated backend property continuation; no configuration changed"
        )

    def decode(value):
        return re.sub(
            r"\\(u[0-9a-fA-F]{4}|.)",
            lambda match: (
                chr(int(match[1][1:], 16))
                if match[1].startswith("u") and len(match[1]) == 5
                else {"t": "\t", "r": "\r", "n": "\n", "f": "\f"}.get(
                    match[1], match[1]
                )
            ),
            value,
        )

    result = {}
    for line in logical:
        if not line or line.startswith(("#", "!")):
            continue
        match = re.search(r"(?<!\\)[=: \t]", line)
        if match:
            result[decode(line[: match.start()])] = decode(
                line[match.end() :].lstrip(" \t=:")
            )
    return result


def unit_quote(value):
    # systemd specifier expansion and its command-line escaping are not shell rules.
    value = str(value).replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
    value = value.replace(" ", "\\x20").replace("\t", "\\x09")
    if "\n" in value or "\r" in value:
        raise DevError("Paths and environment values must not contain newlines")
    return '"' + value + '"'


class Kit:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        self.backend = self.root / "agenthub-backend"
        self.frontend = self.root / "agenthub-frontend"
        self.trace = self.root / "agenttrace"
        self.docs = self.root / "docs"
        self.state = self.root / ".agenthub-dev"
        self.systemd = False
        self._children = {}

    def layout(self):
        for path in (self.backend, self.frontend, self.trace, self.docs):
            if not path.is_dir():
                raise DevError(
                    f"Missing repository: {path}. Clone all four sibling repositories or use --root."
                )

    def tool(self, name):
        if name == "java" and os.environ.get("JAVA_HOME"):
            candidate = Path(os.environ["JAVA_HOME"]) / "bin/java"
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
            raise DevError("JAVA_HOME must point to a Java 21 installation")
        command = shutil.which(name)
        if not command:
            raise DevError(
                f"Missing command: {name}. Install it and add it to PATH; system tools are never installed automatically."
            )
        return command

    def execute(
        self,
        command,
        *,
        cwd=None,
        env=None,
        capture=False,
        allow_failure=False,
        timeout=None,
    ):
        try:
            result = subprocess.run(
                [str(value) for value in command],
                cwd=cwd or self.root,
                env=env,
                text=True,
                capture_output=capture,
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            raise DevError(f"{Path(command[0]).name} timed out") from None
        except OSError as error:
            raise DevError(
                f"Cannot run {Path(command[0]).name}: {error.strerror}"
            ) from None
        if result.returncode and not allow_failure:
            raise DevError(
                f"{Path(command[0]).name} failed (exit {result.returncode}); inspect the command output or dev logs.",
                result.returncode,
            )
        return (result.stdout or "") + (result.stderr or "") if capture else ""

    def preflight(self):
        # Check every dependency before creating configuration or changing services.
        node = self.execute([self.tool("node"), "--version"], capture=True).strip()
        if node != "v" + NODE_VERSION:
            raise DevError(
                f"Node {NODE_VERSION} required; found {node}. Select the repository .node-version."
            )
        java = self.execute([self.tool("java"), "-version"], capture=True)
        if not re.search(r'version "21(?:\.|\")', java):
            raise DevError(
                "Java 21 required. Set JAVA_HOME and PATH to its installation."
            )
        for name in ("uv", "npm", "git", "docker"):
            self.tool(name)
        self.execute(["uv", "--version"], capture=True)
        self.execute(["docker", "compose", "version"], capture=True)
        self.execute(["docker", "info", "--format", "{{.ServerVersion}}"], capture=True)

    def database_settings(self, allow_missing=False):
        backend_path, trace_path = self.backend / ".env.local", self.trace / ".env"
        backend, trace = read_env(backend_path), read_env(trace_path)
        if not allow_missing and (
            not backend_path.is_file() or not trace_path.is_file()
        ):
            raise DevError(
                "Private database configuration is missing; run install first"
            )
        if backend_path.exists() and not backend.get("POSTGRES_PASSWORD"):
            raise DevError(
                "Existing backend .env.local needs POSTGRES_PASSWORD. No files changed."
            )
        if trace_path.exists() and not trace.get("DATABASE_URL"):
            raise DevError(
                "Existing AgentTrace .env needs DATABASE_URL. No files changed."
            )

        def conflict(key):
            raise DevError(
                f"Managed local database credentials or endpoint conflict in {key}; expected agenthub_user at localhost/127.0.0.1:5432/agenthub. No files changed."
            )

        def endpoint(value, key, jdbc=False):
            if jdbc:
                if not value.startswith("jdbc:postgresql://"):
                    conflict(key)
                value = value.removeprefix("jdbc:")
            try:
                parsed = urlparse(value)
                if (
                    parsed.scheme not in ("postgresql", "postgres")
                    or parsed.hostname not in ("localhost", "127.0.0.1")
                    or (5432 if parsed.port is None else parsed.port) != 5432
                    or unquote(parsed.path) != "/agenthub"
                    or parsed.query
                    or parsed.fragment
                    or parsed.params
                ):
                    conflict(key)
                if jdbc:
                    if parsed.username or parsed.password:
                        conflict(key)
                    return ""
                if (
                    unquote(parsed.username or "") != "agenthub_user"
                    or not parsed.password
                ):
                    conflict(key)
                return unquote(parsed.password)
            except ValueError:
                conflict(key)

        passwords = []
        for source in (backend, os.environ):
            if "POSTGRES_PASSWORD" in source:
                if not source["POSTGRES_PASSWORD"]:
                    conflict("POSTGRES_PASSWORD")
                passwords.append(source["POSTGRES_PASSWORD"])
        for source in (trace, os.environ):
            if "DATABASE_URL" in source:
                passwords.append(endpoint(source["DATABASE_URL"], "DATABASE_URL"))
        properties = read_properties(backend_path)
        file_settings = {
            key: backend.get(key, value) if "." not in key else value
            for key, value in properties.items()
        }
        for source in (file_settings, os.environ):
            for key, value in source.items():
                normalized = re.sub(r"[_.-]", "", key).lower()
                if normalized == "springdatasourceurl":
                    endpoint(value, key, jdbc=True)
                elif normalized == "springdatasourceusername":
                    if value != "agenthub_user":
                        conflict(key)
                elif normalized == "springdatasourcepassword":
                    if value in ("${POSTGRES_PASSWORD}", "${POSTGRES_PASSWORD:}"):
                        value = backend.get("POSTGRES_PASSWORD") or os.environ.get(
                            "POSTGRES_PASSWORD", ""
                        )
                    if not value:
                        conflict(key)
                    passwords.append(value)
                elif (
                    normalized.startswith("springdatasource")
                    and normalized != "springdatasourcedriverclassname"
                ):
                    conflict(key)
                elif (
                    normalized == "springdatasourcedriverclassname"
                    and value != "org.postgresql.Driver"
                ):
                    conflict(key)
                elif (
                    normalized
                    in (
                        "springapplicationjson",
                        "springconfiglocation",
                        "springconfigadditionallocation",
                        "springconfigimport",
                    )
                    and value
                ):
                    conflict(key)
        for key in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS"):
            if os.environ.get(key) or backend.get(key):
                conflict(key)
        password = passwords[0] if passwords else secrets.token_hex(24)
        if any(value != password for value in passwords):
            conflict("database passwords")
        if any(character in password for character in "\r\n\x00"):
            raise DevError("Database credentials must not contain control characters")
        return password

    def runtime_environment(self, service):
        env = os.environ.copy()
        if service == "frontend":
            return env
        password = self.database_settings()
        env.update(
            read_env(
                self.backend / ".env.local"
                if service == "backend"
                else self.trace / ".env"
            )
        )
        if service == "backend":
            datasource = {
                "url": "jdbc:postgresql://127.0.0.1:5432/agenthub",
                "username": "agenthub_user",
                "password": password,
                "driver-class-name": "org.postgresql.Driver",
            }
            env.update(
                {
                    "SERVER_ADDRESS": "127.0.0.1",
                    "POSTGRES_PASSWORD": password,
                    "SPRING_DATASOURCE_URL": datasource["url"],
                    "SPRING_DATASOURCE_USERNAME": datasource["username"],
                    "SPRING_DATASOURCE_PASSWORD": password,
                    "SPRING_APPLICATION_JSON": json.dumps(
                        {"spring": {"datasource": datasource}}
                    ),
                }
            )
        else:
            env["DATABASE_URL"] = (
                "postgresql://agenthub_user:"
                + quote(password, safe="")
                + "@127.0.0.1:5432/agenthub"
            )
        return env

    def environment(self):
        backend_path, trace_path = self.backend / ".env.local", self.trace / ".env"
        password = self.database_settings(allow_missing=True)
        # Generated passwords contain only hex; existing passwords remain byte-for-byte unchanged.
        backend_content = "\n".join(
            [
                "# Local only. Keep this file private.",
                "POSTGRES_PASSWORD=" + password,
                "AGENTHUB_JWT_SECRET=" + secrets.token_hex(48),
                "SPRING_PROFILES_ACTIVE=",
                "server.address=127.0.0.1",
                "SERVER_ADDRESS=127.0.0.1",
                "AGENTHUB_FRONTEND_BASE_URL=http://localhost:5173",
                "AGENTTRACE_BASE_URL=http://127.0.0.1:8000",
                "AGENTHUB_TRANSLATION_ENABLED=false",
                "AGENTHUB_TRANSLATION_BASE_URL=https://api.openai.com/v1",
                "GITHUB_SYNC_ENABLED=false",
                "github.sync.enabled=false",
                "GITHUB_TOKEN=",
                "",
            ]
        )
        trace_content = "\n".join(
            [
                "# Local only. Vary optional providers here after installation.",
                "DATABASE_URL=postgresql://agenthub_user:"
                + quote(password, safe="")
                + "@127.0.0.1:5432/agenthub",
                "AGENTS_CALLBACK_URL=http://localhost:8080/api/v1/internal/analysis/callback",
                "AGENTTRACE_OPENAI_API_KEY=",
                "OPENAI_API_KEY=",
                "AGENTTRACE_OPENAI_API_BASE=https://api.openai.com/v1",
                "OPENAI_API_BASE=https://api.openai.com/v1",
                "AGENTTRACE_SUMMARY_MODEL=gpt-4o-mini",
                "AGENTTRACE_ANALYSIS_MODEL=gpt-4o-mini",
                "LANGSMITH_TRACING=false",
                "AGENTTRACE_EXTERNAL_INGEST_ENABLED=false",
                "GITHUB_TOKEN=",
                "",
            ]
        )
        write_new_private(backend_path, backend_content)
        write_new_private(trace_path, trace_content)
        write_new_private(
            self.frontend / ".env.local",
            "# VITE_* values are public; never add secrets.\nVITE_API_BASE_URL=\n",
        )

    def discover_storage(self, adopt_legacy_volumes=False, known_config=None):
        for parent in (self.root, self.backend):
            for kind in ("postgres", "redis"):
                path = parent / "docker_data" / kind
                try:
                    has_data = path.is_symlink() or (
                        path.is_dir() and any(path.iterdir())
                    )
                except OSError:
                    raise DevError(
                        "Cannot inspect legacy bind storage. Make a backup and explicitly migrate/archive it before installing; no replacement will be provisioned."
                    ) from None
                if has_data:
                    raise DevError(
                        "Legacy bind data exists under docker_data. Make a backup and explicitly migrate/archive it before installing; no empty replacement will be provisioned."
                    )
        suffix = hashlib.sha256(str(self.root).encode()).hexdigest()[:10]
        project = "agenthub-" + suffix
        config = dict(
            known_config
            or {
                "project": project,
                "postgres_volume": project + "-postgres",
                "redis_volume": project + "-redis",
                "postgres_container": project + "-postgres",
                "redis_container": project + "-redis",
            }
        )
        for kind in ("postgres", "redis"):
            config.setdefault(kind + "_external", False)

        def metadata(command):
            raw = self.execute(command, capture=True, allow_failure=True)
            try:
                data = json.loads(raw)
                if isinstance(data, list):
                    data = data[0] if data else None
                return data if isinstance(data, dict) else None
            except (ValueError, TypeError):
                return None

        owned, foreign = {}, False
        for kind, name, destination in (
            ("postgres", "agenthub-postgres", "/var/lib/postgresql/data"),
            ("redis", "agenthub-redis", "/data"),
        ):
            data = metadata(
                [
                    "docker",
                    "inspect",
                    name,
                    "--format",
                    '{"Name":{{json .Name}},"Config":{"Labels":{{json .Config.Labels}}},"Mounts":{{json .Mounts}}}',
                ]
            )
            if not data:
                continue
            labels = data.get("Config", {}).get("Labels") or {}
            working_dir = labels.get("com.docker.compose.project.working_dir")
            if (
                labels.get("com.docker.compose.project") != "agenthub-dev"
                or not working_dir
                or Path(working_dir).resolve() not in (self.backend, self.root)
            ):
                foreign = True
                continue
            mounts = [
                mount
                for mount in data.get("Mounts", [])
                if mount.get("Destination") == destination
            ]
            if (
                len(mounts) != 1
                or mounts[0].get("Type") != "volume"
                or not mounts[0].get("Name")
            ):
                raise DevError(
                    "Legacy container uses bind or ambiguous storage. Make a backup and explicitly migrate its data before installing; no empty replacement will be provisioned."
                )
            owned[kind] = mounts[0]["Name"]
        if foreign:
            if owned or adopt_legacy_volumes or config["project"] == "agenthub-dev":
                raise DevError(
                    "Legacy containers belong to another checkout; refusing ambiguous storage ownership"
                )
            return config

        expected_names = {
            kind: "agenthub-dev_agenthub-" + kind + "-data"
            for kind in ("postgres", "redis")
        }
        listed = self.execute(
            [
                "docker",
                "volume",
                "ls",
                "--filter",
                "label=com.docker.compose.project=agenthub-dev",
                "--format",
                "{{.Name}}",
            ],
            capture=True,
        ).splitlines()
        listed = [name.strip() for name in listed if name.strip()]
        candidates = {"postgres": [], "redis": []}
        for name in sorted(set(listed) | set(expected_names.values())):
            data = metadata(
                [
                    "docker",
                    "volume",
                    "inspect",
                    name,
                    "--format",
                    '{"Name":{{json .Name}},"Labels":{{json .Labels}}}',
                ]
            )
            if not data:
                if name in listed:
                    raise DevError(
                        "Cannot validate retained volume metadata; refusing to provision replacement storage"
                    )
                continue
            labels = data.get("Labels") or {}
            kind = next(
                (
                    kind
                    for kind in candidates
                    if labels.get("com.docker.compose.volume")
                    == "agenthub-" + kind + "-data"
                ),
                None,
            )
            if labels.get("com.docker.compose.project") != "agenthub-dev" or not kind:
                if name in expected_names.values():
                    raise DevError(
                        "Known legacy volume has conflicting ownership labels; refusing to adopt it"
                    )
                continue
            owner = labels.get("com.agenthub.root") or labels.get(
                "com.docker.compose.project.working_dir"
            )
            if owner and Path(owner).resolve() not in (self.root, self.backend):
                raise DevError(
                    "Retained volume belongs to another checkout; refusing to adopt it"
                )
            candidates[kind].append((name, bool(owner)))
        for kind, matches in candidates.items():
            names = {name for name, _ in matches}
            if kind in owned:
                names.add(owned[kind])
            if len(names) > 1:
                raise DevError(
                    "Ambiguous retained volumes exist for "
                    + kind
                    + "; verify ownership and backup data before installing"
                )
            if matches:
                name, owner_proven = matches[0]
                remembered = known_config and known_config.get(kind + "_volume") == name
                if not (owner_proven or owned or remembered):
                    if not adopt_legacy_volumes or name != expected_names[kind]:
                        raise DevError(
                            "Retained legacy volume ownership is not tied to this checkout. After verifying its exact project/volume labels, rerun install --adopt-legacy-volumes. No files or containers changed."
                        )
                owned[kind] = name
        if owned:
            config["project"] = "agenthub-dev"
            config.update(
                {
                    "postgres_container": "agenthub-postgres",
                    "redis_container": "agenthub-redis",
                }
            )
            for kind, name in owned.items():
                config[kind + "_volume"] = name
                config[kind + "_external"] = True
        return config

    def compose_document(self, config):
        return {
            "services": {
                "agenthub-db": {
                    "image": "pgvector/pgvector:0.8.7-pg16",
                    "container_name": config["postgres_container"],
                    "ports": ["127.0.0.1:5432:5432"],
                    "environment": {
                        "POSTGRES_USER": "agenthub_user",
                        "POSTGRES_DB": "agenthub",
                        "POSTGRES_PASSWORD": "${POSTGRES_PASSWORD:?Set POSTGRES_PASSWORD in backend .env.local}",
                    },
                    "volumes": ["postgres:/var/lib/postgresql/data"],
                    "healthcheck": {
                        "test": [
                            "CMD-SHELL",
                            "pg_isready -U agenthub_user -d agenthub",
                        ],
                        "interval": "2s",
                        "timeout": "3s",
                        "retries": 30,
                    },
                },
                "agenthub-redis": {
                    "image": "redis:7-alpine",
                    "container_name": config["redis_container"],
                    "ports": ["127.0.0.1:6379:6379"],
                    "command": ["redis-server", "--appendonly", "yes"],
                    "volumes": ["redis:/data"],
                    "healthcheck": {
                        "test": ["CMD", "redis-cli", "ping"],
                        "interval": "2s",
                        "timeout": "3s",
                        "retries": 30,
                    },
                },
            },
            "volumes": {
                kind: {
                    "name": config[kind + "_volume"],
                    **(
                        {"external": True}
                        if config.get(kind + "_external", False)
                        else {}
                    ),
                }
                for kind in ("postgres", "redis")
            },
            "networks": {"default": {"name": "agenthub-local", "external": True}},
        }

    def compose(self):
        config_path = self.state / "config.json"
        if not config_path.exists():
            raise DevError("Run install before managing the local database")
        config = json.loads(config_path.read_text())
        return [
            "docker",
            "compose",
            "--project-name",
            config["project"],
            "--env-file",
            str(self.backend / ".env.local"),
            "-f",
            str(self.state / "compose.yaml"),
        ]

    def sync_trace(self):
        self.execute(
            [
                "uv",
                "sync",
                "--locked",
                "--extra",
                "dev",
                "--extra",
                "integration",
            ],
            cwd=self.trace,
        )

    def ensure_reference(self):
        pin = self.trace / ".reference-docs-revision"
        if not pin.is_file() or not re.fullmatch(
            r"[0-9a-fA-F]{40}", pin.read_text().strip()
        ):
            raise DevError(
                "AgentTrace .reference-docs-revision must contain one full 40-character Git commit SHA"
            )
        revision = pin.read_text().strip().lower()
        reference = self.trace / "docs/reference"
        if reference.is_symlink():
            raise DevError(
                "docs/reference is a symlink. Remove only the reviewed symlink explicitly, then rerun install; its target is never checked out or modified."
            )
        if reference.exists():
            try:
                top = self.execute(
                    ["git", "rev-parse", "--show-toplevel"], cwd=reference, capture=True
                ).strip()
            except DevError:
                raise DevError(
                    "Existing docs/reference is not a Git checkout; preserve or move it explicitly before installing"
                ) from None
            if Path(top).resolve() != reference.resolve():
                raise DevError(
                    "Existing docs/reference is not an independent Git checkout; refusing to overwrite it"
                )
            if self.execute(
                ["git", "status", "--porcelain"], cwd=reference, capture=True
            ).strip():
                raise DevError(
                    "Existing docs/reference is dirty; preserve or commit its changes before installing"
                )
            current = self.execute(
                ["git", "rev-parse", "HEAD"], cwd=reference, capture=True
            ).strip()
            if current == revision:
                return
            common = self.execute(
                ["git", "rev-parse", "--git-common-dir"], cwd=reference, capture=True
            ).strip()
            source_common = self.execute(
                ["git", "rev-parse", "--git-common-dir"], cwd=self.docs, capture=True
            ).strip()
            if (reference / common).resolve() != (self.docs / source_common).resolve():
                raise DevError(
                    "Existing docs/reference belongs to another Git repository; move it explicitly before installing the pinned worktree"
                )
        try:
            self.execute(
                ["git", "cat-file", "-e", revision + "^{commit}"],
                cwd=self.docs,
                capture=True,
            )
        except DevError:
            self.execute(
                ["git", "fetch", "--no-tags", "origin", revision], cwd=self.docs
            )
            self.execute(
                ["git", "cat-file", "-e", revision + "^{commit}"],
                cwd=self.docs,
                capture=True,
            )
        if reference.exists():
            self.execute(["git", "checkout", "--detach", revision], cwd=reference)
        else:
            reference.parent.mkdir(parents=True, exist_ok=True)
            self.execute(
                ["git", "worktree", "add", "--detach", str(reference), revision],
                cwd=self.docs,
            )

    def install(self, systemd=False, adopt_legacy_volumes=False):
        self.database_settings(allow_missing=True)
        self.preflight()
        config_path = self.state / "config.json"
        known = json.loads(config_path.read_text()) if config_path.exists() else None
        config = self.discover_storage(adopt_legacy_volumes, known)
        self.ensure_reference()
        self.environment()
        self.state.mkdir(mode=0o700, exist_ok=True)
        config["mode"] = "systemd" if systemd else "portable"
        config_path.write_text(json.dumps(config, indent=2) + "\n")
        (self.state / "compose.yaml").write_text(
            json.dumps(self.compose_document(config), indent=2) + "\n"
        )
        self.sync_trace()
        self.execute(
            [
                "uv",
                "run",
                "--locked",
                "--no-sync",
                "python",
                "scripts/quality.py",
                "hooks",
            ],
            cwd=self.trace,
        )
        self.execute(["npm", "ci"], cwd=self.frontend)
        if self.docs_locked():
            self.execute(["uv", "sync", "--locked"], cwd=self.docs)
        else:
            self.execute(
                [
                    "uv",
                    "venv",
                    "--allow-existing",
                    "--python",
                    "3.12.11",
                    str(self.docs / ".venv"),
                ]
            )
            self.execute(
                [
                    "uv",
                    "pip",
                    "install",
                    "--python",
                    str(self.docs / ".venv/bin/python"),
                    "-r",
                    str(self.docs / "requirements.txt"),
                ]
            )
        (self.root / "agenthub.code-workspace").write_text(
            json.dumps(self.workspace(), indent=2) + "\n"
        )
        units_dir = self.state / "systemd"
        units_dir.mkdir(exist_ok=True)
        for name, content in self.systemd_units().items():
            (units_dir / name).write_text(content)
        if systemd:
            self.install_systemd(units_dir)
        print(
            "Installed. Existing environment files were preserved. Open agenthub.code-workspace; run start or debug."
        )

    def service_command(self, service):
        python = str(self.trace / ".venv/bin/python")
        if service == "api":
            return [
                python,
                "-m",
                "uvicorn",
                "agenttrace.app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8000",
            ], self.trace
        if service == "worker":
            return [python, "-m", "agenttrace.app.worker"], self.trace
        if service == "frontend":
            return [
                self.tool("node"),
                str(self.frontend / "node_modules/vite/bin/vite.js"),
                "--host",
                "127.0.0.1",
                "--port",
                "5173",
                "--strictPort",
            ], self.frontend
        if service == "backend":
            jars = sorted((self.backend / "build/libs").glob("*.jar"))
            jars = [jar for jar in jars if not jar.name.endswith("-plain.jar")]
            if len(jars) != 1:
                raise DevError(
                    "Expected one executable backend JAR; run build and remove obsolete build outputs if necessary"
                )
            return [self.tool("java"), "-jar", str(jars[0])], self.backend
        raise DevError("Unknown service: " + service)

    def run(self, service):
        command, cwd = self.service_command(service)
        self.execute(command, cwd=cwd, env=self.runtime_environment(service))

    def build(self):
        # Always invoke Gradle: its incremental inputs, not JAR existence, decide freshness.
        self.execute([str(self.backend / "gradlew"), "bootJar"], cwd=self.backend)

    def db(self, action):
        if action == "start":
            self.database_settings()
            self.execute(
                ["docker", "network", "inspect", "agenthub-local"],
                capture=True,
                allow_failure=True,
            )
            # Create only when inspect reports absence, without swallowing real create errors.
            found = self.execute(
                [
                    "docker",
                    "network",
                    "ls",
                    "--filter",
                    "name=^agenthub-local$",
                    "--format",
                    "{{.Name}}",
                ],
                capture=True,
            )
            if "agenthub-local" not in found.splitlines():
                self.execute(
                    ["docker", "network", "create", "agenthub-local"], capture=True
                )
            self.execute(
                [*self.compose(), "up", "-d", "--wait", "--wait-timeout", "90"],
                env={**os.environ, **read_env(self.backend / ".env.local")},
            )
        else:
            self.execute([*self.compose(), action])

    def ensure_ports(self, ports=(8080, 8000, 5173)):
        for port in ports:
            with socket.socket() as connection:
                # Match HTTP servers' address reuse: closed connections in TIME_WAIT
                # must not block restart, while an active listener still rejects bind.
                connection.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    connection.bind(("127.0.0.1", port))
                except OSError:
                    raise DevError(
                        f"Port {port} is occupied. Stop the existing managed or IDE service before starting."
                    ) from None

    def wait_http(self, service, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.alive(service):
                raise DevError(
                    f"{service} exited before becoming healthy; run logs {service}"
                )
            try:
                with urlopen(HEALTH[service], timeout=2) as response:
                    if 200 <= response.status < 300:
                        return
            except (OSError, URLError):
                pass
            time.sleep(0.25)
        raise DevError(f"{service} health timed out; run logs {service}")

    def start(self):
        self.database_settings()
        self.preflight()
        for service in SERVICES:
            if self.alive(service):
                raise DevError(
                    f"{service} is already managed; use restart or stop it explicitly"
                )
        self.ensure_ports()
        self.sync_trace()
        self.db("start")
        self.build()
        acquired = []
        try:
            # Backend Flyway migrates first; Python startup is validation only.
            self.launch("backend")
            acquired.append("backend")
            self.wait_http("backend", timeout=90)
            self.execute(
                [
                    "uv",
                    "run",
                    "--locked",
                    "--no-sync",
                    "python",
                    "-c",
                    "from agenttrace.config import get_settings; from agenttrace.services.database import init_database; init_database(get_settings().database_url)",
                ],
                cwd=self.trace,
                env=self.runtime_environment("api"),
            )
            for service in ("api", "worker", "frontend"):
                self.launch(service)
                acquired.append(service)
                if service == "worker":
                    self.wait_worker()
                if service in HEALTH:
                    self.wait_http(service)
        except BaseException:
            if acquired:
                self.stop_apps(list(reversed(acquired)))
            raise
        print("Ready: frontend http://localhost:5173; backend :8080; AgentTrace :8000")

    def wait_worker(self, timeout=60, poll_interval=0.25):
        deadline = time.monotonic() + timeout
        env = self.runtime_environment("worker")
        while time.monotonic() < deadline:
            if not self.alive("worker"):
                raise DevError("worker exited before becoming ready; run logs worker")
            try:
                self.execute(
                    [
                        str(self.trace / ".venv/bin/python"),
                        "-m",
                        "agenttrace.app.worker_health",
                    ],
                    cwd=self.trace,
                    env=env,
                    capture=True,
                    timeout=min(5, max(0.01, deadline - time.monotonic())),
                )
                return
            except DevError:
                time.sleep(poll_interval)
        raise DevError("worker readiness timed out; run logs worker")

    def registry(self):
        path = self.state / "pids.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def process_matches(self, entry):
        try:
            os.kill(entry["pid"], 0)
        except (OSError, KeyError):
            return False
        command = self.execute(
            ["ps", "-p", str(entry["pid"]), "-o", "args="],
            capture=True,
            allow_failure=True,
        )
        return (
            entry["instance"] in command
            and str(self.backend / "dev/manage.py") in command
        )

    def alive(self, service):
        if self.systemd:
            return (
                self.execute(
                    ["systemctl", "--user", "is-active", UNITS[service]],
                    capture=True,
                    allow_failure=True,
                ).strip()
                == "active"
            )
        entry = self.registry().get(service)
        return bool(entry and self.process_matches(entry))

    def launch(self, service):
        if self.alive(service):
            raise DevError(service + " is already managed; use restart")
        if self.systemd:
            self.execute(["systemctl", "--user", "start", UNITS[service]])
            return
        entries = self.registry()
        if service in entries and self.process_matches(entries[service]):
            raise DevError(service + " is already managed; use restart")
        self.state.mkdir(mode=0o700, exist_ok=True)
        logs = self.state / "logs"
        logs.mkdir(mode=0o700, exist_ok=True)
        instance = secrets.token_hex(16)
        command = [
            sys.executable,
            str(self.backend / "dev/manage.py"),
            "--root",
            str(self.root),
            "run",
            service,
            "--instance",
            instance,
        ]
        with (logs / (service + ".log")).open("a") as output:
            child = subprocess.Popen(
                command,
                cwd=self.root,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        entries[service] = {"pid": child.pid, "instance": instance}
        self._children[service] = child
        (self.state / "pids.json").write_text(json.dumps(entries))

    def stop_apps(self, services=None):
        services = tuple(reversed(SERVICES) if services is None else services)
        if not services:
            return
        if self.systemd:
            self.execute(
                [
                    "systemctl",
                    "--user",
                    "stop",
                    *(UNITS[service] for service in services),
                ]
            )
            return
        entries = self.registry()
        for service in services:
            entry = entries.get(service)
            if entry and self.process_matches(entry):
                os.killpg(entry["pid"], signal.SIGTERM)
                deadline = time.monotonic() + 10
                while self.process_matches(entry) and time.monotonic() < deadline:
                    time.sleep(0.1)
                if self.process_matches(entry):
                    os.killpg(entry["pid"], signal.SIGKILL)
            entries.pop(service, None)
            child = self._children.pop(service, None)
            if child is not None:
                child.wait(timeout=5)
        if self.state.exists():
            (self.state / "pids.json").write_text(json.dumps(entries))

    def stop(self):
        self.stop_apps()
        if (self.state / "config.json").exists():
            self.db("stop")

    def debug(self, backend=False, worker_only=False):
        services = (
            ["worker"]
            if worker_only
            else ["api", "worker"] + (["backend"] if backend else [])
        )
        self.stop_apps(services)
        self.ensure_ports([] if worker_only else [8000] + ([8080] if backend else []))
        print(
            "Debug handoff ready. Start API on 127.0.0.1:8000 and worker from VS Code; start backend on 8080 in IntelliJ when requested. Frontend remains running."
        )

    def migrate(self, adopt_existing=False, reconcile_legacy=False):
        if not adopt_existing:
            raise DevError(
                "Fresh databases migrate during start. Existing databases require migrate --adopt-existing after backup and schema review."
            )
        required = (
            "SCHEMA_ADOPT_JDBC_URL",
            "SCHEMA_ADOPT_USERNAME",
            "SCHEMA_ADOPT_PASSWORD",
        )
        if not all(os.environ.get(key) for key in required):
            raise DevError(
                "Set SCHEMA_ADOPT_JDBC_URL, SCHEMA_ADOPT_USERNAME and SCHEMA_ADOPT_PASSWORD explicitly; values are never inferred or printed."
            )
        self.execute(
            [
                str(self.backend / "gradlew"),
                "schemaAdopt",
                *(["-PreconcileLegacy=true"] if reconcile_legacy else []),
            ],
            cwd=self.backend,
        )

    def systemd_units(self):
        script = self.backend / "dev/manage.py"
        result = {}
        for service in SERVICES:
            command = [
                sys.executable,
                str(script),
                "--root",
                str(self.root),
                "run",
                service,
            ]
            result[UNITS[service]] = "\n".join(
                [
                    "[Unit]",
                    "Description=AgentHub local " + service,
                    "[Service]",
                    "Type=simple",
                    "WorkingDirectory=" + str(self.root).replace("%", "%%"),
                    "Environment=" + unit_quote("PATH=" + os.environ.get("PATH", "")),
                    *(
                        [
                            "Environment="
                            + unit_quote("JAVA_HOME=" + os.environ["JAVA_HOME"])
                        ]
                        if os.environ.get("JAVA_HOME")
                        else []
                    ),
                    "ExecStart="
                    + " ".join(unit_quote(argument) for argument in command),
                    "Restart=no",
                    "KillMode=control-group",
                    "TimeoutStopSec=15",
                    "",
                ]
            )
        # No Requires/PartOf relationships: debug can stop backend/API/worker independently.
        result["agenthub-dev.target"] = (
            "[Unit]\nDescription=AgentHub local development\nWants="
            + " ".join(UNITS.values())
            + "\n"
        )
        return result

    def install_systemd(self, source):
        if not sys.platform.startswith("linux"):
            raise DevError(
                "--systemd is Linux-only; use portable start or run on macOS"
            )
        self.tool("systemctl")
        destination = (
            Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
            / "systemd/user"
        )
        destination.mkdir(parents=True, exist_ok=True)
        for path in source.iterdir():
            shutil.copyfile(path, destination / path.name)
        self.execute(["systemctl", "--user", "daemon-reload"])

    def workspace(self):
        backend = "${workspaceFolder:Backend}"
        trace = "${workspaceFolder:AgentTrace}"
        tasks = []
        for action in ("start", "stop", "status", "debug", "check"):
            tasks.append(
                {
                    "label": "AgentHub: " + action,
                    "type": "process",
                    "command": "python3",
                    "args": [backend + "/dev/manage.py", action],
                    "problemMatcher": [],
                }
            )
        tasks.append(
            {
                "label": "AgentHub: debug worker",
                "type": "process",
                "command": "python3",
                "args": [backend + "/dev/manage.py", "debug", "--worker-only"],
                "problemMatcher": [],
            }
        )
        return {
            "folders": [
                {"name": name, "path": path}
                for name, path in [
                    ("Local setup", "."),
                    ("Backend", "agenthub-backend"),
                    ("Frontend", "agenthub-frontend"),
                    ("AgentTrace", "agenttrace"),
                    ("Docs", "docs"),
                ]
            ],
            "settings": {
                "java.jdt.ls.java.home": "${env:JAVA_HOME}",
                "java.configuration.runtimes": [
                    {"name": "JavaSE-21", "path": "${env:JAVA_HOME}", "default": True}
                ],
                "files.watcherExclude": {
                    "**/.venv/**": True,
                    "**/node_modules/**": True,
                    "**/build/**": True,
                },
                "search.exclude": {
                    "**/.venv": True,
                    "**/node_modules": True,
                    "**/build": True,
                },
            },
            "tasks": {"version": "2.0.0", "tasks": tasks},
            "launch": {
                "version": "0.2.0",
                "configurations": [
                    {
                        "name": "AgentTrace API (8000)",
                        "type": "debugpy",
                        "request": "launch",
                        "python": trace + "/.venv/bin/python",
                        "module": "uvicorn",
                        "cwd": trace,
                        "args": [
                            "agenttrace.app.main:app",
                            "--host",
                            "127.0.0.1",
                            "--port",
                            "8000",
                        ],
                        "envFile": trace + "/.env",
                        "preLaunchTask": "AgentHub: debug",
                        "justMyCode": True,
                    },
                    {
                        "name": "AgentTrace worker",
                        "type": "debugpy",
                        "request": "launch",
                        "python": trace + "/.venv/bin/python",
                        "module": "agenttrace.app.worker",
                        "cwd": trace,
                        "envFile": trace + "/.env",
                        "preLaunchTask": "AgentHub: debug worker",
                        "justMyCode": True,
                    },
                ],
            },
            "extensions": {
                "recommendations": [
                    "ms-python.python",
                    "ms-python.debugpy",
                    "detachhead.basedpyright",
                    "charliermarsh.ruff",
                    "Vue.volar",
                    "dbaeumer.vscode-eslint",
                    "oxc.oxc-vscode",
                    "EditorConfig.EditorConfig",
                ]
            },
        }

    def docs_locked(self):
        return (self.docs / "uv.lock").is_file() and (
            self.docs / "pyproject.toml"
        ).is_file()

    def check(self, integration=False):
        self.sync_trace()
        self.execute(
            [
                "uv",
                "run",
                "--locked",
                "--no-sync",
                "python",
                "scripts/quality.py",
                "check",
            ],
            cwd=self.trace,
        )
        for arguments in (
            ["run", "check"],
            ["test"],
            ["run", "test:e2e"],
            ["run", "build"],
        ):
            self.execute(["npm", *arguments], cwd=self.frontend)
        self.execute(
            [str(self.backend / "gradlew"), "check", "bootJar"], cwd=self.backend
        )
        self.execute(
            [
                *(
                    ["uv", "run", "--locked", "python"]
                    if self.docs_locked()
                    else [str(self.docs / ".venv/bin/python")]
                ),
                "-m",
                "unittest",
                "discover",
                "-s",
                "harness/tests",
                "-v",
            ],
            cwd=self.docs,
        )
        self.execute(
            [sys.executable, "-m", "unittest", "discover", "-s", "dev/tests", "-v"],
            cwd=self.backend,
        )
        if integration:
            self.execute(
                [
                    "uv",
                    "run",
                    "--locked",
                    "--no-sync",
                    "python",
                    "scripts/quality.py",
                    "integration",
                ],
                cwd=self.trace,
            )
            self.execute(
                [str(self.backend / "gradlew"), "integrationTest"], cwd=self.backend
            )

    def status(self):
        if (self.state / "config.json").exists():
            self.execute([*self.compose(), "ps"])
        for service in SERVICES:
            print(service + ": " + ("running" if self.alive(service) else "stopped"))

    def logs(self, service=None):
        services = [service] if service else SERVICES
        if self.systemd:
            self.execute(
                [
                    "journalctl",
                    "--user",
                    "--no-pager",
                    "-n",
                    "100",
                    *(
                        argument
                        for name in services
                        for argument in ["-u", UNITS[name]]
                    ),
                ]
            )
            return
        for name in services:
            path = self.state / "logs" / (name + ".log")
            print("--- " + name + " ---")
            print(
                "\n".join(path.read_text(errors="replace").splitlines()[-100:])
                if path.exists()
                else "No log yet"
            )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[2]
    )
    subparsers = parser.add_subparsers(dest="action", required=True)
    for action in (
        "install",
        "start",
        "stop",
        "restart",
        "status",
        "debug",
        "logs",
        "build",
        "check",
        "migrate",
        "run",
        "db",
    ):
        command = subparsers.add_parser(action)
        if action in ("install", "start", "stop", "restart", "status", "debug", "logs"):
            command.add_argument(
                "--systemd", action="store_true", help="Use installed Linux user units"
            )
        if action == "install":
            command.add_argument(
                "--adopt-legacy-volumes",
                action="store_true",
                help="Explicitly confirm ownership of retained agenthub-dev named volumes",
            )
        if action == "debug":
            command.add_argument(
                "--backend",
                action="store_true",
                help="Also stop backend for IntelliJ on port 8080",
            )
            command.add_argument(
                "--worker-only",
                action="store_true",
                help="Stop only the managed worker; leave the IDE API running",
            )
        if action == "check":
            command.add_argument("--integration", action="store_true")
        if action == "migrate":
            command.add_argument("--adopt-existing", action="store_true")
            command.add_argument(
                "--reconcile-legacy",
                action="store_true",
                help="Explicitly enable the validated legacy-schema reconciliation",
            )
        if action in ("run", "logs"):
            command.add_argument(
                "service", choices=SERVICES, nargs=None if action == "run" else "?"
            )
        if action == "run":
            command.add_argument("--instance", help=argparse.SUPPRESS)
        if action == "db":
            command.add_argument("operation", choices=("start", "stop", "ps"))
    arguments = parser.parse_args(argv)
    kit = Kit(arguments.root)
    kit.systemd = getattr(arguments, "systemd", False)
    config_path = kit.state / "config.json"
    if config_path.exists() and arguments.action != "install":
        kit.systemd = (
            kit.systemd or json.loads(config_path.read_text()).get("mode") == "systemd"
        )
    try:
        kit.layout()
        if arguments.action == "install":
            kit.install(kit.systemd, arguments.adopt_legacy_volumes)
        elif arguments.action == "debug":
            kit.debug(arguments.backend, arguments.worker_only)
        elif arguments.action == "check":
            kit.check(arguments.integration)
        elif arguments.action == "migrate":
            kit.migrate(arguments.adopt_existing, arguments.reconcile_legacy)
        elif arguments.action in ("run", "logs"):
            getattr(kit, arguments.action)(arguments.service)
        elif arguments.action == "db":
            kit.db(arguments.operation)
        elif arguments.action == "restart":
            kit.stop()
            kit.start()
        else:
            getattr(kit, arguments.action)()
    except DevError as error:
        print("agenthub-dev: " + str(error), file=sys.stderr)
        return error.code if 0 < error.code < 126 else 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
