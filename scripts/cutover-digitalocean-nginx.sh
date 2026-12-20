#!/bin/sh
set -eu

usage() {
  printf '%s\n' "Usage:" >&2
  printf '%s\n' "  COSTRUCT_RELEASE_SHA=SHA COSTRUCT_CUTOVER_CONFIRM=cutover-co-struct.ai:SHA $0 cutover" >&2
  printf '%s\n' "  COSTRUCT_ROLLBACK_FILE=/absolute/backup COSTRUCT_CUTOVER_CONFIRM=rollback-co-struct.ai $0 rollback" >&2
}

mode=${1:-}
if [ "$#" -ne 1 ] || { [ "${mode}" != "cutover" ] && [ "${mode}" != "rollback" ]; }; then
  usage
  exit 2
fi

nginx_container=${COSTRUCT_NGINX_CONTAINER:-costruct-nginx-1}
nginx_config=${COSTRUCT_NGINX_CONFIG:?Set COSTRUCT_NGINX_CONFIG to the path of the host nginx.conf}
edge_network=${COSTRUCT_EDGE_NETWORK:-costruct2-edge}
web_alias=${COSTRUCT_WEB_ALIAS:-costruct2-web}
web_port=${COSTRUCT_WEB_PORT:-8080}
host_port=${COSTRUCT_HTTP_PORT:-8081}
public_origin=${COSTRUCT_PUBLIC_ORIGIN:-https://co-struct.ai}
probe_user_agent=${COSTRUCT_PROBE_USER_AGENT:-}
if [ -z "${probe_user_agent}" ]; then
  probe_user_agent='Mozilla/5.0 (compatible; Costruct2 release probe)'
fi
rollback_root=${COSTRUCT_ROLLBACK_ROOT:-/home/costruct2/rollback}
lock_file=${COSTRUCT_CUTOVER_LOCK:-/run/lock/costruct2-nginx-cutover.lock}

require_file() {
  if [ ! -f "$1" ]; then
    printf '%s\n' "Required file not found: $1" >&2
    exit 2
  fi
}

reload_nginx() {
  docker exec "${nginx_container}" nginx -t
  docker exec "${nginx_container}" nginx -s reload
}

probe_http_status() {
  probe_status=$(curl --silent --show-error --user-agent "${probe_user_agent}" \
    --output /dev/null --write-out '%{http_code}' "$1" || true)
  [ "${probe_status}" = "$2" ]
}

probe_http_status_retry() {
  probe_url=$1
  expected_status=$2
  attempts=$3
  while [ "${attempts}" -gt 0 ]; do
    if probe_http_status "${probe_url}" "${expected_status}"; then
      return 0
    fi
    attempts=$((attempts - 1))
    if [ "${attempts}" -gt 0 ]; then
      sleep 1
    fi
  done
  return 1
}

probe_spa_route() {
  probe_result=$(curl --silent --show-error --user-agent "${probe_user_agent}" \
    --output /dev/null --write-out '%{http_code} %{content_type}' "$1" || true)
  case "${probe_result}" in
    "200 text/html"*) return 0 ;;
    *) return 1 ;;
  esac
}

probe_spa_route_retry() {
  probe_url=$1
  attempts=$2
  while [ "${attempts}" -gt 0 ]; do
    if probe_spa_route "${probe_url}"; then
      return 0
    fi
    attempts=$((attempts - 1))
    if [ "${attempts}" -gt 0 ]; then
      sleep 1
    fi
  done
  return 1
}

restore_and_fail() {
  backup=$1
  message=$2
  cp -- "${backup}" "${nginx_config}"
  reload_nginx || true
  printf '%s\n' "Cutover failed and nginx configuration was restored: ${message}" >&2
  exit 1
}

exec 9>"${lock_file}"
if ! flock -n 9; then
  printf '%s\n' "Another Costruct2 nginx operation is already running" >&2
  exit 2
fi

require_file "${nginx_config}"
docker inspect "${nginx_container}" >/dev/null

