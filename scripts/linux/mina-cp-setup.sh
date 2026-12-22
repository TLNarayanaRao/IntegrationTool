#!/usr/bin/env bash
# One-step MINA Control Plane setup for Linux (systemd).
#
#   sudo bash mina-cp-setup.sh                      # install: HTTPS on 9443, generated keys
#   sudo bash mina-cp-setup.sh --upgrade            # new bundle: keep data, keys, certificate
#   sudo bash mina-cp-setup.sh --uninstall [--purge]
#   sudo bash mina-cp-setup.sh --help               # every option
#
# Put this file next to MinaLinuxSetup.zip (created on Windows with
# `py -3 scripts/linux/mina-setup.py bundle`), or run it from a source checkout.
# It installs missing OS prerequisites with apt or dnf, then runs
# `python3 MinaLinuxSetup.zip install "$@"`. See docs/CONTROL_PLANE_SETUP.md.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENTRY=""
SKIP_PREREQS=false
PREREQ_ONLY_CHECK=false
ARGS=()
while (($#)); do
  case "$1" in
    --bundle) ENTRY="${2:?--bundle needs the MinaLinuxSetup.zip path}"; shift 2 ;;
    --bundle=*) ENTRY="${1#--bundle=}"; shift ;;
    --skip-prereqs) SKIP_PREREQS=true; shift ;;
    --uninstall|--help|-h) SKIP_PREREQS=true; ARGS+=("$1"); shift ;;
    --dry-run) PREREQ_ONLY_CHECK=true; ARGS+=("$1"); shift ;;
    *) ARGS+=("$1"); shift ;;
  esac
done

if [[ -z "$ENTRY" ]]; then
  if [[ -f "$SCRIPT_DIR/MinaLinuxSetup.zip" ]]; then
    ENTRY="$SCRIPT_DIR/MinaLinuxSetup.zip"
  elif [[ -f "$SCRIPT_DIR/mina-setup.py" ]]; then
    ENTRY="$SCRIPT_DIR/mina-setup.py"
  else
    echo "MinaLinuxSetup.zip not found next to this script; pass --bundle /path/MinaLinuxSetup.zip" >&2
    exit 2
  fi
fi
[[ -f "$ENTRY" ]] || { echo "Setup bundle not found: $ENTRY" >&2; exit 2; }

if [[ $EUID -ne 0 && "$PREREQ_ONLY_CHECK" != true && " ${ARGS[*]-} " != *" --help "* && " ${ARGS[*]-} " != *" -h "* ]]; then
  echo "Run as root: sudo bash $0 ${ARGS[*]-}" >&2
  echo "No sudo access? Run ./mina-control-plane.sh & instead: it installs in your home folder." >&2
  exit 1
fi

# Newest Python 3.12+ available on the host.
find_python() {
  local candidate
  for candidate in python3.14 python3.13 python3.12 python3; do
    if command -v "$candidate" >/dev/null 2>&1 \
        && "$candidate" -c 'import sys; raise SystemExit(sys.version_info < (3, 12))' 2>/dev/null; then
      command -v "$candidate"; return 0
    fi
  done
  return 1
}

python_ready() {
  local python="$1"
  "$python" -c 'import venv, ensurepip, ssl' >/dev/null 2>&1
}

install_prerequisites() {
  local missing=() python version
  python="$(find_python || true)"
  for tool in tar openssl curl objdump objcopy ldd; do
    command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
  done
  if [[ -n "$python" ]] && python_ready "$python" && ((${#missing[@]} == 0)); then
    return 0
  fi
  if [[ "$PREREQ_ONLY_CHECK" == true ]]; then
    [[ -n "$python" ]] && python_ready "$python" || missing+=("python3.12+ with venv")
    echo "Dry run: would install OS prerequisites with apt-get/dnf (missing: ${missing[*]})"
    return 0
  fi
  echo "==> Installing OS prerequisites"
  if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q
    apt-get install -y -q ca-certificates tar openssl curl binutils libc-bin python3 python3-venv
    python="$(find_python || true)"
    if [[ -z "$python" ]]; then
      apt-get install -y -q python3.12 python3.12-venv || true
      python="$(find_python || true)"
    fi
    if [[ -n "$python" ]]; then
      version="$("$python" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
      # venv + shared libpython are needed for the Administrator source build.
      apt-get install -y -q "python${version}-venv" "libpython${version}" || true
    fi
  elif command -v dnf >/dev/null 2>&1 || command -v yum >/dev/null 2>&1; then
    local manager; manager="$(command -v dnf || command -v yum)"
    "$manager" install -y ca-certificates tar openssl curl binutils glibc-common
    python="$(find_python || true)"
    if [[ -z "$python" ]]; then
      "$manager" install -y python3.12 python3.12-pip || "$manager" install -y python3 python3-pip
      python="$(find_python || true)"
    fi
  else
    echo "No apt-get or dnf found. Install Python 3.12+ (with venv), tar, openssl, curl and binutils, then rerun with --skip-prereqs." >&2
    exit 1
  fi
}

if [[ "$SKIP_PREREQS" != true ]]; then
  install_prerequisites
fi

PYTHON="$(find_python || true)"
if [[ -z "$PYTHON" ]]; then
  echo "Python 3.12 or newer is required (install python3.12 and rerun)." >&2
  exit 1
fi
exec "$PYTHON" "$ENTRY" install ${ARGS[@]+"${ARGS[@]}"}
