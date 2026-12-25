"""Test Connection checks that use a shared connection the way the runtime does."""
import json
import os
from pathlib import Path


def check_tid_store(location: str) -> dict:
    """The SAP server creates the file itself; report whether it will be able to."""
    path = Path(location).expanduser()
    if path.is_dir():
        return {'ok': False, 'message': f'SAP TID storage file is a folder: {path}'}
    folder = path.parent
    if not folder.is_dir():
        return {'ok': False, 'message': f'SAP TID storage folder does not exist: {folder.absolute()}. Create it before starting the SAP listener.'}
    if not os.access(path if path.exists() else folder, os.W_OK):
        return {'ok': False, 'message': f'SAP TID storage is not writable: {path.absolute()}'}
    return {'ok': True, 'message': f'SAP TID storage is ready at {path.absolute()}'}


def check_file_server(kind: str, config: dict) -> dict:
    """Sign in and open the working directory. An open port alone proves neither."""
    from .transfer import transfer
    target = f'{config.get("host") or ""}:{config.get("port") or (22 if kind == "sftp" else 990 if str(config.get("implicitTls")).lower() == "true" else 21)}'
    # The working directory was already opened by the transfer; "." confirms it.
    settings = {key: value for key, value in config.items() if key not in ('operation', 'localPath')}
    try:
        output = transfer(kind, 'change_dir', {**settings, 'remotePath': '.'})
    except Exception as error:
        return {'ok': False, 'message': f'{kind.upper()} connection to {target} failed: {error or type(error).__name__}'}
    return {'ok': True, 'message': f'{kind.upper()} signed in to {target}; directory {output.get("directory") or "."}'}


def kafka_client_settings(config: dict, client_id: str) -> dict:
    """The connection-level settings the Kafka activities send to the client."""
    extra = config.get('clientProperties')
    if isinstance(extra, str):
        extra = json.loads(extra) if extra.strip() else {}
    if extra is not None and not isinstance(extra, dict):
        raise ValueError('Advanced client properties must be a JSON object')
    settings = {'bootstrap.servers': config['bootstrapServers'], 'client.id': config.get('clientId') or client_id, **(extra or {})}
    mechanism = config.get('saslMechanism') or (
        'PLAIN' if str(config.get('authenticationType') or '').strip().lower() == 'api key / secret' else '')
    if mechanism: settings['sasl.mechanism'] = mechanism
    for field, name in (('securityProtocol', 'security.protocol'), ('username', 'sasl.username'), ('password', 'sasl.password'),
                        ('sslCaLocation', 'ssl.ca.location'), ('sslCertificateLocation', 'ssl.certificate.location'),
                        ('sslKeyLocation', 'ssl.key.location'), ('sslKeyPassword', 'ssl.key.password'),
                        ('principalName', 'sasl.kerberos.principal')):
        if config.get(field): settings[name] = config[field]
    return settings
