"""CI/CD pipeline for exported MINA applications (review round 16).

Covers ``CICD/`` and ``backend/app/cicd_export.py``:

* the headless CLI builds the same Engine Python archive as Studio's Package
  endpoint (same members, same bytes per member) and is reproducible;
* per-environment properties, runtime and deploy settings are applied, and no
  secret value reaches the archive or any file in ``dist``;
* missing secrets, secret overrides and empty required properties fail with a
  clear message that names keys but never values;
* a CLI-built archive passes its own preflight, runs a task offline, and an
  HTTP listener archive starts, answers, satisfies the Kubernetes health probe
  and stops;
* GitHub workflow, Kustomize and environment YAML parse and follow the rules
  (least privilege, pinned actions, per-environment concurrency, approvals by
  GitHub Environment); shell scripts have LF endings and pass ``bash -n``.

Nothing here writes to backend/data or administrator/data.
"""
from __future__ import annotations

import atexit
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
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / 'backend'
CICD = ROOT / 'CICD'
SAMPLES = ROOT / 'frontend' / 'public' / 'samples'
CLI = CICD / 'scripts' / 'mina_export.py'
WINDOWS = os.name == 'nt'
_VENV311 = BACKEND / 'build' / '.venv311'
PY311 = next((str(path) for path in (_VENV311 / 'Scripts' / 'python.exe', _VENV311 / 'bin' / 'python') if path.exists()), None)
DEMO_SECRET = 'demo-only-not-for-production-partner-jwt-secret-2026'
PARTNER = 'sample-secure-partner-api'
REST = 'sample-rest-service'
TEST_SECRETS = {'partner.jwtSecret': 'test-only-jwt-signing-secret-value-0123456789',
                'partner.encryptionKey': 'REVNTy1PTkxZLU5PVC1GT1ItUFJPRFVDVElPTi0zMkI='}

_DATA = Path(tempfile.mkdtemp(prefix='mina-r16-cicd-data-'))
atexit.register(shutil.rmtree, _DATA, True)
os.environ.setdefault('MINA_DATA_DIR', str(_DATA))
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app import cicd_export  # noqa: E402

try:
    import yaml  # noqa: E402
except ImportError:  # pragma: no cover
    yaml = None


