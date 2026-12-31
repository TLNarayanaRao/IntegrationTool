from __future__ import annotations
from .json_exact import dumps_exact, loads_exact
from .text_safety import json_surrogates, split_lines, utf8_bytes
from .retry_policy import retry_boolean as flag

import json
import base64
import os
import re
import subprocess
import sys
import tempfile
import asyncio
import queue
import threading
import time
import hashlib
import atexit
import logging
import math
import uuid
from concurrent.futures import Future, TimeoutError as FutureTimeout
from decimal import Decimal
from pathlib import Path
from typing import Any

_logger = logging.getLogger(__name__)


class JavaBridgeError(RuntimeError):
    # The bridge's JSON reply when the Java side answered with a failure;
    # None when the call timed out or the JVM stopped without answering.
    response: dict[str, Any] | None = None


_active_process_lock = threading.Lock()
_active_processes: dict[str, set[subprocess.Popen]] = {}


def terminate_execution_processes(execution_scope: str) -> None:
    """Terminate short-lived vendor bridge JVMs owned by one execution."""
    scope = str(execution_scope or '').strip()
    if not scope: return
    close_jms_senders(scope, force=True)
    with _active_process_lock:
        processes = list(_active_processes.pop(scope, set()))
    for process in processes:
        if process.poll() is not None: continue
        try:
            process.terminate()
            process.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            try:
                process.kill()
                process.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired): pass


_PROCESS_STOP_SECONDS = 5.0


def _end_process(process, *, terminate: bool = False, wait: float | None = None) -> bool:
    """End a bridge JVM: terminate (optional), wait, then kill and reap.

    Returns whether the process has exited. Never raises: it runs on close and
    shutdown paths that must release the remaining resources regardless."""
    wait = _PROCESS_STOP_SECONDS if wait is None else wait
    try:
        if process.poll() is not None:
            return True
        if terminate:
            try: process.terminate()
            except OSError: pass
            try:
                process.wait(timeout=wait)
                return True
            except subprocess.TimeoutExpired:
                pass
        try: process.kill()
        except OSError: pass
        try:
            process.wait(timeout=wait)
            return True
        except subprocess.TimeoutExpired:
            _logger.warning("Java bridge process %s did not exit after kill", getattr(process, 'pid', '?'))
            return False
    except Exception:
        _logger.exception("Java bridge process %s could not be stopped", getattr(process, 'pid', '?'))
        return False


def _track_process(scope: str, process: subprocess.Popen) -> None:
    if not scope: return
    with _active_process_lock: _active_processes.setdefault(scope, set()).add(process)


def _untrack_process(scope: str, process: subprocess.Popen) -> None:
    if not scope: return
    with _active_process_lock:
        values = _active_processes.get(scope)
        if values: values.discard(process)
        if not values: _active_processes.pop(scope, None)


def _flatten_sap_cells(values: dict[str, Any], path: str, value: Any) -> None:
    """Values below a nested table: `cell.HEADER>ITEMS>#0>MATNR` (see MinaJavaBridge.setCell)."""
    if isinstance(value, dict):
        for name, item in value.items(): _flatten_sap_cells(values, f'{path}>{name}', item)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value): _flatten_sap_cells(values, f'{path}>#{index}', item)
    else:
        values[f'cell.{path}'] = '' if value is None else value


def flatten_sap_parameter(values: dict[str, Any], prefix: str, path: str, value: Any) -> None:
    """One RFC parameter as bridge values; lists are ABAP tables at any depth."""
    if isinstance(value, dict):
        for name, item in value.items(): flatten_sap_parameter(values, prefix, f'{path}.{name}', item)
    elif isinstance(value, (list, tuple)):
        _flatten_sap_cells(values, path.replace('.', '>'), value)
    else:
        values[f'{prefix}.{path}'] = '' if value is None else value


def flatten_sap_rows(values: dict[str, Any], prefix: str, table: str, rows: list) -> None:
    for index, row in enumerate(rows):
        if isinstance(row, dict):
            for name, item in row.items():
                if isinstance(item, (dict, list, tuple)): _flatten_sap_cells(values, f'{table}>#{index}>{name}', item)
                else: values[f'{prefix}.{table}.{index}.{name}'] = '' if item is None else item
        elif row is not None:
            _flatten_sap_cells(values, f'{table}>#{index}', row)


def _memory_reason(process: Any) -> str:
    """Name an exhausted Java heap: the JVM ends at once and leaves no other explanation."""
    try:
        if process.wait(timeout=2) != 3:  # the exit code of -XX:+ExitOnOutOfMemoryError
            return ""
        heap = next((str(item)[4:-1] for item in process.args if str(item).startswith("-Xmx")), "")
    except (subprocess.TimeoutExpired, AttributeError, TypeError):
        return ""
    return (f"The Java connector ran out of memory{f' (maximum heap {heap} MB)' if heap else ''}, usually because of a very large message. "
            "Increase the Java maximum heap (MB) of the connection.")


