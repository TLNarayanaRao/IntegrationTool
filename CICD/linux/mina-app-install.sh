#!/usr/bin/env bash
# MINA application installer for on-prem Linux hosts.
#
# Installed once per host by bootstrap-host.sh as /usr/local/sbin/mina-app-install
# (root-owned). The CI deploy user may run only this command with sudo.
#
#   mina-app-install install  --app APP --release-id ID --archive FILE --sha256 HEX \
#                             --runtime-env FILE --profile PROFILE [--secrets FILE] \
#                             [--keep N] [--health-url URL] [--health-timeout SECONDS]
#   mina-app-install rollback --app APP [--to RELEASE_ID]
#   mina-app-install start    --app APP [--health-url URL] [--health-timeout SECONDS]
#   mina-app-install stop     --app APP
#   mina-app-install restart  --app APP [--health-url URL] [--health-timeout SECONDS]
#   mina-app-install logs     --app APP [--lines N]
#   mina-app-install status   --app APP
#   mina-app-install list     --app APP
#   mina-app-install remove   --app APP [--purge-data]
#
# stop also disables the service, so a stopped application stays stopped after a reboot; start,
# restart, rollback and install enable it again.
#
# remove (undeploy) stops and disables mina-app@APP and deletes every release and its
# configuration and secrets. history.log stays (with a "remove" record) unless --purge-data,
# which also deletes the application's data directory (receipts, watermarks).
#
# Layout (defaults from /etc/mina-apps/installer.conf):
#   $INSTALL_ROOT/APP/releases/ID/        extracted archive + .venv (root-owned, read-only to the service)
#   $INSTALL_ROOT/APP/current -> releases/ID
#   $CONFIG_ROOT/APP/ID/{runtime.env,secrets.json}
#   $CONFIG_ROOT/APP/current -> ID
#   $STATE_ROOT/APP                        MINA_DATA_DIR (owned by the service user)
# Exit codes: 0 ok, 1 usage/validation, 2 preflight failed (nothing changed),
#             3 health check failed (rolled back), 4 rollback impossible,
#             5 the service could not be stopped (remove changed nothing),
#             6 another change of the same application is still running on this host (nothing changed).
set -Eeuo pipefail
umask 022

CONF_FILE="${MINA_INSTALLER_CONF:-/etc/mina-apps/installer.conf}"
INSTALL_ROOT=/opt/mina-apps
CONFIG_ROOT=/etc/mina-apps
STATE_ROOT=/var/lib/mina-apps
STAGING_ROOT=/var/lib/mina-deploy/incoming
SERVICE_USER=mina
SERVICE_GROUP=mina
PYTHON_BIN=python3
PIP_ARGS=""
KEEP_RELEASES=5
UNIT_TEMPLATE=mina-app@
STABLE_SECONDS=10
LOCK_WAIT_SECONDS=900
# shellcheck disable=SC1090
[[ -f "$CONF_FILE" ]] && source "$CONF_FILE"

# Nobody may be reading any more (the SSH connection was lost): that must not end a change halfway.
log() { printf '[mina-app-install] %s\n' "$*" || true; }
die() { printf '[mina-app-install] ERROR: %s\n' "$1" >&2 || true; exit "${2:-1}"; }  # die MESSAGE [EXIT_CODE]

[[ $EUID -eq 0 ]] || die "run as root (sudo)"
command -v systemctl >/dev/null || die "systemd is required"

ACTION="${1:-}"; shift || true
APP="" RELEASE_ID="" ARCHIVE="" SHA256="" RUNTIME_ENV="" SECRETS="" PROFILE="" HEALTH_URL="" HEALTH_TIMEOUT=60 TO="" PURGE_DATA=false LINES_WANTED=200
while (($#)); do
  # Without this, an option at the end of the line with no value ended in "unbound variable".
  if [[ "$1" != --purge-data && $# -lt 2 ]]; then die "$1 needs a value"; fi
  case "$1" in
    --app) APP="$2"; shift 2 ;;
    --release-id) RELEASE_ID="$2"; shift 2 ;;
    --archive) ARCHIVE="$2"; shift 2 ;;
    --sha256) SHA256="$2"; shift 2 ;;
    --runtime-env) RUNTIME_ENV="$2"; shift 2 ;;
    --secrets) SECRETS="$2"; shift 2 ;;
    --profile) PROFILE="$2"; shift 2 ;;
    --keep) KEEP_RELEASES="$2"; shift 2 ;;
    --health-url) HEALTH_URL="$2"; shift 2 ;;
    --health-timeout) HEALTH_TIMEOUT="$2"; shift 2 ;;
    --to) TO="$2"; shift 2 ;;
    --lines) LINES_WANTED="$2"; shift 2 ;;
    --purge-data) PURGE_DATA=true; shift ;;
    *) die "unknown option $1" ;;
  esac
