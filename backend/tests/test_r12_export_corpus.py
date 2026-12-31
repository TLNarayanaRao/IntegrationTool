"""Engine Python export corpus (review round 12).

Every sample project in ``frontend/public/samples`` is imported through the
Studio API and exported as an Engine Python archive (``.pympkg``) exactly as
the Studio export dialog does. Each archive is unpacked into a folder whose
path has spaces and non-ASCII characters, and checked the way a user meets it:

* layout: safe member names, the documented entry points, only Python sources,
  ``manifest.json``, ``README.md``, ``requirements.txt`` and legal notices, and
  no secret value baked in; README and requirements.txt match the engine's
  own dependency checks, task inventory and required secret names;
* every generated ``.py`` compiles under Python 3.11 and its module-level
  third-party imports are declared by the archive's own requirements
  (``application/requirements.py``, which ``run.py --check`` and
  ``legal/DEPENDENCIES.json`` are built from);
* ``python -I run.py --check`` runs from another directory with nothing but
  the archive on the path; bad command lines fail with one clear line;
* offline samples give the same results in the exported engine as in a
  Studio Run, with secrets supplied the way a deployment supplies them;
* a listener and a timer application start, bind and stop on Ctrl+Break /
  SIGINT.

Samples that have only Sub Tasks cannot be packaged as-is (the dialog asks for
a Starter Task); their entry tasks are promoted to Starter Tasks first, so the
generated code of every sample is still covered.

The second half holds regression tests for defects found by this corpus.
"""
from __future__ import annotations

import ast
import asyncio
import io
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main, project_logging, store
from app.json_exact import loads_exact
from app.raw_python import engine_python_files

from backend.tests import test_execution_parity_matrix as parity

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
SAMPLES = ROOT / 'frontend' / 'public' / 'samples'
_VENV311 = BACKEND / 'build' / '.venv311'
PY311 = next((str(path) for path in (_VENV311 / 'Scripts' / 'python.exe', _VENV311 / 'bin' / 'python') if path.exists()),
             sys.executable)
WINDOWS = os.name == 'nt'

# Samples whose every task runs offline with an empty payload (see the
# parity matrix). They are compared with a Studio Run through the API export.
OFFLINE_PARITY = ('datacompose-iterations', 'deployment-recovery', 'flat-file-mediation', 'general-activities',
                  'join-compare-orders', 'mapper-foundations', 'scheduler-logging', 'script-transform-orders',
                  'signed-document-exchange', 'secure-partner-api', 'subtask-composition', 'transformation-regression',
                  'variable-scopes', 'webhook-order-gateway', 'xml-json-mediation', 'rest-service',
                  'data-format-parsing-workbench', 'mapping-assistant-patterns', 'edi-partner-document-intake')
# Run with stdin closed and only the archive on sys.path.
ENGINE_SCRIPT = r'''
import asyncio, json, sys
sys.path.insert(0, sys.argv[1])
cases = json.load(open(sys.argv[2], encoding='utf-8'))
from application.engine.json_exact import dumps_exact
from application.main import RUNTIME, prepare
async def main():
    results = []
    for task_id, payload in cases:
        project = prepare()
        task = next(item for item in project.tasks if item.id == task_id)
        result = await RUNTIME.run(task, payload, {item.id: item for item in project.resources},
                                   {item.key: item.value for item in project.properties[project.active_environment]},
                                   project=project)
        fault = (result.task_outputs.get(task_id) or {}).get('error', {}).get('message')
        results.append({'status': result.status, 'output': result.output, 'taskOutputs': result.task_outputs,
                        'logs': [entry for entry in result.logs if entry.get('level') == 'ERROR'], 'fault': fault})
    await RUNTIME.drain_background()
    return results
print(dumps_exact(asyncio.run(main()), default=str))
'''
# Compiles every source under Python 3.11 and lists module-level imports.
COMPILE_SCRIPT = r'''
import ast, json, sys
from pathlib import Path
report = {'stdlib': sorted(sys.stdlib_module_names), 'errors': [], 'imports': {}}
for archive in sys.argv[1:]:
    imports = report['imports'][archive] = {}
    for path in sorted(Path(archive).rglob('*.py')):
        name = path.relative_to(archive).as_posix()
        source = path.read_bytes()
        try:
            tree = compile(source, name, 'exec', ast.PyCF_ONLY_AST)
            compile(source, name, 'exec')
        except SyntaxError as error:
            report['errors'].append(f'{archive}: {name}: {error}')
            continue
        guarded = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Try) and any(h.type is None or any(n in ast.dump(h.type) for n in ('ImportError', 'ModuleNotFoundError', 'Exception'))
                                                 for h in node.handlers):
                guarded.update(id(child) for statement in node.body for child in ast.walk(statement))
        def visit(body):
            for node in body:
                if isinstance(node, (ast.Import, ast.ImportFrom)) and id(node) not in guarded:
                    if isinstance(node, ast.ImportFrom) and node.level:
                        continue
                    for module in ([alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module]):
                        imports.setdefault(module.split('.')[0], []).append(name)
                if isinstance(node, (ast.If, ast.With, ast.Try)):
                    for field in ('body', 'orelse', 'finalbody'):
                        visit(getattr(node, field, []))
                    for handler in getattr(node, 'handlers', []):
                        visit(handler.body)
        visit(tree.body)
print(json.dumps(report))
'''


