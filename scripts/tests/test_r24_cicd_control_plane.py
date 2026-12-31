"""CICD/scripts/operate.sh and mina_ops.py against a real, temporary Control Plane (Linux)."""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_cicd_delivery_team as fixture  # noqa: E402  (as a module, so its tests are not collected twice)

APP, ROOT = fixture.APP, fixture.ROOT


@unittest.skipUnless(fixture.LINUX, 'bash, curl and sha256sum on Linux are required')
class OperateRealControlPlane(fixture.ControlPlaneFixture):
    def operate(self, operation, options='', apps=APP, **changes):
        clean = {key: value for key, value in os.environ.items() if not key.startswith(('MINA_', 'GITHUB_'))}
        env = {**clean, 'MINA_CONTROL_PLANE_URL': self.base, 'MINA_DEPLOY_USERNAME': 'deployer', 'MINA_DEPLOY_PASSWORD': self.password,
               'MINA_ENV': 'dev', 'MINA_DEPLOY_TARGET': 'control-plane', 'MINA_OPERATION': operation, 'MINA_OPERATE_APPS': apps,
               'MINA_OPERATE_OPTIONS': options, 'MINA_DELIVERY_TEAM': 'orders', 'MINA_OPERATE_TIMEOUT': '90', 'MINA_PYTHON': sys.executable, **changes}
        result = subprocess.run(['bash', str(ROOT / 'CICD/scripts/operate.sh')], capture_output=True, text=True, timeout=240, env=env)
        output = result.stdout + result.stderr
        self.assertNotIn(self.password, output)
        return result.returncode, output

    def good(self, *args, **changes):
        code, output = self.operate(*args, **changes)
        self.assertEqual(code, 0, (args, output))
        return output

    def live(self):
        return [item for item in self.rows('orders') if item['state'] == 'RUNNING']

    def test_1_every_operation_in_the_life_of_an_application(self):
        code, output = self.deploy('1.0.0', MINA_RELEASE_COMMENT='first', MINA_RELEASE_STRATEGY='all-at-once', MINA_RELEASE_BAKE_SECONDS='0')
        self.assertEqual(code, 0, output)
        code, output = self.deploy('1.1.0', MINA_RELEASE_STRATEGY='all-at-once', MINA_RELEASE_BAKE_SECONDS='0', MINA_RELEASE_WAIT_MINUTES='4')
        self.assertEqual(code, 0, output)
        self.assertIn('RUNNING', self.good('status'))
        self.good('health')
        self.good('logs', 'lines=20')
        self.assertIn(f'{APP}:1.1.0', self.good('history'))

        before = {worker['id']: worker.get('pid') for worker in self.live()[0]['instances']}
        self.good('restart')
        self.assertNotEqual({worker['id']: worker.get('pid') for worker in self.live()[0]['instances']}, before)
        self.good('stop')
        self.assertEqual(self.live(), [])
        self.assertIn('already stopped', self.good('stop'))
        self.good('start')
        self.assertIn('already running', self.good('start'))

        self.good('rollback')
        self.assertEqual([item['packageId'] for item in self.live()], [f'{APP}:1.0.0'])
        self.assertIn('would use', self.good('deploy', 'version=1.1.0', MINA_DRY_RUN='true'))
        self.assertEqual([item['packageId'] for item in self.live()], [f'{APP}:1.0.0'])
        self.good('deploy', 'version=1.1.0 strategy=all-at-once bake_seconds=0')
        self.assertEqual([item['packageId'] for item in self.live()], [f'{APP}:1.1.0'])

        # A job that is run again while its release is still open follows that release.
        self.good('rollback')
        opened = self.call('/api/releases', {'packageId': f'{APP}:1.1.0', 'environment': 'dev', 'teamId': 'orders', 'strategy': 'all-at-once',
                                             'bakeSeconds': 20})
        code, output = self.deploy('1.1.0')
        self.assertEqual(code, 0, output)
        self.assertIn('following that release', output)
        self.assertIn(opened['id'], output)
        self.assertEqual([item['packageId'] for item in self.live()], [f'{APP}:1.1.0'])

        self.good('configure', 'restart_on_failure=true')
        self.good('redeploy')
        self.good('pause')
        self.good('resume')
        reasons = json.dumps(self.call('/api/audit?limit=200'))
        self.assertIn('from the command line', reasons)

        code, output = self.operate('undeploy')
        self.assertEqual(code, 2, output)
        self.assertEqual(len(self.live()), 1)
        self.good('undeploy', MINA_OPERATE_CONFIRM='dev')
        self.assertEqual({item['state'] for item in self.rows('orders')}, {'UNDEPLOYED'})
        self.good('delete', MINA_OPERATE_CONFIRM='dev')
        self.assertEqual(self.rows('orders'), [])

    def test_2_scopes_and_teams_are_enforced(self):
        reader = self.account('reader', 'billing', ('read',), ())
        code, output = self.deploy('1.0.0', MINA_DEPLOY_USERNAME='billing-ops', MINA_DEPLOY_PASSWORD=self.account('billing-ops', 'billing'))
        self.assertEqual(code, 0, output)
        account = {'MINA_DEPLOY_USERNAME': 'reader', 'MINA_DEPLOY_PASSWORD': reader, 'MINA_DELIVERY_TEAM': 'billing'}
        self.good('status', **account)
        code, output = self.operate('stop', **account)
        self.assertEqual(code, 3, output)
        code, output = self.operate('stop', apps='all', MINA_DELIVERY_TEAM='')  # the other team's application is not visible
        self.assertEqual(code, 2, output)
        self.assertEqual([item['state'] for item in self.rows('billing')], ['RUNNING'])
        code, output = self.operate('status', MINA_DEPLOY_PASSWORD='mina-sa_' + secrets.token_urlsafe(32))
        self.assertEqual(code, 3, output)


if __name__ == '__main__':
    unittest.main()
