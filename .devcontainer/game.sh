#!/usr/bin/env bash
# Disposable simulated model stack. Do not read deployment settings from .env.
set -euo pipefail
cd "$(dirname "$0")/.."
if docker compose version >/dev/null 2>&1; then
  compose=(docker compose)
else
  compose=(docker-compose)
fi
export NGINX_PORT=18080 POSTGRES_PORT=15433 REDIS_PORT=16380
export BACKEND_IMAGE=moonspace-backend:local FRONTEND_IMAGE=moonspace-frontend:local
export COMPOSE_PARALLEL_LIMIT=1 COMPOSE_PROFILES="" KAFKA_EVENTS_ENABLED=false
stack() {
  "${compose[@]}" --env-file /dev/null -p moonspace -f docker-compose.yml \
    -f docker-compose.exercise.yml -f .devcontainer/compose.yml "$@"
}

case "${1:-start}" in
  start|resume)
    if ! docker info >/dev/null 2>&1; then
      echo "Docker 尚未就绪，请稍后重新执行 bash .devcontainer/game.sh start。" >&2
      exit 1
    fi
    if [[ "${1:-start}" == start ]]; then
      stack build backend frontend
    fi
    stack up -d --no-build --wait --wait-timeout 300
    curl --fail --silent --show-error --retry 4 "http://127.0.0.1:$NGINX_PORT/api/v1/health/ready" >/dev/null
    echo "月隐村已就绪。请从端口面板打开 18080，保持 Private。"
    ;;
  status) stack ps -a ;;
  logs) stack logs --tail 60 ;;
  stop) stack down ;;
  check) stack config --quiet ;;
  *) echo "用法：bash .devcontainer/game.sh [start|resume|status|logs|stop|check]" >&2; exit 2 ;;
esac
