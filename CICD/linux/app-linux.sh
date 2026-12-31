#!/usr/bin/env bash
# Operate an installed application on every on-prem Linux host of an environment.
#
#   CICD/linux/app-linux.sh <operation> <app>
#
#   status    installed release and service state      list      installed releases, newest first
#   logs      last log lines                          start     start, enable at boot, wait until healthy
#   stop      stop; it stays stopped after a reboot   restart   restart and wait until healthy
#   rollback  return to the release before, or to MINA_RELEASE_ID
#   undeploy  remove the application (MINA_PURGE_DATA=true also deletes its data)
#
# Hosts are handled one after the other. start, restart and rollback end at the first host that
# fails, so a problem does not reach the remaining hosts; the others go on with every host.
#
# Environment: MINA_LINUX_HOSTS and MINA_SSH_* as for deploy-linux.sh, and
#   MINA_HEALTH_URL       route that must answer after start and restart (optional)
#   MINA_HEALTH_TIMEOUT   seconds to wait for a healthy service (default 60)
#   MINA_LOG_LINES        lines for logs (default 200)
#   MINA_DRY_RUN          true: print the plan only
set -Eeuo pipefail
OPERATION="${1:?usage: app-linux.sh <operation> <app>}"
APP="${2:?usage: app-linux.sh <operation> <app>}"
die() { echo "ERROR: $*" >&2; exit 1; }
[[ "$APP" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$ ]] || die "invalid app '$APP'"
HOSTS="${MINA_LINUX_HOSTS:?set MINA_LINUX_HOSTS}"
HOSTS="${HOSTS//,/ }"
[[ -n "${HOSTS//[[:space:]]/}" ]] || die "set MINA_LINUX_HOSTS"
DRY_RUN="${MINA_DRY_RUN:-false}"
TIMEOUT="${MINA_HEALTH_TIMEOUT:-60}"
[[ "$TIMEOUT" =~ ^[1-9][0-9]{0,3}$ ]] || die "invalid MINA_HEALTH_TIMEOUT"
SSH_OPTS=(-n -o BatchMode=yes -o StrictHostKeyChecking=yes
          -o "UserKnownHostsFile=${MINA_SSH_KNOWN_HOSTS_FILE:-$HOME/.ssh/known_hosts}"
          -o ConnectTimeout=15 -o ServerAliveInterval=15
          -i "${MINA_SSH_KEY_FILE:-$HOME/.ssh/id_ed25519}" -p "${MINA_SSH_PORT:-22}")

changes=true
stop_on_failure=false
args=(sudo /usr/local/sbin/mina-app-install)
case "$OPERATION" in
  status|list) changes=false; args+=("$OPERATION" --app "$APP") ;;
  logs)
    changes=false
    [[ "${MINA_LOG_LINES:-200}" =~ ^[1-9][0-9]{0,4}$ ]] || die "invalid MINA_LOG_LINES"
    args+=(logs --app "$APP" --lines "${MINA_LOG_LINES:-200}") ;;
  stop) args+=(stop --app "$APP") ;;
  start|restart)
    stop_on_failure=true
    args+=("$OPERATION" --app "$APP" --health-timeout "$TIMEOUT")
    if [[ -n "${MINA_HEALTH_URL:-}" ]]; then args+=(--health-url "$MINA_HEALTH_URL"); fi ;;
  rollback)
    stop_on_failure=true
    args+=(rollback --app "$APP" --health-timeout "$TIMEOUT")
    if [[ -n "${MINA_HEALTH_URL:-}" ]]; then args+=(--health-url "$MINA_HEALTH_URL"); fi
    if [[ -n "${MINA_RELEASE_ID:-}" ]]; then
      [[ "$MINA_RELEASE_ID" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$ ]] || die "invalid release ID"
      args+=(--to "$MINA_RELEASE_ID")
    fi ;;
  undeploy)
    args+=(remove --app "$APP")
    if [[ "${MINA_PURGE_DATA:-false}" == true ]]; then args+=(--purge-data); fi ;;
  *) die "unknown operation '$OPERATION'; use status, list, logs, start, stop, restart, rollback or undeploy" ;;
esac

echo "== $OPERATION $APP on [$HOSTS]"
if [[ "$DRY_RUN" == true && "$changes" == true ]]; then echo "   dry run: nothing was changed"; exit 0; fi
status=0
for host in $HOSTS; do
  if ((status != 0)) && [[ "$stop_on_failure" == true ]]; then echo "-- $host: not attempted"; continue; fi
  echo "-- $host"
  if [[ "$OPERATION" == logs ]]; then
    # Application text must not be read as a workflow command by the runner ("::add-mask::", "##[...]").
    ssh "${SSH_OPTS[@]}" "${MINA_SSH_USER:-mina-deploy}@$host" "$(printf '%q ' "${args[@]}")" \
      | sed -e 's/##\[/## [/g' -e 's/^/  | /' || status=1
  elif ! ssh "${SSH_OPTS[@]}" "${MINA_SSH_USER:-mina-deploy}@$host" "$(printf '%q ' "${args[@]}")"; then
    echo "ERROR: $OPERATION of $APP failed on $host" >&2
    status=1
  fi
done
if ((status != 0)); then
  echo "If a host answered with the usage text, run bootstrap-host.sh there again to update mina-app-install." >&2
fi
exit "$status"
