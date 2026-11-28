# Local development

Use this tracked development kit instead of the old untracked parent `dev`, `compose.local.yaml`, workspace, and `SETUP.txt` instructions. The commands below are run from `agenthub-backend`. They discover the parent installation directory; pass `--root "/path with spaces/AgentHub"` **before** the command to select another checkout.

The parent must contain these sibling repositories:

```text
AgentHub/
  agenthub-backend/
  agenthub-frontend/
  agenttrace/
  docs/
```

Install Python 3, uv, Node **24.22.3**, npm, Git, Java **21**, and Docker with the Compose plugin first. Set `JAVA_HOME` to your Java 21 installation and select the frontend `.node-version`. Docker Desktop works on macOS; Linux needs a running Docker daemon accessible to your user. The installer validates versions and Docker access. It never installs system tools. uv respects each repository's exact `.python-version` pin (3.12.11).

## Install and run

```bash
python3 dev/manage.py install
npx --prefix ../agenthub-frontend playwright install chromium
python3 dev/manage.py start
python3 dev/manage.py status
python3 dev/manage.py logs
python3 dev/manage.py restart
python3 dev/manage.py stop
```

For browser installation, running `npx playwright install chromium` directly in `agenthub-frontend` is equivalent. Linux CI can add `--with-deps` for browser system libraries.

`install` runs AgentTrace `uv sync --locked --extra dev --extra integration`, installs its Git hooks, runs frontend `npm ci`, and runs docs `uv sync --locked` when the docs checkout has `pyproject.toml` and `uv.lock`. Older docs checkouts fall back to a Python 3.12.11 environment with `requirements.txt`; its test runner is stdlib `unittest`. It writes a parent `agenthub.code-workspace` and generated runtime configuration under parent `.agenthub-dev/`. Re-running the installer preserves existing environment files, their bytes and permissions. Generated environment files use mode `0600` and share one random database password; JWT secrets are also random. Spring, API and Vite bind to loopback. Provider keys are empty, OpenAI endpoints use `https://api.openai.com/v1`, and GitHub sync, OAuth, translation, external ingest and LangSmith tracing start disabled. Existing conflicting or incomplete database credentials cause an error requiring a manual correction; secrets are never printed.

Before dependency installation, the kit creates `agenttrace/docs/reference` as a detached Git worktree at AgentTrace's full `.reference-docs-revision` commit. If necessary it fetches only that commit from the sibling docs repository's origin. The sibling docs checkout keeps its current HEAD and local changes. Existing reference worktrees must be clean; dirty directories, non-Git directories, and symlinks are preserved and rejected. For an old reference symlink, review and remove **only the symlink** explicitly before rerunning install; never check out a revision through that symlink or delete its docs target. A clean existing linked worktree can move to a newly pinned commit without changing the sibling docs checkout.

`start` validates database configuration, rejects any already-managed application, checks application ports, refreshes the locked Python environment, starts PostgreSQL and Redis with Compose health checks, and **always invokes Gradle `bootJar`**. Gradle decides whether inputs are up to date, so restarting after Java changes cannot silently reuse an old JAR. It then starts the backend, waits for backend health and Flyway migrations, validates the Python schema contract, starts the API and worker, and starts Vite. Worker readiness is checked with `python -m agenttrace.app.worker_health` in its private environment and working directory: status 1 is retried, status 0 means initialized and polling, and exit/deadline failures fail startup. HTTP or worker failures stop only applications acquired by that attempt. Pre-existing applications are never included in rollback. Databases remain available for diagnosis. Use `restart` when services are already managed. Port preflight permits normal TCP TIME_WAIT state after shutdown, so immediate restart and IDE handoff work without a cooldown; active listeners are still rejected. `logs backend`, `logs api`, `logs worker`, and `logs frontend` show individual logs.

Managed database connections are fixed to PostgreSQL at `localhost`/`127.0.0.1`, port `5432`, database `agenthub`, user `agenthub_user`. Installation, startup, foreground application commands, and `db start` validate endpoints and nonempty matching passwords from private files and process overrides. This includes backend `spring.datasource.url/username/password` properties and `SPRING_DATASOURCE_*`, plus AgentTrace `DATABASE_URL`; conflicting overrides fail before configuration writes or service startup, without printing their values. Database URLs with query parameters, nonlocal destinations or missing credentials are rejected. Backend runtime receives canonical datasource settings through private environment variables and Spring JSON; Python receives a complete canonical URL. Files are never rewritten to normalize them. Custom datasource implementations/pool connection overrides, `SPRING_APPLICATION_JSON`, external Spring config overrides and JVM environment option injection (`JAVA_TOOL_OPTIONS`, `_JAVA_OPTIONS`, `JDK_JAVA_OPTIONS`) are rejected for managed execution; remove conflicting shell overrides or explicitly correct the private file before retrying.

The portable default starts native processes in their own process groups. PID records include random instance identifiers; stop verifies the process identity before signalling it. Logs and PID records are in `.agenthub-dev/`. Do not delete that directory while its processes are running. Linux users may instead select user systemd services:

```bash
python3 dev/manage.py install --systemd
python3 dev/manage.py start
```

