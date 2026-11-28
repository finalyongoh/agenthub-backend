#!/usr/bin/env bash
# Invoked only by the opt-in, success-gated deployment workflow.
set -euo pipefail
umask 077

: "${DEPLOY_ROOT:?Set DEPLOY_ROOT}"
: "${RELEASE_ID:?Set RELEASE_ID}"
[[ "$DEPLOY_ROOT" == /* && "$DEPLOY_ROOT" != / && "$DEPLOY_ROOT" != *'/../'* ]]
[[ "$RELEASE_ID" =~ ^[0-9]+-[0-9]+$ ]]
release="$DEPLOY_ROOT/releases/$RELEASE_ID"
[[ -d "$release" && -f "$release/release.json" ]]
[[ -f "$DEPLOY_ROOT/.env" ]] || {
  echo 'Create the server-side .env from deploy/.env.example before enabling deployment.' >&2
  exit 1
}
[[ ! -e "$DEPLOY_ROOT/current" || -L "$DEPLOY_ROOT/current" ]] || {
  echo 'The current release marker must be a symlink.' >&2
  exit 1
}
chmod 600 "$DEPLOY_ROOT/.env"
command -v docker >/dev/null
command -v python3 >/dev/null
command -v flock >/dev/null
exec 9>"$DEPLOY_ROOT/.deployment.lock"
flock -w 600 9

compose=(docker compose --project-name agenthub --project-directory "$release"
  --env-file "$DEPLOY_ROOT/.env" -f "$release/docker-compose.prod.yml")
"${compose[@]}" config --quiet
on_error() {
  echo "Release $RELEASE_ID did not become healthy. The previous current marker was preserved." >&2
  "${compose[@]}" ps || true
  echo 'Inspect container logs on the server; secrets and application data are not copied into CI diagnostics.' >&2
}
trap on_error ERR

"${compose[@]}" up -d --wait --wait-timeout 120 agenthub-postgres agenthub-redis
"${compose[@]}" build
if [[ "${ADOPT_EXISTING_SCHEMA:-false}" == true ]]; then
  "${compose[@]}" run --rm --no-deps --entrypoint sh \
    -e "RECONCILE_LEGACY_SCHEMA=${RECONCILE_LEGACY_SCHEMA:-false}" agenthub-backend -eu -c '
      export SCHEMA_ADOPT_JDBC_URL="$SPRING_DATASOURCE_URL"
      export SCHEMA_ADOPT_USERNAME="$SPRING_DATASOURCE_USERNAME"
      export SCHEMA_ADOPT_PASSWORD="$SPRING_DATASOURCE_PASSWORD"
      set --
      if [ "$RECONCILE_LEGACY_SCHEMA" = true ]; then set -- --reconcile-legacy; fi
      exec java -cp /app/app.jar \
        -Dloader.main=com.yongoh.agenthub_backend.global.schema.SchemaAdopter \
        org.springframework.boot.loader.launch.PropertiesLauncher "$@"
    '
fi
# Backend owns Flyway and starts before the read-only AgentTrace validator.
"${compose[@]}" up -d --no-build --wait --wait-timeout 240 \
  agenthub-backend agenttrace agenttrace-worker agenthub-frontend
export DEPLOY_ROOT RELEASE_ID
python3 -c '
import os, pathlib, uuid
root = pathlib.Path(os.environ["DEPLOY_ROOT"])
temporary = root / (".current-" + uuid.uuid4().hex)
try:
    temporary.symlink_to(root / "releases" / os.environ["RELEASE_ID"])
    os.replace(temporary, root / "current")
finally:
    temporary.unlink(missing_ok=True)
'
"${compose[@]}" ps
echo "Healthy immutable release: $RELEASE_ID"
