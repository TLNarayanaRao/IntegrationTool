#!/usr/bin/env bash
# Deploy exported MINA applications to on-prem Linux hosts over SSH.
#
#   CICD/linux/deploy-linux.sh <dist-dir> <environment>
#
# <dist-dir> is the output of `mina_export.py export` (one folder per app with
# the .pympkg, its .sha256, release.json, runtime-<env>.env and deploy-<env>.env).
# Hosts are prepared once with bootstrap-host.sh.
#
# Environment:
#   MINA_LINUX_HOSTS           space/comma separated hosts (required; GitHub Environment variable)
#   MINA_SSH_USER              deploy user (default mina-deploy)
#   MINA_SSH_KEY_FILE          private key file (default ~/.ssh/id_ed25519)
#   MINA_SSH_KNOWN_HOSTS_FILE  known_hosts with the targets' host keys (strict checking is always on)
#   MINA_SSH_PORT              default 22
#   MINA_SECRETS_DIR           folder with <app>.json written by `mina_export.py secrets`
#   MINA_APPS                  optional space separated subset of apps to deploy
#   MINA_ROLLBACK_ALL_ON_FAILURE  true (default): roll back hosts already updated in this run
#   MINA_DRY_RUN               true: print the plan only
set -Eeuo pipefail

DIST="${1:?usage: deploy-linux.sh <dist-dir> <environment>}"
ENVIRONMENT="${2:?usage: deploy-linux.sh <dist-dir> <environment>}"
[[ "$ENVIRONMENT" =~ ^[a-z][a-z0-9-]{0,31}$ ]] || { echo "invalid environment" >&2; exit 1; }
HOSTS="${MINA_LINUX_HOSTS:-}"
HOSTS="${HOSTS//,/ }"
SSH_USER="${MINA_SSH_USER:-mina-deploy}"
SSH_PORT="${MINA_SSH_PORT:-22}"
KEY_FILE="${MINA_SSH_KEY_FILE:-$HOME/.ssh/id_ed25519}"
KNOWN_HOSTS="${MINA_SSH_KNOWN_HOSTS_FILE:-$HOME/.ssh/known_hosts}"
SECRETS_DIR="${MINA_SECRETS_DIR:-}"
ROLLBACK_ALL="${MINA_ROLLBACK_ALL_ON_FAILURE:-true}"
DRY_RUN="${MINA_DRY_RUN:-false}"
STAGING=/var/lib/mina-deploy/incoming
INSTALLER=/usr/local/sbin/mina-app-install

die() { echo "ERROR: $*" >&2; exit 1; }
[[ -n "${HOSTS// /}" ]] || die "set MINA_LINUX_HOSTS for environment $ENVIRONMENT"
[[ "$SSH_PORT" =~ ^[0-9]{1,5}$ ]] || die "invalid MINA_SSH_PORT"
[[ -f "$DIST/releases.json" ]] || die "$DIST/releases.json not found; run the export first"
if [[ "$DRY_RUN" != true ]]; then
  [[ -f "$KEY_FILE" ]] || die "SSH key not found: $KEY_FILE"
  [[ -f "$KNOWN_HOSTS" ]] || die "known_hosts not found: $KNOWN_HOSTS (strict host key checking is required)"
fi
SSH_OPTS=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o "UserKnownHostsFile=$KNOWN_HOSTS"
          -o ConnectTimeout=15 -o ServerAliveInterval=15 -i "$KEY_FILE" -p "$SSH_PORT")
SCP_OPTS=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o "UserKnownHostsFile=$KNOWN_HOSTS"
          -o ConnectTimeout=15 -i "$KEY_FILE" -P "$SSH_PORT" -q)

remote() { local host="$1"; shift; ssh "${SSH_OPTS[@]}" "$SSH_USER@$host" "$@"; }

deploy_app() {
  local app_dir="$1" env_file app release_id remote_dir secrets_file host updated=() quoted=()
  env_file="$app_dir/deploy-$ENVIRONMENT.env"
  [[ -f "$env_file" ]] || die "$env_file not found; was the app exported for $ENVIRONMENT?"
  # Values were written with shlex.quote by mina_export.py.
  # shellcheck disable=SC1090
  source "$env_file"
  app="$MINA_APP"
  if [[ -n "${MINA_APPS:-}" && " $MINA_APPS " != *" $app "* ]]; then echo "skip $app (not in MINA_APPS)"; return 0; fi
  if [[ "${MINA_APP_ENABLED:-true}" != true ]]; then echo "skip $app (disabled for $ENVIRONMENT)"; return 0; fi
  release_id="${MINA_VERSION}-${MINA_ARCHIVE_SHA256:0:12}"
  (cd "$app_dir" && sha256sum --check --strict --status "$MINA_ARCHIVE.sha256") || die "checksum mismatch for $MINA_ARCHIVE"
  secrets_file=""
  if [[ -n "$SECRETS_DIR" && -f "$SECRETS_DIR/$app.json" ]]; then secrets_file="$SECRETS_DIR/$app.json"; fi
  echo "== $app $release_id -> [$HOSTS] profile=$MINA_PROFILE"
  if [[ "$DRY_RUN" == true ]]; then return 0; fi
  for host in $HOSTS; do
    echo "-- $host"
    remote_dir="$STAGING/$app-$release_id-$$"
    remote "$host" "mkdir -m 0700 -p '$remote_dir'"
    scp "${SCP_OPTS[@]}" "$app_dir/$MINA_ARCHIVE" "$SSH_USER@$host:$remote_dir/$MINA_ARCHIVE"
    scp "${SCP_OPTS[@]}" "$app_dir/runtime-$ENVIRONMENT.env" "$SSH_USER@$host:$remote_dir/runtime.env"
    quoted=(sudo "$INSTALLER" install --app "$app" --release-id "$release_id" --archive "$remote_dir/$MINA_ARCHIVE"
            --sha256 "$MINA_ARCHIVE_SHA256" --runtime-env "$remote_dir/runtime.env" --profile "$MINA_PROFILE"
            --keep "${MINA_LINUX_KEEP_RELEASES:-5}" --health-timeout "${MINA_LINUX_HEALTH_TIMEOUT_SECONDS:-60}")
    if [[ -n "${MINA_HEALTH_URL:-}" ]]; then quoted+=(--health-url "$MINA_HEALTH_URL"); fi
    if [[ -n "$secrets_file" ]]; then
      scp "${SCP_OPTS[@]}" "$secrets_file" "$SSH_USER@$host:$remote_dir/secrets.json"
      quoted+=(--secrets "$remote_dir/secrets.json")
    fi
    if remote "$host" "$(printf '%q ' "${quoted[@]}"); rc=\$?; rm -rf '$remote_dir'; exit \$rc"; then
      updated+=("$host")
    else
      echo "ERROR: $app failed on $host (that host kept or restored its previous release)" >&2
      if [[ "$ROLLBACK_ALL" == true ]]; then
        for done_host in "${updated[@]}"; do
          echo "-- rolling back $app on $done_host"
          remote "$done_host" "sudo $INSTALLER rollback --app $(printf '%q' "$app")" || echo "WARNING: rollback failed on $done_host" >&2
        done
      fi
      return 1
    fi
  done
  echo "OK $app $release_id on ${#updated[@]} host(s)"
}

status=0
shopt -s nullglob
for app_dir in "$DIST"/*/; do
  [[ -f "$app_dir/release.json" ]] || continue
  ( deploy_app "${app_dir%/}" ) || status=1
done
exit "$status"
