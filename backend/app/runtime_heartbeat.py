"""Publish an event-loop heartbeat for the supervisor of a managed worker."""

import asyncio
import logging
import os
from pathlib import Path


async def with_runtime_heartbeat(work):
    filename = os.environ.get('MINA_WORKER_HEARTBEAT_FILE')
    if not filename:
        return await work

    path = Path(filename)
    loop = asyncio.get_running_loop()
    timer = None
    reported_error = False

    def tick():
        nonlocal timer, reported_error
        try:
            path.touch()
            reported_error = False
        except OSError:
            if not reported_error:
                logging.getLogger(__name__).warning('Could not write managed runtime heartbeat', exc_info=True)
                reported_error = True
        timer = loop.call_later(5, tick)

    tick()
    try:
        return await work
    finally:
        timer.cancel()
