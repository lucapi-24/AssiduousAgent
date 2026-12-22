#!/usr/bin/env bash
# Deploys one version on this machine: pull, back up, migrate, switch, and go back if it fails.
#
#   deploy.sh <image-prefix> <commit-sha>      e.g. deploy.sh ghcr.io/acme/plan 3f2a...
#
# Runs from the release directory that holds this version's compose.yaml and Caddyfile.
#   REGISTRY_USER   when set, the registry token is read from stdin and forgotten afterwards
#   SKIP_PULL=1     use images already on this machine (CI smoke test)
#   ASSIDUOUS_ROOT  where .env, backups and releases live (default /opt/assiduous)
set -Eeuo pipefail

ROOT="${ASSIDUOUS_ROOT:-/opt/assiduous}"
KEEP=5 # backups and releases
PREFIX="${1:-}"
TAG="${2:-}"
RELEASE="$(cd "$(dirname "$0")" && pwd)"

log() { printf '[deploy] %s\n' "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }

[[ "$PREFIX" =~ ^[a-z0-9][a-z0-9./_-]*$ ]] || die "invalid image prefix"
[[ "$TAG" =~ ^[0-9a-f]{40}$ ]] || die "the version must be a full commit sha"
[[ -f "$ROOT/.env" ]] || die "$ROOT/.env is missing: run bootstrap.sh first"

trap 'log "ERROR: stopped before switching; the version in service was not touched" >&2' ERR
mkdir -p "$ROOT/backups" "$ROOT/sites"
exec 9>"$ROOT/.deploy.lock"
flock --nonblock 9 || die "another deploy is running"

# compose <release dir> <prefix> <tag> <arguments...>
compose() {
  local dir="$1" prefix="$2" tag="$3"
  shift 3
  IMAGE_PREFIX="$prefix" IMAGE_TAG="$tag" SITES_DIR="$ROOT/sites" docker compose \
    --env-file "$ROOT/.env" --file "$dir/compose.yaml" "$@"
}
new() { compose "$RELEASE" "$PREFIX" "$TAG" "$@"; }

# "current" records the version in service: <release dir> <prefix> <tag>
OLD_RELEASE="" OLD_PREFIX="" OLD_TAG=""
if [[ -f "$ROOT/current" ]]; then
  read -r OLD_RELEASE OLD_PREFIX OLD_TAG <"$ROOT/current"
fi

if [[ -z "${SKIP_PULL:-}" ]]; then
  DOCKER_CONFIG="$(mktemp -d)"
  export DOCKER_CONFIG
  trap 'rm -rf "$DOCKER_CONFIG"' EXIT
  if [[ -n "${REGISTRY_USER:-}" ]]; then
    docker login "${PREFIX%%/*}" --username "$REGISTRY_USER" --password-stdin >/dev/null
  fi
  log "pulling $TAG"
  new --profile tools pull --quiet
fi

log "starting the database and the queue"
new up --detach --wait db redis </dev/null

if [[ -n "$OLD_TAG" ]]; then
  backup="$ROOT/backups/$(date -u +%Y%m%dT%H%M%SZ)-before-${TAG:0:12}.dump"
  log "backing up the database to $backup"
  (umask 077 && new exec -T db pg_dump -U assiduous -Fc assiduous </dev/null >"$backup.part")
  mv "$backup.part" "$backup"
fi

# A migration must keep working with the version in service: going back does not undo it.
log "applying migrations"
new run --rm -T migrate </dev/null

trap - ERR
log "switching to $TAG"
if ! new up --detach --wait --wait-timeout 180 --remove-orphans </dev/null; then
  new ps --all || true
  new logs --tail 60 api worker web caddy || true
  if [[ -n "$OLD_TAG" && -f "$OLD_RELEASE/compose.yaml" ]]; then
    log "the new version is not healthy: going back to $OLD_TAG"
    compose "$OLD_RELEASE" "$OLD_PREFIX" "$OLD_TAG" \
      up --detach --wait --wait-timeout 180 --remove-orphans </dev/null ||
      die "the previous version did not start either"
    die "deploy failed; $OLD_TAG is back in service"
  fi
  new stop api worker web caddy # a crash loop would make the next attempt fail at once
  die "deploy failed and there is no previous version to go back to"
fi
printf '%s %s %s\n' "$RELEASE" "$PREFIX" "$TAG" >"$ROOT/current"

# Clean up only what earlier deploys left: old backups, releases and images of this app.
find "$ROOT/backups" -maxdepth 1 -name '*-before-*.dump' | sort -r | tail -n "+$((KEEP + 1))" |
  xargs -r rm -f
if [[ "$RELEASE" == "$ROOT/releases/"* ]]; then
  find "$ROOT/releases" -mindepth 1 -maxdepth 1 -type d ! -path "$RELEASE" \
    ! -path "${OLD_RELEASE:-$RELEASE}" -printf '%T@ %p\n' | sort -rn | cut -d' ' -f2- |
    tail -n "+$KEEP" | xargs -r rm -rf
fi
for app in api web; do
  docker image ls "$PREFIX-$app" --format '{{.Repository}}:{{.Tag}}' |
    grep -vF -e ":$TAG" -e ":${OLD_TAG:-$TAG}" | xargs -r docker image rm >/dev/null || true
done
log "done: $TAG is in service"
