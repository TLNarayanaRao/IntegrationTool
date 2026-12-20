"""Send Ctrl+Break to a runtime worker's process group (Windows).

Workers are started with CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP, so each
has its own hidden console. GenerateConsoleCtrlEvent reaches only processes on
the caller's console, so a Ctrl+Break sent by the Control Plane or an agent
never arrives (and fails outright when they have no console). This helper runs
as a separate short-lived process: it leaves its own console, attaches to the
worker's, ignores the event itself and raises it for the worker's process group.
The caller's own console is never touched.

Standard library only: it runs as ``python -I console_break.py PID`` and, in the
packaged Control Plane, as ``MinaAdministrator.exe --mina-console-break PID``.
Exit codes: 0 sent, 2 cannot attach, 3 not sent, 64 bad arguments.
"""
import sys

CTRL_BREAK_EVENT = 1


def send(pid: int) -> int:
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.FreeConsole()
    if not kernel32.AttachConsole(pid):
        return 2
    kernel32.SetConsoleCtrlHandler(None, True)  # this helper ignores the event
    return 0 if kernel32.GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, pid) else 3


def main(argv=None) -> int:
    arguments = sys.argv[1:] if argv is None else list(argv)
    try:
        pid = int(arguments[0])
    except (IndexError, ValueError):
        return 64
    if pid <= 0 or sys.platform != "win32":
        return 64
    return send(pid)


if __name__ == "__main__":
    raise SystemExit(main())
