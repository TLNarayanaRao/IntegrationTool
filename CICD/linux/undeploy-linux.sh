#!/usr/bin/env bash
# Undeploy an application from every host of an environment.
#
#   CICD/linux/undeploy-linux.sh <app> [--purge-data]
#
# On each host `mina-app-install remove` stops and disables mina-app@<app> and deletes its
# releases, configuration and secrets. The data directory (/var/lib/mina-apps/<app>) and
# history.log stay unless --purge-data is given. Removing an app that is not installed is a
# no-op, so a failed run can simply be repeated.
# Uses the same MINA_LINUX_HOSTS / MINA_SSH_* variables as deploy-linux.sh;
# MINA_DRY_RUN=true prints the plan only.
set -Eeuo pipefail
APP="${1:?usage: undeploy-linux.sh <app> [--purge-data]}"
PURGE="${2:-}"
[[ "$APP" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$ ]] || { echo "invalid app" >&2; exit 1; }
[[ -z "$PURGE" || "$PURGE" == --purge-data ]] || { echo "usage: undeploy-linux.sh <app> [--purge-data]" >&2; exit 1; }
HOSTS="${MINA_LINUX_HOSTS:?set MINA_LINUX_HOSTS}"
HOSTS="${HOSTS//,/ }"
SSH_OPTS=(-o BatchMode=yes -o StrictHostKeyChecking=yes
          -o "UserKnownHostsFile=${MINA_SSH_KNOWN_HOSTS_FILE:-$HOME/.ssh/known_hosts}"
          -o ConnectTimeout=15 -i "${MINA_SSH_KEY_FILE:-$HOME/.ssh/id_ed25519}" -p "${MINA_SSH_PORT:-22}")
args=(sudo /usr/local/sbin/mina-app-install remove --app "$APP")
if [[ -n "$PURGE" ]]; then args+=(--purge-data); fi
echo "== undeploy $APP from [$HOSTS]${PURGE:+ (purging data)}"
if [[ "${MINA_DRY_RUN:-false}" == true ]]; then exit 0; fi
# Every host is attempted even after a failure, so one unreachable host does not leave the rest running.
status=0
for host in $HOSTS; do
  echo "-- $host"
  if ! ssh "${SSH_OPTS[@]}" "${MINA_SSH_USER:-mina-deploy}@$host" "$(printf '%q ' "${args[@]}")"; then
    echo "ERROR: undeploy of $APP failed on $host" >&2
    status=1
  fi
done
if ((status == 0)); then echo "OK $APP undeployed from every host"; fi
exit "$status"
