import sys

if __name__ == '__main__' and sys.argv[1:2] == ['--mina-console-break']:
    # Packaged Control Plane: Ctrl+Break helper for stopping a worker gracefully
    # (app/worker_shutdown.py). Handled before importing the application.
    from app.console_break import main as console_break
    raise SystemExit(console_break(sys.argv[2:]))

import json
import os
from pathlib import Path

# Settings a service configuration file may supply. Values already present in
# the environment win, so an operator can override one value for a single run.
# Never print these values: the file holds the owner key and encryption key.
CONFIG_KEYS = {
    'host': 'MINA_ADMIN_HOST', 'port': 'MINA_ADMIN_PORT',
    'apiKey': 'MINA_ADMIN_API_KEY', 'secretKey': 'MINA_ADMIN_SECRET_KEY',
    'dataDir': 'MINA_ADMIN_DATA_DIR',
    'tlsCertFile': 'MINA_ADMIN_SSL_CERTFILE', 'tlsKeyFile': 'MINA_ADMIN_SSL_KEYFILE',
    'tlsKeyPassword': 'MINA_ADMIN_SSL_KEYFILE_PASSWORD',
}


def read_config_file(path):
    """Read a JSON object (Windows setup) or a KEY=VALUE environment file (Linux setup)."""
    text = Path(path).read_text(encoding='utf-8-sig')
    if text.lstrip().startswith('{'):
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError(f'{path} must contain a JSON object')
        values = {}
        for key, value in data.items():
            name = CONFIG_KEYS.get(key, key if str(key).startswith(('MINA_', 'FABRIC_')) else None)
            if name and value not in (None, ''):
                values[name] = str(value)
        return values
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(('#', ';')) or '=' not in line:
            continue
        name, value = (part.strip() for part in line.split('=', 1))
        if name.startswith('export '):
            name = name[7:].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
            quote, value = value[0], value[1:-1]
            if quote == '"':
                value = value.replace('\\"', '"').replace('\\\\', '\\')
        values[name] = value
    return values


def default_data_dir(frozen_root):
    """Data directory of a packaged build started without MINA_ADMIN_DATA_DIR.

    Earlier releases kept data inside the extracted program folder, where an
    upgrade replaced it. Keep using such a folder when it already holds data;
    otherwise use a per-user location outside the program folder.
    """
    legacy = Path(frozen_root) / 'data'
    if legacy.is_dir() and any(legacy.iterdir()):
        print(f'WARNING: using data inside the program folder ({legacy}); set MINA_ADMIN_DATA_DIR '
              'to a folder outside the installation before the next upgrade.', file=sys.stderr)
        return legacy
    if os.name == 'nt':
        base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local')
        return base / 'MINA' / 'ControlPlane' / 'data'
    base = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share')
    return base / 'mina-control-plane'


def prepare_environment(argv, environ, *, frozen=False, frozen_root=None):
    """Apply --config/MINA_ADMIN_CONFIG_FILE and data-dir defaults; return server options."""
    config = environ.get('MINA_ADMIN_CONFIG_FILE', '').strip()
    if '--config' in argv:
        index = argv.index('--config')
        if index + 1 >= len(argv):
            raise SystemExit('--config needs a file path')
        config = argv[index + 1]
    if config:
        for name, value in read_config_file(config).items():
            if not str(environ.get(name, '')).strip():
                environ[name] = value
    if frozen and not str(environ.get('MINA_ADMIN_DATA_DIR', '')).strip() \
            and not str(environ.get('FABRIC_ADMIN_DATA_DIR', '')).strip():
        environ['MINA_ADMIN_DATA_DIR'] = str(default_data_dir(frozen_root))

    def value(name, default=''):
        found = str(environ.get(name, '')).strip()
        if found:
            return found
        return str(environ.get('FABRIC_' + name.removeprefix('MINA_'), '')).strip() or default

    certfile, keyfile = value('MINA_ADMIN_SSL_CERTFILE'), value('MINA_ADMIN_SSL_KEYFILE')
    if bool(certfile) != bool(keyfile):
        raise SystemExit('Set both MINA_ADMIN_SSL_CERTFILE and MINA_ADMIN_SSL_KEYFILE to enable HTTPS')
    for label, path in (('certificate', certfile), ('private key', keyfile)):
        if path and not Path(path).is_file():
            raise SystemExit(f'HTTPS {label} file not found: {path}')
    try:
        port = int(value('MINA_ADMIN_PORT', '9080'))
    except ValueError:
        raise SystemExit('MINA_ADMIN_PORT must be a number') from None
    if not 1 <= port <= 65535:
        raise SystemExit('MINA_ADMIN_PORT must be 1..65535')
    options = {'host': value('MINA_ADMIN_HOST', '0.0.0.0'), 'port': port}
    if certfile:
        options.update(ssl_certfile=certfile, ssl_keyfile=keyfile)
        password = value('MINA_ADMIN_SSL_KEYFILE_PASSWORD')
        if password:
            options['ssl_keyfile_password'] = password
    return options


if __name__ == '__main__':
    frozen = bool(getattr(sys, 'frozen', False))
    server = prepare_environment(sys.argv[1:], os.environ, frozen=frozen,
                                 frozen_root=Path(getattr(sys, '_MEIPASS', Path(sys.executable).parent)))
    if not str(os.environ.get('MINA_ADMIN_API_KEY', '') or os.environ.get('FABRIC_ADMIN_API_KEY', '')).strip() \
            and os.environ.get('MINA_ADMIN_ALLOW_LOCAL_OWNER', '').strip() != '1':
        print('WARNING: MINA_ADMIN_API_KEY is not set, so every API call is refused. Install with '
              'scripts/control-plane-setup.ps1 (Windows) or mina-cp-setup.sh (Linux), or set the key.', file=sys.stderr)
    scheme = 'https' if 'ssl_certfile' in server else 'http'
    print(f"MINA Control Plane listening on {scheme}://{server['host']}:{server['port']}", file=sys.stderr, flush=True)
    import uvicorn
    from app.main import app  # imported after the environment is final: app.main reads it at import
    uvicorn.run(app, **server)
