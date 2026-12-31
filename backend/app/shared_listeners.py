"""One HTTP server for the starter tasks of a Studio launch that use the same host and port.

Every task keeps its own execution or debug session. The server starts when the last of them is
ready and sends each request to the task that owns its path and method, as an exported application
does. It stops with its last task.
"""
from __future__ import annotations

import asyncio

from .http_server import serve
from .http_transport import HTTPFault

START_TIMEOUT = 60


class SharedListener:
    def __init__(self, names: dict[str, str]):
        self.names = names  # task ID: task name
        self.waiting = set(names)
        self.members = {}
        self.launched = asyncio.Event()
        self.ready = asyncio.Event()
        self.server = None

    def leave(self, task_id: str) -> None:
        """The launch of a task ended. Do not wait for its routes any longer."""
        self.waiting.discard(task_id)
        self._launch()

    def _launch(self) -> None:
        if self.waiting or self.server or not self.members:
            return
        routes = [route for task_id in self.names if task_id in self.members for route in self.members[task_id][0]]
        self.server = asyncio.create_task(serve(routes, self._dispatch, self.ready))
        self.launched.set()

    async def _dispatch(self, metadata, payload):
        member = self.members.get(metadata[0])
        if member is None:
            raise HTTPFault(f'{self.names.get(metadata[0], "The task")} is stopped', 'HTTP_UNAVAILABLE', 503)
        return await member[1](metadata, payload)

    async def serve(self, task_id: str, routes, handler, ready) -> None:
        """Host the routes of one task until it is cancelled or the server ends."""
        self.members[task_id] = routes, handler
        waiter = None
        try:
            self.leave(task_id)
            await self.launched.wait()
            waiter = asyncio.create_task(self.ready.wait())
            await asyncio.wait({waiter, self.server}, return_when=asyncio.FIRST_COMPLETED)
            if self.ready.is_set():
                ready.set()
            await asyncio.shield(self.server)
        finally:
            if waiter:
                waiter.cancel()
            self.members.pop(task_id, None)
            if not self.members and self.server:
                self.server.cancel()
                await asyncio.gather(self.server, return_exceptions=True)
