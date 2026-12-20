#!/bin/sh
set -eu

repository_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
registry=${COSTRUCT_REGISTRY:-registry.digitalocean.com/costruct}
image_tag=${COSTRUCT_IMAGE_TAG:-$(git -C "${repository_root}" rev-parse HEAD)}
platform=${COSTRUCT_IMAGE_PLATFORM:-linux/amd64}
paint_snapshot_enabled=${COSTRUCT_PAINT_SNAPSHOT_ENABLED:-false}
paint_snapshot_project_ids=${COSTRUCT_PAINT_SNAPSHOT_PROJECT_IDS:-}

if [ "${paint_snapshot_enabled}" != "true" ] && [ "${paint_snapshot_enabled}" != "false" ]; then
  printf '%s\n' "Publish refused: COSTRUCT_PAINT_SNAPSHOT_ENABLED must be true or false" >&2
  exit 2
fi

if ! printf '%s' "${image_tag}" | grep -Eq '^[0-9a-f]{40}$'; then
  printf '%s\n' "Publish refused: image tag must be the exact 40-character release Git SHA" >&2
  exit 2
fi
if [ -n "$(git -C "${repository_root}" status --porcelain)" ]; then
  printf '%s\n' "Publish refused: commit or remove working-tree changes before building a production image" >&2
  exit 2
fi

if [ "${COSTRUCT_SKIP_REGISTRY_LOGIN:-false}" != "true" ]; then
  if ! command -v doctl > /dev/null 2>&1; then
    printf '%s\n' "doctl is required for DigitalOcean registry login" >&2
    exit 2
  fi
  doctl registry login --expiry-seconds 1200
fi

backend_reference="${registry}/costruct2-backend:${image_tag}"
frontend_reference="${registry}/costruct2-frontend:${image_tag}"
for reference in "${backend_reference}" "${frontend_reference}"; do
  if docker buildx imagetools inspect "${reference}" > /dev/null 2>&1; then
    printf '%s\n' "Publish refused: immutable release tag already exists for ${reference}" >&2
    exit 2
  fi
done

docker buildx build --platform "${platform}" \
  --tag "${backend_reference}" --push \
  "${repository_root}/backend"
docker buildx build --platform "${platform}" \
  --build-arg "VITE_PAINT_SNAPSHOT_ENABLED=${paint_snapshot_enabled}" \
  --build-arg "VITE_PAINT_SNAPSHOT_PROJECT_IDS=${paint_snapshot_project_ids}" \
  --tag "${frontend_reference}" --push \
  "${repository_root}/frontend"

registry_digest() {
  # Buildx versions differ in which Go-template fields they expose.  The
  # human-readable inspection contract consistently emits the index digest as
  # the first top-level Digest line, including for images with attestations.
  docker buildx imagetools inspect "$1" \
    | sed -n 's/^Digest:[[:space:]]*//p' \
    | sed -n '1p'
}

backend_digest=$(registry_digest "${backend_reference}")
frontend_digest=$(registry_digest "${frontend_reference}")
for digest in "${backend_digest}" "${frontend_digest}"; do
  if ! printf '%s' "${digest}" | grep -Eq '^sha256:[0-9a-f]{64}$'; then
    printf '%s\n' "Publish failed: registry did not return a valid image digest" >&2
    exit 1
  fi
done

printf '%s\n' "Published ${backend_reference}@${backend_digest}"
printf '%s\n' "Published ${frontend_reference}@${frontend_digest}"
printf '%s\n' "COSTRUCT_BACKEND_IMAGE_DIGEST=${backend_digest}"
printf '%s\n' "COSTRUCT_FRONTEND_IMAGE_DIGEST=${frontend_digest}"
printf '%s\n' "Paint snapshot canary enabled: ${paint_snapshot_enabled}"
printf '%s\n' "Paint snapshot canary projects: ${paint_snapshot_project_ids:-none}"
