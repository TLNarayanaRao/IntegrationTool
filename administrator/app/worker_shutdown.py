"""Stop runtime workers gracefully, then force them, within a bounded time.

Runtime workers (backend/run_deployment.py and the exported engine) stop intake
on SIGTERM, SIGINT or Ctrl+Break, give running jobs MINA_SHUTDOWN_GRACE_SECONDS
(default 30) to finish, and exit 0. Stopping a worker therefore:

1. asks it to stop: SIGTERM on POSIX; Ctrl+Break to its process group on
   Windows (through console_break.py, see there why). On POSIX only the worker
   itself is asked: its Java bridge and command processes would end at once, and
   the running jobs need them. They get SIGTERM when the worker has ended. (A
   JVM only prints its threads on Ctrl+Break.) Behind a shell the whole group is
   asked, because a shell does not pass the signal on;
2. waits for its grace period plus STOP_MARGIN_SECONDS;
3. kills the whole process tree of anything still running and waits
   FORCE_WAIT_SECONDS more.

A force stop (kill) skips steps 1 and 2. All workers handed to stop_workers stop
in parallel, so the total time is bounded by the longest grace period, not the
sum. The grace period is capped at MAX_SHUTDOWN_GRACE_SECONDS, so a hung worker
is always killed.

Standard library only (psutil is used when installed): the standalone Linux
agent imports this module too.
"""
from __future__ import annotations

import math
import os
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:
    import psutil
except ImportError:  # the standalone Linux agent may run without psutil
    psutil = None

GRACE_VARIABLE = "MINA_SHUTDOWN_GRACE_SECONDS"
DEFAULT_SHUTDOWN_GRACE_SECONDS = 30.0
MAX_SHUTDOWN_GRACE_SECONDS = 300.0
STOP_MARGIN_SECONDS = 15.0  # a runtime flushes queued Kafka and Pub/Sub sends for up to 10 s, then closes its clients
FORCE_WAIT_SECONDS = 5.0
POLL_SECONDS = 0.1
MAX_PARALLEL_SIGNALS = 16
SHELLS = {"sh", "bash", "dash", "ash", "ksh", "zsh"}
_PROCESS_ERRORS = (OSError,) + ((psutil.Error,) if psutil is not None else ())


def shutdown_grace(value=None) -> float:
    """Grace period a worker uses for ``value`` of MINA_SHUTDOWN_GRACE_SECONDS
    (same reading as the worker), capped at MAX_SHUTDOWN_GRACE_SECONDS."""
    try:
        grace = float(value) if value not in (None, "") else DEFAULT_SHUTDOWN_GRACE_SECONDS
    except (TypeError, ValueError):
        grace = DEFAULT_SHUTDOWN_GRACE_SECONDS
    if math.isnan(grace):
        grace = DEFAULT_SHUTDOWN_GRACE_SECONDS
    return min(MAX_SHUTDOWN_GRACE_SECONDS, max(0.0, grace))


def stop_timeout(grace: float) -> float:
    """Longest time stop_workers can take for one worker with this grace period."""
    return shutdown_grace(grace) + STOP_MARGIN_SECONDS + FORCE_WAIT_SECONDS


def console_break_command(pid: int) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--mina-console-break", str(pid)]
    return [sys.executable, "-I", str(Path(__file__).with_name("console_break.py")), str(pid)]


_POPEN = subprocess.Popen  # the real class, even while a test replaces subprocess.Popen