if [ "${mode}" = "rollback" ]; then
  rollback_file=${COSTRUCT_ROLLBACK_FILE:-}
  if [ "${COSTRUCT_CUTOVER_CONFIRM:-}" != "rollback-co-struct.ai" ]; then
    printf '%s\n' "Rollback refused: set COSTRUCT_CUTOVER_CONFIRM=rollback-co-struct.ai" >&2
    exit 2
  fi
  require_file "${rollback_file}"
  rollback_file=$(realpath -- "${rollback_file}")
  rollback_root=$(realpath -- "${rollback_root}")
  case "${rollback_file}" in
    "${rollback_root}"/*) ;;
    *)
      printf '%s\n' "Rollback refused: backup is outside ${rollback_root}" >&2
      exit 2
      ;;
  esac
  timestamp=$(date -u +%Y%m%dT%H%M%SZ)
  mkdir -p -- "${rollback_root}/pre-rollback-${timestamp}"
  cp -- "${nginx_config}" "${rollback_root}/pre-rollback-${timestamp}/nginx.conf"
  cp -- "${rollback_file}" "${nginx_config}"
  reload_nginx
  printf '%s\n' "Restored nginx from ${rollback_file}."
  exit 0
fi

release_sha=${COSTRUCT_RELEASE_SHA:-}
if ! printf '%s' "${release_sha}" | grep -Eq '^[0-9a-f]{40}$'; then
  printf '%s\n' "Cutover refused: COSTRUCT_RELEASE_SHA must be the exact 40-character release Git SHA" >&2
  exit 2
fi
required_confirmation="cutover-co-struct.ai:${release_sha}"
if [ "${COSTRUCT_CUTOVER_CONFIRM:-}" != "${required_confirmation}" ]; then
  printf '%s\n' "Cutover refused: set COSTRUCT_CUTOVER_CONFIRM=${required_confirmation}" >&2
  exit 2
fi

if ! probe_http_status "http://127.0.0.1:${host_port}/api/v1/health/ready" 200; then
  printf '%s\n' "Cutover refused: local readiness returned ${probe_status:-no response}, expected 200" >&2
  exit 1
fi
docker network inspect "${edge_network}" >/dev/null
if ! docker inspect "${nginx_container}" \
  --format '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}}{{"\n"}}{{end}}' \
  | grep -Fxq "${edge_network}"; then
  docker network connect "${edge_network}" "${nginx_container}"
fi

timestamp=$(date -u +%Y%m%dT%H%M%SZ)
backup_dir="${rollback_root}/${release_sha}-${timestamp}"
backup_file="${backup_dir}/nginx.conf"
mkdir -p -- "${backup_dir}"
cp -- "${nginx_config}" "${backup_file}"
chmod 600 "${backup_file}"

python3 - "${nginx_config}" "${web_alias}" "${web_port}" <<'PY'
from pathlib import Path
import os
import re
import stat
import sys

path = Path(sys.argv[1])
web_alias = sys.argv[2]
web_port = sys.argv[3]
text = path.read_text()

section_start = text.find("###### COSTRUCT")
section_end = text.find("###### MOONBEAM", section_start + 1)
if section_start < 0 or section_end < 0:
    raise SystemExit("Costruct nginx section markers were not found exactly as expected")

before = text[:section_start]
section = text[section_start:section_end]
after = text[section_end:]

upstream = (
    "\nupstream costruct2_app {\n"
    f"    server {web_alias}:{web_port};\n"
    "}\n"
)
if "upstream costruct2_app" not in before:
    anchor = re.search(
        r"upstream django_costruct_app\s*\{.*?\}\s*",
        before,
        flags=re.DOTALL,
    )
    if anchor is None:
        raise SystemExit("Legacy Costruct upstream block was not found")
    before = before[:anchor.end()] + upstream + before[anchor.end():]

legacy_count = section.count("proxy_pass http://django_costruct_app;")
new_count = section.count("proxy_pass http://costruct2_app;")
if legacy_count == 2 and new_count == 0:
    section = section.replace(
        "proxy_pass http://django_costruct_app;",
        "proxy_pass http://costruct2_app;",
    )
elif legacy_count == 0 and new_count >= 2:
    required_proxy_locations = {
        "websocket": r"location /ws\s*\{.*?proxy_pass http://costruct2_app;",
        "root": r"location /\s*\{.*?proxy_pass http://costruct2_app;",
    }
    missing_proxy_locations = [
        name for name, pattern in required_proxy_locations.items()
        if re.search(pattern, section, flags=re.DOTALL) is None
    ]
    if missing_proxy_locations:
        raise SystemExit(
            "Costruct2 proxy targets are missing from required locations: "
            + ", ".join(missing_proxy_locations)
        )
else:
    raise SystemExit(
        "Expected exactly two legacy proxy targets or migrated Costruct2 proxy targets "
        f"in the Costruct server section; found legacy={legacy_count}, new={new_count}"
    )

# `/auth/social/complete` is a frontend SPA route. The legacy workaround used
# to rewrite every bare `/auth/...` request to `/api/auth/...`, which made the
# OAuth completion redirect land on the API and return a JSON 404.
bare_api_locations = list(re.finditer(
    r"location ~ \^/\((?P<routes>[^)]+)\)\(/\.\*\)\?\$ \{",
    section,
))
matching_locations = [
    match for match in bare_api_locations
    if {"projects_api", "org_admin", "billing"}.issubset(
        set(match.group("routes").split("|"))
    )
]
if len(matching_locations) != 1:
    raise SystemExit(
        "Expected exactly one bare API rewrite location in the Costruct server "
        f"section; found {len(matching_locations)}"
    )
bare_api_location = matching_locations[0]
bare_api_routes = bare_api_location.group("routes").split("|")
if "auth" in bare_api_routes:
    bare_api_routes.remove("auth")
    route_start, route_end = bare_api_location.span("routes")
    section = section[:route_start] + "|".join(bare_api_routes) + section[route_end:]

# Fingerprinted application assets and fonts are immutable public files. They
# must not consume the per-client API/HTML request budget: one cold browser
# navigation fetches enough chunks to exhaust the generic burst and can make
# the next real navigation receive 503 for its entry JavaScript and CSS.
asset_proxy_marker = "# Immutable frontend files do not consume the API request budget."
asset_proxy_block = f"""    {asset_proxy_marker}
    location ^~ /assets/ {{
        proxy_pass http://costruct2_app;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_redirect off;
        proxy_http_version 1.1;
    }}

    location ^~ /fonts/ {{
        proxy_pass http://costruct2_app;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_redirect off;
        proxy_http_version 1.1;
    }}

"""
if asset_proxy_marker not in section:
    main_proxy_anchor = "    location / {\n        limit_req zone=mylimit"
    if section.count(main_proxy_anchor) != 1:
        raise SystemExit(
            "Expected exactly one rate-limited Costruct root proxy location; "
            f"found {section.count(main_proxy_anchor)}"
        )
    section = section.replace(main_proxy_anchor, asset_proxy_block + main_proxy_anchor, 1)

candidate = before + section + after
temporary = path.with_name(path.name + ".costruct2.tmp")
temporary.write_text(candidate)
os.chmod(temporary, stat.S_IMODE(path.stat().st_mode))
os.replace(temporary, path)
PY

if ! reload_nginx; then
  restore_and_fail "${backup_file}" "nginx rejected the Costruct2 configuration"
fi

if ! probe_http_status_retry "${public_origin}/api/v1/health/ready" 200 15; then
  restore_and_fail "${backup_file}" "public readiness returned ${probe_status:-no response}, expected 200"
fi
if ! probe_http_status_retry "${public_origin}/_allauth/google/login/callback/" 404 15; then
  restore_and_fail "${backup_file}" "legacy django-allauth path returned ${probe_status:-no response}, expected 404"
fi
if ! probe_spa_route_retry "${public_origin}/auth/social/complete?return_to=%2Fprojects" 15; then
  restore_and_fail "${backup_file}" "social-auth SPA completion route returned ${probe_result:-no response}, expected 200 text/html"
fi

printf '%s\n' "Costruct2 ${release_sha} is live through ${nginx_container}."
printf '%s\n' "Rollback file: ${backup_file}"
