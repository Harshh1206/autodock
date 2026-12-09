#!/usr/bin/env sh
# AutoDOCK generated operational health helper.
set -eu
COMPOSE_FILE="$(dirname "$0")/docker-compose.yml"
if command -v docker >/dev/null 2>&1; then
  docker compose -f "$COMPOSE_FILE" ps
else
  echo "docker is not installed or not on PATH" >&2
  exit 1
fi