The selected mode is saved, so subsequent commands and workspace tasks use it automatically. `--systemd` can also be passed to `stop` when handing over an old installation that predates generated configuration. Generated units capture installation paths, `PATH`, and `JAVA_HOME`; reinstall after moving the checkout or changing tool installations. Services are not enabled at login. Use the kit's ordered `start` command rather than starting the target directly. Switching modes requires stopping the previous mode first.

| Service | Address |
| --- | --- |
| Frontend | `http://localhost:5173` |
| Backend health | `http://localhost:8080/api/health` |
| AgentTrace health / docs | `http://localhost:8000/health` / `http://localhost:8000/docs` |
| PostgreSQL | `127.0.0.1:5432`, database `agenthub`, user `agenthub_user` |
| Redis | `127.0.0.1:6379` |

PostgreSQL uses `pgvector/pgvector:0.8.7-pg16`, Redis uses `redis:7-alpine`, and both publish only loopback ports on the explicit `agenthub-local` Docker network. New installations have checkout-specific project/container/volume names. On the original installation, Docker metadata identifies the existing `agenthub-dev` project, `agenthub-postgres`/`agenthub-redis` containers and their named volumes. Those volume names are recorded and reused; another checkout's data is never adopted based on container names alone. Existing volumes are marked external individually, so a missing Redis volume can be created without treating it as a retained volume. `stop` stops containers without removing data. This kit never runs `down -v`.

If legacy containers were removed with Compose `down`, the installer inspects retained volume project/volume labels and any checkout-owner metadata. Matching owner metadata or an already-recorded installation permits recovery. Compose's ordinary volume labels do not include the checkout path, so unidentified retained volumes cause an error before any private files, Git reference checkout or containers are provisioned. After independently verifying that the exact `agenthub-dev_agenthub-postgres-data` / `agenthub-dev_agenthub-redis-data` volumes belong to this checkout, explicitly run `python3 dev/manage.py install --adopt-legacy-volumes` (combine with `--systemd` when needed). Conflicting labels, foreign ownership and multiple candidates are rejected. Legacy container bind mounts and nonempty `docker_data/postgres` / `docker_data/redis` directories under this installation or its backend are also rejected: make a backup, explicitly migrate/archive the old data, then rerun installation. The kit never silently replaces bind data with an empty named volume.

## IDE debugging and foreground processes

Open the generated parent `agenthub.code-workspace` in VS Code. It uses named workspace folders and `${env:JAVA_HOME}`, with no machine-specific Java installation path. The generated API and worker launch configurations use `agenttrace/.venv/bin/python` and `agenttrace/.env`.

1. Run `python3 dev/manage.py start` once so databases and canonical migrations are ready.
2. Run `python3 dev/manage.py debug`. This stops the managed API and worker and checks that API port **8000** is free. The managed backend and frontend remain running.
3. Launch **AgentTrace API (8000)** and **AgentTrace worker** in VS Code. Their pre-launch tasks perform the corresponding handoff; the worker task leaves an already-running IDE API alone.
4. For backend debugging, run `python3 dev/manage.py debug --backend`, then run the backend Gradle project in IntelliJ using Java 21, port **8080**, working directory `agenthub-backend`, and its existing `.env.local`. Start the IDE API and worker as above. The frontend remains running and resumes API traffic when the backend is ready.
5. Stop IDE debug sessions before `python3 dev/manage.py restart` to return to managed execution. Occupied ports and already-managed services fail explicitly rather than launching duplicate services.

For macOS or an ordinary terminal, `python3 dev/manage.py run backend`, `run api`, `run worker`, and `run frontend` run each service in the foreground using the same commands and private environment files. Run `db start` and `build` first; start backend and wait for `/api/health` before starting Python services. Foreground sessions are controlled by their terminals and are not stopped by the managed-process registry.

## Existing databases and migration adoption

Fresh databases migrate during backend startup. Flyway refuses to baseline a non-empty database automatically. AgentTrace only validates the migrated schema and never creates shared tables.

For a legacy database, first stop application services, back it up and validate a disposable restored copy. Set `SCHEMA_ADOPT_JDBC_URL`, `SCHEMA_ADOPT_USERNAME`, and `SCHEMA_ADOPT_PASSWORD` explicitly in the shell (avoid putting passwords in shell history), then run:

```bash
python3 dev/manage.py migrate --adopt-existing
```

This invokes backend `./gradlew schemaAdopt`, which validates schema compatibility before baselining. For the supported legacy Hibernate schema that needs the backend's explicit reconciliation step, add `--reconcile-legacy`; this passes `-PreconcileLegacy=true`. This option is never inferred or enabled during install/start. Review backend adoption diagnostics and fix incompatible schemas before retrying; do not enable `baseline-on-migrate` to bypass validation.

## Checks

```bash
python3 dev/manage.py check
python3 dev/manage.py check --integration
python3 -m unittest discover -s dev/tests -v
```

The fast check runs AgentTrace quality gates (including offline tests), frontend lint/format, Vitest, isolated browser E2E and build, backend `./gradlew check bootJar`, docs harness unit tests, and this kit's tests. `--integration` additionally runs AgentTrace and backend Testcontainers suites against disposable PostgreSQL containers. It does not direct tests at the development database. Frontend API traffic is intercepted in E2E. Browser prerequisites must be installed once before running the full check.

On startup failure, inspect `logs` and `status`, fix the actual build/port/schema/dependency error, and retry. Stop IDE processes manually when they own a required port. Reinstalling does not rewrite credentials or repair an incompatible database.
