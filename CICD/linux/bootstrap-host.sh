#!/usr/bin/env bash
# One-time preparation of an on-prem Linux host for MINA application deployments.
# Run as root from a checkout (or a copy) of the CICD/linux folder:
#
#   sudo bash CICD/linux/bootstrap-host.sh --deploy-user mina-deploy \
#        --deploy-key /path/to/ci_deploy_key.pub [--python python3.11]
#
# Creates the service user, directories, the root-owned installer
# /usr/local/sbin/mina-app-install, the systemd unit template mina-app@.service
# and a sudoers rule that lets the deploy user run only that installer.
# Safe to run again (it refreshes the installer and the unit template).
set -Eeuo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
DEPLOY_USER=mina-deploy
DEPLOY_KEY=""
SERVICE_USER=mina
PYTHON_BIN=python3
INSTALL_ROOT=/opt/mina-apps
CONFIG_ROOT=/etc/mina-apps
STATE_ROOT=/var/lib/mina-apps
STAGING_ROOT=/var/lib/mina-deploy/incoming
PIP_ARGS=""
KEEP_RELEASES=5
while (($#)); do
  case "$1" in
    --deploy-user) DEPLOY_USER="$2"; shift 2 ;;
    --deploy-key) DEPLOY_KEY="$2"; shift 2 ;;
    --service-user) SERVICE_USER="$2"; shift 2 ;;
    --python) PYTHON_BIN="$2"; shift 2 ;;
    --install-root) INSTALL_ROOT="$2"; shift 2 ;;
    --config-root) CONFIG_ROOT="$2"; shift 2 ;;
    --pip-args) PIP_ARGS="$2"; shift 2 ;;   # e.g. "--index-url https://pypi.internal/simple" or "--no-index --find-links /srv/wheels"
    --keep) KEEP_RELEASES="$2"; shift 2 ;;
    *) echo "unknown option $1" >&2; exit 1 ;;
  esac
done
[[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 1; }
for name in "$DEPLOY_USER" "$SERVICE_USER"; do
  [[ "$name" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || { echo "invalid user name $name" >&2; exit 1; }
done
command -v systemctl >/dev/null || { echo "systemd is required" >&2; exit 1; }
"$PYTHON_BIN" -c 'import sys, venv, ensurepip; assert sys.version_info >= (3, 11), sys.version' \
  || { echo "$PYTHON_BIN must be Python 3.11+ with venv/ensurepip (e.g. apt install python3.11-venv)" >&2; exit 1; }

id -u "$SERVICE_USER" >/dev/null 2>&1 || useradd --system --home-dir "$STATE_ROOT" --shell /usr/sbin/nologin "$SERVICE_USER"
SERVICE_GROUP="$(id -gn "$SERVICE_USER")"
id -u "$DEPLOY_USER" >/dev/null 2>&1 || useradd --create-home --shell /bin/bash "$DEPLOY_USER"

install -d -m 0755 -o root -g root "$INSTALL_ROOT"
install -d -m 0755 -o root -g root "$CONFIG_ROOT"
install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_GROUP" "$STATE_ROOT"
install -d -m 0755 -o root -g root "$(dirname "$STAGING_ROOT")"
install -d -m 0700 -o "$DEPLOY_USER" -g "$(id -gn "$DEPLOY_USER")" "$STAGING_ROOT"

cat > "$CONFIG_ROOT/installer.conf" <<EOF
# Read by /usr/local/sbin/mina-app-install (written by bootstrap-host.sh).
INSTALL_ROOT=$(printf '%q' "$INSTALL_ROOT")
CONFIG_ROOT=$(printf '%q' "$CONFIG_ROOT")
STATE_ROOT=$(printf '%q' "$STATE_ROOT")
STAGING_ROOT=$(printf '%q' "$STAGING_ROOT")
SERVICE_USER=$(printf '%q' "$SERVICE_USER")
SERVICE_GROUP=$(printf '%q' "$SERVICE_GROUP")
PYTHON_BIN=$(printf '%q' "$(command -v "$PYTHON_BIN")")
PIP_ARGS=$(printf '%q' "$PIP_ARGS")
KEEP_RELEASES=$(printf '%q' "$KEEP_RELEASES")
EOF
chmod 0644 "$CONFIG_ROOT/installer.conf"

install -m 0755 -o root -g root "$HERE/mina-app-install.sh" /usr/local/sbin/mina-app-install
sed -e "s|@INSTALL_ROOT@|$INSTALL_ROOT|g" -e "s|@CONFIG_ROOT@|$CONFIG_ROOT|g" -e "s|@STATE_ROOT@|$STATE_ROOT|g" \
    -e "s|@SERVICE_USER@|$SERVICE_USER|g" -e "s|@SERVICE_GROUP@|$SERVICE_GROUP|g" \
    "$HERE/mina-app@.service" > /etc/systemd/system/mina-app@.service
chmod 0644 /etc/systemd/system/mina-app@.service
systemctl daemon-reload

sudoers="/etc/sudoers.d/mina-deploy"
printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/mina-app-install\n' "$DEPLOY_USER" > "$sudoers.tmp"
chmod 0440 "$sudoers.tmp"
visudo -cf "$sudoers.tmp" >/dev/null
mv -f "$sudoers.tmp" "$sudoers"

if [[ -n "$DEPLOY_KEY" ]]; then
  home="$(getent passwd "$DEPLOY_USER" | cut -d: -f6)"
  install -d -m 0700 -o "$DEPLOY_USER" -g "$(id -gn "$DEPLOY_USER")" "$home/.ssh"
  touch "$home/.ssh/authorized_keys"
  grep -qxF "$(cat "$DEPLOY_KEY")" "$home/.ssh/authorized_keys" || cat "$DEPLOY_KEY" >> "$home/.ssh/authorized_keys"
  chown "$DEPLOY_USER":"$(id -gn "$DEPLOY_USER")" "$home/.ssh/authorized_keys"
  chmod 0600 "$home/.ssh/authorized_keys"
fi

echo "Host ready: deploy user $DEPLOY_USER may run 'sudo /usr/local/sbin/mina-app-install'."
echo "Add this host's key to the MINA_SSH_KNOWN_HOSTS GitHub variable:  ssh-keyscan -t ed25519 $(hostname -f)"
