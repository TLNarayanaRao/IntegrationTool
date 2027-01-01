import os
import socket
import sys
from hmac import compare_digest
from app.library_overrides import activate, diagnostic
activate()
if __name__ == '__main__' and sys.argv[1:] == ['--mina-library-info']:
    diagnostic()
    raise SystemExit(0)

if __name__ == '__main__' and sys.argv[1:] == ['--mina-xslt-worker']:
    from app.mapper_xml import xslt_worker
    raise SystemExit(xslt_worker())

import uvicorn
from app.main import app
from starlette.responses import JSONResponse


class DesktopAccess:
    """Authorize desktop API requests on the host-wide loopback network."""

    header = b'x-mina-desktop-token'
    schema_routes = frozenset({'/docs', '/redoc', '/openapi.json', '/docs/oauth2-redirect'})

    def __init__(self, app, token):
        self.app = app
        self.token = token.encode('ascii')

    async def __call__(self, scope, receive, send):
        if scope['type'] in ('http', 'websocket'):
            route = scope['path']
            # The API schema pages describe every route; other users of a shared host must not read them either.
            if route == '/api' or route.startswith('/api/') or route in self.schema_routes or route.startswith('/docs/'):
                values = [value for key, value in scope['headers'] if key == self.header]
                if len(values) != 1 or not compare_digest(values[0], self.token):
                    if scope['type'] == 'websocket':
                        await send({'type': 'websocket.close', 'code': 1008})
                    else:
                        await JSONResponse({'detail': 'This runtime requires its Studio desktop session.'},
                                           status_code=403, headers={'Cache-Control': 'no-store'})(scope, receive, send)
                    return
                # Preview listeners expose application request headers to
                # mappings. Keep the desktop capability out of that payload.
                scope = {**scope, 'mina.desktop': True,
                         'headers': [(key, value) for key, value in scope['headers'] if key != self.header]}
        await self.app(scope, receive, send)

class RuntimeGuard:
    """Answer the desktop shell's health guard at /api/runtime-guard.

    /api/health returns static data and stayed green while a stuck library load
    kept every new thread from starting. This check starts a thread and waits
    for it, on a worker created before the server, so it cannot block the event
    loop itself. While checks pass, a stack dump of all threads is postponed;
    once they stop, the dump lands in the startup log and shows what is stuck.
    """

    path = '/api/runtime-guard'

    def __init__(self, app, *, wait_seconds=4.0, stall_seconds=20.0):
        from concurrent.futures import ThreadPoolExecutor
        self.app = app
        self.wait_seconds = wait_seconds
        self.stall_seconds = stall_seconds
        self.pending = None
        self.worker = ThreadPoolExecutor(1, thread_name_prefix='mina-runtime-guard')
        self.worker.submit(int).result(10)

    @staticmethod
    def start_thread():
        import threading
        thread = threading.Thread(target=int, name='mina-runtime-guard-check', daemon=True)
        thread.start()
        thread.join(3)
        return not thread.is_alive()

    async def check(self):
        import asyncio
        if self.pending is None or self.pending.done():
            self.pending = self.worker.submit(self.start_thread)
        try:
            healthy = await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(self.pending)), self.wait_seconds)
        except asyncio.TimeoutError:
            return False
        if healthy:
            self.postpone_stack_dump()
        return healthy

    def postpone_stack_dump(self):
        import faulthandler
        try:
            faulthandler.dump_traceback_later(self.stall_seconds, repeat=False)
        except (OSError, RuntimeError, ValueError, AttributeError):
            pass  # No usable standard error stream: recovery works without the dump.

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['path'] != self.path:
            await self.app(scope, receive, send)
            return
        healthy = await self.check()
        await JSONResponse({'status': 'ok' if healthy else 'stuck'}, status_code=200 if healthy else 503,
                           headers={'Cache-Control': 'no-store'})(scope, receive, send)


