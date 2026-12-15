import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.google_pubsub import client_configuration, create_client, credential_summary, project_id
from app.main import deployment_package_files
from app.models import Project, SharedResource


SERVICE_ACCOUNT = {
    "type": "service_account",
    "project_id": "orders-project",
    "private_key_id": "key-id",
    "private_key": "-----BEGIN PRIVATE KEY-----\nnot-a-real-key\n-----END PRIVATE KEY-----\n",
    "client_email": "mina@orders-project.iam.gserviceaccount.com",
    "client_id": "123456789",
    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
    "token_uri": "https://oauth2.googleapis.com/token",
    "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
    "client_x509_cert_url": "https://www.googleapis.com/robot/v1/metadata/x509/mina",
}


class GooglePubSubConnectionTests(unittest.TestCase):
    @patch('app.google_pubsub._credentials_from_info', return_value=object())
    def test_explicit_project_overrides_service_account_home_project(self, _credentials):
        config = {'projectId': 'resource-project', 'serviceAccountJson': SERVICE_ACCOUNT}
        self.assertEqual(project_id(config), 'resource-project')
        self.assertEqual(client_configuration(config)[1], 'resource-project')
        self.assertEqual(credential_summary(config)['projectId'], 'resource-project')

    def test_explicit_emulator_does_not_need_process_environment(self):
        client = MagicMock()
        with patch.dict('os.environ', {'PUBSUB_EMULATOR_HOST': ''}), patch('grpc.insecure_channel') as channel:
            with patch('google.pubsub_v1.services.subscriber.transports.SubscriberGrpcTransport') as transport:
                self.assertIs(create_client(client, {'projectId': 'qa', 'emulatorHost': '127.0.0.1:18085'},
                                            publisher=False), client.return_value)
            channel.assert_called_once_with('127.0.0.1:18085')
            transport.assert_called_once_with(host='127.0.0.1:18085', channel=channel.return_value)

    @patch('app.google_pubsub._credentials_from_info', return_value=object())
    def test_hosted_connection_ignores_ambient_emulator_host(self, credentials):
        config = {'projectId': 'resource-project', 'serviceAccountJson': SERVICE_ACCOUNT,
                  'authenticationType': 'Service Account JSON', 'emulatorHost': '127.0.0.1:3850',
                  'endpoint': 'pubsub.googleapis.com:443'}
        with patch.dict('os.environ', {'PUBSUB_EMULATOR_HOST': '127.0.0.1:18085'}), \
             patch('google.pubsub_v1.services.publisher.transports.PublisherGrpcTransport') as transport:
            client = MagicMock()
            create_client(client, config, publisher=True)
            transport.assert_called_once_with(host='pubsub.googleapis.com:443', credentials=credentials.return_value,
                                              ssl_channel_credentials=None)
            self.assertIs(client.call_args.kwargs['transport'], transport.return_value)

    def test_adc_does_not_load_previous_service_account_or_emulator_settings(self):
        config = {'projectId': 'resource-project', 'authenticationType': 'ADC',
                  'credentialsFile': 'previous-credential.json', 'emulatorHost': '127.0.0.1:18085'}
        self.assertEqual(client_configuration(config), ({}, 'resource-project'))
        self.assertEqual(credential_summary(config), {'projectId': 'resource-project', 'clientEmail': ''})

    @patch("app.google_pubsub._credentials_from_info")
    def test_inline_service_account_json_builds_credentials_and_derives_project(self, create_credentials):
        credentials = object()
        create_credentials.return_value = credentials
        kwargs, project_id = client_configuration({
            "authenticationType": "Service Account JSON",
            "serviceAccountJson": json.dumps(SERVICE_ACCOUNT),
            "endpoint": "pubsub.googleapis.com:443",
        })
        self.assertEqual(project_id, "orders-project")
        self.assertIs(kwargs["credentials"], credentials)
        self.assertEqual(kwargs["client_options"]["api_endpoint"], "pubsub.googleapis.com:443")
        create_credentials.assert_called_once_with(SERVICE_ACCOUNT)
        self.assertEqual(credential_summary({"serviceAccountJson": SERVICE_ACCOUNT})["clientEmail"], SERVICE_ACCOUNT["client_email"])

    def test_service_account_json_validation_is_actionable(self):
        with self.assertRaisesRegex(ValueError, "Service account JSON is invalid"):
            client_configuration({"authenticationType": "Service Account JSON", "serviceAccountJson": "{bad"})
        incomplete = {"type": "service_account", "project_id": "orders-project"}
        with self.assertRaisesRegex(ValueError, "client_email, private_key, token_uri"):
            client_configuration({"authenticationType": "Service Account JSON", "serviceAccountJson": incomplete})

    @patch("app.google_pubsub._credentials_from_info")
    def test_legacy_credentials_file_remains_compatible(self, create_credentials):
        create_credentials.return_value = object()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "service-account.json"
            path.write_text(json.dumps(SERVICE_ACCOUNT), encoding="utf-8")
            _, project_id = client_configuration({"credentialsFile": str(path)})
        self.assertEqual(project_id, "orders-project")

    @patch("app.google_pubsub._credentials_from_info")
    def test_property_resolved_service_account_field_can_be_a_json_file(self, create_credentials):
        create_credentials.return_value = object()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "service-account.json"
            path.write_text(json.dumps(SERVICE_ACCOUNT), encoding="utf-8")
            _, project_id = client_configuration({
                "authenticationType": "Service Account JSON",
                "serviceAccountJson": str(path),
            })
        self.assertEqual(project_id, "orders-project")
        create_credentials.assert_called_once_with(SERVICE_ACCOUNT)

    def test_service_account_json_is_removed_from_deployment_packages(self):
        project = Project(
            id="pubsub-package",
            name="Pub/Sub package",
            resources=[SharedResource(
                id="gcp",
                type="pubsub",
                name="Google Pub/Sub",
                config={"authenticationType": "Service Account JSON", "serviceAccountJson": json.dumps(SERVICE_ACCOUNT)},
            )],
        )
        files = deployment_package_files(project, "on-prem", "local", set())
        packaged = json.loads(files["application/resources/pubsub/gcp.json"])
        self.assertEqual(packaged["config"]["serviceAccountJson"], "")
        manifest = json.loads(files["manifest.json"])
        self.assertIn("resources.gcp.config.serviceAccountJson", manifest["secretKeys"])


if __name__ == "__main__":
    unittest.main()
