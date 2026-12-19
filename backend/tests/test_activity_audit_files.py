"""Regression tests from the File / FTP / SFTP activity audit."""
import importlib.util
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.file_operations import file_activity, file_poll_events
from app.transfer import _ImplicitFTP, _SessionReuseFTP, transfer


def _case_insensitive(folder: Path) -> bool:
    probe = folder / 'case-probe'
    probe.write_text('x')
    try:
        return (folder / 'CASE-PROBE').exists()
    finally:
        probe.unlink()


class FileListAndPollAuditTests(unittest.TestCase):
    def test_list_accepts_wildcard_in_directory_path(self):
        # The List Input field is "Directory / wildcard"; C:\in\*.csv used to return nothing.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('a.csv', 'b.csv', 'c.txt'):
                (root / name).write_text(name)
            result = file_activity('list', {'path': str(root / '*.csv')}, None)
            self.assertEqual([item['fileName'] for item in result['files']], ['a.csv', 'b.csv'])
            # The configured pattern still applies to the wildcard path.
            result = file_activity('list', {'path': str(root / '*.csv'), 'pattern': 'a*'}, None)
            self.assertEqual([item['fileName'] for item in result['files']], ['a.csv'])
            poll = file_activity('poll', {'path': str(root / '*.txt')}, None)
            self.assertEqual([item['fileName'] for item in poll['files']], ['c.txt'])

    def test_poll_of_unavailable_directory_does_not_redeliver_files(self):
        with tempfile.TemporaryDirectory() as folder:
            inbox = Path(folder) / 'inbox'
            inbox.mkdir()
            (inbox / 'order.xml').write_text('<order/>')
            options = {'path': str(inbox), 'eventType': 'Any'}
            _, snapshot = file_poll_events(file_activity('poll', options, None), options, None)
            moved = inbox.rename(Path(folder) / 'offline')  # e.g. a network share drops
            with self.assertRaises(FileNotFoundError):
                file_activity('poll', options, None)
            moved.rename(inbox)
            changed, _ = file_poll_events(file_activity('poll', options, None), options, snapshot)
            self.assertEqual(changed['files'], [], 'existing files must not be re-delivered as Created')

    def test_missing_destination_directory_names_the_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'missing' / 'out.txt'
            with self.assertRaises(FileNotFoundError) as caught:
                file_activity('write', {'path': str(target), 'textContent': 'x', 'createDirectories': False}, None)
            self.assertEqual(caught.exception.filename, str(target.parent))
            self.assertNotIn('.mina-', str(caught.exception))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_case_only_rename_on_case_insensitive_filesystem(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            if not _case_insensitive(root):
                self.skipTest('Requires a case-insensitive filesystem')
            (root / 'report.csv').write_text('data')
            result = file_activity('rename', {'path': str(root / 'report.csv'), 'destination': str(root / 'REPORT.csv')}, None)
            self.assertTrue(result['success'])
            self.assertEqual([item.name for item in root.iterdir()], ['REPORT.csv'])
            self.assertEqual((root / 'REPORT.csv').read_text(), 'data')
            # Copying a file onto itself is still rejected.
            with self.assertRaisesRegex(ValueError, 'different'):
                file_activity('copy', {'path': str(root / 'REPORT.csv'), 'destination': str(root / 'report.csv')}, None)


class SftpHostKeyAuditTests(unittest.TestCase):
    def policy_for(self, config):
        import paramiko
        client = MagicMock()
        client.connect.side_effect = RuntimeError('stop after policy')
        with patch('paramiko.SSHClient', return_value=client), self.assertRaisesRegex(RuntimeError, 'stop after policy'):
            from app.sftp import open_connection
            open_connection({'host': 'test-only', **config})
        policy = client.set_missing_host_key_policy.call_args.args[0]
        return isinstance(policy, paramiko.RejectPolicy)

    @unittest.skipUnless(importlib.util.find_spec('paramiko'), 'Requires optional paramiko adapter')
    def test_blank_host_key_settings_keep_verification_on(self):
        self.assertTrue(self.policy_for({'verifyHostKey': ''}))
        self.assertTrue(self.policy_for({'strictHostKeyChecking': '  '}))
        self.assertTrue(self.policy_for({'verifyHostKey': '', 'strictHostKeyChecking': ''}))
        # A blank activity override inherits the shared connection's explicit choice.
        self.assertFalse(self.policy_for({'verifyHostKey': '', 'strictHostKeyChecking': 'false'}))
        self.assertFalse(self.policy_for({'verifyHostKey': False, 'strictHostKeyChecking': 'true'}))
        self.assertTrue(self.policy_for({'verifyHostKey': True, 'strictHostKeyChecking': 'false'}))
        self.assertFalse(self.policy_for({'allowUnknownHostKey': 'true'}))

    @unittest.skipUnless(importlib.util.find_spec('paramiko'), 'Requires optional paramiko adapter')
    def test_blank_verify_setting_rejects_unknown_server_key(self):
        from tests.test_transfer_network import sftp_server
        with tempfile.TemporaryDirectory() as folder, sftp_server(Path(folder).resolve()) as connection:
            self.assertIn('entries', transfer('sftp', 'dir', connection))
            with self.assertRaises(Exception):
                transfer('sftp', 'dir', {**connection, 'knownHostsFile': '', 'verifyHostKey': ''})


class FtpsAuditTests(unittest.TestCase):
    def test_protected_data_channel_resumes_control_session(self):
        for cls in (_SessionReuseFTP, _ImplicitFTP):
            with self.subTest(cls=cls.__name__):
                client = cls(context=MagicMock(spec=ssl.SSLContext))
                session = object()
                client.host = 'ftp.test'
                client._sock = client.__dict__['sock'] = MagicMock(session=session)
                client._prot_p = True
                raw = MagicMock()
                with patch('ftplib.FTP.ntransfercmd', return_value=(raw, None)):
                    conn, _ = client.ntransfercmd('RETR file')
                client.context.wrap_socket.assert_called_once_with(raw, server_hostname='ftp.test', session=session)
                self.assertIs(conn, client.context.wrap_socket.return_value)

    def test_explicit_tls_transfer_uses_session_reuse_client(self):
        client = MagicMock()
        client.storbinary.side_effect = lambda command, stream: stream.read()
        with patch('app.transfer._SessionReuseFTP', return_value=client) as factory, \
                patch('app.transfer.ssl.create_default_context', return_value=ssl.create_default_context()):
            transfer('ftp', 'put', {'host': 'test-only', 'tls': True, 'remotePath': 'f', 'content': 'x'})
        factory.assert_called_once()
        client.prot_p.assert_called_once()


if __name__ == '__main__':
    unittest.main()