def send_console_break(pid: int, timeout: float = 15.0) -> bool:
    """Ctrl+Break to the Windows process group ``pid``; whether it was delivered."""
    try:
        with _POPEN(console_break_command(pid), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as helper:
            try:
                return helper.wait(timeout) == 0
            except subprocess.TimeoutExpired:
                helper.kill()
                return False
    except OSError:
        return False


def _running(process) -> bool:
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except _PROCESS_ERRORS:
        return False


def _is_os_process(process) -> bool:
    """A real worker handle. Anything else (a test double) is only asked to
    terminate()/kill() itself: its pid must never be signalled."""
    return isinstance(process, _POPEN) or (psutil is not None and isinstance(process, psutil.Process))


class WorkerStop:
    """One worker process tree to stop.

    ``process`` is the worker's subprocess.Popen (polled, so it is reaped) or a
    psutil.Process of a worker started by an earlier Control Plane or agent run.
    ``group``: the worker leads its own process group (POSIX new session or
    Windows CREATE_NEW_PROCESS_GROUP), so the signal reaches its children too."""

    def __init__(self, process, grace=None, *, group: bool = True, label: str = ""):
        self.process, self.pid, self.group = process, process.pid, group
        self.real = _is_os_process(process)
        self.grace = shutdown_grace(grace)
        self.label = label or str(process.pid)
        self.tree: list = []
        self.forced = False
        self.asked = self.swept = False
        self.outcome = None  # graceful | forced | stuck

    def _leader_alive(self) -> bool:
        if hasattr(self.process, "poll"):
            try:
                return self.process.poll() is None
            except OSError:
                return False
        return _running(self.process)

    def alive(self) -> bool:
        if self._leader_alive():
            return True
        if any(_running(child) for child in self.tree):
            return True
        if os.name == "posix" and self.group and psutil is None and self.real:
            try:
                os.killpg(self.pid, 0)  # members of the worker's group are still running
                return True
            except OSError:
                return False
        return False

    def snapshot(self) -> None:
        """Remember the descendants: they must not outlive a stopped worker
        (a SAP bridge child kept its Program ID registered)."""
        if psutil is None or not self.real:
            return
        try:
            self.tree = psutil.Process(self.pid).children(recursive=True) if self._leader_alive() else self.tree
        except _PROCESS_ERRORS:
            pass

    def interrupt(self) -> bool:
        """Ask the worker to drain and exit; False when the request could not be delivered."""
        self.snapshot()
        if not self.real:
            try:
                self.process.terminate()
            except _PROCESS_ERRORS:
                return False
            return True
        if os.name == "nt":
            return send_console_break(self.pid)
        try:
            if self.group and self._is_shell():
                self.swept = True
                os.killpg(self.pid, signal.SIGTERM)
            else:
                os.kill(self.pid, signal.SIGTERM)
        except ProcessLookupError:
            return True
        except OSError:
            return False
        self.asked = True
        return True

    def _is_shell(self) -> bool:
        try:
            return Path(f"/proc/{self.pid}/comm").read_text(encoding="utf-8", errors="replace").strip() in SHELLS
        except OSError:
            return False

    def sweep(self) -> None:
        """POSIX: the worker ended; ask what is left of its process group to end too.

        Includes processes it started after the stop request, which snapshot() did not see."""
        if not self.asked or self.swept or not self.group or self._leader_alive():
            return
        self.swept = True
        if psutil is not None:
            known = {child.pid for child in self.tree}
            for child in psutil.process_iter():
                try:
                    if child.pid not in known and os.getpgid(child.pid) == self.pid:
                        self.tree.append(child)
                except _PROCESS_ERRORS:
                    pass
            if not any(_running(child) for child in self.tree):
                return
        try:
            os.killpg(self.pid, signal.SIGTERM)
        except OSError:
            pass

    def kill(self) -> None:
        self.forced = True
        if not self.tree:
            self.snapshot()
        if not self.real:
            pass
        elif os.name == "posix" and self.group:
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except OSError:
                pass
        elif os.name == "nt" and psutil is None and self._leader_alive():
            taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
            try:
                subprocess.run([str(taskkill), "/PID", str(self.pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10, check=False)
            except (OSError, subprocess.SubprocessError):
                pass
        for child in self.tree:
            try:
                child.kill()
            except _PROCESS_ERRORS:
                pass
        if self._leader_alive():
            try:
                self.process.kill()
            except _PROCESS_ERRORS:
                pass


def _interrupt_all(stops: list[WorkerStop]) -> list[bool]:
    if os.name != "nt" or len(stops) < 2:
        return [stop.interrupt() for stop in stops]
    # Each Windows Ctrl+Break is a helper process: send them concurrently.
    with ThreadPoolExecutor(max_workers=min(MAX_PARALLEL_SIGNALS, len(stops))) as pool:
        return list(pool.map(lambda stop: stop.interrupt(), stops))


def stop_workers(stops, force: bool = False, *, clock=time.monotonic, sleep=time.sleep) -> list[WorkerStop]:
    """Stop every worker in ``stops`` in parallel; return those still running.

    Graceful: each worker gets its grace period plus STOP_MARGIN_SECONDS after
    the stop request, then is killed. ``force`` kills at once."""
    stops = [stop for stop in stops if stop.alive()]
    if not stops:
        return []
    deadlines: dict[WorkerStop, float] = {}
    delivered = [False] * len(stops) if force else _interrupt_all(stops)
    asked = clock()
    for stop, sent in zip(stops, delivered):
        if sent:
            deadlines[stop] = asked + stop.grace + STOP_MARGIN_SECONDS
        else:
            stop.kill()
            deadlines[stop] = clock() + FORCE_WAIT_SECONDS
    stuck = []
    while deadlines:
        current = clock()
        for stop, deadline in list(deadlines.items()):
            stop.sweep()
            if not stop.alive():
                stop.outcome = "forced" if stop.forced else "graceful"
                del deadlines[stop]
            elif current >= deadline:
                if stop.forced:
                    stop.outcome = "stuck"
                    stuck.append(stop)
                    del deadlines[stop]
                else:
                    stop.kill()
                    deadlines[stop] = current + FORCE_WAIT_SECONDS
        if deadlines:
            sleep(POLL_SECONDS)
    return stuck
