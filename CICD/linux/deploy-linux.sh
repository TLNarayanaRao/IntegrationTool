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
# MINA_APPS may be separated by spaces, commas or new lines. A name that is not in this build is an
# error: a misspelled name used to deploy nothing and still end green.
read -r -a wanted_apps <<< "$(tr ',\n\t' '   ' <<< "${MINA_APPS:-}")"
for name in "${wanted_apps[@]}"; do
  [[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ && -f "$DIST/$name/release.json" ]] \
    || die "'$name' in MINA_APPS is not an application of this build; it has: $(cd "$DIST" && for item in */release.json; do printf '%s ' "${item%/*}"; done)"
done
MINA_APPS="${wanted_apps[*]}"
if [[ "$DRY_RUN" != true ]]; then
  [[ -f "$KEY_FILE" ]] || die "SSH key not found: $KEY_FILE"
  [[ -f "$KNOWN_HOSTS" ]] || die "known_hosts not found: $KNOWN_HOSTS (strict host key checking is required)"
fi
SSH_OPTS=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o "UserKnownHostsFile=$KNOWN_HOSTS"
          -o ConnectTimeout=15 -o ServerAliveInterval=15 -i "$KEY_FILE" -p "$SSH_PORT")
SCP_OPTS=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o "UserKnownHostsFile=$KNOWN_HOSTS"
          -o ConnectTimeout=15 -i "$KEY_FILE" -P "$SSH_PORT" -q)

remote() { local host="$1"; shift; ssh "${SSH_OPTS[@]}" "$SSH_USER@$host" "$@"; }

undo_host() {  # undo_host HOST APP NEW_RELEASE RELEASE_BEFORE : return a host of this run to what it ran before
  local host="$1" app="$2" release_id="$3" before="$4"
  if [[ "$before" == "$release_id" ]]; then
    echo "-- $app already ran $release_id on $host before this deployment; leaving it"
  elif [[ -z "$before" ]]; then
    echo "WARNING: $app was new on $host; it keeps running $release_id (undeploy it if you do not want that)" >&2
  else
    echo "-- rolling back $app on $host to $before"
    remote "$host" "sudo $INSTALLER rollback --app $(printf '%q' "$app") --to $(printf '%q' "$before")" \
      || echo "WARNING: rollback failed on $host" >&2
  fi
}

undo_updated() {  # uses the variables of deploy_app
  if [[ "$ROLLBACK_ALL" == true ]]; then
    for position in "${!updated[@]}"; do undo_host "${updated[$position]}" "$app" "$release_id" "${previous[$position]}"; done
  fi
}

deploy_app() {
  local app_dir="$1" env_file app release_id remote_dir secrets_file host before answer position rc updated=() previous=() quoted=()
  env_file="$app_dir/deploy-$ENVIRONMENT.env"
  [[ -f "$env_file" ]] || die "$env_file not found; was the app exported for $ENVIRONMENT?"
  # Values were written with shlex.quote by mina_export.py.
  # shellcheck disable=SC1090
  source "$env_file"
  app="$MINA_APP"
  if [[ -n "${MINA_APPS:-}" && " $MINA_APPS " != *" $app "* ]]; then echo "skip $app (not in MINA_APPS)"; return 0; fi
  if [[ "${MINA_APP_ENABLED:-true}" != true ]]; then echo "skip $app (disabled for $ENVIRONMENT)"; return 0; fi
  release_id="${MINA_VERSION}-${MINA_ARCHIVE_SHA256:0:12}"
  # The installer on the host accepts no other names; better known before anything is copied.
  [[ "$app" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$ ]] || die "the artifact name '$app' cannot be installed on Linux hosts: use at most 64 letters, digits, dots, dashes and underscores, starting with a letter or digit"
  [[ "$release_id" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$ ]] || die "the version '$MINA_VERSION' of $app cannot be installed on Linux hosts: use at most 80 letters, digits, dots, dashes and underscores"
  (cd "$app_dir" && sha256sum --check --strict --status "$MINA_ARCHIVE.sha256") || die "checksum mismatch for $MINA_ARCHIVE"
  secrets_file=""
  if [[ -n "$SECRETS_DIR" && -f "$SECRETS_DIR/$app.json" ]]; then secrets_file="$SECRETS_DIR/$app.json"; fi
  echo "== $app $release_id -> [$HOSTS] profile=$MINA_PROFILE"
  if [[ "$DRY_RUN" == true ]]; then return 0; fi
  for host in $HOSTS; do
    echo "-- $host"
    remote_dir="$STAGING/$app-$release_id-$$"
    # A host that does not answer must not look like one without the app: it would then not be rolled back.
    answer="$(remote "$host" "sudo $INSTALLER status --app $(printf '%q' "$app")")" || answer=""
    if ! grep -q '^current=' <<< "$answer"; then
      echo "ERROR: could not read what runs on $host; that host was not changed. Check the SSH key, MINA_SSH_KNOWN_HOSTS and that bootstrap-host.sh prepared the host" >&2
      undo_updated
      return 1
    fi
    before="$(sed -n 's/^current=\([^ ]*\).*/\1/p' <<< "$answer" | head -n 1)"
    # set -e does not apply here (the caller handles the failure), so every copy is checked.
    if ! { remote "$host" "mkdir -m 0700 -p '$remote_dir'" &&
           scp "${SCP_OPTS[@]}" "$app_dir/$MINA_ARCHIVE" "$SSH_USER@$host:$remote_dir/$MINA_ARCHIVE" &&
           scp "${SCP_OPTS[@]}" "$app_dir/runtime-$ENVIRONMENT.env" "$SSH_USER@$host:$remote_dir/runtime.env" &&
           { [[ -z "$secrets_file" ]] || scp "${SCP_OPTS[@]}" "$secrets_file" "$SSH_USER@$host:$remote_dir/secrets.json"; }; }; then
      echo "ERROR: could not copy $app to $host; that host was not changed" >&2
      remote "$host" "rm -rf '$remote_dir'" 2>/dev/null || true
      undo_updated
      return 1
    fi
    quoted=(sudo "$INSTALLER" install --app "$app" --release-id "$release_id" --archive "$remote_dir/$MINA_ARCHIVE"
            --sha256 "$MINA_ARCHIVE_SHA256" --runtime-env "$remote_dir/runtime.env" --profile "$MINA_PROFILE"
            --keep "${MINA_LINUX_KEEP_RELEASES:-5}" --health-timeout "${MINA_LINUX_HEALTH_TIMEOUT_SECONDS:-60}")
    if [[ -n "${MINA_HEALTH_URL:-}" ]]; then quoted+=(--health-url "$MINA_HEALTH_URL"); fi
    if [[ -n "$secrets_file" ]]; then
      quoted+=(--secrets "$remote_dir/secrets.json")
    fi
    rc=0
    remote "$host" "$(printf '%q ' "${quoted[@]}"); rc=\$?; rm -rf '$remote_dir'; exit \$rc" || rc=$?
    if ((rc == 0)); then
      updated+=("$host"); previous+=("$before")
    else
      case "$rc" in
        255) echo "ERROR: the connection to $host was lost while $app was installed. The installation continues there, so the host may run $release_id or ${before:-nothing}; check it with app-linux.sh status $app" >&2 ;;
        4) echo "ERROR: $app failed on $host and its previous release could not be restored; check that host" >&2 ;;
        *) echo "ERROR: $app failed on $host (that host kept or restored its previous release)" >&2 ;;
      esac
      undo_updated
      return 1
    fi
  done
  echo "OK $app $release_id on ${#updated[@]} host(s)"
}

status=0
shopt -s nullglob
for app_dir in "$DIST"/*/; do
  [[ -f "$app_dir/release.json" ]] || continue
  found=true
  ( deploy_app "${app_dir%/}" ) || status=1
done
[[ "${found:-}" == true ]] || die "$DIST has no application to deploy; run the export again"
exit "$status"
