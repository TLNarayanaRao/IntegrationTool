import io
import json
import tarfile
import unittest
import warnings
import zipfile
from unittest.mock import patch

from starlette.datastructures import UploadFile
from starlette.requests import Request
from administrator.app import main


def request(host='127.0.0.1', headers=None):
    values = {'host': 'localhost:9080', **(headers or {})}
    return Request({'type': 'http', 'method': 'GET', 'path': '/api/session', 'scheme': 'http',
                    'server': ('localhost', 9080), 'client': (host, 50000), 'query_string': b'',
                    'headers': [(key.encode(), value.encode()) for key, value in values.items()]})


class SecurityHardeningTests(unittest.TestCase):
    def test_local_owner_requires_explicit_opt_in(self):
        with patch.object(main, 'API_KEY', ''), patch.object(main, 'ALLOW_LOCAL_OWNER', False):
            self.assertIsNone(main.resolve_identity(request()))
            self.assertIsNone(main.resolve_identity(request('::1')))

    def test_credential_free_owner_requires_direct_local_same_origin_access(self):
        with patch.object(main, 'API_KEY', ''), patch.object(main, 'ALLOW_LOCAL_OWNER', True):
            self.assertIsNotNone(main.resolve_identity(request()))
            self.assertIsNotNone(main.resolve_identity(request('::1', {'origin': 'http://localhost:9080'})))
            for value in (request('10.0.0.5'), request(headers={'origin': 'https://attacker.example'}),
                          request(headers={'origin': 'null'}), request(headers={'origin': 'http://[invalid'}),
                          request(headers={'host': 'attacker.example', 'origin': 'http://attacker.example'}),
                          request(headers={'sec-fetch-site': 'cross-site'}), request(headers={'x-forwarded-for': '127.0.0.1'})):
                with self.subTest(headers=dict(value.headers)):
                    self.assertIsNone(main.resolve_identity(value))
        with patch.object(main, 'API_KEY', 'owner-key'), patch.object(main, 'ALLOW_LOCAL_OWNER', True):
            self.assertIsNotNone(main.resolve_identity(request('10.0.0.5', {'x-admin-key': 'owner-key'})))
            self.assertIsNone(main.resolve_identity(request()))

    def test_invalid_token_expiry_fails_closed(self):
        token = {'tokenHash': main.token_hash('token'), 'status': 'ACTIVE', 'expiresAt': '2027-01-01', 'teamId': 'delivery'}
        with patch.object(main, 'API_KEY', 'owner-key'), patch.object(main, 'read_json', return_value=[token]):
            self.assertIsNone(main.resolve_identity(request(headers={'x-control-plane-key': 'token'})))
        for timestamp in ('2027-01-01', 'invalid'):
            with self.assertRaises(ValueError): main.token_expiry(timestamp)
        self.assertIsNotNone(main.token_expiry('2027-01-01T00:00:00Z').tzinfo)

    def test_invalid_expiry_is_a_validation_error_when_issuing_token(self):
        with patch.object(main, 'require_technology'), patch.object(main, 'team_record', return_value={}):
            with self.assertRaises(main.HTTPException) as error:
                main.issue_team_token('delivery', main.TeamTokenRequest(expiresAt='2027-01-01'), request())
            self.assertEqual(error.exception.status_code, 400)

    def test_portable_package_paths_reject_devices_streams_and_ambiguous_names(self):
        self.assertEqual(main.checked_name('application/core.py'), 'application/core.py')
        for name in ('../escape.py', '.', 'CON', 'application/NUL.py', 'application/core.py:payload', 'application/space ', 'application/trailing.', 'application/a\x00.py'):
            with self.subTest(name=name), self.assertRaises(ValueError): main.checked_name(name)

    def test_duplicate_and_symbolic_link_zip_entries_are_rejected(self):
        for names in (('manifest.json', 'manifest.json'), ('manifest.json', 'MANIFEST.JSON')):
            output = io.BytesIO()
            with warnings.catch_warnings(), zipfile.ZipFile(output, 'w') as archive:
                warnings.simplefilter('ignore')
                for name in names: archive.writestr(name, '{}')
            with self.assertRaisesRegex(ValueError, 'Duplicate'): main.inspect_archive(output.getvalue())
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w') as archive:
            link = zipfile.ZipInfo('application/link')
            link.external_attr = (0o120777 << 16)
            archive.writestr(link, '../outside')
        with self.assertRaisesRegex(ValueError, 'symbolic link'): main.inspect_archive(output.getvalue())

    def test_duplicate_tar_paths_and_upload_size_are_rejected(self):
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode='w:gz') as archive:
            for _ in range(2):
                info = tarfile.TarInfo('manifest.json'); info.size = 2
                archive.addfile(info, io.BytesIO(b'{}'))
        with self.assertRaisesRegex(ValueError, 'Duplicate'): main.inspect_archive(output.getvalue())
        with patch.object(main, 'MAX_PACKAGE_BYTES', 4), self.assertRaisesRegex(ValueError, 'upload limit'):
            main.inspect_archive(b'12345')
        with patch.object(main, 'MAX_MEMBERS', 1), self.assertRaisesRegex(ValueError, 'too many files'):
            main.inspect_archive(output.getvalue())

    def test_existing_deployment_requires_current_team_assignment_for_move_restore_and_start(self):
        deployment = {'id': 'example', 'teamId': 'delivery', 'state': 'STOPPED', 'namespace': 'orders',
                      'dataPlaneId': 'qa', 'machine': 'qa', 'environment': 'test', 'desiredInstances': 1}
        plane = {'id': 'qa', 'namespaces': ['orders'], 'capacity': 10}
        with (patch.object(main, 'read_json', return_value=[deployment]),
              patch.object(main, 'identity', return_value={'name': 'developer'}),
              patch.object(main, 'require_application_manager'),
              patch.object(main, 'require_application_write'),
              patch.object(main, 'data_plane_inventory', return_value=[plane]),
              patch.object(main, 'team_can_use_namespace', return_value=False) as assigned,
              patch.object(main, 'write_json') as write):
            for action in (
                lambda: main.move_deployment('example', {'dataPlaneId': 'qa'}, request()),
                lambda: main.apply_deployment_restore('example', request(), {'namespace': 'orders'}, 'backup.zip'),
                lambda: main.lifecycle('example', 'start', request()),
            ):
                with self.assertRaises(main.HTTPException) as failure:
                    action()
                self.assertEqual(failure.exception.status_code, 403)
            assigned.assert_called_with('delivery', 'qa', 'orders')
            write.assert_not_called()

    def test_deployment_backup_state_is_bounded_and_must_be_an_object(self):
        def backup(state):
            output = io.BytesIO()
            with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
                archive.writestr('deployment-state.json', json.dumps(state))
            return UploadFile(output, filename='test.zip')

        self.assertEqual(main.read_backup_state(backup({'environment': 'test'})), {'environment': 'test'})
        for state, status in (([], 400), ({'description': 'a' * (1024 * 1024)}, 413)):
            with self.subTest(status=status), self.assertRaises(main.HTTPException) as failure:
                main.read_backup_state(backup(state))
            self.assertEqual(failure.exception.status_code, status)

    def test_restore_updates_capability_for_the_authorized_target(self):
        deployment = {'id': 'example', 'packageId': 'pkg', 'teamId': 'delivery', 'state': 'STOPPED',
                      'namespace': 'old', 'machine': 'previous', 'environment': 'test', 'desiredInstances': 1}
        plane = {'id': 'qa', 'namespaces': ['orders'], 'capacity': 10}
        capability = {'id': 'orders-runtime', 'dataPlaneId': 'qa', 'namespace': 'orders', 'type': 'integration-runtime'}
        package = {'packageId': 'pkg', 'teamId': 'delivery', 'environments': ['test']}
        with (patch.object(main, 'read_json', side_effect=lambda path, _default:
                           [deployment] if path == main.DEPLOYMENTS_FILE else [capability]),
              patch.object(main, 'identity', return_value={'name': 'developer'}),
              patch.object(main, 'require_application_write'),
              patch.object(main, 'data_plane_inventory', return_value=[plane]),
              patch.object(main, 'team_can_use_namespace', return_value=True),
              patch.object(main, 'package_inventory', return_value=[package]),
              patch.object(main, 'deployment_secret_values', return_value={}),
              patch.object(main, 'write_json') as write,
              patch.object(main, 'record_revision'), patch.object(main, 'audit')):
            restored = main.apply_deployment_restore('example', request(),
                                                     {'dataPlaneId': 'qa', 'namespace': 'orders', 'desiredInstances': 2},
                                                     'backup.zip')
        self.assertEqual((restored['dataPlaneId'], restored['machine'], restored['capabilityId']),
                         ('qa', 'qa', 'orders-runtime'))
        self.assertEqual((restored['state'], restored['desiredInstances']), ('DEPLOYED', 2))
        write.assert_called_once_with(main.DEPLOYMENTS_FILE, [restored])

    def test_reverting_to_an_earlier_package_requests_a_rolling_redeploy(self):
        deployment = {'id': 'example', 'packageId': 'current', 'state': 'RUNNING', 'dataPlaneId': 'localhost'}
        revision = {'assetType': 'deployment', 'assetId': 'example', 'revision': 1,
                    'snapshot': {'packageId': 'previous', 'environment': 'qa', 'instances': 2}}
        with (patch.object(main, 'read_json', side_effect=[[deployment], [revision]]),
              patch.object(main, 'require_application_manager'),
              patch.object(main, 'rolling_revert_applicable', return_value=True),
              patch.object(main, 'require_application_write')):
            config = main.apply_deployment_revert('example', {'revision': 1}, request())
        # A healthy running local deployment is handed to
        # rolling_deployment_configuration (worker swap outside STATE_LOCK).
        self.assertIsInstance(config, main.DeploymentConfigurationRequest)
        self.assertEqual(config.packageId, 'previous')
        self.assertTrue(config.rolling)
        self.assertTrue(config.redeploy)
        stopped = {'id': 'example', 'packageId': 'current', 'state': 'STOPPED', 'dataPlaneId': 'remote'}
        with (patch.object(main, 'read_json', side_effect=[[stopped], [revision]]),
              patch.object(main, 'require_application_manager'),
              patch.object(main, 'require_application_write')):
            config = main.apply_deployment_revert('example', {'revision': 1}, request())
        # Otherwise the version is replaced without a rolling swap.
        self.assertFalse(config.rolling)
        self.assertFalse(config.redeploy)

    def test_recovery_cannot_start_a_worker_after_namespace_access_is_revoked(self):
        worker = {'id': 'worker', 'deploymentId': 'example', 'state': 'RUNNING', 'ordinal': 1}
        deployment = {'id': 'example', 'teamId': 'delivery', 'state': 'RUNNING', 'machine': 'localhost',
                      'namespace': 'orders', 'restartOnFailure': True, 'instances': [worker]}
        with (patch.object(main, 'read_json', return_value=[deployment]),
              patch.object(main, 'instance_running', return_value=False),
              patch.object(main, 'team_can_use_namespace', return_value=False) as allowed,
              patch.object(main, 'start_instance') as start,
              patch.object(main, 'write_json')):
            main.reconcile_instances()
        allowed.assert_called_once_with('delivery', 'localhost', 'orders')
        start.assert_not_called()
        self.assertEqual(deployment['state'], 'FAILED')