def clean_environment(work: Path, **extra) -> dict:
    environment = {key: value for key, value in os.environ.items() if not key.startswith(('PYTHON', 'MINA_'))}
    home = work / 'home'
    home.mkdir(parents=True, exist_ok=True)
    environment.update(HOME=str(home), USERPROFILE=str(home), MINA_DATA_DIR=str(work / 'data'), **extra)
    return environment


def run_archive(archive: Path, work: Path, *arguments, timeout=120, **environment) -> subprocess.CompletedProcess:
    """``python -I <archive>/run.py ...`` from an unrelated working directory."""
    work.mkdir(parents=True, exist_ok=True)
    return subprocess.run([PY311, '-I', str(archive / 'run.py'), *arguments], cwd=work, capture_output=True,
                          text=True, encoding='utf-8', errors='replace', timeout=timeout,
                          env=clean_environment(work, **environment))


def start_application(archive: Path, work: Path, **environment) -> tuple[subprocess.Popen, Path]:
    work.mkdir(parents=True, exist_ok=True)
    log = work / 'application.log'
    with open(log, 'wb') as stream:  # a file, not a pipe: a full pipe would block the engine
        process = subprocess.Popen([PY311, '-I', str(archive / 'run.py')], cwd=work, stdout=stream, stderr=stream,
                                   env=clean_environment(work, **environment),
                                   creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0)
    return process, log


def stop_application(process: subprocess.Popen, timeout: float) -> float:
    started = time.monotonic()
    process.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT)
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise AssertionError(f'application did not stop within {timeout}s')
    return time.monotonic() - started


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def wait_for_port(port: int, process: subprocess.Popen, seconds: float = 30) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and process.poll() is None:
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def sample_documents() -> dict[str, dict]:
    paths = [*sorted(SAMPLES.glob('*.json')), *sorted((SAMPLES / 'http-rest').glob('*.json')),
             SAMPLES / 'ai-ems-pubsub' / 'project.json']
    documents = {}
    for path in paths:
        document = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(document, dict) and document.get('tasks') and document.get('id'):
            name = path.parent.name if path.name == 'project.json' else path.stem
            documents[name] = document
    return documents


def promote_entry_tasks(document: dict) -> list[str]:
    """Make the tasks no other task calls into Starter Tasks (only when none exist)."""
    if any(task.get('kind') == 'starter' for task in document['tasks']):
        return []
    called = {str((activity.get('config') or {}).get('taskId') or '') for task in document['tasks']
              for activity in task.get('activities', []) if activity.get('type') == 'call_task'}
    promoted = [task['id'] for task in document['tasks'] if task['id'] not in called] or [document['tasks'][0]['id']]
    for task in document['tasks']:
        if task['id'] in promoted:
            task['kind'] = 'starter'
    return promoted


def config_value(document: dict, key: str):
    """Original value of a manifest secret key: a property or resources.<id>.config.<path>."""
    match = re.fullmatch(r'resources\.(.+?)\.config\.(.+)', key)
    if not match:
        for values in (document.get('properties') or {}).values():
            for item in values:
                if item.get('key') == key:
                    return item.get('value')
        return None
    resource = next((item for item in document.get('resources', []) if item.get('id') == match[1]), None)
    value = (resource or {}).get('config')
    for part in re.findall(r'[^.\[\]]+|\[\d+\]', match[2]):
        if value is None:
            return None
        value = value[int(part[1:-1])] if part.startswith('[') and isinstance(value, list) else (
            value.get(part) if isinstance(value, dict) else None)
    return value


