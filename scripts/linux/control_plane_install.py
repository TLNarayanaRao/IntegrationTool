"""One-step MINA Control Plane installation for Linux hosts with systemd.

Entry points: ``sudo bash mina-cp-setup.sh [options]`` (installs OS packages
first) or ``sudo python3 MinaLinuxSetup.zip install [options]``.

The installer creates a system account, installs the Linux Control Plane under
``<prefix>/control-plane``, keeps data and logs outside the installation tree,
generates the owner API key and encryption key when none is supplied, enables
HTTPS (self-signed by default), registers a systemd unit, optionally opens the
firewall port and runs an authenticated health check. Re-running it is safe:
keys, certificates and data are reused. Secrets are written only to the
root-only environment file and shown once on the terminal; never to a log.
"""
import argparse
import configparser
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time

DEFAULT_NAME = 'mina-control-plane'
DEFAULT_PREFIX = '/opt/mina'
DEFAULT_USER = 'mina'
TLS_PORT, PLAIN_PORT = 9443, 9080
ENV_FILE, STATE_FILE, RETAINED_FILE = 'control-plane.env', 'install.json', 'retained.json'
SEMVER = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?')
NAME = re.compile(r'[a-z][a-z0-9-]{0,40}')
USER = re.compile(r'[a-z_][a-z0-9_-]{0,31}')
PLACEHOLDER = ('CHANGE_ME', 'replace-me')
HEALTH_TIMEOUT_SECONDS = 90


# ---------------------------------------------------------------- options --

def build_parser():
    parser = argparse.ArgumentParser(
        prog='mina-cp-setup.sh',
        description='Install, upgrade or remove the MINA Control Plane as a systemd service in one step.')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--upgrade', action='store_true', help='Replace the software with this bundle; keep data, keys and certificates')
    mode.add_argument('--uninstall', action='store_true', help='Remove the service and software; keep data, keys and logs')
    parser.add_argument('--purge', action='store_true', help='With --uninstall: also delete data, keys, certificates, logs and the service account')
    parser.add_argument('--answer-file', '--config', dest='answer_file', type=Path,
                        help='INI answer file ([setup]/[control-plane], same format as mina-control-plane.ini)')
    parser.add_argument('--unattended', '-y', '--yes', dest='unattended', action='store_true', help='Never prompt')
    parser.add_argument('--dry-run', action='store_true', help='Check prerequisites and print the plan without changing anything')
    parser.add_argument('--name', help=f'Service and instance name (default {DEFAULT_NAME})')
    parser.add_argument('--prefix', help=f'Installation root (default {DEFAULT_PREFIX})')
    parser.add_argument('--data-dir', help='Data directory (default /var/lib/<name>)')
    parser.add_argument('--log-dir', help='Log directory (default /var/log/<name>)')
    parser.add_argument('--config-dir', help='Configuration directory for keys and certificates (default /etc/<name>)')
    parser.add_argument('--user', help=f'Service account (default {DEFAULT_USER}; created when missing)')
    parser.add_argument('--port', type=int, help=f'Listener port (default {TLS_PORT} with HTTPS, {PLAIN_PORT} without)')
    parser.add_argument('--bind', help='Listener address (default 0.0.0.0 with HTTPS, 127.0.0.1 without)')
    tls = parser.add_mutually_exclusive_group()
    tls.add_argument('--no-tls', action='store_true', help='Plain HTTP (binds to 127.0.0.1 unless --bind is given)')
    tls.add_argument('--tls-cert', help='PEM certificate (chain) to use instead of a generated self-signed certificate')
    parser.add_argument('--tls-key', help='PEM private key for --tls-cert (unencrypted)')
    parser.add_argument('--tls-hostname', action='append', default=[], help='Extra DNS name or IP for the self-signed certificate (repeatable)')
    parser.add_argument('--regenerate-cert', action='store_true', help='Replace the existing self-signed certificate')
    fw = parser.add_mutually_exclusive_group()
    fw.add_argument('--firewall', dest='firewall', action='store_const', const='on', help='Open the port in ufw/firewalld (default: only when one is active and the bind is not loopback)')
    fw.add_argument('--no-firewall', dest='firewall', action='store_const', const='off', help='Do not touch the firewall')
    parser.add_argument('--version', dest='release', help='Control Plane version to build or install (default: the bundle version)')
    parser.add_argument('--administrator-archive', help='Prebuilt MinaAdministrator-<version>-Linux-x64.tar.gz (skips the source build)')
    parser.add_argument('--rebuild', action='store_true', help='Rebuild the Administrator from source even if a release archive exists')
    parser.add_argument('--pip-index-url', help='Python package mirror for the source build')
    parser.add_argument('--wheelhouse', help='Offline wheel directory for the source build')
    parser.add_argument('--local-runtime', dest='local_runtime', action='store_const', const=True,
                        help='Also install the local Integration Runtime (Data Plane "localhost")')
    parser.add_argument('--no-local-runtime', dest='local_runtime', action='store_const', const=False)
    parser.add_argument('--key-file', help='Write a newly generated owner API key to this root-only file instead of the terminal')
    parser.add_argument('--no-start', action='store_true', help='Install and enable the service without starting it')
    return parser


