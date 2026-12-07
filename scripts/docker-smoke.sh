#!/usr/bin/env bash
# Smoke-test a built image the way people start it: one `docker run` on a fresh volume, no keys
# given. Checks the health check, the UI and a deep link, the never-fall-back paths, the setup code
# in the log, and that recreating the container on the same volume keeps the keys (docs/13 §3.2).
# CI runs it after `docker build`; it cleans up its container and volume.
#
#   scripts/docker-smoke.sh [image]        # default image: banyan; port: $BANYAN_SMOKE_PORT or 18010
set -euo pipefail

image=${1:-banyan}
name=banyan-smoke-$$
volume=banyan-smoke-$$
base=http://127.0.0.1:${BANYAN_SMOKE_PORT:-18010}

cleanup() {
    docker rm -f "$name" >/dev/null 2>&1 || true
    docker volume rm "$volume" >/dev/null 2>&1 || true
}
trap cleanup EXIT

fail() {
    echo "FAIL: $*" >&2
    docker logs "$name" >&2 2>&1 || true
    exit 1
}
expect() { # expect <actual> <wanted> <what>
    [ "$1" = "$2" ] || fail "$3: got '$1', want '$2'"
    echo "ok    $3"
}
status() { curl -s -o /dev/null -w '%{http_code}' "$base$1"; }
header() { curl -s -o /dev/null -D - "$base$1" | tr -d '\r' | grep -i "^$2:" | cut -d' ' -f2- || true; }

start() {
    docker run -d --name "$name" -p "${base#http://}:8010" -v "$volume:/data" "$image" >/dev/null
    for _ in $(seq 60); do
        [ "$(status /api/v1/health)" = 200 ] && return 0
        [ "$(docker inspect -f '{{.State.Running}}' "$name")" = true ] || fail "the container exited"
        sleep 1
    done
    fail "the server did not answer in 60 s"
}

start
echo "ok    server up; image filesystem $(docker exec "$name" du -sxh / 2>/dev/null | cut -f1)"
expect "$(docker exec "$name" id -u)" 10001 "runs as the unprivileged user"
expect "$(curl -s "$base/api/v1/health" | grep -o '"status":"ok"')" '"status":"ok"' "GET /api/v1/health"

index=$(curl -s "$base/")
case $index in *"<html"*) echo "ok    GET / returns the UI" ;; *) fail "GET / is not HTML" ;; esac
expect "$(header / cache-control)" no-cache "index.html is revalidated"
expect "$(curl -s "$base/contents/123")" "$index" "a deep link returns index.html"
expect "$(status /settings/channels)" 200 "another deep link"
expect "$(status /accounts/ana.smith)" 200 "a deep link with a dot in it"

[[ $index =~ /_next/static/[^\"]*\.js ]] || fail "index.html references no /_next/static/ script"
chunk=${BASH_REMATCH[0]}
expect "$(status "$chunk")" 200 "a hashed asset is served"
expect "$(header "$chunk" cache-control)" "public, max-age=31536000, immutable" "hashed assets are cached"
expect "$(status /_next/static/chunks/missing.js)" 404 "a missing asset is 404, not HTML"
expect "$(status /favicon.ico)" 404 "a missing file with an extension is 404"
expect "$(header /api/v1/nope content-type)" application/json "unknown /api paths keep the JSON 404"
expect "$(status /api/v1/nope)" 404 "unknown /api paths are 404"
expect "$(header /mcp content-type)" application/json "/mcp returns JSON, never HTML"
expect "$(status /mcp)" 401 "/mcp requires Bearer auth"
expect "$(status /mcp/nope)" 404 "unknown /mcp paths never fall back"

logs=$(docker logs "$name" 2>&1)
[[ $logs == *"one-time setup code"* ]] || fail "no setup code in the log"
echo "ok    the setup code is in the log"

# Docker's own HEALTHCHECK: every 5 s during the start period on Engine 25+, after 30 s on older
# engines. Wait for it once.
for _ in $(seq 75); do
    case $(docker inspect -f '{{.State.Health.Status}}' "$name") in
        healthy) break ;;
        unhealthy) fail "the image's HEALTHCHECK failed" ;;
    esac
    sleep 1
done
expect "$(docker inspect -f '{{.State.Health.Status}}' "$name")" healthy "the image's HEALTHCHECK passes"

keys=$(docker exec "$name" sha256sum /data/secrets.env)
docker rm -f "$name" >/dev/null
start
expect "$(docker exec "$name" sha256sum /data/secrets.env)" "$keys" "keys survive recreating the container"
expect "$(status /)" 200 "the recreated container serves the UI"

echo "docker smoke test passed"
