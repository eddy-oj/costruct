#!/bin/sh
set -eu

usage() {
  printf '%s\n' "Usage: COSTRUCT_DEPLOY_CONFIRM=deploy-costruct2:TAG $0 [--skip-bootstrap]" >&2
}

run_bootstrap=true
if [ "$#" -gt 1 ]; then
  usage
  exit 2
fi
if [ "$#" -eq 1 ]; then
  if [ "$1" != "--skip-bootstrap" ]; then
    usage
    exit 2
  fi
  run_bootstrap=false
fi

repository_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
environment_file=${COSTRUCT_ENV_FILE:-"${repository_root}/.env.production"}
compose_file=${COSTRUCT_COMPOSE_FILE:-"${repository_root}/compose.digitalocean.yaml"}
compose_project=${COSTRUCT_COMPOSE_PROJECT_NAME:-costruct2-production}

if [ ! -f "${environment_file}" ]; then
  printf '%s\n' "Environment file not found: ${environment_file}" >&2
  exit 2
fi
environment_mode=$(stat -c '%a' "${environment_file}")
if [ $((0${environment_mode} & 077)) -ne 0 ]; then
  printf '%s\n' "Deployment refused: ${environment_file} must not be readable by group or other users" >&2
  exit 2
fi

compose() {
  docker compose --project-name "${compose_project}" --file "${compose_file}" \
    --env-file "${environment_file}" "$@"
}

compose config --quiet
backend_image=$(compose config --images | sed -n '\|/costruct2-backend:|{p;q;}')
frontend_image=$(compose config --images | sed -n '\|/costruct2-frontend:|{p;q;}')
backend_without_digest=${backend_image%@*}
frontend_without_digest=${frontend_image%@*}
backend_digest=${backend_image#*@}
frontend_digest=${frontend_image#*@}
image_tag=${backend_without_digest##*:}
frontend_tag=${frontend_without_digest##*:}
if ! printf '%s' "${image_tag}" | grep -Eq '^[0-9a-f]{40}$'; then
  printf '%s\n' "Deployment refused: image tag must be the exact 40-character release Git SHA" >&2
  exit 2
fi
if [ "${frontend_tag}" != "${image_tag}" ]; then
  printf '%s\n' "Deployment refused: backend and frontend image tags differ" >&2
  exit 2
fi
for digest in "${backend_digest}" "${frontend_digest}"; do
  if ! printf '%s' "${digest}" | grep -Eq '^sha256:[0-9a-f]{64}$'; then
    printf '%s\n' "Deployment refused: backend and frontend images must be pinned by sha256 digest" >&2
    exit 2
  fi
done
required_confirmation="deploy-costruct2:${image_tag}"
if [ "${COSTRUCT_DEPLOY_CONFIRM:-}" != "${required_confirmation}" ]; then
  printf '%s\n' "Deployment refused: set COSTRUCT_DEPLOY_CONFIRM=${required_confirmation}" >&2
  exit 2
fi

compose pull api mcp-api hydration-api web migrate agent-worker scheduler
compose up --no-deps --force-recreate --abort-on-container-exit \
  --exit-code-from migrate migrate

if [ "${run_bootstrap}" = true ]; then
  compose --profile bootstrap run --rm --no-deps -T bootstrap
fi
compose --profile operations run --rm --no-deps -T grant-runtime
compose --profile operations run --rm --no-deps -T readiness
compose up --detach --no-build --wait api mcp-api hydration-api agent-worker scheduler web
compose exec -T api curl --fail http://localhost:8010/api/v1/health/ready > /dev/null
compose exec -T mcp-api curl --fail http://localhost:8010/api/v1/health/ready > /dev/null
compose exec -T hydration-api curl --fail http://localhost:8010/api/v1/health/ready > /dev/null
web_endpoint=$(compose port web 8080)

printf '%s\n' "Release ${image_tag} is healthy on ${web_endpoint}."
printf '%s\n' "The public nginx upstream has not been changed."