def answer_values(path):
    """Map an INI answer file (the existing mina-control-plane.ini format) to option names."""
    config = configparser.ConfigParser(interpolation=None)
    with open(path, encoding='utf-8-sig') as handle:
        config.read_file(handle)
    keys_present = any(config.get('control-plane', key, fallback='').strip() and not
                       config.get('control-plane', key, fallback='').strip().startswith(PLACEHOLDER)
                       for key in ('api_key', 'secret_key'))
    if keys_present and os.name == 'posix' and os.stat(path).st_mode & 0o077:
        print(f'WARNING: {path} contains keys and is readable by other users; run chmod 600 on it.', file=sys.stderr)

    def value(section, key):
        found = config.get(section, key, fallback='').strip()
        return '' if found.startswith(PLACEHOLDER) else found

    def flag(section, key):
        found = value(section, key).lower()
        if not found:
            return None
        if found in ('1', 'true', 'yes', 'on'):
            return True
        if found in ('0', 'false', 'no', 'off'):
            return False
        if found == 'auto':
            return 'auto'
        raise ValueError(f'[{section}] {key} must be true or false')

    values = {
        'prefix': value('setup', 'install_root'), 'release': value('setup', 'version'),
        'administrator_archive': value('setup', 'administrator_archive'),
        'pip_index_url': value('setup', 'pip_index_url'), 'wheelhouse': value('setup', 'wheelhouse'),
        'name': value('control-plane', 'name'), 'bind': value('control-plane', 'host'),
        'port': value('control-plane', 'port'), 'api_key': value('control-plane', 'api_key'),
        'secret_key': value('control-plane', 'secret_key'), 'data_dir': value('control-plane', 'data_dir'),
        'log_dir': value('control-plane', 'log_dir'), 'config_dir': value('control-plane', 'config_dir'),
        'user': value('control-plane', 'service_user'), 'tls_cert': value('control-plane', 'tls_cert'),
        'tls_key': value('control-plane', 'tls_key'),
    }
    tls = flag('control-plane', 'tls')
    if tls is False:
        values['no_tls'] = True
    firewall = flag('control-plane', 'firewall')
    if firewall is not None:
        values['firewall'] = {True: 'on', False: 'off', 'auto': None}[firewall]
    local = flag('control-plane', 'install_local_runtime')
    if local in (True, False):
        values['local_runtime'] = local
    start = flag('setup', 'start')
    if start is False:
        values['no_start'] = True
    names = value('control-plane', 'tls_hostnames')
    if names:
        values['tls_hostname'] = [item.strip() for item in names.split(',') if item.strip()]
    return {key: item for key, item in values.items() if item not in ('', None)}


def is_loopback(address):
    if address in ('localhost',):
        return True
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def resolve(args, answers, state):
    """Combine command-line flags > answer file > previous installation > defaults."""
    def pick(key, default=None, *, remembered=True):
        flag = getattr(args, key, None)
        if flag not in (None, '', [], False):
            return flag
        if key in answers:
            return answers[key]
        if remembered and key in state:
            return state[key]
        return default

    name = pick('name', DEFAULT_NAME)
    if not NAME.fullmatch(name):
        raise ValueError('--name must start with a letter and contain lowercase letters, digits and hyphens')
    user = pick('user', DEFAULT_USER)
    if not USER.fullmatch(user) or user == 'root':
        raise ValueError('--user must be a valid non-root account name')
    # Linux paths (PurePosixPath keeps validation identical when tests run on Windows).
    prefix = PurePosixPath(pick('prefix', DEFAULT_PREFIX))
    paths = {
        'prefix': prefix,
        'data_dir': PurePosixPath(pick('data_dir', f'/var/lib/{name}')),
        'log_dir': PurePosixPath(pick('log_dir', f'/var/log/{name}')),
        'config_dir': PurePosixPath(pick('config_dir', f'/etc/{name}')),
    }
    for label, path in paths.items():
        if not path.is_absolute() or '..' in path.parts:
            raise ValueError(f'{label} must be an absolute path')
        if label != 'prefix' and (path == prefix or prefix in path.parents):
            raise ValueError(f'{label} must be outside the installation root {prefix} so upgrades keep it')
    if paths['config_dir'] in (PurePosixPath('/etc'), PurePosixPath('/')) or paths['data_dir'] in (PurePosixPath('/var/lib'), PurePosixPath('/')):
        raise ValueError('Use a dedicated directory for configuration and data')

    if args.tls_cert or args.tls_key:
        if not (args.tls_cert and args.tls_key):
            raise ValueError('--tls-cert and --tls-key must be given together')
        tls_mode = 'supplied'
    elif args.no_tls or answers.get('no_tls'):
        tls_mode = 'off'
    elif answers.get('tls_cert') or answers.get('tls_key'):
        if not (answers.get('tls_cert') and answers.get('tls_key')):
            raise ValueError('[control-plane] tls_cert and tls_key must be given together')
        tls_mode = 'supplied'
    elif args.regenerate_cert:
        tls_mode = 'self-signed'
    else:
        tls_mode = state.get('tls_mode', 'self-signed')
    tls_cert = args.tls_cert or answers.get('tls_cert') or ''
    tls_key = args.tls_key or answers.get('tls_key') or ''

    explicit_bind = args.bind or answers.get('bind')
    bind = explicit_bind or (state.get('bind') if state.get('tls_mode', tls_mode) == tls_mode else None) \
        or ('0.0.0.0' if tls_mode != 'off' else '127.0.0.1')
    port = args.port or answers.get('port') or (state.get('port') if state.get('tls_mode', tls_mode) == tls_mode else None) \
        or (TLS_PORT if tls_mode != 'off' else PLAIN_PORT)
    try:
        port = int(port)
    except ValueError:
        raise ValueError('port must be a number') from None
    if not 1 <= port <= 65535:
        raise ValueError('port must be 1..65535')
    if bind not in ('0.0.0.0', '::', 'localhost'):
        try:
            ipaddress.ip_address(bind)
        except ValueError:
            raise ValueError('--bind must be an IP address, 0.0.0.0 or ::') from None
    insecure_remote = tls_mode == 'off' and not is_loopback(bind)
    firewall = args.firewall or answers.get('firewall') or state.get('firewall') or 'auto'
    # A release and a prebuilt archive belong to one run: an upgrade takes the
    # version of the new bundle instead of the remembered one.
    release = pick('release', '', remembered=False)
    if release and not SEMVER.fullmatch(release):
        raise ValueError('--version must be a semantic version such as 1.0.5')
    local_runtime = args.local_runtime if args.local_runtime is not None else \
        answers.get('local_runtime', state.get('local_runtime', False))
    return {
        'name': name, 'user': user, **{key: str(value) for key, value in paths.items()},
        'home': str(prefix / 'control-plane'), 'tls_mode': tls_mode, 'tls_cert_source': tls_cert,
        'tls_key_source': tls_key, 'tls_hostnames': list(args.tls_hostname or answers.get('tls_hostname') or state.get('tls_hostnames') or []),
        'bind': bind, 'port': port, 'insecure_remote': insecure_remote, 'firewall': firewall,
        'release': release, 'administrator_archive': pick('administrator_archive', '', remembered=False),
        'pip_index_url': pick('pip_index_url', ''), 'wheelhouse': pick('wheelhouse', ''),
        'local_runtime': bool(local_runtime), 'start': not (args.no_start or answers.get('no_start')),
        'api_key': answers.get('api_key', ''), 'secret_key': answers.get('secret_key', ''),
    }


