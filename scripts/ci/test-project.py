"""Run a saved MYPYUnit suite in Run, Debug and both Python archive formats."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))

from app.integration_libraries import studio_project_input
from app.main import _environment_values
from app.mypyunit import check_case, run_case, validate_suite
from app.project_import import MAX_IMPORT_BYTES, project_payload
from app.raw_python import engine_python_files, raw_python_files


def run_package(root, kind, case, environment, timeout, mock_only):
    result = subprocess.run(
        [sys.executable, str(Path(__file__).with_name('mypyunit-archive.py').resolve()), kind, environment],
        input=json.dumps({'case': case, 'mockOnly': mock_only}, allow_nan=False), cwd=root,
        capture_output=True, text=True, encoding='utf-8', timeout=timeout,
        env={**os.environ, 'PYTHONUTF8': '1'}, check=False)
    if result.returncode:
        raise ValueError('Archive test worker could not run')
    return json.loads(result.stdout)


def write_reports(args, results):
    if args.report:
        args.report.write_text(json.dumps({'results': results}, indent=2), encoding='utf-8')
    if args.junit:
        suite = ElementTree.Element('testsuite', name='MYPYUnit', tests=str(len(results)),
                                    failures=str(sum(not row['passed'] for row in results)),
                                    time=f"{sum(row['durationMs'] for row in results) / 1000:.3f}")
        for row in results:
            name = f"case-{row['case']}" + (f" {row['name']}" if row['name'] else '')
            test = ElementTree.SubElement(suite, 'testcase', classname=row['mode'], name=xml_safe(name),
                                          time=f"{row['durationMs'] / 1000:.3f}")
            if not row['passed']:
                ElementTree.SubElement(test, 'failure').text = xml_safe('\n'.join(row['errors']))
        ElementTree.ElementTree(suite).write(args.junit, encoding='utf-8', xml_declaration=True)


def xml_safe(value):
    return ''.join(c if c in '\t\n\r' or 32 <= ord(c) <= 0xD7FF or 0xE000 <= ord(c) <= 0xFFFD
                   or ord(c) >= 0x10000 else '\uFFFD' for c in value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('suite', type=Path)
    parser.add_argument('--environment', default='local')
    parser.add_argument('--timeout', type=int, default=30)
    parser.add_argument('--report', type=Path)
    parser.add_argument('--junit', type=Path)
    parser.add_argument('--mode', action='append', choices=('run', 'debug', 'direct', 'engine'),
                        help='Select test modes. Repeat the option to run several.')
    parser.add_argument('--case', action='append', type=int, help='Run a numbered case. Repeat to select several.')
    parser.add_argument('--mock-only', action='store_true', help='Require mocks outside the isolated Studio activity set')
    args = parser.parse_args()
    try:
        if not 1 <= args.timeout <= 300:
            raise ValueError('Timeout must be between 1 and 300 seconds')
        with args.project.open('rb') as source:
            project = studio_project_input(json.loads(project_payload(source.read(MAX_IMPORT_BYTES + 1), args.project.name)))
        if args.suite.stat().st_size > 1024 * 1024:
            raise ValueError('Test suite exceeds 1 MiB')
        cases = validate_suite(project, json.loads(args.suite.read_text(encoding='utf-8')))
        selected = set(args.case or range(1, len(cases) + 1))
        if not all(1 <= index <= len(cases) for index in selected):
            raise ValueError('Case number is out of range')
        modes = set(args.mode or ('run', 'debug', 'direct', 'engine'))
        if args.environment not in project.properties:
            raise ValueError('Test environment is missing from the project')
        profiles = {args.environment: [prop.model_dump() for prop in project.properties[args.environment]]}
        properties = _environment_values(project, args.environment)
        results = []
        with tempfile.TemporaryDirectory(prefix='mina-tests-') as directory:
            runners = [(name, None, None) for key, name in [('run', 'Run'), ('debug', 'Debug')] if key in modes]
            unavailable = set()
            for name, kind, compiler in (('Direct Python', 'direct', raw_python_files),
                                         ('Engine Python', 'engine', engine_python_files)):
                if kind not in modes:
                    continue
                root = Path(directory) / kind
                try:
                    for entry, body in compiler(project.model_dump(), profiles).items():
                        path = root / entry
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(body)
                except (ValueError, TypeError, OSError):
                    unavailable.add(kind)
                runners.append((name, root, kind))
            for index, case in enumerate(cases, start=1):
                if index not in selected:
                    continue
                for name, root, kind in runners:
                    started = perf_counter()
                    timeout = min(args.timeout, case.get('timeoutSeconds', args.timeout))
                    try:
                        if kind in unavailable:
                            result = {'status': 'error', 'passed': False, 'errors': [f'Could not generate the {name} archive'], 'coverage': []}
                        elif root is None:
                            observation = asyncio.run(run_case(project, case, args.environment, properties, name, timeout,
                                                               mock_only=args.mock_only))
                            result = check_case(case, observation)
                        else:
                            result = run_package(root, kind, case, args.environment, timeout, args.mock_only)
                    except (TimeoutError, subprocess.TimeoutExpired):
                        result = {'status': 'timeout', 'passed': False, 'errors': ['Case timed out'], 'coverage': []}
                    except (ValueError, TypeError):
                        result = {'status': 'error', 'passed': False, 'errors': ['Case could not execute'], 'coverage': []}
                    results.append({'case': index, 'name': case.get('name', ''), 'mode': name,
                                    'durationMs': round((perf_counter() - started) * 1000, 2),
                                    **{key: result[key] for key in ('status', 'passed', 'errors', 'coverage')}})
                    outcome = 'PASS' if result['passed'] else 'FAIL'
                    print(f'{outcome} case {index} ({name})' + (f': {"; ".join(result["errors"])}' if result['errors'] else ''))
        write_reports(args, results)
        return int(any(not row['passed'] for row in results))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f'MYPYUnit suite could not run: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