class SapJcoListener:
    def __init__(self, process: subprocess.Popen, descriptor: Path, max_pending_events: int = 32):
        self.process = process
        self.descriptor = descriptor
        # Drain the Java bridge continuously.  A large IDoc can be hundreds
        # of KB of JSON; reading stdout only after the previous IDoc finishes
        # processing can fill the Windows pipe and block JCo/SAP callbacks.
        # A bounded queue is deliberate.  Under a burst of large IDocs/RFCs
        # the Java process and SAP gateway apply backpressure instead of
        # allowing Python heap usage to grow without a limit.
        self._events: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=max(2, min(4096, int(max_pending_events))))
        self._command_lock = threading.Lock()
        self._closed = threading.Event()
        self._event_waiters_lock = threading.Lock()
        self._event_waiters: set[tuple[Any, asyncio.Event]] = set()
        self._stderr_tail: queue.Queue[str] = queue.Queue(maxsize=100)
        self._reader = threading.Thread(target=self._read_events, name=f"mina-java-listener-stdout-{getattr(process, 'pid', 0)}", daemon=True)
        self._stderr_reader = threading.Thread(target=self._read_stderr, name=f"mina-java-listener-stderr-{getattr(process, 'pid', 0)}", daemon=True)
        self._reader.start()
        self._stderr_reader.start()

    def _read_stderr(self) -> None:
        try:
            while True:
                line = self.process.stderr.readline() if self.process.stderr else ""
                if not line:
                    return
                line = line.rstrip()
                if not line:
                    continue
                if self._stderr_tail.full():
                    try: self._stderr_tail.get_nowait()
                    except queue.Empty: pass
                self._stderr_tail.put_nowait(line)
        except Exception:
            return

    def _stderr_detail(self) -> str:
        with self._stderr_tail.mutex:
            return "\n".join(list(self._stderr_tail.queue)[-20:]).strip()

    def _read_events(self) -> None:
        descriptor_removed = False
        try:
            while True:
                line = self.process.stdout.readline() if self.process.stdout else ""
                if not line:
                    detail = self._stderr_detail()
                    self._put_event({"event": "bridge_error", "message": _memory_reason(self.process) or detail or f"SAP JCo listener stopped with exit code {self.process.poll()}"})
                    return
                output = _protocol_message(line)
                if output is None:
                    # Vendor code writing to stdout must not end the listener.
                    if line.strip(): _logger.warning("Ignoring non-protocol Java bridge output: %s", line.strip()[:500])
                    continue
                # The JVM loaded its startup properties (SAP password included)
                # before emitting any protocol message; remove them from disk.
                if not descriptor_removed:
                    try:
                        self.descriptor.unlink(missing_ok=True)
                        descriptor_removed = True
                    except OSError: pass  # tried again with the next message
                if not self._put_event(output): return
        except Exception as exc:
            self._put_event({"event": "bridge_error", "message": f"SAP JCo listener reader failed: {exc}"})

    def _put_event(self, event: dict[str, Any]) -> bool:
        while not self._closed.is_set():
            try:
                self._events.put(event, timeout=.2)
                self._wake_event_waiters()
                return True
            except queue.Full:
                continue
        return False

    def _wake_event_waiters(self) -> None:
        with self._event_waiters_lock:
            for loop, ready in self._event_waiters:
                try: loop.call_soon_threadsafe(ready.set)
                except RuntimeError: pass  # An owning event loop may have closed.

    async def next_event(self, timeout: float | None = None) -> dict[str, Any]:
        # Wake on delivery without polling or parking a cancellable queue.get
        # in an executor thread. Register before inspecting the queue so a
        # delivery between inspection and awaiting cannot lose its wakeup.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout if timeout else None
        ready = asyncio.Event()
        waiter = (loop, ready)
        with self._event_waiters_lock: self._event_waiters.add(waiter)
        try:
            while True:
                ready.clear()
                try:
                    event = self._events.get_nowait()
                    break
                except queue.Empty:
                    if self._closed.is_set() or self.process.poll() is not None:
                        raise JavaBridgeError(self._stderr_detail() or f"SAP JCo listener stopped with exit code {self.process.returncode}")
                    remaining = deadline - loop.time() if deadline is not None else None
                    if remaining is not None and remaining <= 0:
                        raise JavaBridgeError("SAP JCo listener timed out while waiting for registration")
                    try: await asyncio.wait_for(ready.wait(), remaining)
                    except asyncio.TimeoutError:
                        raise JavaBridgeError("SAP JCo listener timed out while waiting for registration") from None
        finally:
            with self._event_waiters_lock: self._event_waiters.discard(waiter)
        output = event
        if output.get("event") == "bridge_error":
            raise JavaBridgeError(str(output.get("message") or "SAP JCo listener failed"))
        if not output.get("ok", True) and output.get("event") != "idoc":
            error = JavaBridgeError(str(output.get("message") or "SAP JCo listener failed"))
            error.response = output
            raise error
        return output

    def acknowledge(self, delivery_id: str, success: bool, response: dict[str, Any] | None = None) -> None:
        """Release one SAP callback, optionally populating RFC reply fields."""
        if not delivery_id or not self.process.stdin or self.process.poll() is not None:
            raise JavaBridgeError("SAP JCo listener is not available to acknowledge the IDoc")
        command = ("commit" if success else "rollback") + "\t" + str(delivery_id) + "\n"
        try:
            with self._command_lock:
                if success and isinstance(response, dict):
                    exports = response.get("exports") if isinstance(response.get("exports"), dict) else {key: value for key, value in response.items() if key not in ("tables", "imports", "changing", "RfcRequest")}
                    tables = response.get("tables") if isinstance(response.get("tables"), dict) else {}
                    # CHANGING parameters are returned to the SAP caller as well.
                    changing = response.get("changing") if isinstance(response.get("changing"), dict) else {}
                    values: dict[str, Any] = {}
                    for prefix, group in (("export", exports), ("changing", changing)):
                        for key, value in group.items():
                            flatten_sap_parameter(values, prefix, str(key), value)
                    for table_name, rows in tables.items():
                        flatten_sap_rows(values, "table", str(table_name), rows if isinstance(rows, list) else [rows])
                    for key, value in values.items():
                        encoded = base64.b64encode(str(value if value is not None else "").encode("utf-8")).decode("ascii")
                        self.process.stdin.write(f"set\t{delivery_id}\t{key}\t{encoded}\n")
                self.process.stdin.write(command)
                self.process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise JavaBridgeError(f"SAP JCo listener acknowledgement failed: {exc}") from exc

    def reply_jms(self, delivery_id: str, payload: Any, properties=None, message=None) -> None:
        """Reply on the live provider session so temporary JMS destinations remain valid."""
        if not delivery_id or not self.process.stdin or self.process.poll() is not None:
            raise JavaBridgeError("JMS listener is not available to reply to the request")
        command = 'reply'
        if message is None and all(isinstance(value, str) for value in (properties or {}).values()):
            payload = _jms_text_body(payload)
            body = payload if isinstance(payload, str) else dumps_exact(payload, default=str)
            encoded = base64.b64encode(utf8_bytes(body, 'The JMS reply')).decode('ascii')
            for key, value in (properties or {}).items():
                for part in (key, value):
                    encoded += '\t' + base64.b64encode(str(part).encode('utf-8')).decode('ascii')
        else:
            # Typed properties, other body types and delivery options travel as one descriptor.
            command = 'message'
            values = {'messageType': (message or {}).get('type'), **jms_message_values(payload, (message or {}).get('messageType'), properties), **_jms_delivery_values(message or {})}
            encoded = base64.b64encode(''.join(f'{_escape_property(key)}={_escape_property(value)}\n'
                for key, value in values.items() if value is not None).encode('utf-8')).decode('ascii')
        try:
            with self._command_lock:
                self.process.stdin.write(f"{command}\t{delivery_id}\t{encoded}\n")
                self.process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise JavaBridgeError(f"JMS listener reply failed: {exc}") from exc

    def receive_next(self, destination: str, options: dict[str, Any], timeout: float) -> None:
        """Ask an on-demand JMS listener for one message or batch; it answers with one event."""
        values = {**_jms_listen_values(destination, options), 'timeoutMs': max(1, int(timeout * 1000))}
        body = ''.join(f'{_escape_property(key)}={_escape_property(value)}\n' for key, value in values.items() if value is not None)
        try:
            with self._command_lock:
                self.process.stdin.write(f"next\t{base64.b64encode(utf8_bytes(body, 'The JMS receive')).decode('ascii')}\n")
                self.process.stdin.flush()
        except (OSError, ValueError) as exc:
            raise JavaBridgeError(f"JMS receive failed: {exc}") from exc

    def close(self) -> None:
        self._closed.set()
        self._wake_event_waiters()
        _end_process(self.process, terminate=True)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            try:
                if stream: stream.close()
            except OSError: pass
        if self._reader.is_alive(): self._reader.join(timeout=1)
        if self._stderr_reader.is_alive(): self._stderr_reader.join(timeout=1)
        self.descriptor.unlink(missing_ok=True)
        lock = getattr(self, 'machine_lock', None)
        if lock is not None:
            self.machine_lock = None
            lock.release()


