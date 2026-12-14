#!/usr/bin/env bash
set -euo pipefail

: "${DEPLOY_PATH:?DEPLOY_PATH is required}"
: "${IMAGE_OWNER:?IMAGE_OWNER is required}"
: "${IMAGE_TAG:?IMAGE_TAG is required}"
: "${GHCR_TOKEN:?GHCR_TOKEN is required}"
[[ "$IMAGE_TAG" =~ ^sha-[0-9a-f]{40}$ ]] || { echo "Invalid release revision" >&2; exit 2; }
cd "$DEPLOY_PATH"
login_dir="$(mktemp -d)"
trap 'rm -rf -- "$login_dir"' EXIT
export DOCKER_CONFIG="$login_dir"
printf '%s' "$GHCR_TOKEN" | docker login ghcr.io -u "$IMAGE_OWNER" --password-stdin
unset GHCR_TOKEN
owner=$(printf '%s' "$IMAGE_OWNER" | tr '[:upper:]' '[:lower:]')
export BACKEND_IMAGE="ghcr.io/$owner/aiwerewolf-backend:$IMAGE_TAG"
export FRONTEND_IMAGE="ghcr.io/$owner/aiwerewolf-frontend:$IMAGE_TAG"

docker compose config --quiet
docker compose pull migrate backend match-worker analysis-worker frontend
for image in "$BACKEND_IMAGE" "$FRONTEND_IMAGE"; do
  revision=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")
  test "$revision" = "${IMAGE_TAG#sha-}"
done
docker compose up -d --no-build --pull never --wait --wait-timeout 180 migrate backend match-worker analysis-worker frontend nginx
docker compose ps
endpoint=$(docker compose port nginx 80)
curl --fail --silent --show-error --max-time 10 "http://127.0.0.1:${endpoint##*:}/api/v1/health/ready" >/dev/null
printf '%s\n' 'Deployment health check passed.'