class ExportCorpus(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix='mina export \u00fc '))
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        patcher = patch.multiple(store, DATA_DIR=cls.root / 'studio', PROJECTS_DIR=cls.root / 'studio' / 'projects',
                                 LEGACY_DB=cls.root / 'studio' / 'missing.db')
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        logs = patch.object(project_logging, 'DATA_DIR', cls.root / 'studio')
        logs.start()
        cls.addClassCleanup(logs.stop)
        os.environ['OPENAI_API_KEY'] = ''
        client = TestClient(main.app, raise_server_exceptions=False)
        cls.documents, cls.archives, cls.failures, cls.promoted, cls.manifests = {}, {}, {}, {}, {}
        cls.projects = {}
        for name, document in sample_documents().items():
            original = json.loads(json.dumps(document))
            cls.promoted[name] = promote_entry_tasks(document)
            imported = client.post('/api/projects/import', data={'overwrite': 'true'},
                                   files={'file': (f'{name}.json', json.dumps(document).encode(), 'application/json')})
            if imported.status_code != 200:
                cls.failures[name] = f'import {imported.status_code}: {imported.text[:500]}'
                continue
            project = imported.json()
            environments = list(project.get('properties') or {}) or ['local']
            active = project.get('active_environment') or environments[0]
            environments = [active] + [item for item in environments if item != active]
            response = client.get(f"/api/projects/{project['id']}/package",
                                  params={'archive': 'python-engine', 'environments': ','.join(environments)})
            if response.status_code != 200:
                cls.failures[name] = f'export {response.status_code}: {response.text[:800]}'
                continue
            filename = re.search(r'filename="([^"]+)"', response.headers.get('content-disposition', ''))
            artifact = re.sub(r'[^A-Za-z0-9_.-]+', '-', (project.get('packaging') or {}).get('artifact_name') or project['id']).strip('-')
            version = (project.get('packaging') or {}).get('version') or '1.0.0'
            if not filename or filename[1] != f'{artifact}-{version}-on-prem.pympkg':
                cls.failures[name] = f'download name {filename and filename[1]!r}'
                continue
            folder = cls.root / 'archives' / f'{name} \u00e9t\u00e9'
            with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
                cls.check_members(bundle.namelist())
                bundle.extractall(folder)
            cls.documents[name], cls.archives[name], cls.projects[name] = original, folder, project
            cls.manifests[name] = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))

    @staticmethod
    def check_members(names):
        for name in names:
            parts = name.split('/')
            if name.startswith('/') or '\\' in name or '..' in parts or ':' in name:
                raise AssertionError(f'unsafe archive member {name!r}')

    def test_every_sample_exports_through_the_studio_api(self):
        self.assertEqual(self.failures, {})
        self.assertGreaterEqual(len(self.archives), 59)
        # Sub-Task-only samples are refused unchanged, with the dialog's message.
        self.assertIn('group-operations', self.promoted)
        self.assertTrue(self.promoted['group-operations'])

    def test_archive_layout_and_no_baked_secrets(self):
        for name, folder in self.archives.items():
            with self.subTest(sample=name):
                files = {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob('*') if path.is_file()}
                for required in ('run.py', '__main__.py', 'manifest.json', 'application/main.py', 'application/project.py',
                                 'application/requirements.py', 'application/diagnostics.py', 'legal/DEPENDENCIES.json',
                                 'README.md', 'requirements.txt'):
                    self.assertIn(required, files)
                stray = [path for path in files if not (path.endswith('.py') or path in ('manifest.json', 'README.md', 'requirements.txt', 'constraints.txt', 'service.sh', 'Dockerfile', '.dockerignore') or path.startswith('legal/'))]
                self.assertEqual(stray, [])
                manifest = self.manifests[name]
                self.assertEqual((manifest['runtime'], manifest['pythonSource']['entrypoint']),
                                 ('python-async-standalone', 'application/main.py'))
                secrets = set(manifest.get('secretKeys') or [])
                for keys in (manifest.get('secretKeysByEnvironment') or {}).values():
                    secrets.update(keys)
                for key in secrets:
                    value = config_value(self.documents[name], key)
                    if isinstance(value, str) and len(value) >= 6 and '${' not in value:
                        leaked = [path for path, body in files.items() if value.encode() in body]
                        self.assertEqual(leaked, [], f'secret {key} is baked into the archive')
                requirements = files['application/requirements.py'].decode()
                for environment, keys in (manifest.get('secretKeysByEnvironment') or {}).items():
                    self.assertTrue(set(keys) <= set(self.required_secrets(folder).get(environment, [])), requirements[-400:])

    @staticmethod
    def required_secrets(folder: Path) -> dict:
        namespace: dict = {}
        exec((folder / 'application' / 'requirements.py').read_text(encoding='utf-8'), namespace)
        return namespace.get('REQUIRED_SECRETS') or {}

    def test_readme_and_requirements_txt_match_what_the_engine_checks(self):
        from app.engine_handoff import PIP_PREFIX, _canonical
        try:
            from importlib.metadata import PackageNotFoundError, version as installed_version
            from packaging.requirements import Requirement
        except ImportError:  # pragma: no cover - packaging ships with pip-based venvs
            Requirement = None
        for name, folder in self.archives.items():
            with self.subTest(sample=name):
                namespace: dict = {}
                exec((folder / 'application' / 'requirements.py').read_text(encoding='utf-8'), namespace)
                text = (folder / 'requirements.txt').read_text(encoding='utf-8')
                specs = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')]
                self.assertEqual(len(specs), len({_canonical(spec) for spec in specs}), 'duplicate package lines')
                expected = set()
                for check in namespace['CHECKS']:
                    if check['install'].startswith(PIP_PREFIX) and not check.get('any'):
                        expected.update(_canonical(spec) for spec in check['install'][len(PIP_PREFIX):].replace('"', ' ').split())
                    elif not check['install'].startswith(PIP_PREFIX):
                        self.assertIn(check['name'], text)
                self.assertEqual({_canonical(spec) for spec in specs}, expected)
                if Requirement is not None:
                    for spec in specs:
                        requirement = Requirement(spec)
                        try:
                            current = installed_version(requirement.name)
                        except PackageNotFoundError:
                            continue
                        # The parity runs above use these installed versions, so
                        # the published bounds must admit them.
                        self.assertTrue(requirement.specifier.contains(current, prereleases=True),
                                        f'{spec} excludes the tested version {current}')
                readme = (folder / 'README.md').read_text(encoding='utf-8')
                manifest = self.manifests[name]
                self.assertIn('python run.py --check', readme)
                self.assertIn('pip install -r requirements.txt', readme)
                for task in manifest.get('taskInventory') or []:
                    self.assertIn(f"`{task['id']}`", readme)
                for keys in self.required_secrets(folder).values():
                    for key in keys:
                        self.assertIn(f'`{key}`', readme)
                for path in manifest['pythonSource'].get('externalFiles') or []:
                    self.assertIn(path, readme)

    def test_sources_compile_on_python_311_and_imports_are_declared(self):
        result = subprocess.run([PY311, '-I', '-c', COMPILE_SCRIPT, *map(str, self.archives.values())],
                                capture_output=True, text=True, encoding='utf-8', timeout=300)
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        report = json.loads(result.stdout)
        self.assertEqual(report['errors'], [])
        stdlib = set(report['stdlib']) | {'__future__', 'application'}
        for name, folder in self.archives.items():
            with self.subTest(sample=name):
                namespace: dict = {}
                exec((folder / 'application' / 'requirements.py').read_text(encoding='utf-8'), namespace)
                declared = {module.split('.')[0] for check in namespace['CHECKS'] for module in check['modules']}
                undeclared = {module: sorted(set(files))[:3] for module, files in report['imports'][str(folder)].items()
                              if module not in stdlib and module not in declared}
                self.assertEqual(undeclared, {})
                dependencies = json.loads((folder / 'legal' / 'DEPENDENCIES.json').read_text(encoding='utf-8'))
                self.assertEqual({item['name'] for item in dependencies['requirements']},
                                 {module for check in namespace['CHECKS'] for module in check['modules']})

    def test_preflight_runs_isolated_from_another_directory(self):
        def check(item):
            name, folder = item
            result = run_archive(folder, self.root / 'work' / f'check {name}', '--check')
            return name, result

        with ThreadPoolExecutor(8) as pool:
            results = dict(pool.map(check, self.archives.items()))
        for name, result in results.items():
            with self.subTest(sample=name):
                self.assertIn(result.returncode, (0, 2), result.stderr[-2000:])
                report = json.loads(result.stdout)
                self.assertEqual(report['ready'], result.returncode == 0)
                self.assertNotIn('Traceback', result.stderr)
                # Python packages are installed in the 3.11 test runtime: only
                # customer files, certificates and secrets may be missing.
                kinds = {item['kind'] for item in report['failures']}
                self.assertTrue(kinds <= {'external-file', 'secret', 'executable'}, report['failures'])

    def test_command_line_errors_are_one_clear_line(self):
        folder = self.archives['scheduler-logging']
        work = self.root / 'work' / 'cli errors'
        cases = [(('--environment', 'no-such-env', '--task', 'main'), "Unknown packaged environment 'no-such-env'"),
                 (('--task', 'no-such-task'), 'Unknown task: no-such-task'),
                 (('--task', 'main', '--input', '{broken'), '--input is not valid JSON'),
                 (('--task', 'main', '--input-file', str(work / 'missing.json')), 'Cannot read --input-file')]
        for arguments, message in cases:
            with self.subTest(arguments=arguments):
                result = run_archive(folder, work, *arguments)
                self.assertEqual(result.returncode, 2, result.stderr[-2000:])
                self.assertIn(message, result.stderr)
                self.assertNotIn('Traceback', result.stderr)
        result = run_archive(folder, work, '--task', 'main', MINA_PROP_unused='1')
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        usage = run_archive(folder, work, '--help')
        self.assertEqual(usage.returncode, 0)
        # Every documented variable is read by the engine (MINA_DATA_DIR only by
        # the state modules a project links), not just named in the help text.
        sources = '\n'.join({re.sub(r"_HELP_EPILOG = '''.*?'''", '', path.read_text(encoding='utf-8'), flags=re.S)
                             for archive in self.archives.values() for path in (archive / 'application').rglob('*.py')})
        documented = sorted(set(re.findall(r'\bMINA_[A-Z_]+', usage.stdout)))
        self.assertIn('MINA_LOG_FILE', documented)
        for variable in documented:
            with self.subTest(variable=variable):
                self.assertIn(variable, sources)

    def test_offline_samples_match_a_studio_run(self):
        missing = [name for name in OFFLINE_PARITY if name not in self.archives]
        self.assertEqual(missing, [])

        def engine(name, cases, work, secrets):
            case_file = work / 'cases.json'
            case_file.write_text(json.dumps(cases), encoding='utf-8')
            result = subprocess.run([PY311, '-I', '-c', ENGINE_SCRIPT, str(self.archives[name]), str(case_file)],
                                    cwd=work, capture_output=True, text=True, encoding='utf-8', timeout=300,
                                    env=clean_environment(work, MINA_SECRET_VALUES=json.dumps(secrets)))
            if result.returncode:
                raise AssertionError(f'{name}: {result.stderr[-3000:]}')
            return loads_exact(result.stdout.strip().splitlines()[-1])

        prepared = {}
        for name in OFFLINE_PARITY:
            project = main.get_project(self.projects[name]['id'])
            skipped = parity.SAMPLE_SERVER_TASKS.get(name, set())
            cases = [(task.id, {}) for task in project.tasks if task.id not in skipped and not task.library_origin]
            manifest = self.manifests[name]
            keys = (manifest.get('secretKeysByEnvironment') or {}).get(project.active_environment, [])
            secrets = {key: config_value(self.documents[name], key) for key in keys}
            folders = {path: self.root / 'parity' / name / path for path in ('run', 'engine')}
            for folder in folders.values():
                folder.mkdir(parents=True)
            prepared[name] = (project, cases, secrets, folders)
        with ThreadPoolExecutor(6) as pool:
            exported = {name: pool.submit(engine, name, cases, folders['engine'], secrets)
                        for name, (project, cases, secrets, folders) in prepared.items()}
            for name, (project, cases, secrets, folders) in prepared.items():
                parity._extra_volatile = parity.SAMPLE_VOLATILE.get(name, set())
                parity._volatile_files = parity.SAMPLE_VOLATILE_FILES.get(name, ())
                try:
                    with parity.isolated(folders['run']):
                        async def studio():
                            runtime = parity.WorkflowRuntime()
                            results = [await parity.run_path(runtime, project, task_id, payload, folders['run'])
                                       for task_id, payload in cases]
                            await runtime.drain_background()
                            return results
                        expected = asyncio.run(studio())
                    raw = exported[name].result()
                    actual = [parity.observe(item['status'], item['output'], item['taskOutputs'], item['logs'], task_id,
                                             item['fault'], folders['engine']) for (task_id, _), item in zip(cases, raw)]
                    for (task_id, _), want, got in zip(cases, expected, actual):
                        with self.subTest(sample=name, task=task_id):
                            self.assertEqual(got, want)
                    with self.subTest(sample=name, check='side effects'):
                        engine_effects = {key: value for key, value in parity.side_effects(folders['engine']).items()
                                          if key != 'cases.json'}
                        self.assertEqual(engine_effects, parity.side_effects(folders['run']))
                finally:
                    parity._extra_volatile, parity._volatile_files = set(), ()

    def test_listener_and_timer_applications_start_and_stop(self):
        port = free_port()
        listener, listener_log = start_application(self.archives['rest-service'], self.root / 'work' / 'listener',
                                                   MINA_HTTP_PORT=str(port), MINA_HTTP_HOST='127.0.0.1')
        timer, timer_log = start_application(self.archives['scheduler-logging'], self.root / 'work' / 'timer',
                                             MINA_SHUTDOWN_GRACE_SECONDS='5')
        try:
            bound = wait_for_port(port, listener)
            self.assertTrue(bound, listener_log.read_text(encoding='utf-8', errors='replace')[-3000:])
            time.sleep(1)
            self.assertIsNone(timer.poll(), timer_log.read_text(encoding='utf-8', errors='replace')[-3000:])
            for process, log in ((listener, listener_log), (timer, timer_log)):
                elapsed = stop_application(process, 45)
                text = log.read_text(encoding='utf-8', errors='replace')
                self.assertEqual(process.returncode, 0, text[-3000:])
                self.assertLess(elapsed, 30)
                self.assertIn('Shutdown complete', text)
                self.assertNotIn('Traceback', text)
            with self.assertRaises(OSError):
                socket.create_connection(('127.0.0.1', port), timeout=1).close()
        finally:
            for process in (listener, timer):
                if process.poll() is None:
                    process.kill()
                    process.wait()


