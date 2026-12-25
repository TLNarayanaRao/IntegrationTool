"""Run one task over a JSON Lines file, and list the tasks an exported app contains."""
from __future__ import annotations

import asyncio
from collections import deque
import json
import logging
import os
import sys
import time
from typing import Any, Awaitable, Callable

from .engine.json_exact import dumps_exact

LOG = logging.getLogger('mina.python')


def task_list(project, starter_event: Callable[[Any], Any]) -> list[dict[str, Any]]:
    rows = []
    for task in project.tasks:
        row = {'id': task.id, 'name': task.name, 'kind': task.kind}
        if task.kind == 'starter':
            event = starter_event(task)
            row['startsOn'] = event.type if event is not None else 'application start'
        rows.append(row)
    return rows


async def run_batch(run: Callable[[Any], Awaitable[Any]], input_path: str, output_path: str | None = None,
                    concurrency: int = 1) -> dict[str, Any]:
    """One JSON document per line in, one result per line out, in the same order.

    A bad line or a failed job is reported on its own result line and the rest
    still run. At most ``concurrency`` lines are held in memory."""
    if not 1 <= concurrency <= 1024:
        raise ValueError('--concurrency must be between 1 and 1024')
    if output_path and os.path.exists(output_path) and os.path.samefile(input_path, output_path):
        raise ValueError('--output-file must not be the --batch-file')
    try:
        source = open(input_path, encoding='utf-8-sig')
    except OSError as error:
        raise ValueError(f'Cannot read --batch-file {input_path}: {error.strerror or error}') from None
    started, counts, pending = time.perf_counter(), {'completed': 0, 'failed': 0}, deque()

    async def one(number: int, line: str) -> tuple[str, str]:
        try:
            try:
                payload = json.loads(line)
            except ValueError as error:
                raise ValueError(f'The line is not valid JSON: {error}') from None
            # Written here, so a result JSON cannot hold fails its own line and not the batch.
            return 'completed', dumps_exact({'line': number, 'status': 'completed', 'output': await run(payload)}, default=str)
        except Exception as error:
            return 'failed', dumps_exact({'line': number, 'status': 'failed', 'error': str(error) or type(error).__name__})

    with source:
        try:
            target = open(output_path, 'w', encoding='utf-8', newline='\n') if output_path else sys.stdout
        except OSError as error:
            raise ValueError(f'Cannot write --output-file {output_path}: {error.strerror or error}') from None

        async def write_oldest() -> None:
            status, text = await pending.popleft()
            counts[status] += 1
            target.write(text + '\n')
        try:
            for number, line in enumerate(source, 1):
                if not line.strip():
                    continue
                if len(pending) >= concurrency:
                    await write_oldest()
                pending.append(asyncio.ensure_future(one(number, line)))
            while pending:
                await write_oldest()
        except UnicodeDecodeError as error:
            raise ValueError(f'--batch-file {input_path} is not UTF-8 text: {error}') from None
        finally:
            for job in pending:
                job.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            target.flush()
            if output_path:
                target.close()
    LOG.info('Batch finished: %d completed, %d failed in %.1fs', counts['completed'], counts['failed'], time.perf_counter() - started)
    return counts
