"""Publish an event-loop heartbeat for the supervisor of a managed worker.

The file's time is the heartbeat. Its text is ``starting`` until the application
calls ``mark_ready`` (starters running, HTTP listeners open) and then ``ready``."""

import asyncio
import logging
import os
from pathlib import Path


def thread_inventory(limit: int = 200) -> dict:
    """Live threads of this process, counted by owner.

    MINA threads are named ``mina-<component>[-<detail>]`` (executor workers add
    ``_<n>``), so an operator can see what still runs after an application
    stopped: a count that stays up after Stop or Undeploy points at the owner."""
    import re
    import threading
    owners: dict[str, dict[str, int]] = {'mina': {}, 'other': {}}
    names = []
    for thread in threading.enumerate():
        name = thread.name or ''
        owner = re.sub(r'(?:[-_]\d+)+$', '', name) or name
        group = owners['mina' if name.startswith('mina-') else 'other']
        group[owner] = group.get(owner, 0) + 1
        if len(names) < limit:
            names.append({'name': name, 'daemon': thread.daemon, 'alive': thread.is_alive()})
    return {'total': threading.active_count(), 'minaTotal': sum(owners['mina'].values()),
            'mina': dict(sorted(owners['mina'].items())), 'other': dict(sorted(owners['other'].items())),
            'threads': sorted(names, key=lambda row: row['name'])}


def _write_phase(phase: str) -> None:
    filename = os.environ.get('MINA_WORKER_HEARTBEAT_FILE')
    if not filename:
        return
    path = Path(filename)
    part = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    try:  # replaced in one step: a supervisor never reads a half-written file
        part.write_text(phase, encoding='ascii')
        os.replace(part, path)
    except OSError:
        # Without the text the file still works as a plain heartbeat.
        try:
            part.unlink(missing_ok=True)
            path.write_text('', encoding='ascii')
        except OSError:
            logging.getLogger(__name__).warning('Could not write managed runtime heartbeat', exc_info=True)


def mark_ready() -> None:
    """Tell the supervisor that the application has finished starting."""
    _write_phase('ready')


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

    _write_phase('starting')
    tick()
    try:
        return await work
    finally:
        timer.cancel()
