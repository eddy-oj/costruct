#!/bin/sh
set -eu

umask 077
repository_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
environment_file=${COSTRUCT_ENV_FILE:-"${repository_root}/.env.production"}
compose_file=${COSTRUCT_COMPOSE_FILE:-"${repository_root}/compose.digitalocean.yaml"}
compose_project=${COSTRUCT_COMPOSE_PROJECT_NAME:-costruct2-production}
output_directory=${COSTRUCT_BACKUP_DIR:-"${repository_root}/backups"}
timestamp=$(date -u +%Y%m%dT%H%M%SZ)

if [ ! -f "${environment_file}" ]; then
  printf '%s\n' "Environment file not found: ${environment_file}" >&2
  exit 2
fi
environment_mode=$(stat -c '%a' "${environment_file}")
if [ $((0${environment_mode} & 077)) -ne 0 ]; then
  printf '%s\n' "Backup refused: ${environment_file} must not be readable by group or other users" >&2
  exit 2
fi

compose() {
  docker compose --project-name "${compose_project}" --file "${compose_file}" \
    --env-file "${environment_file}" "$@"
}

# pg_dump does not understand SQLAlchemy's driver-qualified URL schemes. Keep
# the URL inside the short-lived PostgreSQL client container and verify the
# exact logical database before producing any bytes.
dump_command='
case "$DATABASE_URL" in
  postgresql+psycopg://*) database_url="postgresql://${DATABASE_URL#postgresql+psycopg://}" ;;
  postgresql+asyncpg://*) database_url="postgresql://${DATABASE_URL#postgresql+asyncpg://}" ;;
  postgresql://*) database_url="$DATABASE_URL" ;;
  *) printf "%s\n" "Backup refused: expected a PostgreSQL URL" >&2; exit 2 ;;
esac
case "$database_url" in
  *sslmode=require*|*sslmode=verify-full*) ;;
  *) printf "%s\n" "Backup refused: PostgreSQL URL must require TLS" >&2; exit 2 ;;
esac
authority_and_path=${database_url#*://}
database_authority=${authority_and_path%%/*}
database_host=${database_authority##*@}
database_host=${database_host%%:*}
database_path=${authority_and_path#*/}
database_name=${database_path%%\?*}
database_name=${database_name%%\#*}
if [ -z "$database_name" ] || [ "$database_name" != "$EXPECTED_DATABASE" ]; then
  printf "%s\n" "Backup refused: URL database is $database_name, expected $EXPECTED_DATABASE" >&2
  exit 2
fi
if [ -z "$database_host" ] || [ "$database_host" != "$EXPECTED_DATABASE_HOST" ]; then
  printf "%s\n" "Backup refused: URL host does not match the expected cluster" >&2
  exit 2
fi
export PGCONNECT_TIMEOUT=15
exec pg_dump --dbname="$database_url" --format=custom --no-owner --no-privileges
'

compose config --quiet
validate_target_command='
case "$DATABASE_URL" in
  postgresql+psycopg://*) database_url="postgresql://${DATABASE_URL#postgresql+psycopg://}" ;;
  postgresql+asyncpg://*) database_url="postgresql://${DATABASE_URL#postgresql+asyncpg://}" ;;
  postgresql://*) database_url="$DATABASE_URL" ;;
  *) printf "%s\n" "Backup refused: expected a PostgreSQL URL" >&2; exit 2 ;;
esac
case "$database_url" in
  *sslmode=require*|*sslmode=verify-full*) ;;
  *) printf "%s\n" "Backup refused: PostgreSQL URL must require TLS" >&2; exit 2 ;;
esac
authority_and_path=${database_url#*://}
database_authority=${authority_and_path%%/*}
database_host=${database_authority##*@}
database_host=${database_host%%:*}
database_path=${authority_and_path#*/}
database_name=${database_path%%\?*}
database_name=${database_name%%\#*}
if [ -z "$database_name" ] || [ "$database_name" != "$EXPECTED_DATABASE" ]; then
  printf "%s\n" "Backup refused: URL database is $database_name, expected $EXPECTED_DATABASE" >&2
  exit 2
fi
if [ -z "$database_host" ] || [ "$database_host" != "$EXPECTED_DATABASE_HOST" ]; then
  printf "%s\n" "Backup refused: URL host does not match the expected cluster" >&2
  exit 2
fi
printf "%s" "$database_name"
'
database_name=$(compose --profile operations run --quiet-pull --rm --no-deps -T db-tools \
  sh -euc "${validate_target_command}")
backup_file="${output_directory}/${database_name}-${timestamp}.dump"
temporary_file="${backup_file}.partial"
mkdir -p "${output_directory}"
trap 'rm -f -- "${temporary_file}"' EXIT HUP INT TERM

compose --profile operations run --quiet-pull --rm --no-deps -T db-tools \
  sh -euc "${dump_command}" > "${temporary_file}"

if [ ! -s "${temporary_file}" ]; then
  printf '%s\n' "Backup failed: pg_dump produced an empty file" >&2
  exit 1
fi
compose --profile operations run --quiet-pull --rm --no-deps -T db-tools \
  pg_restore --list < "${temporary_file}" > /dev/null

mv "${temporary_file}" "${backup_file}"
backup_directory=$(dirname -- "${backup_file}")
backup_name=$(basename -- "${backup_file}")
(
  cd "${backup_directory}"
  sha256sum "${backup_name}" > "${backup_name}.sha256"
)
trap - EXIT HUP INT TERM

printf '%s\n' "${backup_file}"
printf '%s\n' "${backup_file}.sha256"
