"""Behavioral tests for the portable installer; never use a real daemon or database."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "manage.py"


class DevelopmentKitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agenthub path with spaces ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for repo in ("agenthub-backend", "agenthub-frontend", "agenttrace", "docs"):
            (self.root / repo).mkdir()
        spec = importlib.util.spec_from_file_location("agenthub_manage", SCRIPT)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.kit = self.module.Kit(self.root)

    def test_missing_repository_fails_before_creating_configuration(self):
        (self.root / "docs").rmdir()
        with self.assertRaisesRegex(self.module.DevError, "docs"):
            self.kit.layout()
        self.assertFalse(self.kit.state.exists())

    def test_missing_command_has_an_actionable_failure(self):
        with patch.object(self.module.shutil, "which", return_value=None):
            with self.assertRaisesRegex(self.module.DevError, "uv"):
                self.kit.tool("uv")

    def test_wrong_node_version_is_rejected(self):
        with (
            patch.object(self.kit, "tool", return_value="/tools/node"),
            patch.object(self.kit, "execute", return_value="v22.15.0\n"),
        ):
            with self.assertRaisesRegex(self.module.DevError, "24.22.3"):
                self.kit.preflight()

    def test_environment_generation_is_private_and_shared(self):
        self.kit.environment()
        backend = self.module.read_env(self.kit.backend / ".env.local")
        trace = self.module.read_env(self.kit.trace / ".env")
        self.assertIn(backend["POSTGRES_PASSWORD"], trace["DATABASE_URL"])
        self.assertGreaterEqual(len(backend["AGENTHUB_JWT_SECRET"]), 48)
        self.assertEqual(backend["AGENTHUB_TRANSLATION_ENABLED"], "false")
        self.assertEqual(backend["GITHUB_SYNC_ENABLED"], "false")
        self.assertEqual(trace["LANGSMITH_TRACING"], "false")
        self.assertEqual(trace["AGENTTRACE_OPENAI_API_KEY"], "")
        self.assertEqual(
            trace["AGENTTRACE_OPENAI_API_BASE"], "https://api.openai.com/v1"
        )
        for path in (
            self.kit.backend / ".env.local",
            self.kit.trace / ".env",
            self.kit.frontend / ".env.local",
        ):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_existing_environment_bytes_and_permissions_are_preserved(self):
        existing = self.kit.backend / ".env.local"
        content = (
            b'# private settings\r\nPOSTGRES_PASSWORD="keep-me"\r\nCUSTOM=value\r\n'
        )
        existing.write_bytes(content)
        existing.chmod(0o640)
        self.kit.environment()
        self.assertEqual(existing.read_bytes(), content)
        self.assertEqual(existing.stat().st_mode & 0o777, 0o640)
        trace = self.module.read_env(self.kit.trace / ".env")
        self.assertIn("keep-me", trace["DATABASE_URL"])

    def test_existing_trace_database_password_is_used_for_new_backend_file(self):
        (self.kit.trace / ".env").write_text(
            "DATABASE_URL=postgresql://agenthub_user:old%40password@localhost:5432/agenthub\n"
        )
        self.kit.environment()
        self.assertEqual(
            self.module.read_env(self.kit.backend / ".env.local")["POSTGRES_PASSWORD"],
            "old@password",
        )

    def test_conflicting_existing_database_credentials_are_rejected_without_changes(
        self,
    ):
        backend = self.kit.backend / ".env.local"
        trace = self.kit.trace / ".env"
        backend.write_text("POSTGRES_PASSWORD=one\n")
        trace.write_text(
            "DATABASE_URL=postgresql://agenthub_user:two@localhost:5432/agenthub\n"
        )
        with self.assertRaisesRegex(self.module.DevError, "credentials"):
            self.kit.environment()
        self.assertEqual(backend.read_text(), "POSTGRES_PASSWORD=one\n")

    def test_invalid_existing_environment_is_preserved_and_rejected(self):
        path = self.kit.backend / ".env.local"
        path.write_text("# existing settings without a database password\n")
        with self.assertRaisesRegex(self.module.DevError, "POSTGRES_PASSWORD"):
            self.kit.environment()
        self.assertEqual(
            path.read_text(), "# existing settings without a database password\n"
        )
        self.assertFalse((self.kit.trace / ".env").exists())

    def test_managed_database_rejects_all_trace_endpoint_mismatches_before_writes(self):
        backend = self.kit.backend / ".env.local"
        trace = self.kit.trace / ".env"
        backend.write_text("POSTGRES_PASSWORD=private-fixture\n")
        urls = [
            "postgresql://agenthub_user:private-fixture@remote.invalid:5432/agenthub",
            "postgresql://agenthub_user:private-fixture@localhost:5433/agenthub",
            "postgresql://agenthub_user:private-fixture@localhost:0/agenthub",
            "postgresql://agenthub_user:private-fixture@localhost:5432/another",
            "postgresql://another:private-fixture@localhost:5432/agenthub",
            "mysql://agenthub_user:private-fixture@localhost:5432/agenthub",
            "postgresql://agenthub_user@localhost:5432/agenthub",
            "postgresql://agenthub_user:private-fixture@localhost:5432/agenthub?host=remote.invalid",
        ]
        for url in urls:
            with self.subTest(url=url):
                original = "DATABASE_URL=" + url + "\n"
                trace.write_text(original)
                with self.assertRaises(self.module.DevError) as raised:
                    self.kit.environment()
                self.assertNotIn("private-fixture", str(raised.exception))
                self.assertEqual(trace.read_text(), original)
                self.assertFalse((self.kit.frontend / ".env.local").exists())

    def test_backend_properties_and_process_overrides_are_checked_before_start(self):
        self.kit.environment()
        backend = self.kit.backend / ".env.local"
        original = backend.read_text()
        overrides = [
            ("spring.datasource.url", "jdbc:postgresql://remote.invalid:5432/agenthub"),
            ("spring.datasource.username", "another"),
            ("spring.datasource.password", "private-conflict"),
        ]
        for key, value in overrides:
            with self.subTest(key=key):
                backend.write_text(original + key + ": " + value + "\n")
                with (
                    self.assertRaises(self.module.DevError),
                    patch.object(self.kit, "preflight"),
                    patch.object(self.kit, "ensure_ports"),
                    patch.object(self.kit, "db") as db,
                    patch.object(self.kit, "launch") as launch,
                ):
                    self.kit.start()
                db.assert_not_called()
                launch.assert_not_called()
        backend.write_text(original)
        for key, value in [
            ("SPRING_DATASOURCE_URL", "jdbc:postgresql://remote.invalid:5432/agenthub"),
            ("SPRING_DATASOURCE_USERNAME", "another"),
            ("SPRING_DATASOURCE_PASSWORD", "private-conflict"),
            (
                "DATABASE_URL",
                "postgresql://agenthub_user:private-fixture@remote.invalid:5432/agenthub",
            ),
        ]:
            with self.subTest(key=key), patch.dict(os.environ, {key: value}):
                with (
                    self.assertRaises(self.module.DevError),
                    patch.object(self.kit, "preflight"),
                    patch.object(self.kit, "ensure_ports"),
                    patch.object(self.kit, "db") as db,
                    patch.object(self.kit, "launch") as launch,
                ):
                    self.kit.start()
                db.assert_not_called()
                launch.assert_not_called()

    def test_compose_uses_loopback_ports_pinned_image_and_named_volumes(self):
        data = self.kit.compose_document(
            {
                "project": "test-project",
                "postgres_volume": "pg-data",
                "redis_volume": "redis-data",
                "postgres_container": "pg-test",
                "redis_container": "redis-test",
            }
        )
        self.assertEqual(
            data["services"]["agenthub-db"]["ports"], ["127.0.0.1:5432:5432"]
        )
        self.assertEqual(
            data["services"]["agenthub-redis"]["ports"], ["127.0.0.1:6379:6379"]
        )
        self.assertEqual(
            data["services"]["agenthub-db"]["image"], "pgvector/pgvector:0.8.7-pg16"
        )
        self.assertEqual(data["volumes"]["postgres"]["name"], "pg-data")
        self.assertEqual(data["networks"]["default"]["name"], "agenthub-local")

    def test_existing_volume_names_are_discovered_only_for_the_same_checkout(self):
        metadata = {
            "Name": "/agenthub-postgres",
            "Config": {
                "Labels": {
                    "com.docker.compose.project": "agenthub-dev",
                    "com.docker.compose.project.working_dir": str(self.kit.backend),
                }
            },
            "Mounts": [
                {
                    "Type": "volume",
                    "Name": "existing-postgres",
                    "Destination": "/var/lib/postgresql/data",
                }
            ],
        }

        def inspect_result(command, **kwargs):
            if command[1:3] == ["volume", "ls"]:
                return ""
            return json.dumps([metadata]) if command[2] == "agenthub-postgres" else "[]"

        with patch.object(self.kit, "execute", side_effect=inspect_result):
            config = self.kit.discover_storage()
        self.assertEqual(config["postgres_volume"], "existing-postgres")
        self.assertEqual(config["postgres_container"], "agenthub-postgres")
        metadata["Config"]["Labels"]["com.docker.compose.project.working_dir"] = (
            "/another/checkout"
        )
        with patch.object(self.kit, "execute", side_effect=inspect_result):
            self.assertNotEqual(
                self.kit.discover_storage()["postgres_volume"], "existing-postgres"
            )

    def test_backend_process_receives_loopback_binding_from_generated_environment(self):
        self.kit.environment()
        libs = self.kit.backend / "build/libs"
        libs.mkdir(parents=True)
        (libs / "application.jar").write_bytes(b"jar fixture")
        java = self.root / "fake-java"
        received = self.root / "bound-address"
        java.write_text(
            "#!"
            + sys.executable
            + "\nimport os,pathlib\npathlib.Path("
            + repr(str(received))
            + ').write_text(os.environ.get("SERVER_ADDRESS", ""))\n'
        )
        java.chmod(0o755)
        with patch.object(self.kit, "tool", return_value=str(java)):
            self.kit.run("backend")
        self.assertEqual(received.read_text(), "127.0.0.1")

    def test_reference_worktree_is_pinned_without_moving_sibling_docs_head(self):
        def git(*args):
            return subprocess.check_output(
                [
                    "git",
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.invalid",
                    *args,
                ],
                cwd=self.kit.docs,
                text=True,
            ).strip()

        git("init", "-q")
        (self.kit.docs / "document.txt").write_text("pinned content")
        git("add", "document.txt")
        git("commit", "-qm", "pinned")
        pinned = git("rev-parse", "HEAD")
        (self.kit.docs / "document.txt").write_text("newer content")
        git("commit", "-qam", "newer")
        current = git("rev-parse", "HEAD")
        (self.kit.trace / ".reference-docs-revision").write_text(pinned + "\n")
        self.kit.ensure_reference()
        reference = self.kit.trace / "docs/reference"
        self.assertEqual((reference / "document.txt").read_text(), "pinned content")
        self.assertEqual(git("rev-parse", "HEAD"), current)
        self.kit.ensure_reference()
        (reference / "document.txt").write_text("local work must survive")
        (self.kit.trace / ".reference-docs-revision").write_text(current + "\n")
        with self.assertRaisesRegex(self.module.DevError, "dirty"):
            self.kit.ensure_reference()
        self.assertEqual(
            (reference / "document.txt").read_text(), "local work must survive"
        )
        self.assertEqual(git("rev-parse", "HEAD"), current)

    def test_reference_symlink_is_rejected_without_touching_its_target(self):
        (self.kit.trace / ".reference-docs-revision").write_text("a" * 40)
        reference = self.kit.trace / "docs/reference"
        reference.parent.mkdir()
        reference.symlink_to(self.kit.docs, target_is_directory=True)
        with self.assertRaisesRegex(self.module.DevError, "symlink"):
            self.kit.ensure_reference()
        self.assertTrue(reference.is_symlink())

    def test_native_commands_keep_paths_with_spaces_as_single_arguments(self):
        with patch.object(self.kit, "tool", side_effect=lambda name: "/tools/" + name):
            command, cwd = self.kit.service_command("api")
        self.assertIn(str(self.kit.trace / ".venv/bin/python"), command)
        self.assertEqual(cwd, self.kit.trace)
        self.assertIn("127.0.0.1", command)

    def test_build_always_invokes_gradle_even_when_a_jar_already_exists(self):
        libs = self.kit.backend / "build/libs"
        libs.mkdir(parents=True)
        (libs / "old.jar").write_bytes(b"old")
        with patch.object(self.kit, "execute") as execute:
            self.kit.build()
            self.kit.build()
        self.assertEqual(
            [call.args[0][-1] for call in execute.call_args_list],
            ["bootJar", "bootJar"],
        )

    def test_command_exit_status_propagates_without_leaking_environment(self):
        with patch.object(
            self.module.subprocess,
            "run",
            return_value=subprocess.CompletedProcess(
                ["fake"], 7, "secret-value", "secret-value"
            ),
        ):
            with self.assertRaises(self.module.DevError) as raised:
                self.kit.execute(["fake"], env={"PASSWORD": "secret-value"})
        self.assertEqual(raised.exception.code, 7)
        self.assertNotIn("secret-value", str(raised.exception))

    def test_failed_build_never_launches_applications(self):
        self.kit.environment()
        with (
            patch.object(self.kit, "preflight"),
            patch.object(self.kit, "db"),
            patch.object(self.kit, "sync_trace"),
            patch.object(self.kit, "ensure_ports"),
            patch.object(
                self.kit, "build", side_effect=self.module.DevError("build failed", 9)
            ),
            patch.object(self.kit, "launch") as launch,
        ):
            with self.assertRaises(self.module.DevError) as raised:
                self.kit.start()
        self.assertEqual(raised.exception.code, 9)
        launch.assert_not_called()

    def test_health_failure_stops_started_services_and_propagates(self):
        self.kit.environment()
        with (
            patch.object(self.kit, "preflight"),
            patch.object(self.kit, "db"),
            patch.object(self.kit, "sync_trace"),
            patch.object(self.kit, "ensure_ports"),
            patch.object(self.kit, "build"),
            patch.object(self.kit, "launch"),
            patch.object(
                self.kit, "wait_http", side_effect=self.module.DevError("health failed")
            ),
            patch.object(self.kit, "stop_apps") as stop,
        ):
            with self.assertRaisesRegex(self.module.DevError, "health failed"):
                self.kit.start()
        stop.assert_called_once_with(["backend"])

    def test_preexisting_worker_is_never_stopped_by_a_failed_start(self):
        self.kit.environment()
        with (
            patch.object(self.kit, "preflight"),
            patch.object(self.kit, "ensure_ports"),
            patch.object(
                self.kit, "alive", side_effect=lambda service: service == "worker"
            ),
            patch.object(self.kit, "db") as db,
            patch.object(self.kit, "stop_apps") as stop,
        ):
            with self.assertRaisesRegex(self.module.DevError, "already"):
                self.kit.start()
        db.assert_not_called()
        stop.assert_not_called()

    def test_worker_readiness_retries_pending_health_and_uses_private_runtime_environment(
        self,
    ):
        self.kit.environment()
        interpreter = self.kit.trace / ".venv/bin/python"
        interpreter.parent.mkdir(parents=True)
        count = self.root / "health-count"
        interpreter.write_text(
            "#!"
            + sys.executable
            + "\nimport os,pathlib,sys\np=pathlib.Path("
            + repr(str(count))
            + ")\nn=int(p.read_text()) if p.exists() else 0\np.write_text(str(n+1))\nassert os.getcwd() == "
            + repr(str(self.kit.trace))
            + '\nassert os.environ["DATABASE_URL"].startswith("postgresql://agenthub_user:")\nsys.exit(1 if n == 0 else 0)\n'
        )
        interpreter.chmod(0o755)
        with patch.object(self.kit, "alive", return_value=True):
            self.kit.wait_worker(timeout=2, poll_interval=0.01)
        self.assertEqual(count.read_text(), "2")

    def test_worker_readiness_that_never_succeeds_times_out(self):
        self.kit.environment()
        with (
            patch.object(self.kit, "alive", return_value=True),
            patch.object(
                self.kit, "execute", side_effect=self.module.DevError("pending", 1)
            ),
        ):
            with self.assertRaisesRegex(self.module.DevError, "readiness timed out"):
                self.kit.wait_worker(timeout=0.03, poll_interval=0.005)

    def test_worker_readiness_failure_rolls_back_only_acquired_services(self):
        self.kit.environment()
        with (
            patch.object(self.kit, "preflight"),
            patch.object(self.kit, "alive", return_value=False),
            patch.object(self.kit, "ensure_ports"),
            patch.object(self.kit, "sync_trace"),
            patch.object(self.kit, "db"),
            patch.object(self.kit, "build"),
            patch.object(self.kit, "execute"),
            patch.object(self.kit, "launch"),
            patch.object(self.kit, "wait_http"),
            patch.object(
                self.kit,
                "wait_worker",
                side_effect=self.module.DevError("worker not ready"),
            ),
            patch.object(self.kit, "stop_apps") as stop,
        ):
            with self.assertRaisesRegex(self.module.DevError, "worker not ready"):
                self.kit.start()
        stop.assert_called_once_with(["worker", "api", "backend"])

    def test_occupied_application_port_is_rejected(self):
        import socket

        for reuse_address in (False, True):
            with self.subTest(reuse_address=reuse_address), socket.socket() as occupied:
                occupied.setsockopt(
                    socket.SOL_SOCKET, socket.SO_REUSEADDR, reuse_address
                )
                occupied.bind(("127.0.0.1", 0))
                occupied.listen()
                with self.assertRaisesRegex(self.module.DevError, "occupied"):
                    self.kit.ensure_ports([occupied.getsockname()[1]])

    def test_closed_http_listener_does_not_block_immediate_restart(self):
        import socket

        # Uvicorn/Tomcat use address reuse. Actively close an accepted connection
        # first to leave the server port in TIME_WAIT after the listener exits.
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            address = listener.getsockname()
            with socket.create_connection(address, timeout=2) as client:
                accepted, _ = listener.accept()
                accepted.close()
                self.assertEqual(client.recv(1), b"")
        self.kit.ensure_ports([address[1]])

    def test_debug_stops_managed_api_and_worker_before_releasing_ports(self):
        events = []
        with (
            patch.object(
                self.kit,
                "stop_apps",
                side_effect=lambda services=None: events.append(tuple(services)),
            ),
            patch.object(
                self.kit,
                "ensure_ports",
                side_effect=lambda ports: events.append(tuple(ports)),
            ),
        ):
            self.kit.debug(backend=True)
        self.assertEqual(events, [("api", "worker", "backend"), (8000, 8080)])

    def test_adoption_is_explicit_and_requires_credentials(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(self.kit, "execute") as execute,
        ):
            with self.assertRaisesRegex(self.module.DevError, "SCHEMA_ADOPT"):
                self.kit.migrate(adopt_existing=True)
        execute.assert_not_called()

    def test_portable_process_is_started_and_stopped_without_touching_other_processes(
        self,
    ):
        self.kit.environment()
        script_dir = self.kit.backend / "dev"
        script_dir.mkdir()
        shutil.copyfile(SCRIPT, script_dir / "manage.py")
        interpreter = self.kit.trace / ".venv/bin/python"
        interpreter.parent.mkdir(parents=True)
        marker = self.root / "worker-started"
        interpreter.write_text(
            "#!"
            + sys.executable
            + "\nimport pathlib,time\npathlib.Path("
            + repr(str(marker))
            + ").touch()\ntime.sleep(30)\n"
        )
        interpreter.chmod(0o755)
        self.kit.launch("worker")
        entry = self.kit.registry()["worker"]
        try:
            deadline = time.monotonic() + 3
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(marker.exists(), "worker did not start")
            self.assertTrue(self.kit.alive("worker"))
            self.kit.stop_apps(["worker"])
            self.assertFalse(self.kit.alive("worker"))
            self.assertEqual(self.kit.registry(), {})
        finally:
            self.kit.stop_apps(["worker"])
            try:
                os.waitpid(entry["pid"], 0)
            except ChildProcessError:
                pass

    @unittest.skipUnless(
        shutil.which("docker"), "Docker Compose is optional for this validation"
    )
    def test_generated_compose_is_accepted_without_contacting_a_database(self):
        self.kit.environment()
        config = {
            "project": "test-checkout",
            "postgres_volume": "test-pg",
            "redis_volume": "test-redis",
            "postgres_container": "test-pg",
            "redis_container": "test-redis",
        }
        path = self.root / "compose.json"
        path.write_text(json.dumps(self.kit.compose_document(config)))
        result = subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                str(path),
                "--env-file",
                str(self.kit.backend / ".env.local"),
                "config",
                "--quiet",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_stop_never_removes_database_volumes(self):
        self.kit.state.mkdir()
        (self.kit.state / "config.json").write_text('{"project":"test"}')
        with (
            patch.object(self.kit, "stop_apps"),
            patch.object(self.kit, "execute") as execute,
        ):
            self.kit.stop()
        command = execute.call_args.args[0]
        self.assertEqual(command[-1], "stop")
        self.assertNotIn("down", command)
        self.assertNotIn("-v", command)

    def test_systemd_paths_are_escaped_and_do_not_bind_frontend_to_backend(self):
        with patch.object(self.kit, "tool", return_value="/tools/python3"):
            units = self.kit.systemd_units()
        self.assertIn("\\x20", units["agenthub-backend.service"])
        self.assertNotIn(
            "Requires=agenthub-backend.service", units["agenthub-frontend.service"]
        )
        self.assertNotIn(
            "PartOf=agenthub-dev.target", units["agenthub-frontend.service"]
        )

    @unittest.skipUnless(shutil.which("systemd-analyze"), "systemd-analyze is optional")
    def test_generated_units_are_accepted_by_systemd_with_spaces_in_checkout(self):
        files = []
        for name, content in self.kit.systemd_units().items():
            path = self.root / name
            path.write_text(content)
            files.append(str(path))
        result = subprocess.run(
            ["systemd-analyze", "--user", "verify", *files],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_migration_reconciliation_is_only_an_explicit_gradle_option(self):
        credentials = {
            "SCHEMA_ADOPT_JDBC_URL": "jdbc:postgresql://localhost/test",
            "SCHEMA_ADOPT_USERNAME": "test",
            "SCHEMA_ADOPT_PASSWORD": "private",
        }
        with (
            patch.dict(os.environ, credentials),
            patch.object(self.kit, "execute") as execute,
        ):
            self.kit.migrate(adopt_existing=True, reconcile_legacy=True)
        self.assertEqual(
            execute.call_args.args[0][-2:], ["schemaAdopt", "-PreconcileLegacy=true"]
        )

    def test_worker_debug_does_not_stop_an_already_running_ide_api(self):
        with (
            patch.object(self.kit, "stop_apps") as stop,
            patch.object(self.kit, "ensure_ports") as ports,
        ):
            self.kit.debug(worker_only=True)
        stop.assert_called_once_with(["worker"])
        ports.assert_called_once_with([])


class InstallerBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="real CLI with spaces ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ("agenthub-backend", "agenthub-frontend", "agenttrace", "docs"):
            (self.root / name).mkdir()
        (self.root / "agenttrace/.reference-docs-revision").write_text("a" * 40)
        self.tools = self.root / "fake tools"
        self.tools.mkdir()
        self.log = self.root / "calls.jsonl"
        program = """import json, os, pathlib, sys
