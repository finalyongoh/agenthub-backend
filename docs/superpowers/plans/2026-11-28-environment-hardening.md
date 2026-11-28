# AgentHub Environment Hardening Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans for implementation and superpowers:dispatching-parallel-agents for independent repository tasks.

**Goal:** Resolve the confirmed environment, dependency, test and delivery defects without changing product contracts or losing existing data.

**Architecture:** Preserve three repositories. Backend owns the portable cross-repository development kit and deployment coordinator; each source repository owns its quality checks and dependency lock.

**Tech Stack:** uv/Python 3.12, Vue/Vite/Node, Spring Boot/Java 21/Gradle, Docker Compose, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-11-28-environment-hardening-design.md`

## Global Constraints

- No secret output, no destructive schema changes, no expanding type baselines.
- Existing developer/production databases are excluded from automated tests.
- Root owns workflow files, `dev/`, cross-repo coordination and GitHub settings; delegated repository owners must not edit those files.
- Every behavior change gets a failing regression case before its fix; simple configuration changes use the real consuming checker.

## Review Focus

- Existing non-empty database adoption: validate schema compatibility without allowing an automatic destructive baseline.
- Missing/incorrect deployment host: fail before upload; never infer that two domains have the same owner/server merely from DNS.
- Different checkout paths and spaces: generated services/editors work using installation discovery.
- Partial service failures or occupied ports: lifecycle exits with the actual failure and leaves diagnostics.
- Source revisions moving during deployment: resolve SHAs once and use the tested immutable revision at every step.

### Task 1: Dependency security and repository test gates

**Files:** Python `pyproject.toml`, `uv.lock`, tests/integration assets; frontend `package*.json`, source tests/configs; backend `build.gradle`, wrapper and tests.
**Interfaces:** Produces per-repository quality commands consumed by Task 2 and Task 4. Preserve `python scripts/quality.py check` and `npm run check`.

- [x] Reproduce registry advisory findings; upgrade supported compatible dependencies and inspect release guidance.
- [x] Add frontend behavioral tests and Java checks; fix schema dumping side effects with a regression test and move generation to an explicit task.
- [x] Add isolated real PostgreSQL integration tests; keep fast/offline checks separate.
- [x] Run all repository checks, advisory scans and clean-tree checks; commit verified changes.

### Task 2: Safe CI, repository rules and deployment

**Files:** All `.github/workflows/*`, backend `deploy/` scripts/Compose, workflow/deploy tests.
**Interfaces:** Consumes Task 1 commands and pinned runtime versions. Dispatch payload carries `source_repo`, `source_sha`; deploy resolves remaining repository SHAs exactly once.

- [x] Add executable regression tests for success/failure decisions, malformed SHAs and invalid/unresolvable hosts.
- [x] Gate source dispatches on CI success, consolidate deploy orchestration, validate exact source revisions and serialize deployments.
- [x] Include Worker, correct callback URL, HTTP failure-aware health checks and deployment diagnostics.
- [x] Enable main protection with required CI contexts, PRs, force/deletion protection and no mandatory sole-author review.
- [x] Verify workflows and actual branch protection; commit the delivery changes.

### Task 3: Versioned database initialization

**Files:** Backend migrations/resources, Python initialization configuration, isolated database tests.
**Interfaces:** Backend owns versioned shared schema; Python may validate or initialize only its explicitly versioned contract. Agree this boundary before implementation.

- [x] Inventory current Hibernate and Python DDL against a disposable database.
- [x] Write fresh and existing-schema adoption tests including pgvector and shared tables.
- [x] Add established migration tooling; disable uncontrolled production DDL only after disposable compatibility tests pass.
- [x] Verify idempotent initialization, retained rows and incompatible-schema rejection; commit.

### Task 4: Portable development installation and execution

**Files:** Backend `dev/` installer, lifecycle scripts, Compose overlay, shared IDE assets; per-repo environment examples/ignore files and docs.
**Interfaces:** Installation root contains sibling `agenttrace`, `agenthub-frontend`, `agenthub-backend`, `docs`; generate absolute runtime files from discovered paths. Backend debug points to AgentTrace port 8000 after stopping its managed API instance.

- [x] Write lifecycle/install behavior tests for missing dependencies, spaces, ports, stale JAR rebuild and failure propagation.
- [x] Implement tracked setup and checks, consistent runtime selection, safe environment generation and secret preservation.
- [x] Share editor settings, debug configs, explicit managed/IDE modes, loopback-only Compose and one coherent execution guide.
- [x] Correct outdated paths, reference-document pinning and all conflicting setup instructions.
- [x] Verify a clean installation in a separate directory, then update the authorized local environment and verify health.

### Task 5: Integrated verification and review

- [x] Re-run all quality suites, real database tests, frontend browser smoke and dependency scans.
- [x] Review the complete changes independently; fix material findings with regression cases.
- [x] Push feature branches, verify hosted CI and report exact completed work and external blockers. Do not claim deployment recovery without a successful deployment.

## Verification evidence

- Python: 311 offline unit tests, 11 disposable PostgreSQL integration tests, lint/format and type checking with zero errors.
- Backend: 37 unit tests, 27 disposable PostgreSQL integration tests, explicit schema export and executable JAR/image build; 129 resolved Maven packages with no known OSV matches.
- Frontend: 13 unit and 3 intercepted-API browser tests, lint/format/build and zero npm audit findings. Docs: 98 tests and locked dependency audit.
- Development/delivery: 47 kit tests, 15 release tests, 3 literal OAuth launcher tests and all seven workflows checked by actionlint 1.7.12.
- Real install and reinstall succeed in a separate checkout whose path contains spaces; private bytes/modes and the pinned reference revision remain intact. Occupied-port startup refuses before provisioning or starting services.
- Real all-container startup uses only disposable volumes/networks with no published ports: PostgreSQL, Redis, backend, API, worker and frontend all become healthy. V1 and V2 migrations succeed; URI-delimiter passwords connect through separate PGPASSWORD; worker health succeeds after an actual queue poll.
- Hosted CI, merge and current-checkout application are subsequent operational checks. Production is deliberately disabled; no remote host or DNS has been changed.

## Existing-database catalog follow-up

The first current-checkout adoption correctly refused thirteen CHECK definitions whose stored varchar/text array-cast representation differed from a dump-restored copy. A disposable clone reproducing both the original catalog definitions and the fourteen legacy repository columns fails with the original validator and passes explicit reconciliation with canonical comparison. Actual CHECK definitions remain unchanged; changed allowed-value sets and operators are rejected. Current-checkout activation follows this fix through a separately checked PR.

## Current-checkout activation

Explicit schema adoption and V2 migration succeeded on the authorized developer database. All original 25 table row counts, 13 CHECK definitions and private-file bytes/modes are preserved. Backend/API/frontend health returns HTTP200, and the worker is initialized and polling. Actual IDE handoff and immediate managed restart exposed a TIME_WAIT false-positive in the port preflight; a real closed-listener regression reproduces it. Matching HTTP-server address reuse fixes it while tests still reject active listeners, including listeners with address reuse enabled. The fixed CLI completes real handoff and immediate restart with exit0. Development volumes remain intact.