# ------------------------------------------------------- generated files --

def env_quote(value):
    value = str(value)
    if any(character in value for character in '\n\r\0'):
        raise ValueError('Configuration values cannot contain line breaks')
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def parse_env_file(text):
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = re.sub(r'\\(.)', r'\1', value[1:-1])
        elif len(value) >= 2 and value[0] == value[-1] == "'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def env_file_text(values):
    lines = ['# MINA Control Plane service environment. Generated by the one-step setup.',
             '# Contains the owner API key and the encryption key: keep root-only (chmod 600).',
             '# Losing MINA_ADMIN_SECRET_KEY makes stored secrets unreadable; back this file up.']
    lines += [f'{key}={env_quote(value)}' for key, value in values.items() if value not in (None, '')]
    return '\n'.join(lines) + '\n'


def ensure_keys(existing, supplied_api='', supplied_secret='', environ=os.environ):
    """Return (api_key, secret_key, generated_api_key). Never replaces a stored secret key."""
    api = supplied_api or environ.get('MINA_ADMIN_API_KEY', '').strip() or existing.get('MINA_ADMIN_API_KEY', '')
    secret = existing.get('MINA_ADMIN_SECRET_KEY', '')
    wanted_secret = supplied_secret or environ.get('MINA_ADMIN_SECRET_KEY', '').strip()
    if secret and wanted_secret and wanted_secret != secret:
        raise ValueError('A different encryption key is already installed; changing it would make stored secrets '
                         'unreadable. Remove secret_key/MINA_ADMIN_SECRET_KEY from the input to keep the current one.')
    secret = secret or wanted_secret
    generated = not api
    api = api or 'mina-owner_' + secrets.token_urlsafe(32)
    secret = secret or secrets.token_urlsafe(48)
    for label, value in (('owner API key', api), ('encryption key', secret)):
        if len(value) < 16:
            raise ValueError(f'The {label} must be at least 16 characters')
    return api, secret, generated


def service_environment(plan, api_key, secret_key, tls_files, runtime=None):
    values = {
        'MINA_ADMIN_HOST': plan['bind'], 'MINA_ADMIN_PORT': plan['port'],
        'MINA_ADMIN_DATA_DIR': plan['data_dir'],
        'MINA_ADMIN_API_KEY': api_key, 'MINA_ADMIN_SECRET_KEY': secret_key,
    }
    if tls_files:
        values.update(MINA_ADMIN_SSL_CERTFILE=tls_files[0], MINA_ADMIN_SSL_KEYFILE=tls_files[1])
    values.update(runtime or {})
    return values


def runtime_environment(plan, source):
    prefix, data, logs = PurePosixPath(plan['prefix']), PurePosixPath(plan['data_dir']), PurePosixPath(plan['log_dir'])
    command = f'{shlex.quote(str(prefix / "runtime/mina-runtime"))} --application "{{application}}" --environment "{{environment}}"'
    return {
        'MINA_INSTALL_ROOT': str(prefix), 'MINA_PYTHON_EXECUTABLE': str(prefix / 'runtime/.venv/bin/python'),
        'MINA_ADMIN_RUNTIME_COMMAND': command, 'MINA_DATA_DIR': str(data / 'runtime'),
        'MINA_RUNTIME_LOG_DIR': str(logs / 'runtime'), 'MINA_DRIVER_HOME': str(prefix / 'drivers'),
        'MINA_JAVA_BRIDGE_HOME': str(PurePosixPath(source) / 'java-bridge/build'),
    }


def service_unit(plan, append_output=True):
    protect_home = 'read-only'
    # StandardOutput=append: needs systemd 240+; older hosts log to the journal only.
    output = f"append:{plan['log_dir']}/administrator.log" if append_output else 'journal'
    return f"""[Unit]
Description=MINA Control Plane ({plan['name']})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User={plan['user']}
Group={plan['user']}
EnvironmentFile={plan['config_dir']}/{ENV_FILE}
WorkingDirectory={plan['data_dir']}
ExecStart={plan['home']}/mina-control-plane
Restart=on-failure
RestartSec=5
# Only the Control Plane process is stopped: local runtime workers keep running
# and are reattached on start (see LINUX_SETUP.md, lifecycle).
KillMode=process
TimeoutStopSec=60
UMask=0027
LimitNOFILE=65536
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=full
ProtectHome={protect_home}
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
StandardOutput={output}
StandardError=inherit
SyslogIdentifier={plan['name']}

[Install]
WantedBy=multi-user.target
"""


def logrotate_text(plan):
    return f"""{plan['log_dir']}/*.log {{
    weekly
    rotate 8
    compress
    delaycompress
    missingok
    notifempty
    copytruncate
    su {plan['user']} {plan['user']}
}}
"""


def certificate_names(plan, hostname=None, fqdn=None, addresses=()):
    dns, ips = [], ['127.0.0.1', '::1']
    for name in [fqdn or socket.getfqdn(), hostname or socket.gethostname(), 'localhost', *plan['tls_hostnames']]:
        name = (name or '').strip()
        if not name:
            continue
        try:
            ips.append(str(ipaddress.ip_address(name)))
        except ValueError:
            if re.fullmatch(r'[A-Za-z0-9*]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?', name):
                dns.append(name.lower())
    if plan['bind'] not in ('0.0.0.0', '::'):
        ips.append(plan['bind'])
    ips.extend(addresses)
    dns, ips = list(dict.fromkeys(dns)), list(dict.fromkeys(ips))
    return dns, ips


