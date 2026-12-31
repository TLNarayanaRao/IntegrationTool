#!/usr/bin/env bash
set -euo pipefail
shopt -s extglob

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INI_FILE="${MINA_ADMIN_INI:-$SCRIPT_DIR/mina-control-plane.ini}"
[[ -f "$INI_FILE" ]] || { echo "Configuration file not found: $INI_FILE" >&2; exit 1; }

ini_value() {
  local wanted_section="$1" wanted_key="$2" section="" line key value
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    line="${line#$'\xef\xbb\xbf'}"
    line="${line#${line%%[![:space:]]*}}"
    [[ -z "$line" || "$line" == \#* || "$line" == \;* ]] && continue
    if [[ "$line" =~ ^\[([^]]+)\]$ ]]; then section="${BASH_REMATCH[1]}"; continue; fi
    [[ "$section" == "$wanted_section" && "$line" == *=* ]] || continue
    key="${line%%=*}"; value="${line#*=}"
    key="${key##+([[:space:]])}"; key="${key%%+([[:space:]])}"
    value="${value#${value%%[![:space:]]*}}"; value="${value%%+([[:space:]])}"
    [[ "$key" == "$wanted_key" ]] || continue
    printf '%s' "$value"; return 0
  done < "$INI_FILE"
}

ini_value_or_empty() { ini_value "$1" "$2" || true; }
INSTALL_ROOT="${MINA_INSTALL_ROOT:-$(ini_value_or_empty setup install_root)}"
[[ -n "$INSTALL_ROOT" ]] || INSTALL_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
export MINA_INSTALL_ROOT="$INSTALL_ROOT"

configured_home="$(ini_value_or_empty control-plane home)"
configured_data="$(ini_value_or_empty control-plane data_dir)"
configured_log="$(ini_value_or_empty control-plane log_dir)"
configured_pid="$(ini_value_or_empty control-plane pid_dir)"
export MINA_ADMIN_HOST="$(ini_value_or_empty control-plane host)"
export MINA_ADMIN_PORT="$(ini_value_or_empty control-plane port)"
health_interval="$(ini_value_or_empty control-plane health_interval_seconds)"
agent_health_stale="$(ini_value_or_empty control-plane agent_health_stale_seconds)"
export MINA_ADMIN_HEALTH_INTERVAL_SECONDS="${MINA_ADMIN_HEALTH_INTERVAL_SECONDS:-${health_interval:-30}}"
export MINA_ADMIN_AGENT_HEALTH_STALE_SECONDS="${MINA_ADMIN_AGENT_HEALTH_STALE_SECONDS:-${agent_health_stale:-180}}"
export MINA_ADMIN_HOME="${configured_home:-$INSTALL_ROOT/control-plane}"
export MINA_ADMIN_DATA_DIR="${configured_data:-$INSTALL_ROOT/control-plane-data}"
export MINA_ADMIN_LOG_DIR="${configured_log:-$INSTALL_ROOT/logs/control-plane}"
export MINA_ADMIN_PID_DIR="${configured_pid:-$INSTALL_ROOT/run}"
export MINA_ADMIN_API_KEY="$(ini_value control-plane api_key)"
export MINA_ADMIN_SECRET_KEY="$(ini_value control-plane secret_key)"
configured_runtime_data="$(ini_value_or_empty runtime data_dir)"
configured_runtime_log="$(ini_value_or_empty runtime log_dir)"
configured_driver_home="$(ini_value_or_empty runtime driver_home)"
configured_java_bridge="$(ini_value_or_empty runtime java_bridge_home)"
configured_java="$(ini_value_or_empty runtime java)"
export MINA_DATA_DIR="${configured_runtime_data:-$INSTALL_ROOT/runtime/data}"
export MINA_RUNTIME_LOG_DIR="${configured_runtime_log:-$INSTALL_ROOT/logs/runtime}"
export MINA_DRIVER_HOME="${configured_driver_home:-$INSTALL_ROOT/drivers}"
default_java_bridge="$INSTALL_ROOT/java-bridge/build"
if [[ ! -d "$default_java_bridge/classes" && -d "${MINA_SOURCE_ROOT:-$INSTALL_ROOT/software}/java-bridge/build/classes" ]]; then
  default_java_bridge="${MINA_SOURCE_ROOT:-$INSTALL_ROOT/software}/java-bridge/build"
fi
export MINA_JAVA_BRIDGE_HOME="${configured_java_bridge:-${MINA_JAVA_BRIDGE_HOME:-$default_java_bridge}}"
if [[ -n "$configured_java" ]]; then export MINA_JAVA="$configured_java"; fi
runtime_command="$(ini_value_or_empty control-plane runtime_command)"
local_runtime="$(ini_value_or_empty control-plane install_local_runtime)"
case "${local_runtime,,}" in
  false|no|off|0) ;;
  *)
    if [[ -x "$INSTALL_ROOT/runtime/.venv/bin/python" ]]; then
      export MINA_PYTHON_EXECUTABLE="${MINA_PYTHON_EXECUTABLE:-$INSTALL_ROOT/runtime/.venv/bin/python}"
    fi
    if [[ -z "$runtime_command" && -x "$INSTALL_ROOT/runtime/mina-runtime" ]]; then
      printf -v runtime_command '%q --application "{application}" --environment "{environment}"' "$INSTALL_ROOT/runtime/mina-runtime"
    fi ;;