name=pathlib.Path(sys.argv[0]).name
with open(os.environ['CALLS'], 'a') as output:
 output.write(json.dumps({'name':name,'args':sys.argv[1:],'cwd':os.getcwd()})+'\\n')
if os.environ.get('FAIL_TOOL') == name: sys.exit(17)
if name == 'node': print('v24.22.3')
elif name == 'java': print('openjdk version "21.0.5"')
elif name == 'docker':
 data=json.loads(pathlib.Path(os.environ['DOCKER_DATA']).read_text()) if os.environ.get('DOCKER_DATA') else {}
 if sys.argv[1:2] == ['inspect']: print(json.dumps(data.get('containers',{}).get(sys.argv[2],[])))
 elif sys.argv[1:3] == ['volume','ls']: print('\\n'.join(data.get('volumes',{})))
 elif sys.argv[1:3] == ['volume','inspect']: print(json.dumps(data.get('volumes',{}).get(sys.argv[3],[])))
elif name == 'uv' and sys.argv[1:2] == ['venv']:
 target=pathlib.Path(sys.argv[-1])/'bin'
 target.mkdir(parents=True,exist_ok=True)
 if not (target/'python').exists(): (target/'python').symlink_to(sys.executable)
"""
        for name in ("node", "java", "uv", "npm", "git", "docker"):
            path = self.tools / name
            path.write_text("#!" + sys.executable + "\n" + program)
            path.chmod(0o755)
        self.env = {**os.environ, "PATH": str(self.tools), "CALLS": str(self.log)}
        self.env.pop("JAVA_HOME", None)

    def install(self, extra_args=(), **env):
        return subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--root",
                str(self.root),
                "install",
                *extra_args,
            ],
            env={**self.env, **env},
            capture_output=True,
            text=True,
        )

    def docker_fixture(self, containers=None, volumes=None):
        path = self.root / "docker-metadata.json"
        path.write_text(
            json.dumps({"containers": containers or {}, "volumes": volumes or {}})
        )
        return {"DOCKER_DATA": str(path)}

    def legacy_volume(self, kind, owner=None):
        name = (
            "agenthub-dev_agenthub-"
            + ("postgres" if kind == "postgres" else "redis")
            + "-data"
        )
        labels = {
            "com.docker.compose.project": "agenthub-dev",
            "com.docker.compose.volume": "agenthub-" + kind + "-data",
        }
        if owner:
            labels["com.agenthub.root"] = str(owner)
        return name, {"Name": name, "Labels": labels}

    def test_retained_volumes_require_explicit_checkout_confirmation_without_owner_labels(
        self,
    ):
        volumes = dict([self.legacy_volume("postgres"), self.legacy_volume("redis")])
        env = self.docker_fixture(volumes=volumes)
        denied = self.install(**env)
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn("--adopt-legacy-volumes", denied.stderr)
        self.assertFalse((self.root / "agenthub-backend/.env.local").exists())
        result = self.install(extra_args=["--adopt-legacy-volumes"], **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads((self.root / ".agenthub-dev/config.json").read_text())
        self.assertEqual(
            config["postgres_volume"], "agenthub-dev_agenthub-postgres-data"
        )
        self.assertTrue(config["postgres_external"])
        self.assertTrue(config["redis_external"])

    def test_retained_volume_owner_metadata_allows_automatic_recovery(self):
        env = self.docker_fixture(
            volumes=dict([self.legacy_volume("postgres", self.root)])
        )
        result = self.install(**env)
        self.assertEqual(result.returncode, 0, result.stderr)
        compose = json.loads((self.root / ".agenthub-dev/compose.yaml").read_text())
        self.assertTrue(compose["volumes"]["postgres"]["external"])
        self.assertFalse(compose["volumes"]["redis"].get("external", False))

    def test_single_existing_container_does_not_mark_a_new_volume_external(self):
        container = {
            "Name": "/agenthub-postgres",
            "Config": {
                "Labels": {
                    "com.docker.compose.project": "agenthub-dev",
                    "com.docker.compose.project.working_dir": str(
                        self.root / "agenthub-backend"
                    ),
                }
            },
            "Mounts": [
                {
                    "Type": "volume",
                    "Name": "existing-pg",
                    "Destination": "/var/lib/postgresql/data",
                }
            ],
        }
        result = self.install(
            **self.docker_fixture(containers={"agenthub-postgres": container})
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        compose = json.loads((self.root / ".agenthub-dev/compose.yaml").read_text())
        self.assertEqual(
            compose["volumes"]["postgres"], {"name": "existing-pg", "external": True}
        )
        self.assertFalse(compose["volumes"]["redis"].get("external", False))

    def test_ambiguous_volumes_and_original_bind_data_fail_before_provisioning(self):
        name, volume = self.legacy_volume("postgres", self.root)
        duplicate = {**volume, "Name": "another-pg-volume"}
        result = self.install(
            **self.docker_fixture(
                volumes={name: volume, "another-pg-volume": duplicate}
            )
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "agenthub-backend/.env.local").exists())
        data = self.root / "agenthub-backend/docker_data/postgres/PG_VERSION"
        data.parent.mkdir(parents=True)
        data.write_text("16")
        result = self.install(**self.docker_fixture())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("backup", result.stderr)
        self.assertEqual(data.read_text(), "16")
        self.assertFalse((self.root / ".agenthub-dev").exists())

    def test_install_runs_real_subprocess_boundaries_in_checkout_with_spaces(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertIn(
            {
                "name": "npm",
                "args": ["ci"],
                "cwd": str(self.root / "agenthub-frontend"),
            },
            calls,
        )
        self.assertTrue(
            any(
                call["name"] == "uv"
                and call["args"][:2] == ["sync", "--locked"]
                and "--extra" in call["args"]
                for call in calls
            )
        )
        self.assertTrue((self.root / "agenthub.code-workspace").is_file())
        original = (self.root / "agenttrace/.env").read_bytes()
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual((self.root / "agenttrace/.env").read_bytes(), original)

    def test_installer_propagates_dependency_sync_failure_without_starting_services(
        self,
    ):
        result = self.install(FAIL_TOOL="npm")
        self.assertEqual(result.returncode, 17, result.stderr)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertFalse(
            any("up" in call["args"] or "start" in call["args"] for call in calls)
        )

    def test_docs_use_locked_sync_when_a_docs_lockfile_exists(self):
        (self.root / "docs/pyproject.toml").write_text('[project]\nname="docs"\n')
        (self.root / "docs/uv.lock").write_text("version = 1\n")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertIn(
            {
                "name": "uv",
                "args": ["sync", "--locked"],
                "cwd": str(self.root / "docs"),
            },
            calls,
        )
        self.assertFalse(
            any(
                call["name"] == "uv" and call["args"][:2] == ["pip", "install"]
                for call in calls
            )
        )


class CliTests(unittest.TestCase):
    def test_missing_checkout_returns_nonzero(self):
        with tempfile.TemporaryDirectory(prefix="empty checkout ") as root:
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--root", root, "status"],
                capture_output=True,
                text=True,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing", result.stderr)


if __name__ == "__main__":
    unittest.main()