# ----------------------------------------------------------------- regressions


def small_project(*activities, transitions=None, kind='starter', **fields):
    steps = [dict(id='start', type='start', name='Start', config={}), *activities, dict(id='end', type='end', name='End', config={})]
    ids = [step['id'] for step in steps]
    return dict(id='r12', name='R12', resources=[], tasks=[dict(
        id='main', name='Main', kind=kind, groups=[], activities=steps,
        transitions=transitions or [dict(id=f'{a}-{b}', source=a, target=b) for a, b in zip(ids, ids[1:])])], **fields)


def write_archive(folder: Path, project: dict, profiles=None, required_secrets=None) -> Path:
    for name, body in engine_python_files(project, profiles or {'local': []}, required_secrets).items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
    return folder


class EngineCommandLine(unittest.TestCase):
    """Failures, exit codes, logging and shutdown of the exported engine."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='mina engine \u00fc '))
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_task_failure_is_one_line_exit_1_and_debug_adds_the_traceback(self):
        folder = write_archive(self.root / 'app', small_project(
            dict(id='boom', type='throw', name='Boom', config={'message': 'Expected R12 failure'})))
        result = run_archive(folder, self.root / 'work', '--task', 'main')
        self.assertEqual(result.returncode, 1, result.stderr[-2000:])
        self.assertIn('Python application failed: RuntimeError: Task Main failed: Expected R12 failure', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        result = run_archive(folder, self.root / 'work', '--task', 'main', MINA_LOG_LEVEL='debug')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Traceback', result.stderr)

    def test_invalid_property_override_is_a_configuration_error(self):
        folder = write_archive(self.root / 'app', small_project(),
                               {'local': [dict(key='batch.size', value=5, data_type='integer')]})
        result = run_archive(folder, self.root / 'work', '--task', 'main', MINA_SECRET_VALUES='{"batch.size": "many-private"}')
        self.assertEqual(result.returncode, 2, result.stderr[-2000:])
        self.assertIn('Invalid integer override for property batch.size', result.stderr)
        self.assertNotIn('many-private', result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_log_format_file_rotation_and_invalid_settings(self):
        folder = write_archive(self.root / 'app', small_project(
            dict(id='log', type='log', name='Log', config={'message': 'x' * 400})))
        log_file = self.root / 'logs dir' / 'engine.log'
        for _ in range(3):
            result = run_archive(folder, self.root / 'work', '--task', 'main', MINA_LOG_FORMAT='json',
                                 MINA_LOG_FILE=str(log_file), MINA_LOG_MAX_BYTES='2048', MINA_LOG_BACKUP_COUNT='2')
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        records = [json.loads(line) for line in result.stderr.splitlines() if line.strip()]
        self.assertTrue(any(record.get('kind') == 'lifecycle' for record in records), records[:3])
        self.assertTrue(all('level' in record and 'logger' in record for record in records))
        self.assertTrue(log_file.is_file())
        self.assertTrue(log_file.with_name('engine.log.1').is_file())
        self.assertFalse(log_file.with_name('engine.log.3').exists())
        result = run_archive(folder, self.root / 'work', '--task', 'main', MINA_LOG_LEVEL='verbose',
                             MINA_LOG_FORMAT='xml', MINA_ENABLED_STARTERS='not json')
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertIn("MINA_LOG_LEVEL='VERBOSE' is not DEBUG", result.stderr)
        self.assertIn("MINA_LOG_FORMAT='xml' is not text or json", result.stderr)

    def test_missing_secrets_are_named_by_preflight_and_at_startup(self):
        profiles = {'local': [dict(key='partner.token', value='', data_type='password')]}
        folder = write_archive(self.root / 'app', small_project(), profiles, {'local': ['partner.token']})
        result = run_archive(folder, self.root / 'work', '--check')
        self.assertEqual(result.returncode, 2, result.stdout)
        failures = json.loads(result.stdout)['failures']
        self.assertEqual([(item['kind'], item['name']) for item in failures], [('secret', 'partner.token')])
        result = run_archive(folder, self.root / 'work', '--check', MINA_SECRET_VALUES='{"partner.token": "s3cr3t-value"}')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn('s3cr3t-value', result.stdout)
        result = run_archive(folder, self.root / 'work', '--check', **{'MINA_PROP_partner.token': 'from-env'})
        self.assertEqual(result.returncode, 0, result.stdout)
        result = run_archive(folder, self.root / 'work', '--task', 'main')
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertIn("Secret values not supplied for environment 'local': partner.token", result.stderr)

    def test_stop_does_not_wait_for_a_worker_thread_blocked_in_io(self):
        """A job blocked in a thread (a database connect) kept the process
        alive long after the shutdown grace period: asyncio.run waited for it."""
        sleeper = dict(id='block', type='python', name='Block', config={
            'operation': 'invoke', 'function': 'run', 'timeout': 300,
            'sourceCode': 'import time\ndef run(value):\n    time.sleep(120)\n    return value\n'})
        folder = write_archive(self.root / 'app', small_project(sleeper))
        process, log = start_application(folder, self.root / 'work', MINA_SHUTDOWN_GRACE_SECONDS='1')
        try:
            # Job records are logged when the job ends, so give the job time to reach the sleep.
            time.sleep(5)
            self.assertIsNone(process.poll(), log.read_text(encoding='utf-8', errors='replace')[-2000:])
            elapsed = stop_application(process, 60)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        text = log.read_text(encoding='utf-8', errors='replace')
        self.assertLess(elapsed, 20, text[-2000:])
        self.assertEqual(process.returncode, 0, text[-2000:])
        self.assertIn('still blocked in I/O', text)


class ComposedCredentialPackaging(unittest.TestCase):
    """An Authorization header built from an earlier activity's token was
    blanked as an inline secret: the deployment package sent requests without
    credentials and the Python engine export refused the project."""

    def project(self, header):
        from app.models import Project
        return Project.model_validate(dict(id='composed', name='Composed', properties={'local': []}, tasks=[dict(
            id='main', name='Main', kind='starter', activities=[
                dict(id='start', type='start', name='Start', config={}),
                dict(id='token', type='basic', name='Token', config={'operation': 'assign', 'variable': 'token',
                                                                     'inputMappings': {'value': '"abc"'}}),
                dict(id='call', type='basic', name='Call', config={
                    'operation': 'graphql_invoke', 'url': 'http://127.0.0.1:9/graphql', 'query': '{ ping }',
                    'inputMappings': {'headers': {'Authorization': header}}}),
                dict(id='end', type='end', name='End', config={})],
            transitions=[dict(id='a', source='start', target='token'), dict(id='b', source='token', target='call'),
                         dict(id='c', source='call', target='end')])]))

    def packaged_header(self, header, archive):
        body, _name, _media, manifest = main.build_deployment_archive(self.project(header), 'on-prem', ['local'], None, archive, None)
        with zipfile.ZipFile(io.BytesIO(body)) as bundle:
            if archive == 'python-engine':
                source = '\n'.join(bundle.read(name).decode() for name in bundle.namelist() if name.startswith('application/tasks/'))
                return source, manifest
            project = json.loads(bundle.read('application/project.json'))
        return project['tasks'][0]['activities'][2]['config']['inputMappings']['headers']['Authorization'], manifest

    def test_reference_built_credentials_are_kept(self):
        header = 'concat("Bearer ", ${activities.token.output.value})'
        value, manifest = self.packaged_header(header, 'zip')
        self.assertEqual(value, header)
        self.assertEqual(manifest['secretKeys'], [])
        source, _ = self.packaged_header(header, 'python-engine')
        self.assertIn('${activities.token.output.value}', source)

    def test_literal_credentials_are_still_removed(self):
        for header in ('concat("Bearer abc.def", ${activities.token.output.value})', '"Bearer abc.def"',
                       'concat(secretvalue, ${activities.token.output.value})'):
            with self.subTest(header=header):
                value, manifest = self.packaged_header(header, 'zip')
                self.assertEqual(value, '')
                self.assertTrue(manifest['secretKeys'])


class EngineHandoffDocuments(unittest.TestCase):
    """README.md and requirements.txt shipped in every engine archive."""

    CHECKS = [
        {'name': 'Compatibility engine', 'modules': ['pydantic', 'httpx'], 'any': False,
         'install': 'python -m pip install "pydantic>=2.12,<3" "httpx==0.28.1" "lxml>=6,<7"'},
        {'name': 'HTTP transport', 'modules': ['httpx'], 'any': False, 'install': 'python -m pip install httpx'},
        {'name': 'JWT activities', 'modules': ['jwt'], 'any': False,
         'install': 'python -m pip install "PyJWT[crypto]>=2.15,<3" "cryptography>=50"'},
        {'name': 'PKCS12 stores', 'modules': ['cryptography'], 'any': False, 'install': 'python -m pip install cryptography'},
        {'name': 'Oracle driver', 'modules': ['oracledb', 'cx_Oracle'], 'any': True,
         'install': 'python -m pip install oracledb cx_Oracle'},
        {'name': 'Java Invoke toolchain', 'modules': [], 'any': False, 'executables': ['java', 'javac'],
         'install': 'Install a JDK and put java and javac on PATH.'},
    ]

    def test_requirements_are_merged_constrained_first_and_keep_extras(self):
        from app.engine_handoff import pip_requirements, requirements_txt
        specs, alternatives, manual = pip_requirements(self.CHECKS)
        self.assertEqual(specs, ['cryptography>=50', 'httpx==0.28.1', 'lxml>=6,<7', 'pydantic>=2.12,<3', 'PyJWT[crypto]>=2.15,<3'])
        self.assertEqual(alternatives, [{'name': 'Oracle driver', 'specs': ['oracledb', 'cx_Oracle']}])
        self.assertEqual([item['name'] for item in manual], ['Java Invoke toolchain'])
        text = requirements_txt(self.CHECKS, 'Orders').decode()
        self.assertIn('\nhttpx==0.28.1\n', text)
        self.assertNotIn('\nhttpx\n', text)
        self.assertIn('# oracledb', text)
        self.assertIn('Java Invoke toolchain', text)
        try:
            from packaging.requirements import Requirement
        except ImportError:  # pragma: no cover
            return
        for line in text.splitlines():
            if line and not line.startswith('#'):
                Requirement(line)

    def test_readme_names_tasks_and_secrets_but_never_values(self):
        from app.engine_handoff import readme_md
        manifest = {'applicationName': 'Orders | API', 'version': '2.1.0',
                    'pythonSource': {'defaultEnvironment': 'test', 'qualificationCommand': 'python run.py --qualify-task <task-id>'},
                    'taskInventory': [{'id': 'receive', 'name': 'Receive orders', 'kind': 'starter', 'starter': True, 'activityCount': 4},
                                      {'id': 'enrich', 'name': 'Enrich', 'kind': 'subtask', 'starter': False, 'activityCount': 2}]}
        profiles = {'test': [{'key': 'api.port', 'value': '9191', 'data_type': 'integer'},
                             {'key': 'crm.token', 'value': 'never-shown-7f3a', 'data_type': 'password'}],
                    'prod': [{'key': 'api.port', 'value': '443', 'data_type': 'integer'}]}
        readme = readme_md(manifest, self.CHECKS, ['${data.dir}/rates.csv'], profiles, {'test': ['crm.token'], 'prod': []}).decode()
        self.assertTrue(readme.startswith('# Orders | API 2.1.0'))
        for expected in ('`receive`', '`enrich`', '`crm.token`', '`api.port`', '${data.dir}/rates.csv',
                         'MINA_ENABLED_STARTERS', 'python run.py --check', 'Java Invoke toolchain', '`test`', '`prod`'):
            self.assertIn(expected, readme)
        for value in ('never-shown-7f3a', '9191', '443'):
            self.assertNotIn(value, readme)


if __name__ == '__main__':
    unittest.main()
