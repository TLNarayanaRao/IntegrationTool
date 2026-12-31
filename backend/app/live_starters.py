"""Start and stop Starter Tasks while the application keeps running.

The Control Plane, or its agent on another machine, writes ``MINA_STARTERS_FILE``::

    {"revision": "...", "enabled": ["taskId", ...]}

The worker follows it without a restart and answers in ``MINA_STARTERS_STATUS_FILE``::

    {"revision": "...", "running": ["taskId", ...], "errors": {"taskId": "why it could not start"}}

Starter Tasks that use the same host and port share one HTTP server. Stopping one of them leaves the server
and the other endpoints alone; its own endpoint answers 503 until it is started again. Without the two
variables this module does nothing. Used by exported Python applications and by run_deployment.py.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import os
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

POLL_SECONDS = 0.25
RESPONSE_FLUSH_SECONDS = 0.5

# The Starter Task that the current coroutine belongs to.
STARTER: contextvars.ContextVar[str | None] = contextvars.ContextVar('mina_starter', default=None)


class LiveStarters:
    def __init__(self, control: Path, status: Path, grace_seconds: Callable[[], float] = lambda: 30.0):
        self.control, self.status, self.grace_seconds = control, status, grace_seconds
        self.halted: set[str] = set()   # stopped, or not started
        self.enabled: set[str] = set()
        self.errors: dict[str, str] = {}
        self.jobs: dict[asyncio.Future, str] = {}
        self.workers: dict[str, asyncio.Task] = {}
        self.servers: dict[tuple, tuple[asyncio.Task, list[str]]] = {}
        self.names: dict[str, str] = {}
        self.work: dict[str, Callable[[], Awaitable[Any]]] = {}
        self.routes: dict[str, tuple] = {}
        self._signature: Any = None
        self._revision: str | None = None
        self._answered: str | None = None

    @classmethod
    def from_environment(cls, grace_seconds: Callable[[], float]) -> 'LiveStarters | None':
        control, status = os.environ.get('MINA_STARTERS_FILE'), os.environ.get('MINA_STARTERS_STATUS_FILE')
        return cls(Path(control), Path(status), grace_seconds) if control and status else None

    # ---------------------------------------------------------------- jobs
    def track(self, job: asyncio.Future) -> None:
        """Remember which Starter Task a job belongs to, so that a stop waits for its jobs only."""
        owner = STARTER.get()
        if owner is not None:
            self.jobs[job] = owner
            job.add_done_callback(lambda done: self.jobs.pop(done, None))

    def stopping(self) -> bool:
        """Whether the Starter Task of the current coroutine is being stopped."""
        return STARTER.get() in self.halted

    # --------------------------------------------------------------- files
    def _read(self) -> list[str] | None:
        """The wanted Starter Tasks when the file has a new revision."""
        try:
            stat = self.control.stat()
            signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
            if signature == self._signature:
                return None
            value = json.loads(self.control.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None  # it is being replaced; the next poll reads it
        enabled = value.get('enabled') if isinstance(value, dict) else None
        self._signature = signature
        if not isinstance(enabled, list) or value.get('revision') == self._revision:
            return None
        self._revision = str(value.get('revision') or '')
        return [task_id for task_id in enabled if isinstance(task_id, str)]

    def initial(self, fallback: set[str]) -> set[str]:
        """The Starter Tasks to begin with: those of the file, or ``fallback`` when it cannot be read."""
        enabled = self._read()
        return fallback if enabled is None else set(enabled)

    def _answer(self) -> None:
        if self._answered == self._revision:
            return
        temporary = self.status.with_name(f'{self.status.name}.{uuid.uuid4().hex}.tmp')
        try:
            temporary.write_text(json.dumps({'revision': self._revision, 'running': sorted(self.enabled), 'errors': self.errors}), encoding='utf-8')
            os.replace(temporary, self.status)
        except OSError:
            temporary.unlink(missing_ok=True)  # another process reads the file: the next poll tries again
        else:
            self._answered = self._revision

    # ---------------------------------------------------------------- HTTP
    def _address(self, task_id: str) -> tuple:
        _metadata, connection, activity = self.routes[task_id]
        config = {**connection, **activity}
        return str(config.get('host') or self.http.default_listener_host()), str(config.get('port') or 8080)

    def _members(self, address: tuple, enabled: set[str]) -> list[str]:
        """The routes of one server: the enabled tasks, and the stopped ones that fit beside them."""
        same = [task_id for task_id in self.routes if self._address(task_id) == address]
        members = [task_id for task_id in same if task_id in enabled]
        for task_id in same:
            if task_id not in enabled and self.http.routes_fit([self.routes[value] for value in (*members, task_id)]):
                members.append(task_id)
        return members

    async def _handle(self, metadata, payload):
        task_id = metadata[0].id
        STARTER.set(task_id)
        if task_id in self.halted:
            error = self.http.HTTPFault(f'{self.names[task_id]} is stopped', 'HTTP_CAPACITY', 503)
            error.headers = {'Retry-After': '30'}
            raise error
        return await self.handler(metadata, payload)

    async def _open(self, address: tuple, members: list[str]) -> None:
        ready = asyncio.Event()
        server = asyncio.create_task(self.http.serve([self.routes[task_id] for task_id in members], self._handle, ready))
        waiter = asyncio.create_task(ready.wait())
        try:
            await asyncio.wait({server, waiter}, return_when=asyncio.FIRST_COMPLETED)
            if server.done():
                await server  # why the port could not be opened
                raise RuntimeError('HTTP listener exited during startup')
        except BaseException:
            server.cancel()
            await asyncio.gather(server, return_exceptions=True)
            raise
        finally:
            waiter.cancel()
        self.servers[address] = server, members

    async def _close(self, address: tuple) -> None:
        server, members = self.servers.pop(address)
        await self._drain(set(members))
        await asyncio.sleep(RESPONSE_FLUSH_SECONDS)  # the answers of the last jobs are being sent
        server.cancel()
        await asyncio.gather(server, return_exceptions=True)

    # ------------------------------------------------------------- changes
    async def _drain(self, task_ids: set[str]) -> None:
        """Let the running jobs of these tasks finish within the shutdown time, then cancel them."""
        jobs = {job for job, owner in self.jobs.items() if owner in task_ids}
        if jobs:
            _done, pending = await asyncio.wait(jobs, timeout=self.grace_seconds())
            for job in pending:
                job.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    async def _stop_worker(self, task_id: str) -> None:
        worker = self.workers.pop(task_id, None)
        await self._drain({task_id})
        if worker is not None:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            await self._drain({task_id})  # a message that arrived while it was stopped
        self.on_stop(task_id)

    def _start_worker(self, task_id: str) -> None:
        async def run():
            STARTER.set(task_id)
            await self.work[task_id]()
        self.workers[task_id] = asyncio.create_task(run())

    async def _start_route(self, task_id: str) -> None:
        address = self._address(task_id)
        current = self.servers.get(address)
        if current and task_id in current[1]:
            return
        members = self._members(address, self.enabled | {task_id})
        self.http.check_routes([self.routes[value] for value in members])  # before the open server is touched
        if current is None:
            return await self._open(address, members)
        # Its route did not fit beside another one until now: the server needs the new set of routes.
        await self._close(address)
        try:
            await self._open(address, members)
        except Exception:
            await self._open(address, current[1])
            raise

    async def _apply(self, wanted: set[str]) -> None:
        self.errors = {}
        known = {*self.work, *self.routes}
        stopped = self.enabled - wanted
        self.halted |= stopped
        self.enabled -= stopped
        for address, (_server, members) in list(self.servers.items()):
            if not self.enabled.intersection(members):
                await self._close(address)
        await asyncio.gather(*(self._stop_worker(task_id) for task_id in stopped if task_id in self.work))
        for task_id in stopped:
            self.log('INFO', f'Starter Task {self.names[task_id]} stopped')
        for task_id in sorted((wanted & known) - self.enabled, key=[*self.names].index):
            try:
                if task_id in self.routes:
                    await self._start_route(task_id)
                self.halted.discard(task_id)
                if task_id in self.work:
                    self._start_worker(task_id)
            except Exception as error:
                self.halted.add(task_id)
                self.errors[task_id] = str(getattr(error, 'detail', None) or error)
                self.log('ERROR', f'Starter Task {self.names[task_id]} could not start: {self.errors[task_id]}')
            else:
                self.enabled.add(task_id)
                self.log('INFO', f'Starter Task {self.names[task_id]} started')

    # ----------------------------------------------------------------- run
    async def run(self, names: dict[str, str], enabled: set[str], work: dict[str, Callable[[], Awaitable[Any]]],
                  routes: dict[str, tuple], handler, http, ready: Callable[[], None], log: Callable[[str, str], None],
                  on_stop: Callable[[str], None] = lambda task_id: None,
                  finished: Callable[[], Awaitable[None]] | None = None) -> None:
        """Run the enabled Starter Tasks and follow the control file until cancelled.

        ``work`` starts a listener, consumer or one-time task; ``routes`` are the HTTP listeners. A problem at
        the first start ends the application, as without this module. ``finished`` runs when every task that
        was started has completed by itself."""
        self.names, self.work, self.routes, self.handler, self.http = names, work, routes, handler, http
        self.log, self.on_stop = log, on_stop
        self.enabled = {task_id for task_id in names if task_id in enabled}
        self.halted = set(names) - self.enabled
        try:
            for task_id in names:
                if task_id in self.enabled and task_id in work:
                    self._start_worker(task_id)
            for address in dict.fromkeys(self._address(task_id) for task_id in routes if task_id in self.enabled):
                await self._open(address, self._members(address, self.enabled))
            ready()
            while True:
                watched = {*self.workers.values(), *(server for server, _members in self.servers.values())}
                if watched:
                    await asyncio.wait(watched, timeout=POLL_SECONDS, return_when=asyncio.FIRST_COMPLETED)
                else:
                    await asyncio.sleep(POLL_SECONDS)
                for server, _members in self.servers.values():
                    if server.done():
                        await server
                        raise RuntimeError('An HTTP listener stopped')
                ended = [task_id for task_id, worker in self.workers.items() if worker.done()]
                for task_id in ended:
                    await self.workers.pop(task_id)
                if ended and finished and not self.workers and not self.servers:
                    await finished()
                self._answer()
                wanted = self._read()
                if wanted is not None:
                    await self._apply(set(wanted))
                    self._answer()
        finally:
            tasks = [*self.workers.values(), *(server for server, _members in self.servers.values())]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
