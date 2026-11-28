# Optional production deployment

Production deployment is disabled unless the repository variable `AGENTHUB_DEPLOY_ENABLED` is exactly `true`. Keep it disabled while the home-server service is retired. Development and CI do not need a deployment host.

## Verified release flow

Each repository runs its own quality, tests, integration and advisory checks. Successful **main push CI** can request deployment; pull-request CI cannot. Only the backend repository deploys. It resolves the three commit SHAs once, confirms successful main CI for each revision and checks that each commit belongs to main. `release.json` records the exact combination. All deployment requests share one concurrency group. Delayed automatic requests are skipped when their source commit has been superseded on main; they cannot roll a newer release back. Manual dispatch is allowed only from main, and the coordinator itself is always checked out from main. No checkout or upload follows a skipped resolution.

Uploads go to `DEPLOY_PATH/releases/RUN_ID-ATTEMPT`. The server retains a private `DEPLOY_PATH/.env` outside releases; CI does not replace that file. Docker uses the stable `agenthub` project name and existing named volumes. After all application health checks pass, the `current` symlink changes atomically. Old release directories are retained; a failed health wait does not move that marker, although containers may already have been replaced. Diagnose and redeploy a verified previous revision when necessary; the marker alone is not an automatic container rollback.

## Before re-enabling

1. Confirm the actual SSH endpoint and public application domain; historical wolyong.cloud values are not assumed valid.
2. Populate the backend repository secrets: `SERVER_HOST`, `SERVER_PORT`, `SERVER_USER`, `DEPLOY_PATH`, and either `SERVER_SSH_KEY` or `SERVER_PASSWORD`. Set `SERVER_HOST_FINGERPRINT` to the independently verified OpenSSH SHA256 host fingerprint. DNS and destination checks fail before upload.
3. Set `REPO_ACCESS_TOKEN` for cross-repository deployment dispatch/read access. Do not put it in source or the application environment.
4. Install Docker Compose, Python 3 and flock on the server. Configure its reverse proxy and external `web_network` separately.
5. Create `DEPLOY_PATH/.env` from this directory's `.env.example`, fill database password, a long random JWT secret, public frontend URL and optional provider/OAuth credentials, then `chmod 600` it. This file stays on the server.
6. Fresh databases migrate through backend Flyway. Existing databases require the explicit validated adoption described in [schema/README.md](../config/schema/README.md). Set backend variable `AGENTHUB_ADOPT_EXISTING_SCHEMA=true` only for this deliberate adoption. If the validator identifies the known Python-first schema, also explicitly set `AGENTHUB_RECONCILE_LEGACY_SCHEMA=true`; it never guesses or fills row values. Reset both after adoption.
7. Set `AGENTHUB_DEPLOY_ENABLED=true` in backend and in source repositories whose successful main CI should request releases. Restrict the backend `production` environment to protected branches (main) before activation; the configured repository environment already uses this policy.

The backend's manual workflow accepts optional full commit SHAs for deliberate historical releases; every supplied SHA must still have successful main CI and belong to main. Re-enabling deployment is separate from fixing local development.

## Database and readiness

Backend owns the shared versioned schema and starts before AgentTrace. AgentTrace validates schema read-only. The worker is explicitly included in every application update; API callbacks address `agenthub-backend:8080` inside Docker. Backend/frontend health checks reject HTTP errors. Worker health requires a live worker marker written after schema initialization and a successful queue poll, plus a read-only database probe; merely keeping its shell process alive does not pass. Python database URLs omit the password and use libpq `PGPASSWORD` separately, preserving passwords containing URI delimiters such as `/`, `@`, `%` and `:`. Source files, credentials and databases are not removed by the release activation script.

## Local verification

```sh
python3 -m unittest discover -s deploy/tests -v
bash -n deploy/remote.sh
```