done

[[ "$APP" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$ ]] || die "invalid --app"
[[ "$KEEP_RELEASES" =~ ^[1-9][0-9]?$ ]] || die "invalid --keep"
[[ "$HEALTH_TIMEOUT" =~ ^[1-9][0-9]{0,3}$ ]] || die "invalid --health-timeout"
[[ "$LINES_WANTED" =~ ^[1-9][0-9]{0,4}$ ]] || die "invalid --lines"
if [[ -n "$HEALTH_URL" && ! "$HEALTH_URL" =~ ^https?://[^[:space:]]+$ ]]; then die "invalid --health-url"; fi
APP_ROOT="$INSTALL_ROOT/$APP"
APP_CONFIG="$CONFIG_ROOT/$APP"
UNIT="${UNIT_TEMPLATE}${APP}.service"

staged() {  # Only files the deploy user put in the staging directory are accepted.
  local path real
  path="$1"
  [[ -f "$path" && ! -L "$path" ]] || die "staged file not found: $path"
  real="$(readlink -f -- "$path")"
  [[ "$real" == "$STAGING_ROOT"/* ]] || die "file must be inside $STAGING_ROOT: $path"
  printf '%s' "$real"
}

stage_link() {  # Prepare the replacement of a link; a link that is right already needs none.
  rm -f -- "$2.new" || return 1
  [[ "$(readlink -- "$2" 2>/dev/null || true)" == "$1" ]] || ln -sfn -- "$1" "$2.new"
}
use_link() { [[ ! -L "$1.new" ]] || mv -Tf -- "$1.new" "$1"; }  # atomic

set_previous() {  # Written aside and renamed: a full disk must not leave an empty file, that is no way back.
  if printf '%s' "$1" > "$APP_ROOT/previous.new" && mv -Tf -- "$APP_ROOT/previous.new" "$APP_ROOT/previous"; then return 0; fi
  rm -f -- "$APP_ROOT/previous.new" || true
  return 1
}

only_one() {  # Two changes of one application at the same time would mix their releases and configuration.
  local lock="$INSTALL_ROOT/.$APP.lock"
  install -d -m 0755 "$INSTALL_ROOT"
  exec 9> "$lock"
  if ! flock -n 9; then
    log "another change of $APP is running on this host; waiting for it"
    flock -w "$LOCK_WAIT_SECONDS" 9 || die "another change of $APP is still running on this host; nothing was changed. Try again when it has finished" 6
  fi
}

current_release() { [[ -L "$APP_ROOT/current" ]] && basename "$(readlink -- "$APP_ROOT/current")" || true; }

service_healthy() {
  local deadline restarts_before restarts stable_since now
  # Less time than the service must be stable could never succeed: every release would be rolled back.
  deadline=$((SECONDS + (HEALTH_TIMEOUT > STABLE_SECONDS + 5 ? HEALTH_TIMEOUT : STABLE_SECONDS + 5)))
  restarts_before="$(systemctl show -p NRestarts --value "$UNIT" 2>/dev/null || echo 0)"
  stable_since=""
  while ((SECONDS < deadline)); do
    now=$SECONDS
    restarts="$(systemctl show -p NRestarts --value "$UNIT" 2>/dev/null || echo 0)"
    if systemctl is-active --quiet "$UNIT" && [[ "$restarts" == "$restarts_before" ]]; then
      [[ -n "$stable_since" ]] || stable_since=$now
      if ((now - stable_since >= STABLE_SECONDS)); then
        if [[ -z "$HEALTH_URL" ]]; then return 0; fi
        if curl --fail --silent --show-error --max-time 5 -o /dev/null -- "$HEALTH_URL"; then return 0; fi
      fi
    else
      stable_since=""
      restarts_before="$restarts"
      if systemctl is-failed --quiet "$UNIT"; then return 1; fi
    fi
    sleep 2
  done
  return 1
}

activate() {  # activate RELEASE_ID : point both links at a release and restart the service.
  # Returns non-zero instead of exiting, so callers can roll back when systemd refuses the start.
  local id="$1"
  [[ -d "$APP_ROOT/releases/$id" && -d "$APP_CONFIG/$id" ]] || return 4
  # set -e does not apply here. Both links are prepared before one is changed: on a full disk the old
  # release used to be restarted and reported as the new one.
  if ! { stage_link "releases/$id" "$APP_ROOT/current" && stage_link "$id" "$APP_CONFIG/current"; }; then
    rm -f -- "$APP_ROOT/current.new" "$APP_CONFIG/current.new" || true
    return 5
  fi
  use_link "$APP_ROOT/current" || return 5
  use_link "$APP_CONFIG/current" || return 5
  systemctl daemon-reload || return 5
  systemctl enable --quiet "$UNIT" || return 5
  # A release that crash-looped leaves the unit at its start limit (StartLimitBurst); without this a
  # fix deployed within StartLimitIntervalSec is refused with "Start request repeated too quickly".
  systemctl reset-failed "$UNIT" 2>/dev/null || true
  systemctl restart "$UNIT" || return 5
}

deactivate() {  # A failed release with nothing to fall back to must not become the next rollback target.
  systemctl disable --now --quiet "$UNIT" || true
  rm -f -- "$APP_ROOT/current" "$APP_CONFIG/current"
}

record() {  # A full disk must not stop a rollback because its history line cannot be written.
  printf '%s %s %s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2" "${SUDO_USER:-root}" >> "$APP_ROOT/history.log" \
    || log "WARNING: could not write $APP_ROOT/history.log"
}

clean_up() {  # Staged secrets and whatever an install did not finish are removed whatever happens.
  [[ -z "${STAGED_SECRETS:-}" ]] || rm -f -- "$STAGED_SECRETS" || true
  [[ -z "${STAGED_CONFIG:-}" ]] || rm -rf -- "$STAGED_CONFIG" || true
  # Half-unpacked releases used disk space and counted as kept releases.
  if [[ -n "${INCOMPLETE:-}" && "$(current_release)" != "$(basename "$INCOMPLETE")" ]]; then rm -rf -- "$INCOMPLETE" || true; fi
}

prune() {
  local keep_current keep_previous id index=0
  keep_current="$(current_release)"
  keep_previous="$(cat "$APP_ROOT/previous" 2>/dev/null || true)"
  # Newest first; never delete the current or the previous (rollback) release.
  while IFS= read -r id; do
    [[ -n "$id" ]] || continue
    index=$((index + 1))
    if [[ "$id" == "$keep_current" || "$id" == "$keep_previous" ]]; then continue; fi
    if ((index > KEEP_RELEASES)); then
      log "pruning release $id"
      rm -rf -- "${APP_ROOT:?}/releases/$id" "${APP_CONFIG:?}/$id" "${APP_CONFIG:?}/$id.bak" "${APP_CONFIG:?}/$id.new"
    fi
  done < <(ls -1t -- "$APP_ROOT/releases" 2>/dev/null)
}

do_install() {
  [[ "$RELEASE_ID" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$ ]] || die "invalid --release-id"
  [[ "$SHA256" =~ ^[0-9a-f]{64}$ ]] || die "invalid --sha256"
  [[ "$PROFILE" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$ ]] || die "invalid --profile"
  local archive runtime secrets="" release config previous earlier report rc restored=false
  local -a pins=()
  trap clean_up EXIT
  archive="$(staged "$ARCHIVE")"
  runtime="$(staged "$RUNTIME_ENV")"
  if [[ -n "$SECRETS" ]]; then secrets="$(staged "$SECRETS")"; STAGED_SECRETS="$secrets"; fi

  echo "$SHA256  $archive" | sha256sum --check --status || die "checksum mismatch for $(basename "$archive")"
  release="$APP_ROOT/releases/$RELEASE_ID"
  config="$APP_CONFIG/$RELEASE_ID"
  install -d -m 0755 -o root -g root "$APP_ROOT" "$APP_ROOT/releases"
  install -d -m 0750 -o root -g "$SERVICE_GROUP" "$APP_CONFIG"
  install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_GROUP" "$STATE_ROOT/$APP"

  if [[ -f "$release/.mina-release" && "$(cat "$release/.mina-release")" == "$SHA256" ]]; then
    log "release $RELEASE_ID already unpacked; reusing it"
  else
    rm -rf -- "$release"
    INCOMPLETE="$release"
    install -d -m 0755 "$release"
    log "unpacking $(basename "$archive") into $release"
    "$PYTHON_BIN" -m zipfile -e "$archive" "$release"
    log "creating virtual environment and installing requirements"
    "$PYTHON_BIN" -m venv "$release/.venv"
    # The exact versions the application was built with. Archives of older MINA versions have no such file.
    if [[ -f "$release/constraints.txt" ]]; then pins=(-c "$release/constraints.txt"); fi
    # shellcheck disable=SC2086
    "$release/.venv/bin/python" -m pip install --disable-pip-version-check --no-input --quiet \
      -r "$release/requirements.txt" ${pins[@]+"${pins[@]}"} $PIP_ARGS \
      || die "the packages of $APP $RELEASE_ID could not be installed; the running release was not changed. Check the message above, the package index (PIP_INDEX_URL) and that $PYTHON_BIN is the Python version that built the archive, then deploy again"
    "$release/.venv/bin/python" -m compileall -q "$release/application" "$release/run.py" >/dev/null || true
    chown -R root:root "$release"
    chmod -R u=rwX,go=rX "$release"
    printf '%s' "$SHA256" > "$release/.mina-release"
    INCOMPLETE=""
  fi

  # The new configuration is staged next to the release's config and swapped in
  # only after the preflight passes.
  rm -rf -- "$config.new"
  STAGED_CONFIG="$config.new"
  install -d -m 0750 -o root -g "$SERVICE_GROUP" "$config.new"
  install -m 0640 -o root -g "$SERVICE_GROUP" "$runtime" "$config.new/runtime.env"
  printf 'MINA_DATA_DIR=%s\n' "$STATE_ROOT/$APP" >> "$config.new/runtime.env"
  if [[ -n "$secrets" ]]; then
    install -m 0640 -o root -g "$SERVICE_GROUP" "$secrets" "$config.new/secrets.json"
  else
    printf '{}' > "$config.new/secrets.json"
    chown root:"$SERVICE_GROUP" "$config.new/secrets.json"; chmod 0640 "$config.new/secrets.json"
  fi
  rm -f -- "$archive" "$runtime"

  previous="$(current_release)"
  # $config.bak is left when an install was interrupted before the service took over the new configuration.
  if [[ "$previous" == "$RELEASE_ID" && ! -d "$config.bak" ]] && systemctl is-active --quiet "$UNIT" \
     && cmp -s "$config.new/runtime.env" "$config/runtime.env" && cmp -s "$config.new/secrets.json" "$config/secrets.json"; then
    rm -rf -- "$config.new"
    log "$APP $RELEASE_ID is already running with the same configuration; nothing to do"
    return 0
  fi

  log "preflight: run.py --check --environment $PROFILE"
  set +e
  report="$(cd "$release" && runuser -u "$SERVICE_USER" -- env -i PATH=/usr/local/bin:/usr/bin:/bin HOME="$STATE_ROOT/$APP" \
    MINA_ENVIRONMENT="$PROFILE" MINA_SECRET_FILE="$config.new/secrets.json" MINA_DATA_DIR="$STATE_ROOT/$APP" \
    "$release/.venv/bin/python" -I "$release/run.py" --check --environment "$PROFILE")"
  rc=$?
  set -e
  if ((rc != 0)); then
    printf '%s\n' "$report" | "$PYTHON_BIN" -c 'import json,sys
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)
for item in data.get("failures", []):
    print("  missing %s: %s -> %s" % (item.get("kind"), item.get("name"), item.get("install")))' >&2 || true
    rm -rf -- "$config.new"
    die "preflight failed for $APP $RELEASE_ID (exit $rc); the running release was not changed" 2
  fi

  earlier="$(cat "$APP_ROOT/previous" 2>/dev/null || true)"
  if [[ -n "$previous" && "$previous" != "$RELEASE_ID" ]]; then
    set_previous "$previous" || die "could not write $APP_ROOT/previous (is the disk full?); the running release was not changed"
  fi
  # Same release redeployed with new configuration: keep the old one to restore. One that an interrupted
  # install left is the last configuration that worked, so it stays.
  if [[ -d "$config.bak" ]]; then rm -rf -- "$config"; elif [[ -d "$config" ]]; then mv -T -- "$config" "$config.bak"; fi
  mv -T -- "$config.new" "$config"
  log "activating $RELEASE_ID (previous: ${previous:-none})"
  if activate "$RELEASE_ID" && service_healthy; then
    rm -rf -- "$config.bak"
    record deploy "$RELEASE_ID"
    log "$UNIT is healthy on release $RELEASE_ID"
    prune
    return 0
  fi
  log "start or health check failed; recent log:"
  journalctl -u "$UNIT" -n 40 --no-pager >&2 || true
  record failed "$RELEASE_ID"
  if [[ -d "$config.bak" ]]; then
    log "restoring the previous configuration of $RELEASE_ID"
    rm -rf -- "$config"; mv -T -- "$config.bak" "$config"
    restored=true
  fi
  if [[ "$previous" == "$RELEASE_ID" && "$restored" == true ]]; then
    activate "$RELEASE_ID" || die "restoring the previous configuration failed" 4
    record rollback "$RELEASE_ID"
    if service_healthy; then log "previous configuration restored"; else log "WARNING: previous configuration is not healthy either"; fi
  elif [[ -n "$previous" && "$previous" != "$RELEASE_ID" ]]; then
    log "rolling back to $previous"
    activate "$previous" || die "rollback to $previous failed" 4
    # Without this a later rollback would "return" to the release that runs already, and report success.
    if [[ -z "$earlier" || "$earlier" == "$previous" ]] || ! set_previous "$earlier"; then rm -f -- "$APP_ROOT/previous"; fi
    record rollback "$previous"
    if service_healthy; then log "rolled back to $previous"; else log "WARNING: $previous is not healthy either"; fi
  else
    deactivate
    log "no previous release; service stopped"
  fi
  exit 3
}

do_rollback() {
  local current target rc=0
  current="$(current_release)"
  target="${TO:-$(cat "$APP_ROOT/previous" 2>/dev/null || true)}"
  [[ -n "$target" ]] || die "no previous release recorded for $APP; pass --to RELEASE_ID" 4
  [[ "$target" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$ ]] || die "invalid --to"
  [[ -d "$APP_ROOT/releases/$target" && -d "$APP_CONFIG/$target" ]] || die "release $target is not installed" 4
  log "rolling back $APP from ${current:-none} to $target"
  activate "$target" || rc=$?
  # Also when the service refused to start: the links point at the target then, and this is the way back.
  if [[ -n "$current" && "$current" != "$target" && "$(current_release)" == "$target" ]]; then
    set_previous "$current" || log "WARNING: could not write $APP_ROOT/previous; return with --to $current"
  fi
  if ((rc != 0)); then die "rollback failed; $(current_release) is the selected release now" 4; fi
  record rollback "$target"
  if service_healthy; then log "$UNIT is healthy on $target"; else die "$UNIT is not healthy after rollback" 3; fi
}

do_remove() {
  local current unit_known
  current="$(current_release)"
  unit_known="$(systemctl show -p LoadState --value "$UNIT" 2>/dev/null || true)"
  # Kept data and history alone do not count as installed, unless they are what --purge-data removes.
  if [[ ! -d "$APP_ROOT/releases" && ! -d "$APP_CONFIG" ]] \
     && [[ "$PURGE_DATA" != true || ( ! -d "$STATE_ROOT/$APP" && ! -d "$APP_ROOT" ) ]] \
     && ! systemctl is-enabled --quiet "$UNIT" 2>/dev/null && ! systemctl is-active --quiet "$UNIT"; then
    log "$APP is not installed; nothing to remove"
    return 0
  fi
  log "stopping and disabling $UNIT (release ${current:-none})"
  # Stop first and delete nothing until the unit is really down: a remove that cannot stop the
  # service must not leave it running without its release or configuration.
  if [[ "$unit_known" != not-found ]]; then
    systemctl disable --now --quiet "$UNIT" 2>/dev/null || systemctl stop "$UNIT" 2>/dev/null || true
    systemctl reset-failed "$UNIT" 2>/dev/null || true
  fi
  if systemctl is-active --quiet "$UNIT"; then die "$UNIT is still running; nothing was removed" 5; fi
  rm -rf -- "${APP_ROOT:?}/releases" "$APP_ROOT/current" "$APP_ROOT/previous"
  rm -rf -- "${APP_CONFIG:?}"  # every release's runtime.env and secrets.json
  if [[ "$PURGE_DATA" == true ]]; then
    rm -rf -- "${STATE_ROOT:?}/$APP" "${APP_ROOT:?}"
    log "removed $APP, its configuration, secrets, data directory and history"
    return 0
  fi
  install -d -m 0755 -o root -g root "$APP_ROOT"
  record remove "${current:-none}"
  log "removed $APP and its configuration and secrets; kept $STATE_ROOT/$APP and $APP_ROOT/history.log (--purge-data deletes them)"
}

do_start() {  # do_start start|restart
  local current
  current="$(current_release)"
  [[ -n "$current" && -d "$APP_ROOT/releases/$current" ]] || die "$APP is not installed on this host; deploy it first" 4
  if [[ "$1" == start ]] && systemctl is-active --quiet "$UNIT"; then
    systemctl enable --quiet "$UNIT" || true
    log "$UNIT is already running release $current"
    return 0
  fi
  log "$1 $UNIT (release $current)"
  systemctl enable --quiet "$UNIT" || die "$UNIT could not be enabled" 5
  systemctl reset-failed "$UNIT" 2>/dev/null || true
  if systemctl restart "$UNIT" && service_healthy; then
    record "$1" "$current"
    log "$UNIT is healthy on release $current"
    return 0
  fi
  log "$1 failed; recent log:"
  journalctl -u "$UNIT" -n 40 --no-pager >&2 || true
  record "$1-failed" "$current"
  die "$UNIT is not healthy after $1" 3
}

do_stop() {
  local current
  current="$(current_release)"
  [[ -n "$current" ]] || die "$APP is not installed on this host" 4
  if ! systemctl is-active --quiet "$UNIT" && ! systemctl is-enabled --quiet "$UNIT" 2>/dev/null; then
    log "$UNIT is already stopped"
    return 0
  fi
  log "stopping $UNIT (release $current); work in progress may finish first"
  systemctl disable --now --quiet "$UNIT" 2>/dev/null || systemctl stop "$UNIT" 2>/dev/null || true
  if systemctl is-active --quiet "$UNIT"; then die "$UNIT is still running" 5; fi
  systemctl reset-failed "$UNIT" 2>/dev/null || true
  record stop "$current"
  log "$UNIT is stopped and stays stopped after a reboot"
}

# A lost connection must not end a change between two steps; it runs to its end on this host.
case "$ACTION" in install|start|restart|stop|rollback|remove) trap '' HUP PIPE; only_one ;; esac
case "$ACTION" in
  install) do_install ;;
  start|restart) do_start "$ACTION" ;;
  stop) do_stop ;;
  logs) journalctl -u "$UNIT" -n "$LINES_WANTED" --no-pager -o cat ;;
  rollback) do_rollback ;;
  remove) do_remove ;;
  status)
    printf 'current=%s previous=%s service=%s\n' "$(current_release)" "$(cat "$APP_ROOT/previous" 2>/dev/null || true)" \
      "$(systemctl is-active "$UNIT" 2>/dev/null || true)"
    systemctl status --no-pager --lines=0 "$UNIT" || true ;;
  list) ls -1t -- "$APP_ROOT/releases" 2>/dev/null || true ;;
  *) die "usage: mina-app-install install|rollback|start|stop|restart|logs|status|list|remove --app APP ..." ;;
esac
