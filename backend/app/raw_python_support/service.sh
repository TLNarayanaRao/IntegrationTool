#!/bin/sh
# Run this application in the background with your own account (no sudo).
#   sh service.sh setup | check | start | stop | restart | status | logs | run
# Settings: app.env beside this file, one NAME=value per line.
cd "$(dirname "$0")" || exit 1
PYTHON=${PYTHON:-python3}
VENV_PYTHON=.venv/bin/python
PID_FILE=service.pid
LOG_DIR=logs

fail() { echo "$*" >&2; exit 1; }

process_command() {  # small container images have no ps, or one without -p
    if [ -r "/proc/$1/cmdline" ]; then tr '\0' ' ' < "/proc/$1/cmdline"; else ps -p "$1" -o args= 2>/dev/null; fi
}

application_pid() {  # prints the process id while the application runs
    [ -f "$PID_FILE" ] || return 1
    pid=$(cat "$PID_FILE")
    case $pid in ''|*[!0-9]*) return 1 ;; esac
    kill -0 "$pid" 2>/dev/null || return 1
    # The number may belong to another program after a reboot, also to another MINA application.
    case $(process_command "$pid") in *run.py*) ;; *) return 1 ;; esac
    if [ -d /proc/self ]; then
        [ "/proc/$pid/cwd" -ef . ] || return 1  # the same folder
    else
        case $(process_command "$pid") in *"$PWD/run.py"*) ;; *) return 1 ;; esac
    fi
    echo "$pid"
}

with_settings() {  # runs a command with the values of app.env, which are never evaluated
    count=$#
    number=0
    if [ -f app.env ]; then
        while IFS= read -r line || [ -n "$line" ]; do
            number=$((number + 1))
            line=$(printf '%s' "$line" | tr -d '\r')
            # Some Windows editors start the file with a mark that hides the first name.
            if [ "$number" -eq 1 ]; then line=${line#"$(printf '\357\273\277')"}; fi
            line=${line#"${line%%[![:space:]]*}"}  # leading blanks
            line=${line#export }
            case $line in '#'*|'') continue ;; *=*) set -- "$@" "$line" ;; *) fail "app.env: line $number is not NAME=value" ;; esac
        done < app.env
    fi
    # Move the command behind the settings: env NAME=value ... command
    while [ "$count" -gt 0 ]; do set -- "$@" "$1"; shift; count=$((count - 1)); done
    exec env "$@"
}

need_setup() { [ -x "$VENV_PYTHON" ] || fail "Run first: sh service.sh setup"; }

setup() {
    "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 11))' || fail "Python 3.11 or later is needed. Set PYTHON=/path/to/python3"
    [ -x "$VENV_PYTHON" ] || "$PYTHON" -m venv .venv || fail "Could not create .venv"
    if [ "$1" = --latest ]; then
        "$VENV_PYTHON" -m pip install --upgrade -r requirements.txt || fail "The packages could not be installed"
    else
        "$VENV_PYTHON" -m pip install -r requirements.txt -c constraints.txt ||
            fail "The tested versions could not be installed. To allow newer ones: sh service.sh setup --latest"
    fi
    echo "Ready. Next: sh service.sh check"
}

start() {
    need_setup
    if pid=$(application_pid); then echo "Already running (process $pid)"; return 0; fi
    mkdir -p "$LOG_DIR" && chmod 700 "$LOG_DIR"
    MINA_LOG_FILE=$PWD/$LOG_DIR/application.log MINA_LOG_CONSOLE=0  # app.env may change both
    export MINA_LOG_FILE MINA_LOG_CONSOLE
    ( with_settings nohup "$VENV_PYTHON" "$PWD/run.py" "$@" ) \
        </dev/null >"$LOG_DIR/console.log" 2>&1 &
    pid=$!
    echo "$pid" > "$PID_FILE"
    waited=0
    while [ "$waited" -lt 3 ]; do
        sleep 1
        waited=$((waited + 1))
        if ! kill -0 "$pid" 2>/dev/null; then
            wait "$pid"
            code=$?
            rm -f "$PID_FILE"
            if [ "$code" -eq 0 ]; then echo "The application finished its work"; return 0; fi
            tail -n 5 "$LOG_DIR/application.log" "$LOG_DIR/console.log" 2>/dev/null | cut -c1-500 >&2
            fail "The application stopped with exit code $code. Logs: $LOG_DIR"
        fi
    done
    echo "Started (process $pid). Logs: $LOG_DIR/application.log"
}

stop() {
    if ! pid=$(application_pid); then rm -f "$PID_FILE"; echo "Not running"; return 0; fi
    echo "Stopping process $pid; jobs in flight finish first"
    kill -TERM "$pid"
    waited=0
    while application_pid >/dev/null; do  # an ended process nobody waited for still answers kill -0
        [ "$waited" -lt "${STOP_SECONDS:-60}" ] || fail "Still running after $waited seconds. Run stop again to wait longer, or: kill -9 $pid"
        sleep 1
        waited=$((waited + 1))
    done
    rm -f "$PID_FILE"
    echo "Stopped"
}

command=${1:-help}
[ $# -eq 0 ] || shift
case $command in
    setup) setup "$@" ;;
    check) need_setup; with_settings "$VENV_PYTHON" run.py --check "$@" ;;
    run) need_setup; with_settings "$VENV_PYTHON" run.py "$@" ;;
    start) start "$@" ;;
    stop) stop ;;
    restart) stop && start "$@" ;;
    status) if pid=$(application_pid); then echo "Running (process $pid)"; else echo "Not running"; exit 3; fi ;;
    logs) tail -n "${LINES_SHOWN:-100}" -F "$LOG_DIR/application.log" ;;
    *) sed -n '2,4s/^# *//p' "$(basename "$0")"; exit 2 ;;
esac