class SapJcoWorker:
    """One persistent SAP client JVM with a live JCo destination pool."""
    def __init__(self, process: subprocess.Popen, descriptor: Path, loaded_jars: list[str], startup_timeout: float = 30, connector_name: str = "SAP JCo"):
        self.process, self.descriptor, self.loaded_jars = process, descriptor, loaded_jars
        self.connector_name = connector_name
        self._lock, self._closed = threading.Lock(), threading.Event()
        self._responses: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)
        self._stderr: queue.Queue[str] = queue.Queue(maxsize=100)
        self._stdout_thread = threading.Thread(target=self._read_stdout, name=f"mina-java-worker-stdout-{getattr(process, 'pid', 0)}", daemon=True)
        self._stderr_thread = threading.Thread(target=self._read_stderr, name=f"mina-java-worker-stderr-{getattr(process, 'pid', 0)}", daemon=True)
        self._stdout_thread.start(); self._stderr_thread.start()
        try: ready = self._responses.get(timeout=startup_timeout)
        except queue.Empty as exc:
            detail = '; '.join(list(self._stderr.queue)[-5:])
            self.close()
            raise JavaBridgeError(f"{self.connector_name} worker startup timed out{': ' + detail if detail else ''}") from exc
        if ready.get("event") != "ready" or not ready.get("ok", False):
            self.close()
            error = JavaBridgeError(str(ready.get("message") or f"{self.connector_name} worker did not become ready"))
            # Keep the bridge's error class (for example a missing JCo class) for fault mapping.
            if ready.get("errorType"): error.response = ready
            raise error
        # The JVM read its startup properties (which can hold the SAP or JDBC
        # password) before reporting ready; do not leave them on disk while it runs.
        self.descriptor.unlink(missing_ok=True)

    def _read_stdout(self) -> None:
        try:
            while not self._closed.is_set():
                line = self.process.stdout.readline() if self.process.stdout else ""
                if not line: return
                value = _protocol_message(line)
                if value is None:
                    if line.strip(): _logger.warning("Ignoring non-protocol %s worker output: %s", self.connector_name, line.strip()[:500])
                    continue
                self._responses.put(value)
        except Exception as exc:
            if not self._closed.is_set():
                try: self._responses.put_nowait({"ok":False, "message":f"SAP worker reader failed: {exc}"})
                except queue.Full: pass

    def _read_stderr(self) -> None:
        try:
            while not self._closed.is_set():
                line = self.process.stderr.readline() if self.process.stderr else ""
                if not line: return
                if self._stderr.full():
                    try: self._stderr.get_nowait()
                    except queue.Empty: pass
                self._stderr.put_nowait(line.rstrip())
        except Exception: return

    def request(self, action: str, values: dict[str, Any] | None = None, timeout: float = 35) -> dict[str, Any]:
        if self._closed.is_set() or self.process.poll() is not None or not self.process.stdin or self.process.stdin.closed:
            raise JavaBridgeError(f"{self.connector_name} worker is not running")
        request_id = str(uuid.uuid4())
        command = self._command(action, request_id, values)
        deadline = time.monotonic() + timeout  # waiting for a call in progress counts
        if not self._lock.acquire(timeout=max(0.0, timeout)):
            error = JavaBridgeError(f"{self.connector_name} worker request timed out after {timeout:g} seconds; it waited for another call and was not sent")
            error.timed_out = error.unsent = True
            raise error
        try:
            if self._closed.is_set():
                error = JavaBridgeError(f"{self.connector_name} worker was stopped before the request was sent")
                error.timed_out, error.unsent = False, True
                raise error
            try:
                self.process.stdin.write(command); self.process.stdin.flush()
                while True:
                    if self._closed.is_set(): raise JavaBridgeError(f"{self.connector_name} worker was stopped")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        error = JavaBridgeError(f"{self.connector_name} worker request timed out after {timeout:g} seconds")
                        error.timed_out = True
                        raise error
                    try: response = self._responses.get(timeout=min(.2, remaining))
                    except queue.Empty:
                        if self.process.poll() is not None: raise JavaBridgeError(f"{self.connector_name} worker exited")
                        continue
                    if response.get("requestId") == request_id: break
            except (OSError, ValueError) as exc:
                # ValueError: the worker was closed (evicted) and its stdin is a
                # closed file. BrokenPipeError is an OSError.
                raise JavaBridgeError(f"{self.connector_name} worker request failed: {exc}") from exc
        finally:
            self._lock.release()
        return self._checked(response)

    @staticmethod
    def _command(action: str, request_id: str, values: dict[str, Any] | None) -> str:
        if values is None:
            return f"{action}\t{request_id}\n"
        body = "".join(f"{_escape_property(key)}={_escape_property(value)}\n" for key, value in values.items() if value is not None)
        return f"{action}\t{request_id}\t{base64.b64encode(utf8_bytes(body, 'The Java connector request')).decode('ascii')}\n"

    def _checked(self, response: dict[str, Any]) -> dict[str, Any]:
        if not response.get("ok", False):
            # The worker answered, so it is healthy; keep its reply (for example a tRFC TID).
            error = JavaBridgeError(str(response.get("message") or f"{self.connector_name} worker call failed"))
            error.response = response
            raise error
        response["loadedJars"] = self.loaded_jars
        return response

    def close(self) -> None:
        if self._closed.is_set(): return
        self._closed.set()
        try:
            if self.process.poll() is None and self.process.stdin:
                self.process.stdin.write("stop\tshutdown\n"); self.process.stdin.flush(); self.process.wait(timeout=5)
        except Exception:
            pass
        # A JVM that ignored "stop" (or whose stdin was already closed) used
        # to get one terminate() and nothing else: a JVM busy in a shutdown hook
        # or a hung vendor call kept running, with its SAP/JDBC session.
        _end_process(self.process, terminate=True)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            try:
                if stream: stream.close()
            except OSError: pass
        self._stdout_thread.join(timeout=1); self._stderr_thread.join(timeout=1)
        self.descriptor.unlink(missing_ok=True)


class JmsSenderWorker(SapJcoWorker):
    """The persistent JMS sender JVM. Several calls can be in flight at once;
    each reply goes to the caller with that request ID."""
    _lost = False  # the JVM ended because its idle connection broke; it started no call without a reply

    def __init__(self, *args, **kwargs):
        self._pending: dict[str, Future] = {}
        self._pending_lock, self._ended = threading.Lock(), False
        super().__init__(*args, **kwargs)

    def _read_stdout(self) -> None:
        try:
            while line := (self.process.stdout.readline() if self.process.stdout else ""):
                value = _protocol_message(line)
                if value is None:
                    if line.strip(): _logger.warning("Ignoring non-protocol %s worker output: %s", self.connector_name, line.strip()[:500])
                elif value.get("requestId"):
                    with self._pending_lock: waiting = self._pending.pop(value["requestId"], None)
                    if waiting is not None: waiting.set_result(value)
                else:
                    if value.get("event") == "connection_lost": self._lost = True
                    self._responses.put(value)
        except (OSError, ValueError):
            pass  # the pipe closed with the process
        finally:
            with self._pending_lock:
                self._ended = True
                waiting, self._pending = list(self._pending.values()), {}
            for item in waiting: item.set_result(None)

    def _ended_error(self, message: str) -> JavaBridgeError:
        reason = "" if self._closed.is_set() else _memory_reason(self.process)
        error = JavaBridgeError(f"{self.connector_name} worker {message}{f'. {reason}' if reason else ''}")
        error.not_sent = self._lost and not self._closed.is_set()
        return error

    def request(self, action: str, values: dict[str, Any] | None = None, timeout: float = 35) -> dict[str, Any]:
        if self._closed.is_set() or self.process.poll() is not None or not self.process.stdin or self.process.stdin.closed:
            raise self._ended_error("is not running")
        request_id, reply = str(uuid.uuid4()), Future()
        command = self._command(action, request_id, values)
        with self._pending_lock:
            if self._ended: raise self._ended_error("exited")
            self._pending[request_id] = reply
        try:
            with self._lock:
                self.process.stdin.write(command); self.process.stdin.flush()
            response = reply.result(timeout)
        except FutureTimeout:
            error = JavaBridgeError(f"{self.connector_name} worker request timed out after {timeout:g} seconds")
            error.timed_out = True
            raise error from None
        except (OSError, ValueError) as exc:
            self._stdout_thread.join(timeout=2)  # its last line tells why the JVM ended
            raise self._ended_error(f"request failed: {exc}") from exc
        finally:
            with self._pending_lock: self._pending.pop(request_id, None)
        if response is None:
            raise self._ended_error("was stopped" if self._closed.is_set() else "exited")
        return self._checked(response)