def openssl_command(cert, key, dns, ips, days=825):
    common_name = (dns[0] if dns else 'mina-control-plane')[:64]
    san = ','.join([f'DNS:{name}' for name in dns] + [f'IP:{address}' for address in ips])
    return ['openssl', 'req', '-x509', '-newkey', 'rsa:3072', '-sha256', '-nodes', '-days', str(days),
            '-keyout', str(key), '-out', str(cert), '-subj', f'/CN={common_name}/O=MINA Control Plane',
            '-addext', f'subjectAltName={san}', '-addext', 'basicConstraints=critical,CA:FALSE',
            '-addext', 'keyUsage=critical,digitalSignature,keyEncipherment',
            '-addext', 'extendedKeyUsage=serverAuth']


def firewall_commands(tool, port, remove=False):
    if tool == 'ufw':
        return [['ufw', 'delete', 'allow', f'{port}/tcp']] if remove else \
            [['ufw', 'allow', f'{port}/tcp', 'comment', 'MINA Control Plane']]
    if tool == 'firewalld':
        action = '--remove-port' if remove else '--add-port'
        return [['firewall-cmd', '--permanent', action, f'{port}/tcp'], ['firewall-cmd', '--reload']]
    return []


# ------------------------------------------------------------- execution --

class Runner:
    """Executes changes, or prints them in --dry-run mode. Never echoes file contents."""

    def __init__(self, dry_run=False):
        self.dry_run = dry_run

    def step(self, message):
        print(f'==> {message}', flush=True)

    def run(self, command, *, check=True, env=None, mutate=True, quiet=False):
        if self.dry_run and mutate:
            print('    would run: ' + ' '.join(shlex.quote(str(part)) for part in command))
            return subprocess.CompletedProcess(command, 0, '', '')
        return subprocess.run([str(part) for part in command], check=check, env=env, text=True,
                              capture_output=quiet)

    def write(self, path, text, mode=0o644, owner=None, *, secret=False):
        path = Path(path)
        if self.dry_run:
            print(f'    would write {path} (mode {mode:o}{", secret" if secret else ""})')
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f'.{path.name}.tmp')
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            handle.write(text)
        os.chmod(temporary, mode)
        if owner:
            shutil.chown(temporary, *owner)
        os.replace(temporary, path)

    def directory(self, path, mode, owner=None):
        path = Path(path)
        if self.dry_run:
            print(f'    would create {path} (mode {mode:o}{", owner " + owner[0] if owner else ""})')
            return
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, mode)
        if owner:
            shutil.chown(path, *owner)

    def remove(self, path):
        path = Path(path)
        if not path.exists() and not path.is_symlink():
            return
        if self.dry_run:
            print(f'    would remove {path}')
        elif path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def load_state(config_dir):
    path = Path(config_dir) / STATE_FILE
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise ValueError(f'Cannot read {path}: {error}') from error