def bind_desktop_port(listener, port, *, timeout=30.0):
    """Bind the loopback port exclusively. A restarted runtime reuses its port,
    which Windows can keep for a moment after the previous process ended."""
    import time
    deadline = time.monotonic() + timeout
    if os.name != 'nt':  # Linux keeps a port of closed connections for a minute; a listening process still refuses it.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    while True:
        try:
            listener.bind(('127.0.0.1', port))
            return
        except OSError:
            if not port or time.monotonic() >= deadline:
                raise
            time.sleep(0.25)


def _child_pids(parent_pid):
    """{pid: parent pid} of every process, without psutil (not bundled)."""
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes

        class Entry(ctypes.Structure):
            _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
                        ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wintypes.DWORD),
                        ('cntThreads', wintypes.DWORD), ('th32ParentProcessID', wintypes.DWORD),
                        ('pcPriClassBase', ctypes.c_long), ('dwFlags', wintypes.DWORD), ('szExeFile', ctypes.c_wchar * 260)]
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if snapshot in (None, wintypes.HANDLE(-1).value):
            return {}
        parents = {}
        try:
            entry = Entry()
            entry.dwSize = ctypes.sizeof(Entry)
            more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while more:
                parents[entry.th32ProcessID] = entry.th32ParentProcessID
                more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snapshot)
        return parents
    import subprocess
    listing = subprocess.run(['ps', '-A', '-o', 'pid=,ppid='], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=5, check=False).stdout.decode('ascii', 'replace')
    parents = {}
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[0].isdigit() and fields[1].isdigit():
            parents[int(fields[0])] = int(fields[1])
    return parents