def _application_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _bridge_home() -> Path:
    override = os.environ.get("MINA_JAVA_BRIDGE_HOME") or os.environ.get("FABRIC_JAVA_BRIDGE_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "java-bridge"
    return _application_root() / "java-bridge" / "build"


def _java_executable() -> Path | str:
    override = os.environ.get("MINA_JAVA") or os.environ.get("FABRIC_JAVA")
    if override:
        return override
    bundled = _bridge_home() / "runtime" / "bin" / ("java.exe" if os.name == "nt" else "java")
    return bundled if bundled.exists() else "java"


def _java_command(config: dict[str, Any], classpath: str, descriptor: str, family: str | None = None) -> list[str]:
    """Build a bounded JVM command for native connector bridge processes."""
    initial = max(16, min(4096, int(config.get("jvmInitialHeapMb") or 64)))
    maximum = max(initial, min(8192, int(config.get("jvmMaximumHeapMb") or 512)))
    native_options: list[str] = []
    if family == "sap":
        native_directories = [str(path) for path in driver_directories_checked(config, "sap") if path.exists()]
        if native_directories:
            native_options.append(f"-Djava.library.path={os.pathsep.join(native_directories)}")
    return [
        str(_java_executable()), f"-Xms{initial}m", f"-Xmx{maximum}m",
        "-XX:+ExitOnOutOfMemoryError", *native_options, "-cp", classpath,
        "com.mina.bridge.MinaJavaBridge", descriptor,
    ]


def _java_environment(config: dict[str, Any], family: str) -> dict[str, str]:
    environment = os.environ.copy()
    if family == 'sap':
        directories = [str(path) for path in driver_directories_checked(config, family) if path.is_dir()]
        # java.library.path locates JCo itself. The native linker must also
        # be able to find companion libraries, including SNC libraries.
        # macOS uses DYLD_LIBRARY_PATH (the bundled, unprotected JVM keeps it).
        variable = 'PATH' if os.name == 'nt' else 'DYLD_LIBRARY_PATH' if sys.platform == 'darwin' else 'LD_LIBRARY_PATH'
        supplied = environment.get(variable)
        if directories:
            environment[variable] = os.pathsep.join([*directories, *([supplied] if supplied else [])])
    return environment


def default_driver_home() -> Path:
    override = os.environ.get("MINA_DRIVER_HOME") or os.environ.get("FABRIC_DRIVER_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt" and os.environ.get("PROGRAMDATA"):
        return Path(os.environ["PROGRAMDATA"]) / "MINA Studio" / "drivers"
    return Path("/opt/mina/drivers") if os.name != "nt" else Path.home() / ".mina" / "drivers"


def driver_directories(config: dict[str, Any], family: str) -> list[Path]:
    configured = str(config.get("driverDirectory") or "").strip()
    candidates = []
    if configured:
        candidates.append(Path(configured).expanduser())
    candidates.append(default_driver_home() / family)
    # Keep existing installations operational after the MINA rebrand.
    if os.name == "nt" and os.environ.get("PROGRAMDATA"):
        legacy_windows_brand = "Integration" + " Fabric Studio"
        candidates.append(Path(os.environ["PROGRAMDATA"]) / legacy_windows_brand / "drivers" / family)
    elif os.name != "nt":
        candidates.append(Path("/opt/integrationfabric/drivers") / family)
    else:
        candidates.append(Path.home() / ".integration-fabric" / "drivers" / family)
    candidates.append(_application_root() / "drivers" / family)
    unique: list[Path] = []
    for path in candidates:
        resolved = path.resolve()
        if resolved not in unique:
            unique.append(resolved)
    return unique


def _shared_driver_roots() -> list[Path]:
    """Machine-wide driver folders that every user's runtime loads code from."""
    if os.environ.get("MINA_DRIVER_HOME") or os.environ.get("FABRIC_DRIVER_HOME"):
        return []  # An administrator chose the location; it is not a default shared root.
    if os.name == "nt" and os.environ.get("PROGRAMDATA"):
        base = Path(os.environ["PROGRAMDATA"])
        return [(base / "MINA Studio").resolve(), (base / ("Integration" + " Fabric Studio")).resolve()]
    if os.name != "nt":
        return [Path("/opt/mina").resolve(), Path("/opt/integrationfabric").resolve()]
    return []


# Rights that let a principal add, replace or re-permission driver code.
_WRITE_RIGHTS = 0x2 | 0x4 | 0x40 | 0x10000 | 0x40000 | 0x80000 | 0x10000000 | 0x40000000
# SYSTEM, Administrators and TrustedInstaller.
_TRUSTED_SIDS = {"S-1-5-18", "S-1-5-32-544",
                 "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"}


def _windows_untrusted_writer(path: Path) -> str | None:
    """Name why a non-administrator could change ``path``, or None when it is safe."""
    import ctypes
    from ctypes import wintypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    advapi32.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
                                               ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                                               ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p)]
    status = advapi32.GetNamedSecurityInfoW(str(path), 1, 0x1 | 0x4, ctypes.byref(owner), None, ctypes.byref(dacl), None,
                                            ctypes.byref(descriptor))
    if status:
        return f"its permissions could not be read (error {status})"

    def sid_text(sid) -> str:
        text = wintypes.LPWSTR()
        advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
        if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            return "?"
        try:
            return text.value
        finally:
            kernel32.LocalFree(text)

    try:
        owner_sid = sid_text(owner)
        if owner_sid not in _TRUSTED_SIDS:
            return f"it is owned by {owner_sid}, not an administrator"
        if not dacl.value:
            return "it has no access control list, so everyone can change it"
        ace_count = ctypes.c_ushort.from_address(dacl.value + 4).value
        advapi32.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
        for index in range(ace_count):
            ace = ctypes.c_void_p()
            if not advapi32.GetAce(dacl, index, ctypes.byref(ace)):
                return "its access control list could not be read"
            ace_type = ctypes.c_ubyte.from_address(ace.value).value
            ace_flags = ctypes.c_ubyte.from_address(ace.value + 1).value
            if ace_type != 0 or ace_flags & 0x08:  # Only allow-ACEs that apply to this object grant access.
                continue
            mask = ctypes.c_uint32.from_address(ace.value + 4).value
            sid = sid_text(ctypes.c_void_p(ace.value + 8))
            if mask & _WRITE_RIGHTS and sid not in _TRUSTED_SIDS:
                return f"{sid} can change it"
        return None
    finally:
        kernel32.LocalFree(descriptor)


def _posix_untrusted_writer(path: Path) -> str | None:
    info = path.stat()
    if info.st_uid != 0:
        return f"it is owned by uid {info.st_uid}, not root"
    if info.st_mode & 0o022:
        return "group or other users can write to it"
    return None


def _check_shared_driver_folder(directory: Path) -> None:
    """Refuse driver code that a non-administrator could have placed in a machine-wide folder.

    On a shared host every developer's runtime loads JARs (and for SAP, native
    libraries) from these folders, so one user able to write there could run
    code in every other user's session.
    """
    if os.environ.get("MINA_TRUST_SHARED_DRIVER_FOLDERS", "").strip().lower() in ("1", "true", "yes"):
        return
    root = next((item for item in _shared_driver_roots() if directory == item or item in directory.parents), None)
    if root is None or not directory.exists():
        return
    chain = [root, *[parent for parent in reversed(directory.parents) if root in parent.parents], directory]
    checked = list(dict.fromkeys([*chain, *sorted(directory.rglob("*"))]))
    check = _windows_untrusted_writer if os.name == "nt" else _posix_untrusted_writer
    for path in checked:
        problem = check(path)
        if problem:
            raise JavaBridgeError(
                f"Driver folder {path} is shared by every user of this machine, but {problem}. "
                "An administrator must restrict it so only administrators can change it (run "
                "scripts/secure-driver-folders.ps1 as administrator). On a single-user machine you can set "
                "MINA_TRUST_SHARED_DRIVER_FOLDERS=1 instead.")


def driver_directories_checked(config: dict[str, Any], family: str) -> list[Path]:
    directories = driver_directories(config, family)
    for directory in directories:
        _check_shared_driver_folder(directory)
    return directories


def _classpath(config: dict[str, Any], family: str) -> tuple[str, list[Path]]:
    classes = _bridge_home() / "classes"
    if not classes.exists():
        raise JavaBridgeError(
            f"The Java bridge classes are missing at {classes}. Build scripts/build-java-bridge.ps1 on the build host and set MINA_JAVA_BRIDGE_HOME to the directory containing classes on the runtime."
        )
    directories = driver_directories_checked(config, family)
    jars = sorted({jar.resolve() for directory in directories if directory.exists() for jar in directory.rglob("*.jar")})
    if not jars:
        searched = ", ".join(str(item) for item in directories)
        raise JavaBridgeError(f"No vendor JARs were found for {family}. Place the licensed driver JARs in: {searched}")
    return os.pathsep.join([str(classes), *(str(jar) for jar in jars)]), jars


