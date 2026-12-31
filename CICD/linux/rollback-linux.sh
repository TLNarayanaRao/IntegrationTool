#!/usr/bin/env bash
# Roll an application back on every host of an environment.
#
#   CICD/linux/rollback-linux.sh <app> [release-id]
#
# Without release-id each host returns to the release it ran before the last
# deployment. List installed releases with:  ssh host sudo mina-app-install list --app <app>
# Uses the same MINA_LINUX_HOSTS / MINA_SSH_* variables as deploy-linux.sh.
set -Eeuo pipefail
APP="${1:?usage: rollback-linux.sh <app> [release-id]}"
TO="${2:-}"
[[ "$APP" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$ ]] || { echo "invalid app" >&2; exit 1; }
[[ -z "$TO" || "$TO" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$ ]] || { echo "invalid release id" >&2; exit 1; }
HOSTS="${MINA_LINUX_HOSTS:?set MINA_LINUX_HOSTS}"
HOSTS="${HOSTS//,/ }"
SSH_OPTS=(-o BatchMode=yes -o StrictHostKeyChecking=yes
          -o "UserKnownHostsFile=${MINA_SSH_KNOWN_HOSTS_FILE:-$HOME/.ssh/known_hosts}"
          -o ConnectTimeout=15 -o ServerAliveInterval=15
          -i "${MINA_SSH_KEY_FILE:-$HOME/.ssh/id_ed25519}" -p "${MINA_SSH_PORT:-22}")
args=(sudo /usr/local/sbin/mina-app-install rollback --app "$APP")
if [[ -n "$TO" ]]; then args+=(--to "$TO"); fi
status=0
for host in $HOSTS; do
  echo "-- $host"
  ssh "${SSH_OPTS[@]}" "${MINA_SSH_USER:-mina-deploy}@$host" "$(printf '%q ' "${args[@]}")" || status=1
done
exit "$status"
