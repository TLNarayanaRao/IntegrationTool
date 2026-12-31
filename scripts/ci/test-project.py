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
from app.mypyunit import activity_names, check_case, run_case, validate_suite
from app.raw_python import engine_python_files
from project_source import read_project


def run_package(root, kind, case, environment, timeout, mock_only, names):
    result = subprocess.run(
        [sys.executable, str(Path(__file__).with_name('mypyunit-archive.py').resolve()), kind, environment],
        input=json.dumps({'case': case, 'mockOnly': mock_only, 'names': [[*key, name] for key, name in names.items()]}, allow_nan=False), cwd=root,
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
    parser.add_argument('suite', type=Path, nargs='?', help='Standalone suite JSON file')
    parser.add_argument('--project-suite', help='Name of a suite stored in the Studio project')
    parser.add_argument('--environment', default='local')
    parser.add_argument('--timeout', type=int, default=30)
    parser.add_argument('--report', type=Path)
    parser.add_argument('--junit', type=Path)
    parser.add_argument('--mode', action='append', type=lambda mode: 'engine' if mode == 'direct' else mode, choices=('run', 'debug', 'engine'),
                        help='Select test modes. Repeat the option to run several.')
    parser.add_argument('--case', action='append', type=int, help='Run a numbered case. Repeat to select several.')
    parser.add_argument('--mock-only', action='store_true', help='Require mocks outside the isolated Studio activity set')
    parser.add_argument('--validate-only', action='store_true', help='Check the suite without running or packaging the project')
    args = parser.parse_args()
    try:
        if not 1 <= args.timeout <= 300:
            raise ValueError('Timeout must be between 1 and 300 seconds')
        if (args.suite is None) == (args.project_suite is None):
            raise ValueError('Choose a suite JSON file or use --project-suite NAME')
        project = studio_project_input(read_project(args.project))
        if args.project_suite is not None:
            if args.project_suite not in project.test_suites:
                available = ', '.join(sorted(project.test_suites)) or '(none)'
                raise ValueError(f'Project suite {args.project_suite!r} was not found. Available suites: {available}')
            suite = project.test_suites[args.project_suite]
        else:
            if args.suite.stat().st_size > 1024 * 1024:
                raise ValueError('Test suite exceeds 1 MiB')
            suite = json.loads(args.suite.read_text(encoding='utf-8-sig'))
        cases = validate_suite(project, suite)
        selected = set(args.case or range(1, len(cases) + 1))
        if not all(1 <= index <= len(cases) for index in selected):
            raise ValueError('Case number is out of range')
        modes = set(args.mode or ('run', 'debug', 'engine'))
        if args.environment not in project.properties:
            raise ValueError('Test environment is missing from the project')
        if args.validate_only:
            print(f'Validated {len(cases)} MYPYUnit cases')
            return 0
        profiles = {args.environment: [prop.model_dump() for prop in project.properties[args.environment]]}
        properties = _environment_values(project, args.environment)
        results, names = [], activity_names(project)
        with tempfile.TemporaryDirectory(prefix='mina-tests-') as directory:
            runners = [(name, None, None) for key, name in [('run', 'Run'), ('debug', 'Debug')] if key in modes]
            unavailable = set()
            if 'engine' in modes:
                name, kind = 'Engine Python', 'engine'
                root = Path(directory) / kind
                try:
                    for entry, body in engine_python_files(project.model_dump(exclude={'test_suites'}), profiles).items():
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
                            result = check_case(case, observation, names)
                        else:
                            result = run_package(root, kind, case, args.environment, timeout, args.mock_only, names)
                    except (TimeoutError, subprocess.TimeoutExpired):
                        result = {'status': 'timeout', 'passed': False, 'errors': ['Case timed out'], 'coverage': []}
                    except Exception as exc:  # noqa: BLE001 - the other cases still run and the report is still written
                        result = {'status': 'error', 'passed': False, 'coverage': [],
                                  'errors': [f'Case could not execute ({type(exc).__name__})']}
                    results.append({'case': index, 'name': case.get('name', ''), 'mode': name,
                                    'durationMs': round((perf_counter() - started) * 1000, 2),
                                    'order': result.get('order', []),
                                    'trace': result.get('trace', []),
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
