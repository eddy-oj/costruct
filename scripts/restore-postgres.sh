#!/bin/sh
set -eu

if [ "$#" -ne 1 ]; then
  printf '%s\n' "Usage: COSTRUCT_RESTORE_CONFIRM=restore:costruct2 $0 BACKUP.dump" >&2
  exit 2
fi

repository_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
environment_file=${COSTRUCT_ENV_FILE:-"${repository_root}/.env.production"}
compose_file=${COSTRUCT_COMPOSE_FILE:-"${repository_root}/compose.digitalocean.yaml"}
compose_project=${COSTRUCT_COMPOSE_PROJECT_NAME:-costruct2-production}
backup_file=$1

if [ ! -f "${environment_file}" ]; then
  printf '%s\n' "Environment file not found: ${environment_file}" >&2
  exit 2
fi
environment_mode=$(stat -c '%a' "${environment_file}")
if [ $((0${environment_mode} & 077)) -ne 0 ]; then
  printf '%s\n' "Restore refused: ${environment_file} must not be readable by group or other users" >&2
  exit 2
fi
if [ ! -f "${backup_file}" ]; then
  printf '%s\n' "Backup not found: ${backup_file}" >&2
  exit 2
fi

compose() {
  docker compose --project-name "${compose_project}" --file "${compose_file}" \
    --env-file "${environment_file}" "$@"
}

validate_target_command='
case "$DATABASE_URL" in
  postgresql+psycopg://*) database_url="postgresql://${DATABASE_URL#postgresql+psycopg://}" ;;
  postgresql+asyncpg://*) database_url="postgresql://${DATABASE_URL#postgresql+asyncpg://}" ;;
  postgresql://*) database_url="$DATABASE_URL" ;;
  *) printf "%s\n" "Restore refused: expected a PostgreSQL URL" >&2; exit 2 ;;
esac
case "$database_url" in
  *sslmode=require*|*sslmode=verify-full*) ;;
  *) printf "%s\n" "Restore refused: PostgreSQL URL must require TLS" >&2; exit 2 ;;
esac
authority_and_path=${database_url#*://}
database_authority=${authority_and_path%%/*}
database_host=${database_authority##*@}
database_host=${database_host%%:*}
database_path=${authority_and_path#*/}
database_name=${database_path%%\?*}
database_name=${database_name%%\#*}
if [ -z "$database_name" ] || [ "$database_name" != "$EXPECTED_DATABASE" ]; then
  printf "%s\n" "Restore refused: URL database is $database_name, expected $EXPECTED_DATABASE" >&2
  exit 2
fi
if [ -z "$database_host" ] || [ "$database_host" != "$EXPECTED_DATABASE_HOST" ]; then
  printf "%s\n" "Restore refused: URL host does not match the expected cluster" >&2
  exit 2
fi
printf "%s" "$database_name"
'

compose config --quiet
database_name=$(compose --profile operations run --quiet-pull --rm --no-deps -T db-tools \
  sh -euc "${validate_target_command}")
required_confirmation="restore:${database_name}"
if [ "${COSTRUCT_RESTORE_CONFIRM:-}" != "${required_confirmation}" ]; then
  printf '%s\n' "Restore refused: set COSTRUCT_RESTORE_CONFIRM=${required_confirmation}" >&2
  exit 2
fi

checksum_file="${backup_file}.sha256"
if [ -f "${checksum_file}" ]; then
  backup_directory=$(CDPATH= cd -- "$(dirname -- "${backup_file}")" && pwd)
  checksum_name=$(basename -- "${checksum_file}")
  (
    cd "${backup_directory}"
    sha256sum --check --status "${checksum_name}"
  ) || {
    printf '%s\n' "Restore refused: backup checksum verification failed" >&2
    exit 2
  }
else
  printf '%s\n' "Restore refused: checksum sidecar not found at ${checksum_file}" >&2
  exit 2
fi

compose --profile operations run --quiet-pull --rm --no-deps -T db-tools \
  pg_restore --list < "${backup_file}" > /dev/null

printf '%s\n' "Stopping application services before restoring ${database_name}." >&2
compose stop api agent-worker scheduler web

restore_command='
case "$DATABASE_URL" in
  postgresql+psycopg://*) database_url="postgresql://${DATABASE_URL#postgresql+psycopg://}" ;;
  postgresql+asyncpg://*) database_url="postgresql://${DATABASE_URL#postgresql+asyncpg://}" ;;
  postgresql://*) database_url="$DATABASE_URL" ;;
  *) printf "%s\n" "Restore refused: expected a PostgreSQL URL" >&2; exit 2 ;;
esac
case "$database_url" in
  *sslmode=require*|*sslmode=verify-full*) ;;
  *) printf "%s\n" "Restore refused: PostgreSQL URL must require TLS" >&2; exit 2 ;;
esac
authority_and_path=${database_url#*://}
database_authority=${authority_and_path%%/*}
database_host=${database_authority##*@}
database_host=${database_host%%:*}
database_path=${authority_and_path#*/}
database_name=${database_path%%\?*}
database_name=${database_name%%\#*}
if [ "$database_name" != "$EXPECTED_DATABASE" ]; then
  printf "%s\n" "Restore refused: URL database is $database_name, expected $EXPECTED_DATABASE" >&2
  exit 2
fi
if [ -z "$database_host" ] || [ "$database_host" != "$EXPECTED_DATABASE_HOST" ]; then
  printf "%s\n" "Restore refused: URL host does not match the expected cluster" >&2
  exit 2
fi
export PGCONNECT_TIMEOUT=15
exec pg_restore --dbname="$database_url" --clean --if-exists --no-owner \
  --no-privileges --exit-on-error --single-transaction
'

if ! compose --profile operations run --quiet-pull --rm --no-deps -T db-tools \
  sh -euc "${restore_command}" < "${backup_file}"; then
  printf '%s\n' "Restore failed; application services remain stopped for investigation." >&2
  exit 1
fi

compose up --no-deps --force-recreate --abort-on-container-exit \
  --exit-code-from migrate migrate
compose --profile operations run --rm --no-deps -T grant-runtime
compose --profile operations run --rm --no-deps -T readiness
compose up --detach --no-build --wait api agent-worker scheduler web

printf '%s\n' "Restore completed from ${backup_file}; readiness checks passed."