_PROPERTY_ESCAPES = str.maketrans({"\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t", "\f": "\\f",
                                   "=": "\\=", ":": "\\:", "#": "\\#", "!": "\\!", " ": "\\ "})


def _escape_property(value: Any) -> str:
    """Escape a key or value for java.util.Properties.load.

    Separators (=, :, whitespace) and comment markers are escaped everywhere,
    which is valid for both keys and values and preserves leading whitespace
    that Properties.load would otherwise strip from values.
    """
    text = "" if value is None else str(value)
    # Half of an emoji travels as its \\uD83D escape, which Properties.load reads.
    return json_surrogates(text.translate(_PROPERTY_ESCAPES))


def _protocol_message(line: str) -> dict[str, Any] | None:
    """Parse one JSON-lines protocol message; vendor log noise returns None."""
    text = line.strip()
    if not text.startswith("{"):
        return None
    try:
        value = loads_exact(text)  # SAP and database decimals keep every digit
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def invoke(command: str, config: dict[str, Any], values: dict[str, Any] | None = None, *, family: str, timeout: float | None = None) -> dict[str, Any]:
    classpath, jars = _classpath(config, family)
    process_env = _java_environment(config, family)
    properties = {"command": command, **(values or {})}
    descriptor = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".properties", delete=False)
    process = None
    execution_scope = str(config.get('_executionScope') or '')
    try:
        with descriptor:
            for key, value in properties.items():
                if value is not None:
                    descriptor.write(f"{_escape_property(key)}={_escape_property(value)}\n")
        process = subprocess.Popen(
            _java_command(config, classpath, descriptor.name, family=family),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
            env=process_env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        _track_process(execution_scope, process)
        timeout_budget = timeout or float(config.get("timeoutSeconds") or 30) + 5
        try:
            stdout, stderr = process.communicate(timeout=timeout_budget)
        except subprocess.TimeoutExpired as exc:
            process.kill(); process.communicate()
            # Windows can expose a negative remaining timeout after a host
            # suspend/resume; report the configured budget, not that artifact.
            raise JavaBridgeError(f"Java connector timed out after {timeout_budget:g} seconds") from exc
    except FileNotFoundError as exc:
        raise JavaBridgeError("Java runtime is unavailable. Rebuild the desktop installer so its bundled Java runtime is included.") from exc
    finally:
        if process is not None: _untrack_process(execution_scope, process)
        Path(descriptor.name).unlink(missing_ok=True)
    stdout = stdout or ""
    stderr = stderr or ""
    lines = [line for line in split_lines(stdout) if line.strip()]
    if not lines:
        detail = stderr.strip() or f"Java bridge exited with code {process.returncode}"
        raise JavaBridgeError(detail)
    # The result is the last protocol line; earlier vendor log lines are ignored.
    output = next((message for message in map(_protocol_message, reversed(lines)) if message is not None), None)
    if output is None:
        raise JavaBridgeError(f"Java bridge returned invalid output: {lines[-1]}")
    if process.returncode or not output.get("ok", False):
        error = JavaBridgeError(str(output.get("message") or stderr.strip() or "Java connector failed"))
        error.response = output
        raise error
    output["loadedJars"] = [jar.name for jar in jars]
    return output


class MachineListenerLock:
    """A lock every user of the host sees, held for the life of one listener.

    SAP spreads IDocs across every server registered with the same program ID
    on a gateway. Two developers on one shared host must therefore not register
    the same program ID, or each silently receives part of the other's data.
    The Java bridge's own lock lives in the user's %TEMP% and only covers one
    user, so the runtime also holds this machine-wide lock.
    """

    def __init__(self, handle, path: Path):
        self._handle, self.path = handle, path

    @staticmethod
    def folder() -> Path | None:
        if os.name == "nt":
            base = os.environ.get("PROGRAMDATA")
            # Created by the installer with change rights for Users; absent on development checkouts.
            return Path(base) / "MINA Studio" / "locks" if base else None
        return Path(tempfile.gettempdir()) / "mina-listener-locks"

    @classmethod
    def acquire(cls, name: str, description: str) -> "MachineListenerLock | None":
        folder = cls.folder()
        if folder is None:
            return None
        if os.name != "nt":
            try:
                folder.mkdir(mode=0o1777, exist_ok=True)
            except OSError:
                return None
        elif not folder.is_dir():
            return None
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name.lower())[:180]
        path = folder / f"{safe}.lock"
        try:
            handle = open(path, "a+b")
        except OSError:
            return None  # No shared lock folder access: the per-user bridge lock still applies.
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            raise JavaBridgeError(f"{description} is already registered by another MINA Studio on this machine "
                                  "(possibly another user's session). Use a different program ID for each developer.") from None
        return cls(handle, path)

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            handle.close()


def start_sap_listener(config: dict[str, Any], values: dict[str, Any]) -> SapJcoListener:
    classpath, _ = _classpath(config, "sap")
    process_env = _java_environment(config, 'sap')
    program = str(values.get("jco.server.progid") or "")
    gateway = f"{values.get('jco.server.gwhost') or ''}:{values.get('jco.server.gwserv') or ''}"
    # Several instances of one application may register the same program ID, and
    # SAP spreads the IDocs over them. It has to be asked for: otherwise a second
    # Studio on the machine would silently take part of another developer's IDocs.
    shared = flag(os.environ.get("MINA_SAP_SHARED_PROGRAM_ID"))
    machine_lock = MachineListenerLock.acquire(f"sap-{gateway}-{program}", f"SAP program ID '{program}' on gateway {gateway}") if program and not shared else None
    descriptor = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".properties", delete=False)
    with descriptor:
        for key, value in {"command": "sap.listen", **({"sharedProgramId": "true"} if shared else {}), **values}.items():
            if value is not None: descriptor.write(f"{_escape_property(key)}={_escape_property(value)}\n")
    try:
        process = subprocess.Popen(
            _java_command(config, classpath, descriptor.name, family="sap"),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=process_env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), bufsize=1,
        )
    except BaseException as exc:
        Path(descriptor.name).unlink(missing_ok=True)
        if machine_lock: machine_lock.release()
        if isinstance(exc, FileNotFoundError):
            raise JavaBridgeError("Java runtime is unavailable for the SAP JCo listener") from exc
        raise
    maximum = int(values.get("jco.server.max_pending_events") or max(4, int(values.get("jco.server.connection_count") or 8) * 2))
    listener = SapJcoListener(process, Path(descriptor.name), maximum)
    listener.machine_lock = machine_lock
    return listener


def start_sap_worker(config: dict[str, Any], values: dict[str, Any]) -> SapJcoWorker:
    classpath, jars = _classpath(config, "sap")
    process_env = _java_environment(config, 'sap')
    descriptor = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".properties", delete=False)
    with descriptor:
        for key, value in {"command":"sap.worker", **values}.items():
            if value is not None: descriptor.write(f"{_escape_property(key)}={_escape_property(value)}\n")
    try:
        process = subprocess.Popen(_java_command(config, classpath, descriptor.name, family="sap"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=process_env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), bufsize=1)
        return SapJcoWorker(process, Path(descriptor.name), [jar.name for jar in jars], float(config.get("timeoutSeconds") or 30) + 5)
    except Exception:
        Path(descriptor.name).unlink(missing_ok=True)
        raise


