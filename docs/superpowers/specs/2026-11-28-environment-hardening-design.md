# AgentHub environment hardening

The user authorized fixing every finding in the environment audit in priority order, preserving existing features and data. This document records implementation choices; it does not expand API or database contracts.

## Approach

Keep the existing three repositories and tools. Upgrade vulnerable dependencies within compatible release lines, then verify with tests and registry advisories. Add portable development assets to the backend repository's `dev/` directory; its installer locates sibling repositories and generates machine-local settings without committing secrets. Keep ordinary editor debugging and a managed background stack as explicit modes.

Use one backend deployment workflow triggered only by successful source CI (or an explicitly requested manual deployment). Frontend and AgentTrace dispatch successful, immutable source SHAs. The deployment coordinator resolves all three SHAs once, validates each revision and deploys that exact bundle. Preserve password authentication support while validating DNS before uploading; do not guess or replace the deployment host.

The user subsequently recalled retiring the home-server application. Deployment is therefore opt-in: `AGENTHUB_DEPLOY_ENABLED` defaults to false, and no live production activation or DNS changes are part of this task. Preserve the verified release path for deliberate future reactivation.

Alternatives: a new umbrella repository would add repository administration and migration; putting every app in a devcontainer would change the user's IntelliJ/VS Code workflow. Neither is needed to fix the defects.

## Required outcomes

- No known advisory matches in supported installed/locked application dependencies after compatible updates; report any unavoidable residual with applicability evidence.
- Required PR checks, blocked force pushes/deletions, and CI-gated deployment without demanding self-approval from a sole developer.
- No deployment invocation silently omits a worker; container callback URLs and HTTP readiness checks address the correct services.
- Test execution does not modify tracked files. Default Python tests stay offline. Add isolated PostgreSQL/pgvector integration verification and meaningful frontend behavior tests.
- Pin Node and Python consistently across developer setup, CI and images; pin reference documents and uv used for reproducible builds.
- Portable, tracked setup/start/stop/check/debug assets. No rebuild-on-every-save requirement and no stale JAR after an explicit restart.
- An integrated debugger receives actual backend requests, and managed services do not compete with IDE instances for ports.
- Environment examples cover essential settings, default external collectors/tracing/OAuth to opt-in, and Git/Docker exclude populated environment variants.
- Version database changes through an established migration tool with fresh-database and existing-schema validation. Do not drop or rename data or switch an existing database until compatibility is verified.
- Shared Java style/static checks, explicit test layers, accurate docs, and removal of existing type baseline errors where tractable; never expand a baseline to hide regressions.

## Constraints and boundaries

Work in separate Git worktrees; preserve the user's live services and secret files until validation. Secrets must never appear in output. GitHub rules changes are authorized by the user's request. Push/CI may be used to verify concrete changes; do not merge or deploy unverified changes. The actual server hostname is required user information if connected/local evidence cannot establish it.

Local services use loopback bindings. New tests use ephemeral containers/databases, never the developer or production database. A local installer may generate absolute systemd paths; tracked configurations use relative paths or workspace variables.

## Validation

Run Python quality plus isolated PostgreSQL tests; frontend lint, formatting, unit tests, browser smoke and build; Java style/static checks, all tests and PostgreSQL integration tests; exercise the installer and lifecycle in a temporary directory with controlled process boundaries; validate workflow YAML and deployment argument/error paths. Re-scan dependency advisories. Verify real local stack health, Git cleanliness and hosted CI before completion.