def find_bash():
    candidates = [shutil.which('bash')]
    local = Path(os.environ.get('LOCALAPPDATA', ''))
    if local.is_dir():
        candidates += sorted(map(str, local.glob('GitHubDesktop/app-*/resources/app/git/usr/bin/bash.exe')), reverse=True)
        candidates += sorted(map(str, local.glob('GitHubDesktop/app-*/resources/app/git/usr/bin/sh.exe')), reverse=True)
    candidates += [r'C:\Program Files\Git\bin\bash.exe']
    for candidate in candidates:
        if not candidate or not Path(candidate).is_file():
            continue
        if WINDOWS and (Path(candidate).parent == Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32'
                        or Path(candidate).parent.name.lower() == 'windowsapps'):
            continue  # WSL launchers (System32 or a distro's WindowsApps alias) cannot open Windows paths
        try:
            probe = subprocess.run([candidate, '-c', 'echo "$BASH_VERSION"'], capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if probe.returncode == 0 and probe.stdout.strip():
            return candidate
    return None


def cli_env(**extra):
    env = {key: value for key, value in os.environ.items() if not key.startswith('MINA_')}
    env.update({'MINA_DATA_DIR': str(_DATA), 'OPENAI_API_KEY': ''})
    env.update(extra)
    return env


def run_cli(*args, **extra):
    return subprocess.run([sys.executable, str(CLI), *map(str, args)], capture_output=True, text=True,
                          env=cli_env(**extra), timeout=600, cwd=str(ROOT))


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class CliExport(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix='mina r16 cicd '))
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        cls.dist = cls.root / 'dist'
        result = run_cli('export', '--project', SAMPLES / 'secure-partner-api.json', '--project', SAMPLES / 'rest-service.json',
                         '--output-dir', cls.dist)
        if result.returncode:
            raise AssertionError(f'export failed: {result.stdout}\n{result.stderr}')
        cls.export_output = result.stdout
        cls.releases = {item['app']: item for item in json.loads((cls.dist / 'releases.json').read_text())['releases']}

    def archive(self, app):
        release = self.releases[app]
        return self.dist / app / release['archive']

    def members(self, app):
        with zipfile.ZipFile(self.archive(app)) as bundle:
            return {name: bundle.read(name) for name in bundle.namelist()}

    # ------------------------------------------------------------------ export identity

    def test_cli_archive_matches_studio_package_endpoint(self):
        from fastapi.testclient import TestClient
        from app import main, project_logging, store
        studio = self.root / 'studio'
        with patch.multiple(store, DATA_DIR=studio, PROJECTS_DIR=studio / 'projects', LEGACY_DB=studio / 'missing.db'), \
                patch.object(project_logging, 'DATA_DIR', studio):
            client = TestClient(main.app, raise_server_exceptions=False)
            configs = cicd_export.load_environments(CICD / 'environments')
            for sample, app in (('secure-partner-api.json', PARTNER), ('rest-service.json', REST)):
                document = cicd_export.read_project_document(SAMPLES / sample)
                original = list(document.get('properties') or {})
                for config in configs:
                    cicd_export.apply_environment(document, config, original)
                imported = client.post('/api/projects/import', data={'overwrite': 'true'},
                                       files={'file': (sample, json.dumps(document).encode(), 'application/json')})
                self.assertEqual(imported.status_code, 200, imported.text[:500])
                project_id = imported.json()['id']
                response = client.get(f'/api/projects/{project_id}/package',
                                      params={'archive': 'python-engine', 'environments': 'dev,qa,pre,prod'})
                self.assertEqual(response.status_code, 200, response.text[:500])
                filename = re.search(r'filename="([^"]+)"', response.headers['content-disposition'])[1]
                self.assertEqual(filename, self.releases[app]['archive'])
                with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
                    studio_members = {name: bundle.read(name) for name in bundle.namelist()}
                cli_members = self.members(app)
                self.assertEqual(sorted(studio_members), sorted(cli_members), app)
                for name in ('run.py', '__main__.py', 'manifest.json', 'README.md', 'requirements.txt',
                             'application/main.py'):
                    self.assertIn(name, cli_members)
                differing = [name for name in cli_members if cli_members[name] != studio_members[name]]
                self.assertEqual(differing, [], f'{app}: members differ from the Studio export')

    def test_export_is_reproducible_and_checksummed(self):
        again = self.root / 'again'
        result = run_cli('export', '--project', SAMPLES / 'secure-partner-api.json', '--output-dir', again)
        self.assertEqual(result.returncode, 0, result.stderr)
        second = json.loads((again / 'releases.json').read_text())['releases'][0]
        self.assertEqual(second['sha256'], self.releases[PARTNER]['sha256'])
        self.assertEqual(cicd_export.sha256_file(self.archive(PARTNER)), self.releases[PARTNER]['sha256'])
        sums = (self.dist / 'SHA256SUMS').read_text().splitlines()
        self.assertIn(f'{self.releases[PARTNER]["sha256"]}  {PARTNER}/{self.releases[PARTNER]["archive"]}', sums)
        check = run_cli('checksum', '--dist', self.dist)
        self.assertEqual(check.returncode, 0, check.stderr)
        tampered = self.root / 'tampered'
        shutil.copytree(self.dist, tampered)
        with open(tampered / REST / self.releases[REST]['archive'], 'ab') as stream:
            stream.write(b'x')
        bad = run_cli('checksum', '--dist', tampered)
        self.assertEqual(bad.returncode, 1)
        self.assertIn('Checksum mismatch', bad.stderr)

    # ------------------------------------------------------------------ per-environment values

    def test_environment_values_profiles_and_settings_are_applied(self):
        members = self.members(PARTNER)
        manifest = json.loads(members['manifest.json'])
        self.assertEqual(manifest['environments'], ['dev', 'qa', 'pre', 'prod'])
        self.assertEqual(manifest['secretKeysByEnvironment']['prod'], ['partner.encryptionKey', 'partner.jwtSecret'])
        text = b'\n'.join(members.values())
        for host in (b'partner-api.dev.example.invalid', b'partner-api.qa.example.invalid',
                     b'partner-api.pre.example.invalid', b'partner-api.example.invalid/graphql'):
            self.assertIn(host, text)
        release = self.releases[PARTNER]
        self.assertEqual(release['profiles'], {'dev': 'dev', 'qa': 'qa', 'pre': 'pre', 'prod': 'prod'})
        self.assertEqual(release['requiredSecrets']['qa'], ['partner.encryptionKey', 'partner.jwtSecret'])
        runtime = (self.dist / PARTNER / 'runtime-prod.env').read_text()
        self.assertIn('MINA_ENVIRONMENT=prod\n', runtime)
        self.assertIn('MINA_LOG_LEVEL=WARNING\n', runtime)
        deploy = (self.dist / PARTNER / 'deploy-qa.env').read_text()
        self.assertIn('MINA_KUBERNETES_NAMESPACE=mina-qa\n', deploy)
        self.assertIn(f'MINA_ARCHIVE_SHA256={release["sha256"]}\n', deploy)
        self.assertIn('MINA_DEPLOY_TARGET=control-plane\n', deploy)
        self.assertIn("profile 'dev' created from 'local'", self.export_output)

    def test_no_secret_value_in_archive_or_dist(self):
        for path in self.dist.rglob('*'):
            if path.is_file():
                data = path.read_bytes()
                self.assertNotIn(DEMO_SECRET.encode(), data, path)
                if path.suffix == '.pympkg':
                    with zipfile.ZipFile(path) as bundle:
                        for name in bundle.namelist():
                            self.assertNotIn(DEMO_SECRET.encode(), bundle.read(name), f'{path.name}:{name}')

    def test_apply_environment_rules(self):
        base = cicd_export.read_project_document(SAMPLES / 'secure-partner-api.json')
        config = {'name': 'prod', 'profile': 'prod', 'path': 'prod.yaml', 'deploy': {'target': 'linux'}}

        def apply(**changes):
            document = json.loads(json.dumps(base))
            return document, cicd_export.apply_environment(document, {**config, **changes}, list(base['properties']))

        with self.assertRaisesRegex(cicd_export.CicdError, r"'partner.jwtSecret' is a secret property.*MINA_SECRETS_JSON"):
            apply(properties={'partner.jwtSecret': 'x'})
        with self.assertRaisesRegex(cicd_export.CicdError, r"app property 'nope.url' is not defined"):
            apply(apps={PARTNER: {'properties': {'nope.url': 'x'}}})
        with self.assertRaisesRegex(cicd_export.CicdError, r'required properties are empty.*partner.graphqlUrl'):
            apply(apps={PARTNER: {'properties': {'partner.graphqlUrl': ''}, 'required_properties': ['partner.graphqlUrl']}})
        with self.assertRaisesRegex(cicd_export.CicdError, 'require_profile'):
            apply(require_profile=True)
        with self.assertRaisesRegex(cicd_export.CicdError, "base_profile 'missing'"):
            apply(base_profile='missing')
        document, notes = apply(properties={'partner.graphqlUrl': 'https://global.example.invalid', 'unknown.key': 1},
                                apps={PARTNER: {'properties': {'partner.graphqlUrl': 'https://app.example.invalid'}}})
        rows = {row['key']: row for row in document['properties']['prod']}
        self.assertEqual(rows['partner.graphqlUrl']['value'], 'https://app.example.invalid')
        self.assertEqual(rows['partner.jwtSecret']['value'], DEMO_SECRET)  # copied; stripped by the packager
        self.assertNotIn('unknown.key', rows)
        self.assertEqual(notes, ["profile 'prod' created from 'local'"])
        self.assertEqual(len(document['properties']['local']), len(rows))

    # ------------------------------------------------------------------ secrets

    def test_missing_secret_fails_with_names_only(self):
        partial = json.dumps({'partner.encryptionKey': TEST_SECRETS['partner.encryptionKey']})
        result = run_cli('secrets', '--dist', self.dist, '--environment', 'qa', MINA_SECRETS_JSON=partial)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Missing required secrets for environment 'qa'", result.stderr)
        self.assertIn(f'{PARTNER}: partner.jwtSecret', result.stderr)
        self.assertIn('MINA_SECRETS_JSON', result.stderr)
        self.assertNotIn('partner.encryptionKey,', result.stderr)
        self.assertNotIn(TEST_SECRETS['partner.encryptionKey'], result.stderr + result.stdout)
        invalid = run_cli('secrets', '--dist', self.dist, '--environment', 'qa', MINA_SECRETS_JSON='{not json')
        self.assertEqual(invalid.returncode, 1)
        self.assertIn('not valid JSON', invalid.stderr)
        self.assertNotIn('{not json', invalid.stderr)

    def test_secrets_are_rendered_per_app(self):
        out = self.root / 'secrets-scoped'
        scoped = json.dumps({'common': {'unused.value': 'u'}, 'apps': {PARTNER: TEST_SECRETS}})
        result = run_cli('secrets', '--dist', self.dist, '--environment', 'prod', '--out-dir', out, MINA_SECRETS_JSON=scoped)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((out / f'{PARTNER}.json').read_text()), TEST_SECRETS)
        self.assertEqual(json.loads((out / f'{REST}.json').read_text()), {})
        self.assertNotIn(TEST_SECRETS['partner.jwtSecret'], result.stdout + result.stderr)

    # ------------------------------------------------------------------ run the CLI-built archive

    @unittest.skipUnless(PY311, 'backend/build/.venv311 is required to run the archive under Python 3.11')
    def test_cli_archive_preflight_and_offline_task_under_python311(self):
        secrets = self.root / 'secrets-run'
        result = run_cli('secrets', '--dist', self.dist, '--environment', 'dev', '--out-dir', secrets,
                         MINA_SECRETS_JSON=json.dumps(TEST_SECRETS))
        self.assertEqual(result.returncode, 0, result.stderr)
        missing = run_cli('verify', '--dist', self.dist, '--environment', 'dev', '--python', PY311, '--require-secrets')
        self.assertEqual(missing.returncode, 1)
        self.assertIn('secrets not supplied: partner.encryptionKey, partner.jwtSecret', missing.stderr)
        verified = run_cli('verify', '--dist', self.dist, '--environment', 'dev', '--python', PY311, '--secrets-dir', secrets,
                           '--require-secrets', '--smoke-task', f'{PARTNER}:Run-Offline-Demo')
        self.assertEqual(verified.returncode, 0, verified.stdout + verified.stderr)
        self.assertIn(f'{PARTNER} [dev/dev]: ready', verified.stdout)
        self.assertIn(f'{REST} [dev/dev]: ready', verified.stdout)
        self.assertIn(f'smoke {PARTNER}:Run-Offline-Demo [dev]: exit 0', verified.stdout)

    @unittest.skipUnless(PY311, 'backend/build/.venv311 is required to run the archive under Python 3.11')
    def test_cli_archive_listener_runs_and_passes_health_probe(self):
        folder = self.root / 'rest run'
        with zipfile.ZipFile(self.archive(REST)) as bundle:
            bundle.extractall(folder)
        port = free_port()
        env = cli_env(MINA_ENVIRONMENT='qa', MINA_HTTP_HOST='127.0.0.1', MINA_HTTP_PORT=str(port),
                      MINA_DATA_DIR=str(self.root / 'rest-state'), MINA_LOG_FORMAT='json')
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0
        log = self.root / 'rest-run.log'
        with open(log, 'wb') as stream:  # a file, not a pipe: a full pipe would block the engine
            process = subprocess.Popen([PY311, '-I', str(folder / 'run.py')], cwd=str(self.root), env=env,
                                       stdout=stream, stderr=stream, stdin=subprocess.DEVNULL, creationflags=flags)
        probe = CICD / 'kubernetes' / 'healthcheck.py'

        def health(**values):
            return subprocess.run([PY311, '-I', str(probe)], env=cli_env(**values), capture_output=True, timeout=30).returncode

        try:
            deadline = time.monotonic() + 60
            while health(MINA_CICD_HEALTH_TCP_PORT=str(port)) != 0:
                self.assertIsNone(process.poll(), 'the exported listener exited early')
                self.assertLess(time.monotonic(), deadline, 'listener did not open its port')
                time.sleep(0.5)
            request = urllib.request.Request(f'http://127.0.0.1:{port}/samples/customers', method='POST',
                                             data=json.dumps({'id': 'C-1', 'name': 'Ada'}).encode(),
                                             headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(request, timeout=30) as response:
                self.assertEqual(response.status, 202)
                body = json.loads(response.read())
            self.assertEqual(body, {'status': 'accepted', 'customer': {'id': 'C-1', 'name': 'Ada'}})
            # GET answers 405 (< 500): the probe treats the route as alive.
            self.assertEqual(health(MINA_CICD_HEALTH_URL=f'http://127.0.0.1:{port}/samples/customers'), 0)
        finally:
            if process.poll() is None:
                process.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGTERM)
                try:
                    process.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=30)
        text = log.read_text(encoding='utf-8', errors='replace')
        self.assertEqual(process.returncode, 0, text[-3000:])
        self.assertIn('Shutdown complete', text)
        self.assertRegex(text, r'POST /samples/customers HTTP/1.1\\*" 202')
        self.assertEqual(health(MINA_CICD_HEALTH_TCP_PORT=str(port)), 1)

    # ------------------------------------------------------------------ deploy scripts with the CLI output

    def test_linux_and_kubernetes_dry_runs(self):
        bash = find_bash()
        if not bash:
            self.skipTest('bash is not available')
        tools = subprocess.run([bash, '-c', 'command -v sha256sum && command -v python3'], capture_output=True, text=True)
        if tools.returncode:
            self.skipTest('sha256sum/python3 are not available to bash')
        dist = self.dist.as_posix()
        env = cli_env(MINA_DRY_RUN='true', MINA_LINUX_HOSTS='app01.dev.example.invalid,app02.dev.example.invalid')
        result = subprocess.run([bash, (CICD / 'linux' / 'deploy-linux.sh').as_posix(), dist, 'dev'],
                                capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        sha12 = self.releases[PARTNER]['sha256'][:12]
        self.assertIn(f'== {PARTNER} 1.0.0-{sha12} -> [app01.dev.example.invalid app02.dev.example.invalid] profile=dev',
                      result.stdout)


class StaticAssets(unittest.TestCase):
    def test_environment_files(self):
        configs = cicd_export.load_environments(CICD / 'environments')
        self.assertEqual([config['name'] for config in configs], ['dev', 'qa', 'pre', 'prod'])
        for config in configs:
            text = Path(config['path']).read_text(encoding='utf-8')
            self.assertNotRegex(text, r'(?i)(password|token|api.?key)\s*:\s*\S', config['path'])
            overlay = CICD / 'kubernetes' / 'overlays' / config['deploy']['kubernetes']['overlay']
            if yaml:
                kustomization = yaml.safe_load((overlay / 'kustomization.yaml').read_text())
                self.assertEqual(kustomization['namespace'], config['deploy']['kubernetes']['namespace'])
        self.assertTrue(next(c for c in configs if c['name'] == 'prod')['fail_on_empty_properties'])
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder) / 'bad.yaml'
            bad.write_text('name: bad\nruntime:\n  MINA_DB_PASSWORD: x\n', encoding='utf-8')
            with self.assertRaisesRegex(cicd_export.CicdError, 'looks like a secret'):
                cicd_export.load_environment(bad)
            bad.write_text('name: bad\ndeploy:\n  target: ftp\n', encoding='utf-8')
            with self.assertRaisesRegex(cicd_export.CicdError, 'deploy.target'):
                cicd_export.load_environment(bad)

    @unittest.skipUnless(yaml, 'PyYAML is required')
    def test_workflows(self):
        live = ROOT / '.github' / 'workflows'
        names = ('mina-apps-ci.yml', 'mina-apps-deploy.yml', 'mina-apps-deploy-environment.yml')
        for name in names:
            source = (live / name).read_bytes()
            self.assertEqual(source, (CICD / 'github-workflows' / name).read_bytes(), f'{name}: template copy drifted')
            self.assertNotIn(b'\r', source)
            document = yaml.safe_load(source)
            triggers = document.get('on', document.get(True))
            self.assertTrue(triggers, name)
            self.assertEqual(document['permissions'], {'contents': 'read'}, name)
            text = source.decode()
            for line in text.splitlines():
                if 'uses:' in line and not line.strip().startswith('uses: ./'):
                    self.assertRegex(line, r'uses: [\w.-]+/[\w.-]+@v\d+$', line)
                if '${{ secrets.' in line:
                    self.assertNotRegex(line, r'\b(echo|printf)\b', f'{name}: secret used in a shell line: {line}')
            for job in document['jobs'].values():
                if 'runs-on' in job:
                    self.assertIn('timeout-minutes', job)
        deploy = yaml.safe_load((live / 'mina-apps-deploy.yml').read_text())
        triggers = deploy.get('on', deploy.get(True))
        self.assertEqual(triggers['workflow_dispatch']['inputs']['environment']['options'], ['dev', 'qa', 'pre', 'prod'])
        self.assertEqual(triggers['push']['branches'], ['main'])
        self.assertEqual(triggers['release']['types'], ['published'])
        environments = {}
        for job_id, job in deploy['jobs'].items():
            if job_id.startswith('deploy-'):
                self.assertEqual(job['uses'], './.github/workflows/mina-apps-deploy-environment.yml')
                self.assertEqual(job['secrets'], 'inherit')
                environments[job_id] = job['with']['environment']
        self.assertEqual(environments, {'deploy-dev': 'dev', 'deploy-qa': 'qa', 'deploy-pre': 'pre', 'deploy-prod': 'prod'})
        self.assertIn('deploy-dev', deploy['jobs']['deploy-qa']['needs'])
        self.assertIn('deploy-pre', deploy['jobs']['deploy-prod']['needs'])
        self.assertEqual(deploy['jobs']['build']['permissions'], {'contents': 'read', 'actions': 'read'})
        reusable = yaml.safe_load((live / 'mina-apps-deploy-environment.yml').read_text())
        job = reusable['jobs']['deploy']
        self.assertEqual(job['environment']['name'], '${{ inputs.environment }}')
        self.assertEqual(job['concurrency'], {'group': 'mina-apps-deploy-${{ inputs.environment }}', 'cancel-in-progress': False})
        steps = ' '.join(json.dumps(step) for step in job['steps'])
        for needle in ('deploy-linux.sh', 'deploy-k8s.sh', 'deploy-control-plane.sh', 'mina_export.py secrets',
                       '--require-secrets', 'Remove credentials'):
            self.assertIn(needle, steps)

    @unittest.skipUnless(yaml, 'PyYAML is required')
    def test_kubernetes_manifests(self):
        for path in (CICD / 'kubernetes').rglob('*.yaml'):
            self.assertTrue(list(yaml.safe_load_all(path.read_text(encoding='utf-8'))), path)
        deployment = yaml.safe_load((CICD / 'kubernetes' / 'base' / 'deployment.yaml').read_text())
        spec = deployment['spec']['template']['spec']
        container = spec['containers'][0]
        for probe in ('startupProbe', 'readinessProbe', 'livenessProbe'):
            self.assertEqual(container[probe]['exec']['command'][-1], '/opt/mina-health/healthcheck.py')
        self.assertIn('limits', container['resources'])
        self.assertTrue(container['securityContext']['readOnlyRootFilesystem'])
        self.assertEqual(spec['initContainers'][0]['args'][0], '--check')
        self.assertEqual(spec['volumes'][0]['secret']['secretName'], 'mina-secrets')
        self.assertTrue(spec['securityContext']['runAsNonRoot'])
        self.assertEqual(deployment['spec']['strategy']['rollingUpdate']['maxUnavailable'], 0)
        for environment in ('dev', 'qa', 'pre', 'prod'):
            overlay = yaml.safe_load((CICD / 'kubernetes' / 'overlays' / environment / 'kustomization.yaml').read_text())
            self.assertEqual(overlay['resources'], ['../../base'])
            patch_ops = yaml.safe_load((CICD / 'kubernetes' / 'overlays' / environment / 'resources.yaml').read_text())
            self.assertEqual(patch_ops[0]['path'], '/spec/template/spec/containers/0/resources')
        dockerfile = (CICD / 'kubernetes' / 'Dockerfile').read_text()
        self.assertIn('requirements.txt', dockerfile)
        self.assertIn('USER 10001', dockerfile)
        self.assertNotIn('\r', dockerfile)
        kubectl = shutil.which('kubectl')
        if kubectl:
            for environment in ('dev', 'qa', 'pre', 'prod'):
                rendered = subprocess.run([kubectl, 'kustomize', str(CICD / 'kubernetes' / 'overlays' / environment)],
                                          capture_output=True, text=True, timeout=60)
                self.assertEqual(rendered.returncode, 0, rendered.stderr)

    def test_shell_scripts(self):
        scripts = sorted(CICD.rglob('*.sh'))
        self.assertGreaterEqual(len(scripts), 7)
        for script in scripts + [CICD / 'linux' / 'mina-app@.service']:
            data = script.read_bytes()
            self.assertNotIn(b'\r', data, f'{script.name} must use LF line endings')
        for script in scripts:
            self.assertTrue(script.read_text().startswith('#!/usr/bin/env bash\n'), script.name)
            self.assertIn('set -Eeuo pipefail', script.read_text(), script.name)
        control_plane = (CICD / 'control-plane' / 'deploy-control-plane.sh').read_text()
        for needle in ('/api/packages', '/api/releases', 'waitSeconds=120', 'ci.exitCode', 'ci.done', '/api/releases/plan',
                       'idempotencyKey', '423'):
            self.assertIn(needle, control_plane)
        attributes = (ROOT / '.gitattributes').read_text() + (CICD / '.gitattributes').read_text()
        self.assertIn('*.sh text eol=lf', attributes)
        bash = find_bash()
        if not bash:
            self.skipTest('bash is not available for syntax checks')
        for script in scripts:
            result = subprocess.run([bash, '-n', script.as_posix()], capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, f'{script.name}: {result.stderr}')

    @unittest.skipUnless(PY311, 'backend/build/.venv311 is required')
    def test_python311_compile(self):
        for path in (BACKEND / 'app' / 'cicd_export.py', CLI, CICD / 'kubernetes' / 'healthcheck.py'):
            source = 'import sys; compile(open(sys.argv[1], encoding="utf-8").read(), sys.argv[1], "exec")'
            result = subprocess.run([PY311, '-c', source, str(path)], capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, f'{path.name}: {result.stderr}')


if __name__ == '__main__':
    unittest.main()