def start_jdbc_worker(config: dict[str, Any], values: dict[str, Any], family: str) -> SapJcoWorker:
    """Start a persistent, single-session JDBC transaction bridge."""
    classpath, jars = _classpath(config, family)
    descriptor = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".properties", delete=False)
    with descriptor:
        for key, value in {"command": "jdbc.worker", **values}.items():
            if value is not None: descriptor.write(f"{_escape_property(key)}={_escape_property(value)}\n")
    try:
        process = subprocess.Popen(
            _java_command(config, classpath, descriptor.name, family=family), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=os.environ.copy(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), bufsize=1,
        )
        worker = SapJcoWorker(process, Path(descriptor.name), [jar.name for jar in jars], float(config.get("timeoutSeconds") or 30) + 5, "JDBC")
        try:
            worker.request("begin", timeout=float(config.get("timeoutSeconds") or 30) + 5)
        except BaseException:
            # Do not leak the JVM and its open database connection.
            worker.close()
            if worker.process.poll() is None:
                try: worker.process.kill()
                except OSError: pass
            raise
        return worker
    except Exception:
        Path(descriptor.name).unlink(missing_ok=True)
        raise


# JBoss messaging providers of a JMS connection. A JBoss connection needs only its
# naming URL and credentials: blank JNDI settings are filled from the provider,
# and the connection always uses JNDI. The bridge calls JMS by reflection with
# JMS 1.1 methods, so javax.jms (JBoss 4 to EAP 7) and jakarta.jms (EAP 8,
# WildFly 27+) clients both work. The client JARs come from the JBoss server.
JBOSS_PROVIDERS: dict[str, dict[str, str]] = {
    "JBoss EAP 7/8 or WildFly (ActiveMQ Artemis)": {
        "jndiContextFactory": "org.wildfly.naming.client.WildFlyInitialContextFactory",
        "jndiProviderUrl": "http-remoting://localhost:8080",
        "connectionFactory": "jms/RemoteConnectionFactory",
    },
    "JBoss EAP 6 (HornetQ)": {
        "jndiContextFactory": "org.jboss.naming.remote.client.InitialContextFactory",
        "jndiProviderUrl": "remote://localhost:4447",
        "connectionFactory": "jms/RemoteConnectionFactory",
    },
    "JBoss AS 4/5 (JBoss MQ)": {
        "jndiContextFactory": "org.jnp.interfaces.NamingContextFactory",
        "jndiProviderUrl": "jnp://localhost:1099",
        "connectionFactory": "ConnectionFactory",
    },
}


def is_jboss(config: dict[str, Any] | None) -> bool:
    return str((config or {}).get("provider") or "").strip() in JBOSS_PROVIDERS


def jboss_config(config: dict[str, Any]) -> dict[str, Any]:
    """A JMS connection config with its JBoss provider's JNDI defaults filled in."""
    preset = JBOSS_PROVIDERS.get(str(config.get("provider") or "").strip())
    if not preset:
        return config
    merged = {**config, "connectionFactoryType": "JNDI"}
    for key, value in preset.items():
        if not str(merged.get(key) or "").strip():
            merged[key] = value
    # JBoss remoting authenticates naming and messaging with the same application user.
    if not str(merged.get("jndiUsername") or "").strip() and str(merged.get("username") or "").strip():
        merged["jndiUsername"], merged["jndiPassword"] = merged.get("username"), merged.get("password")
    return merged


def jms_values(config: dict[str, Any]) -> dict[str, Any]:
    config = jboss_config(config)
    jndi = str(config.get("connectionFactoryType") or "Direct").lower() == "jndi"
    return {
        "serverUrl": config.get("serverUrl"), "username": config.get("username"), "password": config.get("password"),
        "clientId": config.get("clientId"), "connectionFactoryClass": config.get("connectionFactoryClass"),
        "jndiEnabled": str(jndi).lower(), "connectionFactory": config.get("connectionFactory"),
        "jndiContextFactory": config.get("jndiContextFactory"),
        "jndiProviderUrl": config.get("jndiProviderUrl"),
        "jndiUsername": config.get("jndiUsername"), "jndiPassword": config.get("jndiPassword"),
        "sslEnabled": str(flag(config.get("sslEnabled"))).lower(), "sslTrustedCertificates": config.get("sslTrustedCertificates"),
        "sslTrustStorePassword": config.get("sslTrustStorePassword"),
        "reconnectAttempts": config.get("reconnectAttempts"), "reconnectDelayMs": config.get("reconnectDelayMs"),
    }


def _separate_jms_factories(config: dict[str, Any]) -> bool:
    return (str(config.get("messagingStyle") or "").strip().lower() == "queue/topic"
            and str(config.get("connectionFactoryType") or "").strip().lower() == "jndi")


def _jms_session_values(config: dict[str, Any], topic_subscriber: bool = False, topic: bool = False) -> dict[str, Any]:
    """Connection settings for one bridge process.

    A provider accepts a client ID only once at a time, and only topic
    subscriptions need the exact one. Every other connection adds a suffix, so
    sending with a connection cannot lock out its own durable subscriber.
    """
    values = jms_values(config)
    if _separate_jms_factories(config):
        values["connectionFactory"] = config.get("topicConnectionFactory" if topic else "queueConnectionFactory") or values["connectionFactory"]
    if str(values.get("clientId") or "").strip() and not topic_subscriber:
        values["clientId"] = f"{values['clientId']}-{uuid.uuid4().hex[:8]}"
    return values


def test_jms(config: dict[str, Any]) -> dict[str, Any]:
    return invoke("jms.test", config, _jms_session_values(config), family="jms", timeout=float(config.get("connectionTimeoutSeconds") or 30) + 5)


_jms_senders_lock = threading.Lock()
_jms_senders: dict[str, dict] = {}
_jms_reaper_started = False
_JMS_REAP_INTERVAL_SECONDS = 30.0
# Set when the last sender is closed, so the cleanup thread ends at once
# instead of sleeping out its interval after every application stopped.
_jms_reaper_wake = threading.Event()


def _reap_jms_senders() -> None:
    # The cleanup thread used to run for the rest of the process once any JMS
    # send happened, even after every application was stopped. It now ends
    # when no persistent sender is left; the next send starts it again.
    global _jms_reaper_started
    while True:
        _jms_reaper_wake.wait(_JMS_REAP_INTERVAL_SECONDS)
        _jms_reaper_wake.clear()
        _reap_idle_jms_senders()
        with _jms_senders_lock:
            if not _jms_senders:
                _jms_reaper_started = False
                return


def _reap_idle_jms_senders() -> None:
    expired = []
    with _jms_senders_lock:
        for key, entry in list(_jms_senders.items()):
            if time.monotonic() - entry.get('lastUsed', time.monotonic()) < 60: continue
            if entry.get('active') or not entry['lock'].acquire(blocking=False): continue
            # 'idle', not True: a send that already looked this entry up
            # starts a new sender instead of failing (see _send_jms_reused).
            entry['stopped'] = 'idle'
            del _jms_senders[key]
            expired.append(entry)
    for entry in expired:
        try:
            if entry.get('worker'): entry['worker'].close()
        finally: entry['lock'].release()


def close_jms_senders(scope: str | None = None, *, force: bool = False) -> None:
    with _jms_senders_lock:
        entries = [entry for entry in _jms_senders.values() if scope is None or entry['scope'] == scope]
        for key, entry in list(_jms_senders.items()):
            if entry in entries:
                entry['stopped'] = True
                del _jms_senders[key]
        if not _jms_senders:
            _jms_reaper_wake.set()
    for entry in entries:
        worker = entry.get('worker')
        if worker:
            if force and worker.process.poll() is None:
                try: worker.process.terminate()
                except OSError: pass
            worker.close()


atexit.register(close_jms_senders, force=True)


