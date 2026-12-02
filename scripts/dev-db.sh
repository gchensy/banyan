#!/usr/bin/env bash
# Optional PostgreSQL for development and for running the tests on both databases.
# SQLite needs none of this. Listens on 127.0.0.1:5434 (kivi-ui uses 5433, so both can run).
#
#   scripts/dev-db.sh start   # create or start the container
#   scripts/dev-db.sh stop
#   scripts/dev-db.sh url     # print the URLs to export
set -euo pipefail

NAME=banyan-dev-db
# 16 is the oldest supported version and what CI runs; override to try another one.
IMAGE="${BANYAN_DEV_PG_IMAGE:-postgres:16}"
PORT=5434
HERE="$(cd "$(dirname "$0")" && pwd)"

case "${1:-start}" in
  start)
    if docker container inspect "$NAME" >/dev/null 2>&1; then
      docker start "$NAME" >/dev/null
    else
      docker run -d --name "$NAME" \
        -e POSTGRES_USER=banyan -e POSTGRES_PASSWORD=banyan -e POSTGRES_DB=banyan \
        -p "127.0.0.1:${PORT}:5432" \
        -v "$HERE/init-db.sql:/docker-entrypoint-initdb.d/init-db.sql:ro" \
        --health-cmd "pg_isready -U banyan -d banyan" --health-interval 2s \
        "$IMAGE" >/dev/null
    fi
    for _ in $(seq 1 60); do
      [ "$(docker inspect -f '{{.State.Health.Status}}' "$NAME")" = healthy ] && break
      sleep 1
    done
    "$0" url
    ;;
  stop)
    docker stop "$NAME" >/dev/null
    ;;
  url)
    echo "export BANYAN_DATABASE_URL=postgresql+psycopg://banyan:banyan@127.0.0.1:${PORT}/banyan"
    echo "export BANYAN_TEST_DATABASE_URL=postgresql+psycopg://banyan:banyan@127.0.0.1:${PORT}/banyan_test"
    ;;
  *)
    echo "usage: $0 start|stop|url" >&2
    exit 2
    ;;
esac
