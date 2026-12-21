"""Regression checks for CICD/linux/mina-app-install.sh recovery paths.

Found by the Linux end-to-end run (December 2026):
- a release that crash-looped left mina-app@<app> at its systemd start limit, so the next
  deploy within StartLimitIntervalSec was refused ("Start request repeated too quickly");
- under ``set -e`` that refused ``systemctl restart`` ended the installer before rollback,
  leaving ``current`` on the new release with the service down;
- a failed first release stayed ``current`` and became the next deploy's rollback target.

The installer needs root and systemd, so the behaviour is verified on a Linux host; these
tests pin the structure that makes it work.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / 'CICD' / 'linux' / 'mina-app-install.sh'


def function_body(source: str, name: str) -> str:
    match = re.search(rf'^{name}\(\) \{{.*?^\}}', source, re.S | re.M)
    if not match:
        raise AssertionError(f'{name}() not found in {INSTALLER.name}')
    return match.group(0)


class InstallerRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = INSTALLER.read_text(encoding='utf-8')

    def test_activate_clears_the_start_limit_before_restarting(self):
        body = function_body(self.source, 'activate')
        self.assertIn('systemctl reset-failed "$UNIT"', body)
        self.assertLess(body.index('reset-failed'), body.index('systemctl restart'))

    def test_activate_reports_failure_instead_of_exiting(self):
        body = function_body(self.source, 'activate')
        for command in ('systemctl daemon-reload', 'systemctl enable --quiet "$UNIT"', 'systemctl restart "$UNIT"'):
            line = next(line for line in body.splitlines() if command in line)
            self.assertRegex(line, r'\|\| (return|true)', f'{command} must not end the installer under set -e')

    def test_install_rolls_back_when_the_restart_is_refused(self):
        body = function_body(self.source, 'do_install')
        self.assertIn('if activate "$RELEASE_ID" && service_healthy; then', body)
        self.assertNotRegex(body, r'^\s*activate "\$RELEASE_ID"\s*$', 'a bare activate call skips rollback on failure')

    def test_failed_first_release_is_not_kept_as_current(self):
        body = function_body(self.source, 'deactivate')
        self.assertIn('rm -f -- "$APP_ROOT/current" "$APP_CONFIG/current"', body)
        self.assertIn('deactivate', function_body(self.source, 'do_install'))


class UndeployTests(unittest.TestCase):
    """The Linux target had no undeploy: the end-to-end run had to stop the unit by hand."""

    @classmethod
    def setUpClass(cls):
        cls.source = INSTALLER.read_text(encoding='utf-8')
        cls.remove = function_body(cls.source, 'do_remove')

    def test_remove_is_a_documented_action(self):
        self.assertIn('remove) do_remove ;;', self.source)
        self.assertIn('mina-app-install remove   --app APP [--purge-data]', self.source)
        self.assertIn('--purge-data) PURGE_DATA=true; shift ;;', self.source)

    def test_nothing_is_deleted_while_the_service_still_runs(self):
        stop = self.remove.index('systemctl disable --now')
        check = self.remove.index('if systemctl is-active --quiet "$UNIT"; then die')
        first_delete = self.remove.index('rm -rf')
        self.assertLess(stop, check)
        self.assertLess(check, first_delete)
        self.assertIn('nothing was removed" 5', self.remove)

    def test_secrets_go_and_data_stays_unless_purged(self):
        self.assertIn('rm -rf -- "${APP_CONFIG:?}"', self.remove)
        self.assertIn('rm -rf -- "${APP_ROOT:?}/releases" "$APP_ROOT/current" "$APP_ROOT/previous"', self.remove)
        purge = self.remove.index('if [[ "$PURGE_DATA" == true ]]; then\n    rm -rf')
        self.assertIn('"${STATE_ROOT:?}/$APP"', self.remove[purge:])
        self.assertIn('record remove', self.remove)

    def test_removing_twice_is_a_no_op(self):
        self.assertIn('is not installed; nothing to remove', self.remove)

    def test_runner_script_and_workflow(self):
        script = (INSTALLER.parent / 'undeploy-linux.sh').read_text(encoding='utf-8')
        self.assertIn('mina-app-install remove --app "$APP"', script)
        self.assertIn('StrictHostKeyChecking=yes', script)
        workflow = (ROOT / '.github' / 'workflows' / 'mina-apps-undeploy.yml').read_text(encoding='utf-8')
        for needle in ('workflow_dispatch', 'CICD/linux/undeploy-linux.sh', 'group: mina-apps-deploy-${{ inputs.environment }}',
                       'confirm must be', 'name: ${{ inputs.environment }}', 'Remove credentials from the runner'):
            self.assertIn(needle, workflow)
        self.assertNotIn('push:', workflow, 'undeploy must only run when started by hand')


if __name__ == '__main__':
    unittest.main()