esac
if [[ -n "$runtime_command" ]]; then export MINA_ADMIN_RUNTIME_COMMAND="$runtime_command"; else unset MINA_ADMIN_RUNTIME_COMMAND; fi

EXECUTABLE="$MINA_ADMIN_HOME/mina-control-plane"
if [[ ! -x "$EXECUTABLE" && -x "$MINA_ADMIN_HOME/MinaAdministrator" ]]; then
  EXECUTABLE="$MINA_ADMIN_HOME/MinaAdministrator"
fi
PID_FILE="$MINA_ADMIN_PID_DIR/control-plane.pid"
PROCESS_LOG="$MINA_ADMIN_LOG_DIR/administrator.log"
mkdir -p "$MINA_ADMIN_DATA_DIR" "$MINA_ADMIN_LOG_DIR" "$MINA_ADMIN_PID_DIR"
running() {
  local pid
  [[ -f "$PID_FILE" ]] || return 1
  pid="$(cat "$PID_FILE")"
  [[ "$pid" =~ ^[1-9][0-9]*$ && -r "/proc/$pid/cmdline" ]] || return 1
  grep -Fzx -- "$EXECUTABLE" "/proc/$pid/cmdline" >/dev/null && kill -0 "$pid" 2>/dev/null
}
start() { if running; then echo "Already running (PID $(cat "$PID_FILE"))"; return; fi; [[ -x "$EXECUTABLE" ]] || { echo "Executable not found: $EXECUTABLE" >&2; return 1; }; nohup "$EXECUTABLE" >> "$PROCESS_LOG" 2>&1 & echo $! > "$PID_FILE"
  sleep 2  # a wrong setting or a busy port ends the program at once
  running || { echo "The Control Plane ended right after it started. The end of $PROCESS_LOG:" >&2; tail -n 15 "$PROCESS_LOG" >&2; rm -f "$PID_FILE"; return 1; }
  echo "Started (PID $(cat "$PID_FILE"))"; }
stop() { if ! running; then echo "Already stopped"; rm -f "$PID_FILE"; return; fi; kill "$(cat "$PID_FILE")"; for _ in {1..30}; do running || break; sleep 1; done; running && { echo "Did not stop gracefully" >&2; return 1; }; rm -f "$PID_FILE"; echo "Stopped"; }
status() { if running; then echo "RUNNING PID $(cat "$PID_FILE")"; else echo "STOPPED"; fi; }
case "${1:-start}" in start) start;; stop) stop;; restart) stop; start;; status) status;; *) echo "Usage: $0 {start|stop|restart|status}" >&2; exit 2;; esac