def load_retained(config_dir):
    try:
        return json.loads((Path(config_dir) / RETAINED_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def systemd_available():
    return shutil.which('systemctl') is not None and Path('/run/systemd/system').is_dir()


def systemd_version():
    try:
        result = subprocess.run(['systemctl', '--version'], capture_output=True, text=True, timeout=10)
        return int(re.match(r'systemd (\d+)', result.stdout).group(1))
    except (OSError, subprocess.SubprocessError, AttributeError, ValueError):
        return 0


def service_active(name):
    return subprocess.run(['systemctl', 'is-active', '--quiet', name]).returncode == 0


def detect_firewall():
    if shutil.which('ufw'):
        result = subprocess.run(['ufw', 'status'], capture_output=True, text=True)
        if result.returncode == 0 and 'Status: active' in result.stdout:
            return 'ufw'
    if shutil.which('firewall-cmd'):
        result = subprocess.run(['firewall-cmd', '--state'], capture_output=True, text=True)
        if result.returncode == 0 and result.stdout.strip() == 'running':
            return 'firewalld'
    return None


def port_in_use(port, host='127.0.0.1'):
    family = socket.AF_INET6 if ':' in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        return probe.connect_ex((host, port)) == 0


def probe_host(bind):
    return {'0.0.0.0': '127.0.0.1', '::': '::1', 'localhost': '127.0.0.1'}.get(bind, bind)


def first_certificate_der(path):
    text = Path(path).read_text(encoding='ascii')
    match = re.search(r'-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----', text, re.S)
    if not match:
        raise ValueError(f'No PEM certificate found in {path}')
    return ssl.PEM_cert_to_DER_cert(match.group(0))


def request(host, port, path, *, key=None, pinned_der=None, timeout=5):
    """GET a JSON endpoint. Over HTTPS, the served certificate must equal the
    installed one (pinning) before the key is sent."""
    if pinned_der is not None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE  # replaced by the exact-certificate pin below
        connection = http.client.HTTPSConnection(host, port, context=context, timeout=timeout)
        connection.connect()
        if connection.sock.getpeercert(binary_form=True) != pinned_der:
            connection.close()
            raise ValueError(f'The listener on {host}:{port} does not serve the installed certificate')
    else:
        connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request('GET', path, headers={'X-Admin-Key': key} if key else {})
        response = connection.getresponse()
        body = response.read()
    finally:
        connection.close()
    try:
        data = json.loads(body) if body else {}
    except ValueError:
        data = {}
    return response.status, data


def health_check(plan, api_key, cert_file, log_file, timeout=HEALTH_TIMEOUT_SECONDS):
    host = probe_host(plan['bind'])
    pinned = first_certificate_der(cert_file) if cert_file else None
    deadline = time.monotonic() + timeout
    while True:
        try:
            status, health = request(host, plan['port'], '/api/health', pinned_der=pinned)
            if status == 200:
                break
        except (OSError, http.client.HTTPException):
            status = None
        if time.monotonic() >= deadline:
            if pinned is not None:
                try:
                    if request(host, plan['port'], '/api/health')[0] == 200:
                        raise ValueError('The installed Control Plane answers plain HTTP: the archive predates HTTPS '
                                         'support. Rebuild it from this release (omit --administrator-archive) or use --no-tls.')
                except (OSError, http.client.HTTPException):
                    pass
            raise ValueError(f'The Control Plane did not become healthy within {timeout} s; inspect '
                             f'{log_file}' + (f' and `journalctl -u {plan["name"]}`' if plan.get('user') else ''))
        time.sleep(1)
    if health.get('status') != 'ok' or health.get('component') != 'mina-control-plane':
        raise ValueError(f'Port {plan["port"]} answers, but not as the MINA Control Plane')
    status, _ = request(host, plan['port'], '/api/session', key=api_key, pinned_der=pinned)
    if status != 200:
        raise ValueError(f'The Control Plane is running but refused the installed owner key (HTTP {status})')
    return health


def local_addresses():
    try:
        result = subprocess.run(['hostname', '-I'], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for item in result.stdout.split():
        try:
            address = ipaddress.ip_address(item.split('%')[0])
        except ValueError:
            continue
        if not address.is_link_local:
            found.append(str(address))
    return found


def public_url(plan, names):
    host = plan['bind']
    if host in ('0.0.0.0', '::'):
        host = names[0] if names else socket.getfqdn()
    if ':' in host:
        host = f'[{host}]'
    scheme = 'https' if plan['tls_mode'] != 'off' else 'http'
    return f'{scheme}://{host}:{plan["port"]}/'


def show_key_once(api_key, key_file, runner):
    if key_file:
        runner.write(key_file, api_key + '\n', 0o600, secret=True)
        print(f'The owner API key was written to {key_file} (root-only).')
        return
    banner = ('\n' + '=' * 72 + '\nOWNER API KEY (shown once; store it in your password manager):\n\n    '
              + api_key + '\n\nIt is kept root-only in the service environment file.\n' + '=' * 72 + '\n')
    try:
        with open('/dev/tty', 'w', encoding='utf-8') as terminal:
            terminal.write(banner)
            return
    except OSError:
        sys.stdout.write(banner)
        sys.stdout.flush()


# ---------------------------------------------------------------- actions --

def prepare_source(context, plan, state, runner):
    """Return the software tree used for the build (bundle extracted under the prefix, or this checkout)."""
    if not context['from_bundle']:
        return Path(context['software']), False
    entry, source = Path(context['entry']), Path(plan['prefix']) / 'software'
    digest = sha256(entry)
    receipt = source / '.mina-transfer-sha256'
    if receipt.is_file() and receipt.read_text(encoding='ascii').strip() == digest:
        return source, True
    if source.exists() and any(source.iterdir()):
        if not (context['upgrade'] or state.get('source_managed')):
            raise ValueError(f'{source} holds another software tree. Re-run with --upgrade to replace it, '
                             'or choose another --prefix.')
        if not (context['upgrade']):
            raise ValueError('This bundle differs from the installed release; re-run with --upgrade')
        previous = source.with_name(f'.software-previous-{int(time.time())}')
        runner.step(f'Replacing the software tree (previous copy kept at {previous} until success)')
        if not runner.dry_run:
            source.rename(previous)
        context['cleanup'].append(previous)
    runner.step(f'Extracting the software bundle to {source}')
    if not runner.dry_run:
        context['extract'](entry, source)
        context['normalize'](source)
    return source, True


def read_version(source):
    try:
        found = (Path(source) / 'VERSION').read_text(encoding='utf-8').strip()
    except OSError:
        return ''
    return found if SEMVER.fullmatch(found) else ''


def bundle_version(context):
    """Version recorded in the transfer ZIP (for --dry-run, before extraction)."""
    if not context.get('from_bundle'):
        return ''
    import zipfile
    try:
        with zipfile.ZipFile(context['entry']) as archive:
            found = archive.read('software/VERSION').decode('utf-8').strip()
    except (OSError, KeyError, zipfile.BadZipFile, UnicodeDecodeError):
        return ''
    return found if SEMVER.fullmatch(found) else ''


def obtain_archive(plan, source, runner, rebuild=False):
    release = plan['release']
    if plan['administrator_archive']:
        archive = Path(plan['administrator_archive'])
        if not archive.is_file():
            raise ValueError(f'Administrator archive not found: {archive}')
        return archive
    archive = Path(source) / f'administrator/release/MinaAdministrator-{release}-Linux-x64.tar.gz'
    if archive.is_file() and not rebuild:
        return archive
    script = Path(source) / 'scripts/build-administrator-linux.sh'
    if runner.dry_run and not script.is_file():
        runner.step(f'Would build the Linux Control Plane {release} from the extracted bundle')
        return archive
    if not script.is_file():
        raise ValueError(f'No Administrator archive and no build script in {source}')
    missing = [tool for tool in ('bash', 'ldd', 'objdump', 'objcopy', 'tar') if not shutil.which(tool)]
    if missing:
        raise ValueError('The Administrator source build needs: ' + ', '.join(missing)
                         + ' (run mina-cp-setup.sh, which installs OS prerequisites)')
    env = os.environ.copy()
    env.update(MINA_PYTHON=sys.executable, MINA_PYPI_INDEX_URL=plan['pip_index_url'], MINA_WHEELHOUSE=plan['wheelhouse'])
    runner.step(f'Building the Linux Control Plane {release} from source (several minutes; needs the package index or a wheelhouse)')
    runner.run(['bash', script, release], env=env)
    if not runner.dry_run and not archive.is_file():
        raise ValueError(f'The build did not produce {archive}')
    return archive


def install_binaries(archive, plan, runner):
    home = Path(plan['home'])
    runner.step(f'Installing the Control Plane executable into {home}')
    if runner.dry_run:
        return
    home.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(home.parent, 0o755)
    staging = Path(tempfile.mkdtemp(prefix='.control-plane-new-', dir=home.parent))
    try:
        with tempfile.TemporaryDirectory(dir=home.parent, prefix='.control-plane-extract-') as extract:
            with tarfile.open(archive) as package:
                package.extractall(extract, filter='data')
            executable = next((path for path in Path(extract).rglob('MinaAdministrator') if path.is_file()), None)
            if executable is None:
                raise ValueError('The archive does not contain the Linux MinaAdministrator executable')
            shutil.copytree(executable.parent, staging, dirs_exist_ok=True)
        shutil.copy2(staging / 'MinaAdministrator', staging / 'mina-control-plane')
        for directory, folders, files in os.walk(staging):
            os.chown(directory, 0, 0)
            os.chmod(directory, 0o755)
            for name in files:
                path = Path(directory) / name
                if path.is_symlink():
                    continue
                os.chown(path, 0, 0)
                os.chmod(path, 0o755 if path.stat().st_mode & 0o111 else 0o644)
        for name in ('MinaAdministrator', 'mina-control-plane'):
            os.chmod(staging / name, 0o755)
        previous = None
        if home.exists():
            previous = home.with_name(f'.control-plane-previous-{int(time.time())}')
            home.rename(previous)
        staging.rename(home)
        if previous:
            shutil.rmtree(previous, ignore_errors=True)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def prepare_tls(plan, state, runner, regenerate=False):
    # plan['user'] is None for an installation by an ordinary account (user_run.py): files stay with that account.
    owner = ('root', plan['user']) if plan['user'] else None
    key_mode = 0o640 if owner else 0o600
    if plan['tls_mode'] == 'off':
        return None
    tls_dir = Path(plan['config_dir']) / 'tls'
    cert, key = tls_dir / 'control-plane.crt', tls_dir / 'control-plane.key'
    runner.directory(tls_dir, 0o750 if owner else 0o700, owner)
    if plan['tls_mode'] == 'supplied':
        cert_source, key_source = Path(plan['tls_cert_source']), Path(plan['tls_key_source'])
        for label, path in (('certificate', cert_source), ('private key', key_source)):
            if not path.is_file():
                raise ValueError(f'TLS {label} not found: {path}')
        try:
            ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert_source, key_source)
        except (ssl.SSLError, OSError) as error:
            raise ValueError(f'The TLS certificate and key do not form a usable pair (an encrypted key is not supported): {error}') from None
        runner.step('Installing the supplied TLS certificate')
        if cert_source.resolve() != cert.resolve():
            runner.write(cert, cert_source.read_text(encoding='ascii'), 0o644, owner)
        if key_source.resolve() != key.resolve():
            runner.write(key, key_source.read_text(encoding='ascii'), key_mode, owner, secret=True)
        return str(cert), str(key)
    if cert.is_file() and key.is_file() and not regenerate and state.get('tls_mode') == 'self-signed':
        runner.step(f'Reusing the self-signed certificate {cert}')
        if not runner.dry_run:
            if owner:
                shutil.chown(key, *owner)
            os.chmod(key, key_mode)
        return str(cert), str(key)
    if not shutil.which('openssl'):
        raise ValueError('openssl is required to generate the self-signed certificate (or pass --tls-cert/--tls-key)')
    dns, ips = certificate_names(plan, addresses=local_addresses())
    runner.step('Generating a self-signed TLS certificate for ' + ', '.join(dns + ips))
    if not runner.dry_run:
        with tempfile.TemporaryDirectory(dir=tls_dir) as work:
            new_cert, new_key = Path(work) / 'cert.pem', Path(work) / 'key.pem'
            subprocess.run(openssl_command(new_cert, new_key, dns, ips), check=True, capture_output=True)
            for path, mode in ((new_key, key_mode), (new_cert, 0o644)):
                if owner:
                    shutil.chown(path, *owner)
                os.chmod(path, mode)
            os.replace(new_key, key)
            os.replace(new_cert, cert)
    return str(cert), str(key)


def ensure_user(plan, runner):
    import pwd
    try:
        pwd.getpwnam(plan['user'])
        return False
    except KeyError:
        pass
    shell = '/usr/sbin/nologin' if Path('/usr/sbin/nologin').exists() else '/sbin/nologin'
    runner.step(f'Creating the system account {plan["user"]}')
    runner.run(['useradd', '--system', '--user-group', '--home-dir', plan['data_dir'], '--no-create-home',
                '--shell', shell, '--comment', 'MINA Control Plane', plan['user']])
    return True


def chown_tree(path, user):
    for directory, folders, files in os.walk(path):
        shutil.chown(directory, user, user)
        for name in files:
            target = Path(directory) / name
            if not target.is_symlink():
                shutil.chown(target, user, user)


def unit_path(plan):
    return Path('/etc/systemd/system') / f'{plan["name"]}.service'


def install(args, context):
    runner = Runner(args.dry_run)
    if os.geteuid() != 0 and not args.dry_run:
        raise ValueError('Run the setup as root (sudo), or without sudo run ./mina-control-plane.sh &')
    if not systemd_available():
        if not args.dry_run:
            raise ValueError('systemd is required for the service installation; without it run ./mina-control-plane.sh & with your own account')
        print('WARNING: systemd was not detected', file=sys.stderr)
    answers = answer_values(args.answer_file) if args.answer_file else {}
    config_dir = Path(args.config_dir or answers.get('config_dir') or f'/etc/{args.name or answers.get("name") or DEFAULT_NAME}')
    state = load_state(config_dir)
    if args.upgrade and not state:
        raise ValueError(f'No installation found in {config_dir}; run without --upgrade to install')
    plan = resolve(args, answers, state)
    context.update(upgrade=args.upgrade, cleanup=[])

    print(f'MINA Control Plane one-step setup ({"upgrade" if args.upgrade else "repair/re-run" if state else "new installation"})')
    print(f'  service {plan["name"]}  account {plan["user"]}  install {plan["home"]}')
    print(f'  data {plan["data_dir"]}  logs {plan["log_dir"]}  config {plan["config_dir"]}')
    print(f'  listener {plan["bind"]}:{plan["port"]}  TLS {plan["tls_mode"]}  firewall {plan["firewall"]}'
          f'  local runtime {"yes" if plan["local_runtime"] else "no"}')
    if plan['insecure_remote']:
        print('WARNING: plain HTTP on a non-loopback address sends the owner key unencrypted. Use TLS for remote access.',
              file=sys.stderr)
    if not args.unattended and not args.dry_run and sys.stdin.isatty():
        if input('Continue? [Y/n] ').strip().lower() not in ('', 'y', 'yes'):
            raise ValueError('Cancelled')

    # Pre-flight checks that must pass before anything changes.
    if plan['tls_mode'] == 'self-signed' and not shutil.which('openssl'):
        raise ValueError('openssl is required for the self-signed certificate (or pass --tls-cert/--tls-key or --no-tls)')
    was_active = systemd_available() and service_active(plan['name'])
    previous_port = state.get('port')
    if port_in_use(plan['port'], probe_host(plan['bind'])) and not (was_active and previous_port == plan['port']):
        raise ValueError(f'Port {plan["port"]} is already in use by another program; choose --port')

    source, managed = prepare_source(context, plan, state, runner)
    if not plan['release']:
        plan['release'] = read_version(source) or bundle_version(context) or state.get('release') or '1.0.0'

    retained = load_retained(plan['config_dir'])
    created_user = ensure_user(plan, runner) or state.get('created_user', False) or \
        (retained.get('created_user', False) and retained.get('user') == plan['user'])
    owner = (plan['user'], plan['user'])
    runner.step('Preparing directories')
    runner.directory(plan['config_dir'], 0o750, ('root', plan['user']))
    runner.directory(plan['data_dir'], 0o750, owner)
    runner.directory(plan['log_dir'], 0o750, owner)
    if not runner.dry_run and Path(plan['data_dir']).is_dir():
        chown_tree(plan['data_dir'], plan['user'])

    env_path = Path(plan['config_dir']) / ENV_FILE
    existing_env = parse_env_file(env_path.read_text(encoding='utf-8')) if env_path.is_file() else {}
    api_key, secret_key, generated = ensure_keys(existing_env, plan['api_key'], plan['secret_key'])
    # A generated key is shown once, after a successful start. If an earlier run
    # failed before that point, the stored (still unseen) key is shown now.
    key_generated = generated or (state.get('key_generated', False) and existing_env.get('MINA_ADMIN_API_KEY') == api_key)
    must_show = key_generated and (generated or not state.get('key_shown', False))
    if not state and existing_env and not generated:
        must_show = False  # keys kept from an uninstalled installation: never re-displayed

    tls_files = prepare_tls(plan, state, runner, args.regenerate_cert)

    archive = obtain_archive(plan, source, runner, args.rebuild)
    archive_digest = sha256(archive) if Path(archive).is_file() else ''
    binaries_current = archive_digest and archive_digest == state.get('archive_sha256') \
        and (Path(plan['home']) / 'mina-control-plane').is_file()
    if binaries_current:
        runner.step('The installed executable is current')
    else:
        if was_active:
            runner.step('Stopping the running service for the software update')
            runner.run(['systemctl', 'stop', plan['name']])
        install_binaries(archive, plan, runner)

    runtime = None
    if plan['local_runtime']:
        runner.step('Installing the local Integration Runtime (Data Plane "localhost")')
        env = os.environ.copy()
        env.update(MINA_INSTALL_ROOT=plan['prefix'], MINA_SOURCE_ROOT=str(source), MINA_PYTHON=sys.executable,
                   MINA_DRIVER_HOME=str(Path(plan['prefix']) / 'drivers'), MINA_PYPI_INDEX_URL=plan['pip_index_url'],
                   MINA_WHEELHOUSE=plan['wheelhouse'], MINA_INSTALL_DB2='false', MINA_BUILD_JAVA_BRIDGE='false',
                   MINA_JAVA_BRIDGE_HOME=str(Path(source) / 'java-bridge/build'))
        runner.run(['bash', Path(source) / 'scripts/linux/install-runtime.sh'], env=env)
        runtime = runtime_environment(plan, source)
        for folder in (Path(plan['data_dir']) / 'runtime', Path(plan['log_dir']) / 'runtime'):
            runner.directory(folder, 0o750, owner)

    runner.step(f'Writing {env_path} (root-only)')
    runner.write(env_path, env_file_text(service_environment(plan, api_key, secret_key, tls_files, runtime)), 0o600,
                 ('root', 'root'), secret=True)

    runner.step(f'Registering the systemd service {plan["name"]}')
    append_output = systemd_version() >= 240
    runner.write(unit_path(plan), service_unit(plan, append_output), 0o644)
    if not append_output:
        print(f'    systemd < 240: service output goes to the journal (journalctl -u {plan["name"]})')
    if Path('/etc/logrotate.d').is_dir():
        runner.write(Path('/etc/logrotate.d') / plan['name'], logrotate_text(plan), 0o644)
    runner.run(['systemctl', 'daemon-reload'])
    runner.run(['systemctl', 'enable', plan['name']], quiet=True)

    firewall_rule = state.get('firewall_rule')
    if firewall_rule and (plan['firewall'] == 'off' or firewall_rule.get('port') != plan['port']):
        runner.step(f'Removing the previous firewall rule for port {firewall_rule.get("port")}')
        for command in firewall_commands(firewall_rule.get('tool'), firewall_rule.get('port'), remove=True):
            runner.run(command, check=False)
        firewall_rule = None
    if plan['firewall'] != 'off' and not is_loopback(plan['bind']):
        tool = detect_firewall()
        if tool:
            runner.step(f'Opening TCP {plan["port"]} in {tool}')
            for command in firewall_commands(tool, plan['port']):
                runner.run(command)
            firewall_rule = {'tool': tool, 'port': plan['port']}
        elif plan['firewall'] == 'on':
            print('WARNING: --firewall was requested but neither ufw nor firewalld is active', file=sys.stderr)

    new_state = {key: plan[key] for key in ('name', 'user', 'prefix', 'data_dir', 'log_dir', 'config_dir', 'bind',
                                            'port', 'tls_mode', 'tls_hostnames', 'firewall', 'release', 'local_runtime')}
    new_state.update(archive_sha256=archive_digest, source_managed=managed or state.get('source_managed', False),
                     source=str(source), created_user=created_user, firewall_rule=firewall_rule,
                     key_generated=key_generated, key_shown=state.get('key_shown', False) and not generated, installed_at=state.get('installed_at') or
                     time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), updated_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
    if plan['administrator_archive']:
        new_state['administrator_archive'] = plan['administrator_archive']
    runner.write(Path(plan['config_dir']) / STATE_FILE, json.dumps(new_state, indent=2) + '\n', 0o600)

    log_file = Path(plan['log_dir']) / 'administrator.log'
    if plan['start']:
        runner.step('Starting the service')
        runner.run(['systemctl', 'restart', plan['name']])
        if not runner.dry_run:
            runner.step('Health check (authenticated' + (', certificate pinned)' if tls_files else ')'))
            health = health_check(plan, api_key, tls_files[0] if tls_files else None, log_file)
            print(f'    healthy: version {health.get("version") or plan["release"]}')
    for leftover in context['cleanup']:
        runner.remove(leftover)

    names = certificate_names(plan)[0] if plan['tls_mode'] != 'off' else []
    print()
    print(f'MINA Control Plane {"ready" if plan["start"] else "installed (not started)"}: {public_url(plan, names)}')
    if tls_files:
        fingerprint = hashlib.sha256(first_certificate_der(tls_files[0])).hexdigest() if Path(tls_files[0]).is_file() else ''
        print(f'  certificate: {tls_files[0]}' + (f'  (SHA-256 {fingerprint[:32]}...)' if fingerprint else ''))
        if plan['tls_mode'] == 'self-signed':
            print('  Data Planes and Studio: copy that certificate and use it as the CA bundle (ca_bundle).')
    print(f'  service: systemctl status {plan["name"]}   logs: {log_file}')
    print(f'  keys: {env_path} (root-only; back it up with the data directory {plan["data_dir"]})')
    if must_show and not runner.dry_run:
        show_key_once(api_key, args.key_file, runner)
        new_state['key_shown'] = True
        runner.write(Path(plan['config_dir']) / STATE_FILE, json.dumps(new_state, indent=2) + '\n', 0o600)
    elif not runner.dry_run:
        print('  owner API key: unchanged (sudo grep MINA_ADMIN_API_KEY ' + str(env_path) + ')')


def uninstall(args, context):
    runner = Runner(args.dry_run)
    if os.geteuid() != 0 and not args.dry_run:
        raise ValueError('Run the setup as root (sudo)')
    name = args.name or DEFAULT_NAME
    config_dir = Path(args.config_dir or f'/etc/{name}')
    state = load_state(config_dir)
    retained = load_retained(config_dir)
    plan = {**{'name': name, 'user': DEFAULT_USER, 'prefix': DEFAULT_PREFIX, 'data_dir': f'/var/lib/{name}',
               'log_dir': f'/var/log/{name}', 'config_dir': str(config_dir)}, **retained, **state}
    unit = unit_path(plan)
    if not state and not unit.exists():
        if not (args.purge and retained):
            print(f'No {name} installation found in {config_dir}')
            return
        state = {}  # software already removed; purge what an earlier --uninstall kept
    if args.purge and not args.unattended and not args.dry_run:
        if not sys.stdin.isatty():
            raise ValueError('--purge deletes data and keys permanently; add --unattended to confirm without a prompt')
        answer = input(f'Permanently delete {plan["data_dir"]}, {plan["config_dir"]} (keys) and {plan["log_dir"]}? '
                       'Type "delete" to confirm: ')
        if answer.strip() != 'delete':
            raise ValueError('Cancelled')
    runner.step(f'Stopping and removing the service {name}')
    if systemd_available():
        runner.run(['systemctl', 'disable', '--now', name], check=False, quiet=True)
    runner.remove(unit)
    runner.remove(Path('/etc/logrotate.d') / name)
    if systemd_available():
        runner.run(['systemctl', 'daemon-reload'], check=False)
    rule = state.get('firewall_rule')
    if rule:
        runner.step(f'Removing the firewall rule for TCP {rule.get("port")}')
        for command in firewall_commands(rule.get('tool'), rule.get('port'), remove=True):
            runner.run(command, check=False)
    prefix = Path(plan['prefix'])
    runner.step(f'Removing the software under {prefix}')
    runner.remove(prefix / 'control-plane')
    if state.get('source_managed'):
        runner.remove(prefix / 'software')
    if state.get('local_runtime'):
        runner.remove(prefix / 'runtime')
    if prefix.is_dir() and not runner.dry_run:
        for leftover in prefix.glob('.control-plane-*'):
            runner.remove(leftover)
        try:
            prefix.rmdir()
        except OSError:
            pass
    runner.remove(config_dir / STATE_FILE)
    if args.purge:
        runner.step('Purging data, keys, certificates and logs')
        for path in (plan['data_dir'], plan['config_dir'], plan['log_dir']):
            runner.remove(path)
        if state.get('created_user') or retained.get('created_user'):
            runner.run(['userdel', plan['user']], check=False)
        print(f'{name} removed completely.')
    else:
        # Remember what a later reinstall or --purge needs (no secrets).
        runner.write(config_dir / RETAINED_FILE, json.dumps(
            {key: plan.get(key) for key in ('user', 'data_dir', 'log_dir', 'config_dir', 'created_user')}, indent=2) + '\n', 0o600)
        print(f'{name} removed. Kept: data {plan["data_dir"]}, keys/certificates {plan["config_dir"]}, logs {plan["log_dir"]}.')
        print('Re-running the setup reuses them; --uninstall --purge deletes them.')


def main(argv, *, entry, from_bundle, software, extract, normalize):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.purge and not args.uninstall:
        parser.error('--purge is only valid with --uninstall')
    if sys.platform != 'linux' and not args.dry_run:
        raise ValueError('The one-step Control Plane setup runs on Linux; use scripts/control-plane-setup.ps1 on Windows')
    os.umask(0o022)
    context = {'entry': entry, 'from_bundle': from_bundle, 'software': software, 'extract': extract, 'normalize': normalize}
    (uninstall if args.uninstall else install)(args, context)
