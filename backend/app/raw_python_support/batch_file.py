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

from .engine.json_exact import dumps_exact, loads_exact

LOG = logging.getLogger('mina.python')
AHEAD = 16  # results that may wait for a slow line, for each line that may run at once


def task_list(project, starter_event: Callable[[Any], Any]) -> list[dict[str, Any]]:
    rows = []
    for task in project.tasks:
        row = {'id': task.id, 'name': task.name, 'kind': task.kind}
        if task.kind == 'starter':
            event = starter_event(task)
            row['startsOn'] = event.type if event is not None else 'application start'
        rows.append(row)
    return rows


def _result_row(raw: bytes) -> tuple[int, str]:
    """The line number and status of one written result; ValueError for anything else."""
    row = json.loads(raw) if raw.endswith(b'\n') else None
    try:
        number, status = row['line'], row['status']
    except (KeyError, TypeError):
        raise ValueError('not a result') from None
    if type(number) is not int or number < 1 or status not in ('completed', 'failed'):
        raise ValueError('not a result')
    return number, status


def finished_lines(output_path: str) -> tuple[int, int, dict[str, int]]:
    """The last input line with a result in ``output_path``, the size of the file up to there and the results by status.

    Results are written in input order, so everything up to that line is done.
    A result that was cut off while it was written does not count."""
    last = size = 0
    counts = {'completed': 0, 'failed': 0}
    try:
        with open(output_path, 'rb') as stream:
            for raw in stream:
                try:
                    number, status = _result_row(raw)
                    if number <= last:
                        raise ValueError
                except ValueError:
                    cut_off = not raw.endswith(b'\n') and raw[:7] == b'{"line"'[:len(raw)]
                    if stream.read(1) or not cut_off:
                        raise ValueError(f'--resume: {output_path} is not a result file of --batch-file (after line {last})') from None
                    break
                last, size = number, size + len(raw)
                counts[status] += 1
    except FileNotFoundError:
        pass
    except OSError as error:
        raise ValueError(f'Cannot read --output-file {output_path}: {error.strerror or error}') from None
    return last, size, counts


class Waiting:
    """Results that are ready before an earlier line: kept beside the output file, so a resumed run does not repeat them."""

    def __init__(self, output_path: str | None, resume: bool, done: int) -> None:
        self.path = f'{output_path}.waiting' if output_path else None
        self.ready: dict[int, tuple[str, str]] = {}  # results of the earlier run
        self.numbers: set[int] = set()  # lines whose result is in the file and not yet in the output
        self.stream = None
        if not self.path:
            return
        if resume:
            try:
                with open(self.path, 'rb') as stream:
                    for raw in stream:
                        try:
                            number, status = _result_row(raw)
                        except ValueError:
                            break  # cut off while it was written
                        if number > done:
                            self.ready[number] = status, raw.decode('utf-8').rstrip('\n')
            except OSError:
                pass
        try:
            self.stream = open(self.path, 'w', encoding='utf-8', newline='\n')
            for number, (status, text) in self.ready.items():
                self.add(number, text)
        except OSError as error:
            raise ValueError(f'Cannot write {self.path}: {error.strerror or error}') from None

    def add(self, number: int, text: str) -> None:
        if self.stream and number not in self.numbers:
            self.numbers.add(number)
            self.stream.write(text + '\n')
            self.stream.flush()

    def written(self, number: int) -> None:
        if number in self.numbers:
            self.numbers.discard(number)
            if not self.numbers:  # everything is in the output file: start again, so the file stays small
                self.stream.seek(0)
                self.stream.truncate()

    def close(self) -> None:
        if self.stream:
            self.stream.close()
            if not self.numbers:
                try:
                    os.remove(self.path)
                except OSError:
                    pass


async def run_batch(run: Callable[[Any], Awaitable[Any]], input_path: str, output_path: str | None = None,
                    concurrency: int = 1, resume: bool = False, *, console: Any = None) -> dict[str, Any]:
    """One JSON document per line in, one result per line out, in the same order.

    A bad line or a failed job is reported on its own result line and the rest
    still run. At most ``concurrency`` lines run at once; a slow line does not hold
    up the others until ``AHEAD`` times as many results wait for it. With ``resume``
    the lines that already have a result are not run again; the returned numbers
    include them."""
    if not 1 <= concurrency <= 1024:
        raise ValueError('--concurrency must be between 1 and 1024')
    if output_path and os.path.exists(output_path) and os.path.samefile(input_path, output_path):
        raise ValueError('--output-file must not be the --batch-file')
    try:
        source = open(input_path, encoding='utf-8-sig')
    except OSError as error:
        raise ValueError(f'Cannot read --batch-file {input_path}: {error.strerror or error}') from None
    try:
        done, size, counts = finished_lines(output_path) if resume and output_path else (0, 0, {'completed': 0, 'failed': 0})
    except ValueError:
        source.close()
        raise
    if done:
        LOG.info('Batch continues after line %d', done)
    started = time.perf_counter()
    pending: deque[tuple[int, asyncio.Future]] = deque()  # in the order of the input
    running: set[asyncio.Future] = set()

    async def one(number: int, line: str) -> tuple[str, str]:
        try:
            try:
                payload = loads_exact(line)
            except ValueError as error:
                raise ValueError(f'The line is not valid JSON: {error}') from None
            # Written here, so a result JSON cannot hold fails its own line and not the batch.
            return 'completed', dumps_exact({'line': number, 'status': 'completed', 'output': await run(payload)}, default=str)
        except Exception as error:
            return 'failed', dumps_exact({'line': number, 'status': 'failed', 'error': str(error) or type(error).__name__})

    with source:
        try:
            target = open(output_path, 'r+' if done else 'w', encoding='utf-8', newline='\n') if output_path else console or sys.stdout
            if done:
                target.seek(size)
                target.truncate()
        except OSError as error:
            raise ValueError(f'Cannot write --output-file {output_path}: {error.strerror or error}') from None

        def write_ready() -> None:
            while pending and pending[0][1].done():
                number, job = pending.popleft()
                status, text = job.result()
                counts[status] += 1
                target.write(text + '\n')
                target.flush()  # A run that is stopped or killed keeps every finished result.
                waiting.written(number)

        async def next_result() -> None:
            finished, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
            running.difference_update(finished)
            write_ready()
            for number, job in pending:
                if job in finished:
                    waiting.add(number, job.result()[1])
        waiting = None
        try:
            waiting = Waiting(output_path, resume, done)
            for number, line in enumerate(source, 1):
                if number <= done or not line.strip():
                    continue
                while len(running) >= concurrency or len(pending) >= concurrency * AHEAD and running:
                    await next_result()
                if number in waiting.ready:
                    job = asyncio.get_running_loop().create_future()
                    job.set_result(waiting.ready.pop(number))
                else:
                    job = asyncio.ensure_future(one(number, line))
                    running.add(job)
                pending.append((number, job))
                write_ready()
            while running:
                await next_result()
            write_ready()
        except UnicodeDecodeError as error:
            raise ValueError(f'--batch-file {input_path} is not UTF-8 text: {error}') from None
        finally:
            for job in running:
                job.cancel()
            await asyncio.gather(*running, return_exceptions=True)
            if waiting:
                waiting.close()
            target.flush()
            if output_path:
                target.close()
    LOG.info('Batch finished: %d completed, %d failed in %.1fs', counts['completed'], counts['failed'], time.perf_counter() - started)
    return counts