def _start_jms_sender(config: dict[str, Any], values: dict[str, Any]) -> SapJcoWorker:
    classpath, jars = _classpath(config, 'jms')
    descriptor = tempfile.NamedTemporaryFile('w', encoding='utf-8', suffix='.properties', delete=False)
    process = None
    try:
        with descriptor:
            for key, value in {'command': 'jms.sender_worker', 'idleProbeSeconds': os.environ.get('MINA_JMS_PROBE_SECONDS'), **values}.items():
                if value is not None: descriptor.write(f'{_escape_property(key)}={_escape_property(value)}\n')
        process = subprocess.Popen(_java_command(config, classpath, descriptor.name, family='jms'),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding='utf-8', errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), bufsize=1)
        _track_process(str(config.get('_executionScope') or ''), process)
        return JmsSenderWorker(process, Path(descriptor.name), [jar.name for jar in jars],
            float(config.get('connectionTimeoutSeconds') or 30) + 5, 'JMS sender')
    except Exception:
        if process is not None and process.poll() is None:
            process.kill(); process.wait(timeout=5)
        Path(descriptor.name).unlink(missing_ok=True)
        raise
    finally:
        if process is not None: _untrack_process(str(config.get('_executionScope') or ''), process)


def _call_jms_pooled(config: dict[str, Any], values: dict[str, Any], timeout: float, operation: str) -> dict:
    """Request/reply and single Get: use a free warm session, up to four per connection.

    These calls wait for the broker, so they never queue behind each other; when
    all sessions are busy the call starts its own short-lived process.
    """
    for slot in range(4):
        result = _send_jms_reused(config, values, timeout, operation, slot=slot)
        if result is not None:
            return result
    return invoke('jms.' + operation, config, values, family='jms', timeout=timeout)


def _send_jms_reused(config: dict[str, Any], values: dict[str, Any], timeout: float, operation: str = "send", slot: int | None = None,
                     again: bool = True) -> dict:
    global _jms_reaper_started
    # Scope isolation keeps Debug Stop from closing another application's sender.
    identity = config if operation == "send" else {**config, "_bridgeRole": "receive",
        "_destination":values.get('destination'), "_selector":values.get('selector'),
        "_topic":values.get('topic'), "_jndiDestination":values.get('jndiDestination')}
    if _separate_jms_factories(config):
        identity = {**identity, "_topic": values.get('topic')}
    role = operation
    if slot is not None:
        role = f'pooled-{operation}'
        identity = {**config, "_bridgeRole": role, "_slot": slot,
                    "_topic": values.get('topic') if _separate_jms_factories(config) else None}
    key = hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()
    with _jms_senders_lock:
        entry = _jms_senders.get(key)
        # Receive fanout must not exhaust the existing publisher cache budget.
        limit = 8 if operation == 'send' else 4
        if entry is None and sum(item.get('operation','send') == role for item in _jms_senders.values()) < limit:
            entry = {'lock': threading.Lock(), 'worker': None, 'operation':role, 'active': 0,
                     'scope': str(config.get('_executionScope') or ''), 'stopped': False, 'lastUsed': time.monotonic()}
            _jms_senders[key] = entry
        if _jms_senders and not _jms_reaper_started:
            threading.Thread(target=_reap_jms_senders, name='mina-jms-idle-cleanup', daemon=True).start()
            _jms_reaper_started = True
    if entry is None:
        # Bound persistent JVMs when dynamic destinations/configuration have high cardinality.
        return invoke('jms.' + operation, config, values, family='jms', timeout=timeout)
    connection_values = {name: values.get(name) for name in jms_values(config)}
    request_values = {name: value for name, value in values.items() if name not in connection_values}
    waiting = time.perf_counter()
    if not entry['lock'].acquire(blocking=slot is None):
        return None  # This warm session is waiting for another message.
    # Sends of parallel jobs share the JVM, which has a session for each of them;
    # the lock only covers starting it. Receive and request keep the JVM to themselves.
    held, worker = True, None
    try:
        session_wait_ms = (time.perf_counter() - waiting) * 1000
        if entry['stopped'] == 'idle':
            # The idle reaper or a failed send retired this sender between the lookup
            # and the lock; it is no longer registered, so the retry starts a new one.
            entry['lock'].release(); held = False
            return _send_jms_reused(config, values, timeout, operation, slot, again)
        if entry['stopped']: raise JavaBridgeError(entry.get('startError') or 'JMS sender was stopped')
        worker = entry.get('worker')
        reused = worker is not None and worker.process.poll() is None
        if not reused:
            if worker: worker.close()
            worker = None
            # The persistent JVM opens its connection before reading
            # commands. Send message data only on its stdin command pipe.
            try: worker = _start_jms_sender(config, connection_values)
            except Exception as exc:
                # Callers already waiting get the reason, not one connection attempt each.
                _retire_jms_sender(key, entry, True)
                entry['startError'] = str(exc)
                raise
            entry['worker'] = worker
        with _jms_senders_lock:
            entry['active'] += 1
            _track_process(entry['scope'], worker.process)
        try:
            if entry['stopped']: raise JavaBridgeError('JMS sender was stopped')
            if operation == 'send':
                entry['lock'].release(); held = False
            result = worker.request(operation, request_values, timeout=timeout)
            if operation == 'send':
                result['sessionWaitMs'] = round(session_wait_ms, 3)
            return {**result, ('senderReused' if operation == 'send' else 'receiverReused'): reused}
        except Exception as exc:
            # Never replay an uncertain send. Later callers use a new connection.
            again = again and getattr(exc, 'not_sent', False) and entry['stopped'] in (False, 'idle')
            _retire_jms_sender(key, entry, 'idle')
            if not again: raise
        finally:
            with _jms_senders_lock:
                entry['active'] -= 1
                entry['lastUsed'] = time.monotonic()
                last = not entry['active']
                if last: _untrack_process(entry['scope'], worker.process)
            # The last caller closes a retired sender, so one failure does not
            # interrupt messages of other jobs that are still being sent.
            if last and entry['stopped']:
                if worker.process.poll() is None:
                    try: worker.process.terminate()
                    except OSError: pass
                worker.close()
    finally:
        if held: entry['lock'].release()
    # The connection was found broken before this message was handed to it.
    return _send_jms_reused(config, values, timeout, operation, slot, False)


def _retire_jms_sender(key: str, entry: dict, reason) -> None:
    with _jms_senders_lock:
        if _jms_senders.get(key) is entry: del _jms_senders[key]
        entry['stopped'] = entry['stopped'] or reason


def _jms_text_body(payload: Any) -> Any:
    """A text message body: bytes must be UTF-8 text."""
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        return payload
    try:
        return bytes(payload).decode('utf-8')
    except UnicodeDecodeError as exc:
        raise _jms_message_fault('The JMS message body is binary data, not UTF-8 text. Select the Bytes message type.') from exc


def _jms_message_fault(message: str):
    from .faults import MinaFault
    return MinaFault(message, fault_type='JMSMessageCreateException')


def _jms_typed(value: Any) -> tuple[str, Any] | None:
    """The JMS type name and text form of one property or map value."""
    if value is None: return None
    if isinstance(value, bool): return 'boolean', str(value).lower()
    if isinstance(value, int):
        if -2 ** 31 <= value < 2 ** 31: return 'int', value
        return ('long', value) if -2 ** 63 <= value < 2 ** 63 else ('string', str(value))
    if isinstance(value, (float, Decimal)): return ('double', str(value)) if math.isfinite(value) else ('string', str(value))
    if isinstance(value, (bytes, bytearray, memoryview)): return 'bytes', base64.b64encode(bytes(value)).decode('ascii')
    return 'string', value if isinstance(value, str) else dumps_exact(value, default=str) if isinstance(value, (dict, list, tuple)) else str(value)


