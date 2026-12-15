"""Run the shipped File Batch Readers sample in Studio Run, Debug, and both archives."""
import argparse
import asyncio
import importlib.util
import json
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import perf_counter
from unittest.mock import patch

import psutil


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / 'frontend/public/samples/file-batch-readers.json'
MODES = ('run', 'debug', 'python-direct', 'python-engine')
BATCH_SIZE = 8
PAYLOAD = b'x' * (256 * 1024)
CASES = (
    ('Read-Delimited-CSV', '.csv', b'id,description\n', b'', b'', lambda index: f'{index},'.encode() + PAYLOAD + b'\n'),
    ('Read-Flat-Lines', '.txt', b'', b'', b'', lambda index: f'{index:08}'.encode() + PAYLOAD + b'\n'),
    ('Read-XML-Records', '.xml', b'<orders xmlns="urn:mina:batch:sample">', b'', b'</orders>',
     lambda index: f'<order id="{index}">'.encode() + PAYLOAD + b'</order>'),
    ('Read-JSON-Records', '.json', b'[', b',', b']',
     lambda index: f'{{"id":{index},"description":"'.encode() + PAYLOAD + b'"}'),
)


def load_harness():
    spec = importlib.util.spec_from_file_location('file_batch_flow_harness', ROOT / 'scripts/flow-throughput.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_summary(output, records, batch_size):
    batches = math.ceil(records / batch_size)
    last_start = (batches - 1) * batch_size
    expected = {'recordsProcessed': records, 'batchesProcessed': batches, 'endOfFile': True,
                'lastBatchStart': last_start, 'lastBatchCount': records - last_start}
    observed = {key: output.get(key) for key in expected}
    if observed != expected:
        raise AssertionError(f'Expected {expected}; received {observed}')


def measure_memory(pid):
    process = psutil.Process(pid)
    baseline = process.memory_info().rss
    peak = [baseline]
    stopped = Event()

    def sample():
        while not stopped.wait(.02):
            peak[0] = max(peak[0], process.memory_info().rss)

    thread = Thread(target=sample, daemon=True)
    thread.start()

    def finish():
        stopped.set()
        thread.join()
        peak[0] = max(peak[0], process.memory_info().rss)
        return round((peak[0] - baseline) / 1024**2, 2)

    return finish


async def qualify(executors, size_mib, folder):
    results, smoke_tests = [], []
    # Deliberately end on a partial batch even when the requested size divides evenly.
    records = math.ceil(size_mib * 1024**2 / len(PAYLOAD)) + 1
    if records % BATCH_SIZE == 0:
        records += 1
    for task, suffix, head, separator, tail, encode in CASES:
        fixture = folder / ('large' + suffix)
        with fixture.open('xb') as stream:
            stream.write(head)
            for index in range(records):
                if index:
                    stream.write(separator)
                stream.write(encode(index))
            stream.write(tail)
        original = fixture.stat()
        for executor in executors:
            demo = await executor.execute(task, {})
            check_summary(demo, 5, 2)
            generated = Path(demo['path'])
            if not generated.is_relative_to(folder / '.mina-samples') or not generated.is_file():
                raise AssertionError(f'The sample did not create its own fixture: {generated}')
            smoke_tests.append({'mode': executor.mode, 'task': task, 'records': 5, 'batches': 3})
            finish_memory = measure_memory(executor.interpreter_pid)
            started = perf_counter()
            try:
                output = await executor.execute(task, {'path': str(fixture), 'batchSize': BATCH_SIZE})
            finally:
                peak_growth = finish_memory()
            elapsed = perf_counter() - started
            check_summary(output, records, BATCH_SIZE)
            after = fixture.stat()
            if Path(output['path']) != fixture or (after.st_size, after.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
                raise AssertionError('The supplied fixture was not used unchanged')
            result = {'mode': executor.mode, 'task': task, 'fileBytes': original.st_size,
                      'seconds': round(elapsed, 2), 'peakRssGrowthMiB': peak_growth,
                      **{key: value for key, value in output.items() if key != 'path'}}
            results.append(result)
            print(json.dumps(result), file=sys.stderr, flush=True)
        fixture.unlink()
    return {'smallFixtures': smoke_tests, 'largeFiles': results}


async def main(args):
    harness = load_harness()
    project = harness.Project.model_validate_json(SAMPLE.read_text(encoding='utf-8'))
    args.scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='mina-batch-sample-', dir=args.scratch) as temporary:
        folder = Path(temporary).resolve()
        with patch.dict(os.environ, {'HOME': str(folder), 'USERPROFILE': str(folder)}):
            executors = []
            try:
                for mode in MODES:
                    executor = harness.Executor(mode, project, str(folder / (mode + '.log')))
                    executors.append(executor)
                    await executor.start()
                report = await qualify(executors, args.size_mib, folder)
            finally:
                for executor in reversed(executors):
                    await executor.close()
    if args.report:
        args.report.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(f"Passed {len(report['smallFixtures'])} sample smoke runs and {len(report['largeFiles'])} file qualification runs")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--size-mib', type=int, default=1024, choices=range(1, 8193), metavar='1..8192')
    parser.add_argument('--scratch', type=Path, default=ROOT / 'tmp', help='Directory for temporary fixtures and archives')
    parser.add_argument('--report', type=Path, help='Write the results to this JSON file')
    asyncio.run(main(parser.parse_args()))
