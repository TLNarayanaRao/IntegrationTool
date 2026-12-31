"""Git Actions -> Control Plane: username/password sign-in and delivery team spaces.

Starts a real, temporary Control Plane on a loopback port and runs the pipeline's own
``CICD/control-plane/deploy-control-plane.sh`` against it. Needs Linux (bash, curl,
sha256sum) and the backend requirements. The YAML checks below run everywhere.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))

from app import cicd_export  # noqa: E402

try:
    import yaml  # noqa: E402
except ImportError:  # pragma: no cover
    yaml = None

APP = 'sample-rest-service'
SCRIPT = ROOT / 'CICD' / 'control-plane' / 'deploy-control-plane.sh'
LINUX = os.name == 'posix' and all(map(shutil.which, ('bash', 'curl', 'sha256sum', 'python3')))


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class EnvironmentFiles(unittest.TestCase):
    def test_every_environment_deploys_to_a_delivery_team_space(self):
        for config in cicd_export.load_environments(ROOT / 'CICD' / 'environments'):
            self.assertEqual(config['deploy']['target'], 'control-plane', config['name'])
            self.assertLessEqual({'delivery_team', 'data_plane', 'namespace'}, set(config['deploy']['control_plane']))

    def test_an_app_can_name_its_own_space(self):
        config = {'name': 'dev', 'profile': 'dev', 'deploy': {'target': 'control-plane', 'control_plane': {'delivery_team': 'shared'}}}
        release = {key: 'x' for key in ('app', 'k8sName', 'version', 'archive', 'sha256')}
        text = cicd_export.deploy_env(config, {'delivery_team': 'orders', 'data_plane': 'linux-1', 'namespace': 'orders'}, release)
        for line in ('MINA_CONTROL_PLANE_DELIVERY_TEAM=shared', 'MINA_APP_DELIVERY_TEAM=orders', 'MINA_APP_DATA_PLANE=linux-1',
                     'MINA_APP_NAMESPACE=orders'):
            self.assertIn(line + '\n', text)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'dev.yaml'
            path.write_text('name: dev\ndeploy:\n  target: control-plane\n  control_plane:\n    delivery_team: "a b"\n', encoding='utf-8')
            with self.assertRaisesRegex(cicd_export.CicdError, 'delivery_team'):
                cicd_export.load_environment(path)

    @unittest.skipUnless(yaml, 'PyYAML is required')
    def test_workflows_pass_the_team_and_the_credentials(self):
        for folder in ('.github/workflows', 'CICD/github-workflows'):
            deploy = yaml.safe_load((ROOT / folder / 'mina-apps-deploy.yml').read_text(encoding='utf-8'))
            self.assertIn('delivery_team', deploy[True]['workflow_dispatch']['inputs'])
            for name in ('dev', 'qa', 'pre', 'prod'):
                self.assertEqual(deploy['jobs'][f'deploy-{name}']['with']['delivery_team'], "${{ inputs.delivery_team || '' }}")
            reusable = yaml.safe_load((ROOT / folder / 'mina-apps-deploy-environment.yml').read_text(encoding='utf-8'))
            env = next(step['env'] for step in reusable['jobs']['deploy']['steps'] if 'MINA_DEPLOY_PASSWORD' in (step.get('env') or {}))
            self.assertEqual(env['MINA_DEPLOY_PASSWORD'], '${{ secrets.MINA_DEPLOY_PASSWORD }}')
            self.assertEqual(env['MINA_DELIVERY_TEAM'], '${{ inputs.delivery_team }}')


class ControlPlaneFixture(unittest.TestCase):
    """A real, temporary Control Plane with two delivery teams (no tests of its own)."""

    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix='mina-team-deploy-'))
        cls.addClassCleanup(shutil.rmtree, cls.work, True)
        cls.key, cls.port = secrets.token_urlsafe(32), free_port()
        cls.base = f'http://127.0.0.1:{cls.port}'
        worker = ROOT / 'backend' / 'run_deployment.py'
        environment = {**{key: value for key, value in os.environ.items() if not key.startswith('MINA_')},
                       'PYTHONPATH': os.pathsep.join([str(ROOT), str(ROOT / 'backend')]),
                       'MINA_ADMIN_DATA_DIR': str(cls.work / 'control-plane'), 'MINA_DATA_DIR': str(cls.work / 'runtime'),
                       'MINA_ADMIN_API_KEY': cls.key, 'MINA_ADMIN_SECRET_KEY': secrets.token_urlsafe(32),
                       'MINA_HTTP_PORT': str(free_port()), 'MINA_ADMIN_ALLOW_DELIVERY_TEAMS_ON_LOCALHOST': '1',
                       'MINA_ADMIN_RUNTIME_COMMAND': f'"{sys.executable}" "{worker}" --application "{{application}}" --environment "{{environment}}"'}
        cls.log = (cls.work / 'control-plane.log').open('wb')
        cls.addClassCleanup(cls.log.close)
        cls.server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'administrator.app.main:app', '--host', '127.0.0.1',
                                       '--port', str(cls.port)], cwd=ROOT, env=environment, stdout=cls.log, stderr=subprocess.STDOUT)
        cls.addClassCleanup(cls.stop_server)
        deadline = time.monotonic() + 60
        while True:
            try:
                cls.call('/api/deployments')
                break
            except (urllib.error.URLError, ConnectionError):
                if cls.server.poll() is not None or time.monotonic() > deadline:
                    raise AssertionError((cls.work / 'control-plane.log').read_text(errors='replace')[-3000:])
                time.sleep(.3)
        # Every delivery team has a namespace of its own.
        cls.call('/api/data-planes/localhost', {'name': 'Control Plane machine', 'type': 'on-premises',
                                                'namespaces': ['default', 'orders', 'billing']}, 'PUT')
        for name in ('orders', 'billing'):
            cls.call('/api/capabilities', {'name': 'Integration Runtime', 'dataPlaneId': 'localhost', 'namespace': name})
            cls.call('/api/teams', {'id': name, 'name': name.title(), 'namespaceScopes': [{'dataPlaneId': 'localhost', 'namespace': name}]})
        cls.password = cls.account('deployer', 'orders')
        for version in ('1.0.0', '1.1.0'):
            cls.export(version)

    @classmethod
    def stop_server(cls):
        try:
            for item in cls.call('/api/deployments'):
                if item.get('state') == 'RUNNING':
                    cls.call(f'/api/deployments/{item["id"]}/stop', {})
        except (urllib.error.URLError, ConnectionError):
            pass
        cls.server.terminate()
        cls.server.wait(timeout=20)

    @classmethod
    def call(cls, path, payload=None, method=None):
        request = urllib.request.Request(cls.base + path, method=method, headers={'X-Admin-Key': cls.key, 'Content-Type': 'application/json'},
                                         data=None if payload is None else json.dumps(payload).encode())
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as error:
            raise AssertionError(f'{path}: {error.code} {error.read().decode()[:500]}') from error

    @classmethod
    def account(cls, username, team, scopes=('read', 'deploy', 'operate', 'secrets'), dev=('deploy', 'operate', 'secrets')):
        return cls.call('/api/governance/service-accounts', {
            'name': username, 'username': username, 'teamId': team, 'scopes': list(scopes),
            'environmentScopes': {'dev': list(dev)}})['token']

    @classmethod
    def export(cls, version):
        result = subprocess.run([sys.executable, str(ROOT / 'CICD/scripts/mina_export.py'), 'export', '--project',
                                 str(ROOT / 'frontend/public/samples/rest-service.json'), '--version', version,
                                 '--output-dir', str(cls.work / version)], capture_output=True, text=True, cwd=ROOT, timeout=300,
                                env={**os.environ, 'MINA_DATA_DIR': str(cls.work / 'studio')})
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)

    def deploy(self, version='1.0.0', environment='dev', **changes):
        clean = {key: value for key, value in os.environ.items() if not key.startswith('MINA_')}
        env = {**clean, 'MINA_CONTROL_PLANE_URL': self.base, 'MINA_DEPLOY_USERNAME': 'deployer', 'MINA_DEPLOY_PASSWORD': self.password,
               'GITHUB_RUN_ID': secrets.token_hex(4), **changes}
        result = subprocess.run(['bash', str(SCRIPT), str(self.work / version), environment], capture_output=True, text=True,
                                timeout=300, env={key: value for key, value in env.items() if value is not None})
        output = result.stdout + result.stderr
        self.assertNotIn(self.password, output)
        return result.returncode, output

    def rows(self, team):
        return [item for item in self.call('/api/deployments') if item.get('teamId') == team]


@unittest.skipUnless(LINUX, 'bash, curl and sha256sum on Linux are required')
class DeployToTeamSpace(ControlPlaneFixture):
    def test_1_first_deployment_then_upgrade_in_the_team_space(self):
        code, output = self.deploy()
        self.assertEqual(code, 0, output)
        self.assertIn('delivery team orders', output)
        self.assertIn('first deployment in localhost/orders', output)
        self.assertEqual([(item['environment'], item['namespace'], item['state']) for item in self.rows('orders')], [('dev', 'orders', 'RUNNING')])
        code, output = self.deploy('1.1.0', MINA_DELIVERY_TEAM='orders')
        self.assertEqual(code, 0, output)
        running = [item for item in self.rows('orders') if item['state'] == 'RUNNING']
        self.assertEqual([item['packageId'] for item in running], [f'{APP}:1.1.0'], output)
        self.assertEqual(self.rows('billing'), [])

    def test_2_wrong_credentials_teams_and_environments_are_refused(self):
        for changes, message in (
                ({'MINA_DEPLOY_PASSWORD': 'mina-sa_' + 'x' * 43}, 'refused the username or password'),
                ({'MINA_DEPLOY_USERNAME': 'someone-else'}, 'refused the username or password'),
                ({'MINA_DEPLOY_PASSWORD': 'an-ordinary-password'}, 'must be the token'),
                ({'MINA_DEPLOY_USERNAME': None}, 'set MINA_DEPLOY_USERNAME'),
                ({'MINA_DEPLOY_USERNAME': None, 'MINA_DEPLOY_PASSWORD': None}, 'MINA_DEPLOY_USERNAME and MINA_DEPLOY_PASSWORD'),
                ({'MINA_DELIVERY_TEAM': 'billing'}, 'cannot deploy for delivery team billing'),
                ({'MINA_NAMESPACE': 'elsewhere'}, 'has no space */elsewhere; it can use: localhost/orders'),
                ({'MINA_CONTROL_PLANE_URL': 'http://control.example'}, 'https://')):
            code, output = self.deploy(**changes)
            self.assertNotEqual(code, 0, output)
            self.assertIn(message, output)
        before = len(self.call('/api/deployments'))
        code, output = self.deploy(environment='qa')  # this account may deploy to dev only
        self.assertNotEqual(code, 0, output)
        self.assertEqual(len(self.call('/api/deployments')), before)

    def test_3_plan_changes_nothing(self):
        password = self.account('billing-bot', 'billing')
        code, output = self.deploy(MINA_DEPLOY_USERNAME='billing-bot', MINA_DEPLOY_PASSWORD=password, MINA_RELEASE_PLAN_ONLY='true')
        self.assertEqual(code, 0, output)
        self.assertIn('plan: mode=create problems=[]', output)
        self.assertEqual(self.rows('billing'), [])

    def test_4_the_older_deploy_mode_uses_the_same_sign_in(self):
        password = self.account('legacy-bot', 'billing')
        code, output = self.deploy('1.1.0', MINA_DEPLOY_USERNAME='legacy-bot', MINA_DEPLOY_PASSWORD=password, MINA_CONTROL_PLANE_MODE_OVERRIDE='deploy',
                                   MINA_HEALTH_ATTEMPTS='6', MINA_START_AFTER_DEPLOY='true')
        self.assertIn('Delivery team: billing', output)
        self.assertEqual(len(self.rows('billing')), 1, output)

    def test_5_a_key_without_a_username_still_works(self):
        code, output = self.deploy('1.1.0', MINA_DEPLOY_USERNAME=None, MINA_DEPLOY_PASSWORD=None, MINA_CONTROL_PLANE_KEY=self.password)
        self.assertEqual(code, 0, output)
        self.assertIn('mode=noop', output)


if __name__ == '__main__':
    unittest.main()
