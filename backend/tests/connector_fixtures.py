"""Ephemeral loopback connector fixtures. No existing server data is used."""
import ipaddress
import importlib
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from pathlib import Path
from uuid import uuid4


@contextmanager
def generated_connectors(files):
    """Import the generated adapter with the relative imports of an actual archive."""
    package = 'application'
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory) / package
        for name, content in files.items():
            if not name.startswith('application/'):
                continue
            path = target / name.removeprefix('application/')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        saved = {key:sys.modules.pop(key) for key in tuple(sys.modules) if key == package or key.startswith(package + ".")}
        sys.path.insert(0, directory)
        try:
            runtime = importlib.import_module(f'{package}.engine.runtime').WorkflowRuntime()
            try:
                yield EngineMessaging(runtime)
            finally:
                runtime.close_publishers()
        finally:
            sys.path.remove(directory)
            for name in tuple(sys.modules):
                if name == package or name.startswith(f'{package}.'):
                    sys.modules.pop(name, None)
            sys.modules.update(saved)


class EngineMessaging:
    """Exercise the shared runtime with a minimal resource and delivery scope."""
    def __init__(self, runtime=None):
        if runtime is None:
            from app.runtime import WorkflowRuntime
            runtime = WorkflowRuntime()
        self.runtime = runtime
        self.scope = set()

    async def call(self, kind, operation, config, options, payload=None):
        from types import SimpleNamespace
        if kind=='pubsub' and not config.get('serviceAccountJson'):
            config = {'authenticationType':'adc',**config}
        resource = SimpleNamespace(id='connection', type=kind, config=config)
        ctx = {'resources': {resource.id: resource}, 'last': payload, 'properties': {},
               'vars': {}, 'input': {}, 'context': {}, '_deliveryScope': self.scope}
        return await self.runtime.messaging(kind, {**options, 'operation': operation, 'resourceId': resource.id}, ctx)

    async def close(self):
        await self.runtime.release_delivery_scope(self.scope)
        self.runtime.close_publishers()


def certificates(root):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes,serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID,ExtendedKeyUsageOID
    now=datetime.now(timezone.utc)
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'MINA disposable connector test CA')])
    issuer_key = x509.SubjectKeyIdentifier.from_public_key(key.public_key())
    ca_usage = x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                            data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                            encipher_only=False, decipher_only=False)
    ca = (x509.CertificateBuilder()
          .subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number())
          .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=2))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(ca_usage, critical=True)
          .add_extension(issuer_key, critical=False)
          .sign(key, hashes.SHA256()))
    server_key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')]))
            .issuer_name(name).public_key(server_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost'),
                                                        x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(issuer_key), critical=False)
            .sign(key, hashes.SHA256()))
    files={'ca':root/'ca.pem','cert':root/'server.pem','key':root/'server-key.pem'}
    files['ca'].write_bytes(ca.public_bytes(serialization.Encoding.PEM));files['cert'].write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    files['key'].write_bytes(server_key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.TraditionalOpenSSL,serialization.NoEncryption()))
    return files
