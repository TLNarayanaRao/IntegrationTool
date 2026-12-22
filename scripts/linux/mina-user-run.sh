#!/usr/bin/env bash
# MINA on Linux with your own account: no sudo, no systemd, nothing outside your home folder.
#
#   ./mina-control-plane.sh &        # first run installs, every run starts it
#   ./mina-control-plane.sh key      # show the owner key
#   ./mina-control-plane.sh status | stop | upgrade | help
#
#   ./mina-data-plane.sh &           # machine that runs applications (first run writes the INI to fill in)
#
# One source file, copied under both names: the name selects the component.
# Everything is installed in $HOME/mina (change it with MINA_HOME or --home).
# See docs/LINUX_NO_SUDO.md.
set -euo pipefail
trap '' HUP   # keep running after the terminal is closed

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
case "$(basename "$0")" in
  *data-plane*) COMPONENT=data-plane ;;
  *) COMPONENT=control-plane ;;
esac

HOME_DIR="${MINA_HOME:-}"
if [[ -z "$HOME_DIR" ]]; then
  if [[ -f "$HERE/software/scripts/linux/mina-setup.py" ]]; then HOME_DIR="$HERE"; else HOME_DIR="$HOME/mina"; fi
fi
previous=""
for argument in "$@"; do
  if [[ "$previous" == --home ]]; then HOME_DIR="$argument"; fi
  case "$argument" in --home=*) HOME_DIR="${argument#--home=}" ;; esac
  previous="$argument"
done
[[ "$HOME_DIR" == /* ]] || HOME_DIR="$PWD/$HOME_DIR"
export MINA_HOME="$HOME_DIR"

if [[ -f "$HERE/MinaLinuxSetup.zip" ]]; then
  ENTRY="$HERE/MinaLinuxSetup.zip"
elif [[ -f "$HOME_DIR/software/scripts/linux/mina-setup.py" ]]; then
  ENTRY="$HOME_DIR/software/scripts/linux/mina-setup.py"
else
  echo "MinaLinuxSetup.zip not found. Copy it next to this script ($HERE)." >&2
  exit 2
fi

PYTHON=""
for candidate in "${MINA_PYTHON:-}" python3.14 python3.13 python3.12 python3 \
    "$HOME/.local/bin/python3.14" "$HOME/.local/bin/python3.13" "$HOME/.local/bin/python3.12"; do
  [[ -n "$candidate" ]] && command -v "$candidate" >/dev/null 2>&1 || continue
  if "$candidate" -c 'import sys, venv, ensurepip, ssl; raise SystemExit(sys.version_info < (3, 12))' >/dev/null 2>&1; then
    PYTHON="$(command -v "$candidate")"; break
  fi
done
if [[ -z "$PYTHON" ]]; then
  cat >&2 <<'EOF'
Python 3.12 or newer (with venv) was not found. You can install it in your own account, without sudo:
    curl -LsSf https://astral.sh/uv/install.sh | sh
    ~/.local/bin/uv python install 3.12
Then run this script again. If Python is somewhere else, set MINA_PYTHON=/path/to/python3.12.
EOF
  exit 1
fi
# A background job must never read the terminal: it would be suspended.
exec "$PYTHON" "$ENTRY" user "$COMPONENT" "$@" </dev/null