def _created(pid):
    """Creation time of a Windows process, or None when it ended or belongs to someone else."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(ctypes.c_void_p(handle), *map(ctypes.byref, times)):
            return None
        return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def _is_child(pid, parent):
    """Windows keeps the ID of an ended parent and gives that ID to new processes.

    A process older than its recorded parent was started by an earlier owner of the ID, not by this runtime."""
    if os.name != 'nt':
        return True
    child, owner = _created(pid), _created(parent)
    return child is not None and owner is not None and child >= owner


def kill_descendants(root=None):
    """Kill every descendant of this runtime (JVM bridges, XSLT workers)."""
    root = root or os.getpid()
    parents = _child_pids(root)
    descendants, frontier = [], [root]
    while frontier:
        current = frontier.pop()
        for pid, parent in parents.items():
            if parent == current and pid not in descendants and pid != root and _is_child(pid, current):
                descendants.append(pid)
                frontier.append(pid)
    for pid in reversed(descendants):
        try:
            if os.name == 'nt':
                import ctypes
                kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
                kernel32.OpenProcess.restype = ctypes.c_void_p
                handle = kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
                if handle:
                    try: kernel32.TerminateProcess(ctypes.c_void_p(handle), 1)
                    finally: kernel32.CloseHandle(ctypes.c_void_p(handle))
            else:
                import signal
                os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    return descendants


def claim_lifeline_stream(stream):
    """Move the lifeline pipe off standard input and leave NUL there.

    On Windows a pending blocking read on the standard input pipe also blocks
    every other call on that handle. The C runtime of a native library queries
    standard input while it loads, so a library first imported by a request never
    finished loading. A mapping workbook in AI Build imports numpy: that request
    and every later AI Build request hung, in the installed Studio only. The lifeline is read from a private,
    non-inherited duplicate instead.
    """
    descriptor = stream.fileno()
    private = os.dup(descriptor)
    empty = os.open(os.devnull, os.O_RDONLY)
    try:
        os.dup2(empty, descriptor)
    finally:
        os.close(empty)
    if os.name == 'nt':
        # dup2 updates the Win32 handle for console programs only.
        import ctypes
        import msvcrt
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel32.SetStdHandle.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        kernel32.SetStdHandle(0xFFFFFFF6, msvcrt.get_osfhandle(descriptor))  # STD_INPUT_HANDLE
    return os.fdopen(private, 'rb', buffering=0)


def watch_parent_lifeline(server, stream, *, grace_seconds=5.0, force_exit=os._exit, sleep=None, kill_children=None):
    """Stop the runtime when the desktop shell closes its standard input.

    Studio keeps a pipe open to this process. A normal quit closes it, and so
    does the operating system when the shell crashes or is killed. Uvicorn then
    runs its shutdown handlers (listeners, JVM bridges, SAP sessions, logs)
    instead of being terminated or left running as an orphan that still holds
    listener ports and consumes messages. A hung shutdown is ended after
    ``grace_seconds``.
    """
    import threading
    import time

    def wait():
        try:
            while stream.read(65536):
                pass
        except (OSError, ValueError):
            pass
        server.should_exit = True
        (sleep or time.sleep)(grace_seconds)
        # os._exit skips atexit and shutdown handlers: stop the JVM bridges,
        # XSLT workers and other children first, or they outlive Studio.
        # (Only with the real os._exit: a test's fake exit must not kill the test runner's children.)
        killer = kill_children if kill_children is not None else (kill_descendants if force_exit is os._exit else None)
        try:
            if killer is not None:
                killer()
        except Exception:
            pass
        force_exit(0)

    thread = threading.Thread(target=wait, name='mina-parent-lifeline', daemon=True)
    thread.start()
    return thread


def kill_children_with_runtime():
    """Put this runtime in a Windows job that ends its children when it ends.

    The stdin lifeline covers a normal quit or a crashed Studio. If the runtime
    itself crashes or is ended from Task Manager, Windows closes the job handle
    and ends every JVM bridge and worker it started, so none keeps a JMS or SAP
    registration or a listener port in another user's view of the host.
    Returns the job handle (kept open for the life of the process) or None.
    """
    if os.name != 'nt':
        return None
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                    ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                    ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                    ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD)]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in ('ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
                                                         'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [('BasicLimitInformation', BasicLimits), ('IoInfo', IoCounters), ('ProcessMemoryLimit', ctypes.c_size_t),
                    ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t),
                    ('PeakJobMemoryUsed', ctypes.c_size_t)]

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    limits = ExtendedLimits()
    # KILL_ON_JOB_CLOSE; BREAKAWAY_OK lets a deliberately detached process opt out.
    limits.BasicLimitInformation.LimitFlags = 0x2000 | 0x800
    if (not kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            or not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess())):
        kernel32.CloseHandle(job)
        return None
    return job


if __name__ == '__main__':
    port = int(os.environ.get('MINA_PORT', '8787'))
    _runtime_job = kill_children_with_runtime() if os.environ.get('MINA_PARENT_LIFELINE') == 'stdin' else None
    token = os.environ.pop('MINA_DESKTOP_TOKEN', '')
    if port == 0 and len(token) < 32:
        raise SystemExit('Dynamic desktop startup requires a per-launch token.')
    lifeline = os.environ.pop('MINA_PARENT_LIFELINE', '') == 'stdin'
    guarded = RuntimeGuard(app) if lifeline else app
    sidecar = DesktopAccess(guarded, token) if token else guarded
    config = uvicorn.Config(sidecar, host='127.0.0.1', port=port, proxy_headers=not token,
                            # Uvicorn knows only lower-case names; "WARNING" stopped the runtime at start.
                            log_level=(os.environ.get('MINA_LOG_LEVEL') or 'warning').strip().lower(), access_log=not token,
                            timeout_keep_alive=30 if token else 5)
    server = uvicorn.Server(config)
    if lifeline and sys.stdin is not None:
        watch_parent_lifeline(server, claim_lifeline_stream(sys.stdin.buffer))
    if not token:
        server.run()
    else:
        # Keep ownership from selection through Uvicorn startup. Closing and
        # reopening a selected port races other logons on the same host.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            elif port:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            bind_desktop_port(listener, port)
            print(f'MINA_DESKTOP_PORT={listener.getsockname()[1]}', flush=True)
            server.run(sockets=[listener])