def jms_message_values(payload: Any, message_type: Any = None, properties: dict[str, Any] | None = None) -> dict[str, Any]:
    """Describe a JMS message (body type, body and typed properties) for the bridge."""
    kind = str(message_type or 'Text').strip().lower()
    values: dict[str, Any] = {}
    if kind == 'bytes':
        data = payload if isinstance(payload, (bytes, bytearray, memoryview)) else (
            '' if payload is None else payload if isinstance(payload, str) else dumps_exact(payload, default=str)).encode('utf-8')
        values.update(bodyType='bytes', body=base64.b64encode(bytes(data)).decode('ascii'))
    elif kind in ('map', 'stream'):
        content = payload
        if isinstance(content, (str, bytes)):
            try: content = loads_exact(content)
            except ValueError: content = None
        if kind == 'map' and not isinstance(content, dict):
            raise _jms_message_fault('A JMS Map message needs an object of names and values as its body')
        if kind == 'stream' and not isinstance(content, (list, tuple)):
            raise _jms_message_fault('A JMS Stream message needs a list of values as its body')
        entries = [(name, value) for name, value in (content.items() if kind == 'map' else (('', value) for value in content))]
        typed = [(name, _jms_typed(value) or ('string', '')) for name, value in entries if value is not None or kind == 'stream']
        values.update(bodyType=kind, body='', entryCount=len(typed))
        for index, (name, (value_type, value)) in enumerate(typed):
            values.update({f'entry.{index}.name': name, f'entry.{index}.type': value_type, f'entry.{index}.value': value})
    elif kind == 'simple':
        values.update(bodyType='none', body='')
    else:
        # Object messages would need the receiver's Java classes, so they are sent as text.
        payload = _jms_text_body(payload)
        values['body'] = payload if isinstance(payload, str) else dumps_exact(payload)
    for key, value in (properties or {}).items():
        if (typed_value := _jms_typed(value)) is None: continue
        value_type, value = typed_value
        if value_type == 'bytes': value_type = 'string'  # JMS properties cannot hold binary values
        values[f'messageProperty.{key}'] = value
        if value_type != 'string': values[f'messagePropertyType.{key}'] = value_type
    return values


def jms_message_body(message: dict[str, Any]) -> Any:
    """The MINA value of a received message body: parsed JSON, text, bytes, an object or a list."""
    body = message.get('body')
    if message.pop('bodyEncoding', None) == 'base64' and isinstance(body, str):
        return base64.b64decode(body)
    if isinstance(body, str):
        try: return loads_exact(body)
        except ValueError: pass
    return body


def _jms_delivery_values(options: dict[str, Any]) -> dict[str, Any]:
    def number(name, default):
        value = options.get(name)
        return default if value in (None, '') else int(float(value))
    return {"persistent": str(str(options.get("deliveryMode") or "Persistent").lower() == "persistent").lower(),
            "priority": number("priority", 4), "expiration": number("expiration", 0),
            "disableMessageId": str(flag(options.get("disableMessageId"))).lower(),
            "disableTimestamp": str(flag(options.get("disableTimestamp"))).lower()}


def _jms_subscription_values(options: dict[str, Any]) -> dict[str, Any]:
    return {"durable": str(flag(options.get("durable"))).lower(), "sharedSubscription": str(flag(options.get("sharedSubscription"))).lower(),
            "subscriptionName": options.get("subscriptionName"),
            "bodyBase64": str(str(options.get("messageType") or '').strip().lower() == 'bytes').lower()}


def execute_jms(config: dict[str, Any], operation: str, destination: str, payload: Any = None, options: dict[str, Any] | None = None) -> dict[str, Any]:
    options = options or {}
    topic = flag(options.get("topic"))
    wait = options.get("requestTimeout") if operation == 'request' else None
    values = {
        **_jms_session_values(config, topic and operation == 'receive', topic), "destination": destination, "topic": str(topic).lower(),
        "jndiDestination": str(flag(options.get("jndiDestination", config.get("jndiDestination")))).lower(),
        "selector": options.get("messageSelector"), "timeoutMs": int(float(wait or options.get("receiveTimeout") or 30000)),
        "maxMessages": max(1, min(10000, int(options.get("maxMessages") or 1))),
        "clientAcknowledge": str(flag(options.get("clientAcknowledge"))).lower(),
        "correlationId": options.get("correlationId"), "messageType": options.get("type"),
        "replyTo": None if operation == 'request' and flag(options.get("temporaryReplyDestination")) else options.get("replyTo"),
        "replyTopic": str(flag(options.get("replyTopic"))).lower(), **_jms_delivery_values(options),
        **_jms_subscription_values(options), **jms_message_values(payload, options.get("messageType") if operation != 'receive' else None, options.get("properties")),
    }
    timeout = max(10, values['timeoutMs'] / 1000 + 10)
    if operation == 'send': return _send_jms_reused(config, values, timeout)
    if operation == 'request': return _call_jms_pooled(config, values, timeout, operation)
    # A client ID has provider-wide uniqueness/lifetime rules on a topic
    # subscription. Preserve one-shot ownership for those connections.
    if operation == 'receive' and not str(config.get('clientId') or '').strip():
        if values['maxMessages'] > 1: return _send_jms_reused(config, values, timeout, operation='receive')
        return _call_jms_pooled(config, values, timeout, operation)
    return invoke(f"jms.{operation}", config, values, family="jms", timeout=timeout)


def _jms_listen_values(destination: str, options: dict[str, Any]) -> dict[str, Any]:
    """What to receive: the settings that belong to a consumer, not to its connection."""
    return {**_jms_subscription_values(options), "destination": destination,
            "topic": str(flag(options.get("topic"))).lower(),
            "jndiDestination": str(flag(options.get("jndiDestination"))).lower(),
            "maxMessages": max(1, min(10000, int(options.get("clientBatchSize") or 1))),
            "batchRequests": str(flag(options.get("batchRequests"))).lower(), "batchWaitMs": options.get("batchWaitMs"),
            "selector": options.get("messageSelector")}


def start_jms_listener(config: dict[str, Any], destination: str, options: dict[str, Any] | None = None) -> SapJcoListener:
    """Keep one provider session alive until each delivery is confirmed/recovered."""
    options = options or {}
    options = {**options, "jndiDestination": options.get("jndiDestination", config.get("jndiDestination"))}
    classpath, _ = _classpath(config, "jms")
    values = {**_jms_session_values(config, flag(options.get("topic")), flag(options.get("topic"))), **_jms_listen_values(destination, options),
              "reportSettlement": str(flag(options.get("confirmOnSuccess")) or flag(options.get("reportSettlement"))).lower(),
              "onDemand": str(flag(options.get("onDemand"))).lower(),
              "parallelSessions": options.get("parallelSessions"),
              "idleProbeSeconds": os.environ.get("MINA_JMS_PROBE_SECONDS")}
    if flag(options.get("sharedSubscription")) and int(options.get("parallelSessions") or 1) > 1:
        # A client ID is accepted once at a time, so only the first session could connect.
        # Without one, the subscription name alone identifies the shared subscription (JMS 2.0).
        values["clientId"] = None
    descriptor = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".properties", delete=False)
    with descriptor:
        for key, value in {"command": "jms.listen", **values}.items():
            if value is not None: descriptor.write(f"{_escape_property(key)}={_escape_property(value)}\n")
    try:
        process = subprocess.Popen(_java_command(config, classpath, descriptor.name, family="jms"),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), bufsize=1)
        return SapJcoListener(process, Path(descriptor.name), 2)
    except Exception:
        Path(descriptor.name).unlink(missing_ok=True)
        raise


_NO_REPLY = object()


async def settle_jms_delivery(listener: SapJcoListener, delivery_id: str, success: bool, *, reply=_NO_REPLY, properties=None, message=None) -> dict[str, Any]:
    """Wait for the JMS provider to finish the acknowledgement or recovery."""
    try:
        if reply is _NO_REPLY:
            await asyncio.to_thread(listener.acknowledge, delivery_id, success)
        else:
            await asyncio.to_thread(listener.reply_jms, delivery_id, reply, properties, *([message] if message else []))
        result = await listener.next_event(timeout=30)
        if result.get('event') != 'settled' or result.get('deliveryId') != delivery_id:
            raise JavaBridgeError('JMS bridge did not confirm the expected delivery. Rebuild the Java bridge.')
        return result
    except BaseException:
        listener.close()
        raise
