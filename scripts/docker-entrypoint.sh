#!/bin/sh
set -eu
if [ -n "${SERVICE_EVENT_DIR:-}" ]; then
    export SERVICE_EVENT_LOG="$SERVICE_EVENT_DIR/$(hostname)-$$.jsonl"
fi
python -c "from backend.core.config import validate_production_configuration; validate_production_configuration()"
if [ "${AUTO_MIGRATE:-true}" = true ]; then
    python -c "from backend.db.database import init_db; init_db()"
fi
exec "$@"
