"""``--check-connections`` and ``--show-config`` of an exported application.

Both answer deployment questions without running a task. The connection check
opens a TCP connection to each server the packaged tasks use (and completes the
TLS handshake where the connection starts with one). It never signs in, sends a
request or reads data, so it is safe against production systems. The
configuration report says which value every property ends up with and where it
came from; secrets are masked.
"""
from __future__ import annotations

import json
import re
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlsplit

MASK = '********'
DATABASE_PORTS = {'postgresql': 5432, 'postgres': 5432, 'mysql': 3306, 'mariadb': 3306, 'oracle': 1521,
                  'sqlserver': 1433, 'mssql': 1433, 'db2': 50000, 'databricks': 443, 'snowflake': 443}
_SECRET_KEY = re.compile(r'(?i)(password|passwd|pwd|passcode|passphrase|authorization|cookie|secret|private[-_]?key|credentials?|api[-_]?key|access[-_]?key'
                         r'|client[-_]?secret|token|sas[-_]?key|serviceaccountjson|connectionstring|authorizationcode)$')
# Names of properties the export itself treats as secrets (app.main.PACKAGE_SECRET_NAME), wherever the word stands.
_SECRET_PROPERTY = re.compile(r'(?i)password|passwd|secret|token|private.?key|credential|service.?account|api.?key$|access.?key$')
# user:password@ of a URL. A password may contain @, or / when the text after the colon is no port.
_URL_LOGIN = re.compile(r'(?<=://)(?:[^/?#\s]+|[^/:@\s\[]+:(?!\d+(?:[/?,]|$))\S+)(?=@)')
_ORACLE_LOGIN = re.compile(r'(?i)(?<=jdbc:oracle:)(\w+:)[^/@\s]+/\S+(?=@)')
_URL_SECRET = re.compile(r'(?i)((?:^|[?&;])\s*(?:[\w.-]*(?:password|pwd|passwd|token|secret|api[-_]?key|access[-_]?key)|sig)\s*=)[^&;\s]+')
_REFERENCE = re.compile(r'\$\{[^{}]+\}')


class Unresolved(ValueError):
    """An address that cannot be checked; the message says why."""


def _yes(value: Any) -> bool:
    return str(value).strip().lower() in ('true', '1', 'yes', 'on')


def _text(value: Any) -> str:
    return '' if value is None else str(value).strip()


def _port(value: Any, default: int) -> int:
    text = _text(value)
    if not text:
        return default
    try:
        port = int(float(text)) if re.fullmatch(r'\d+\.0+', text) else int(text)
    except ValueError:
        raise Unresolved(f'Port {text!r} is not a number') from None
    if not 1 <= port <= 65535:
        raise Unresolved(f'Port {port} is not between 1 and 65535')
    return port


def _host_port(text: str, default: int | None) -> tuple[str, int]:
    """``host``, ``host:port``, ``[::1]:port`` or a bare IPv6 address."""
    text = text.strip().rsplit('@', 1)[-1]
    bracketed = re.fullmatch(r'\[([^\]]+)\](?::(\S+))?', text)
    if bracketed:
        host, port = bracketed[1], bracketed[2]
    elif text.count(':') > 1:
        host, port = text, None
    else:
        host, _, port = text.partition(':')
    if not host:
        raise Unresolved('No host name is configured')
    if not port and default is None:
        raise Unresolved(f'No port is configured for {host}')
    return host, _port(port, default or 0)


def _url(text: str, defaults: dict[str, int]) -> tuple[str, str, int]:
    try:
        parts = urlsplit(text if '://' in text else f'//{text}')
        netloc = parts.netloc
    except ValueError:
        raise Unresolved('The URL is not valid') from None
    scheme = (parts.scheme or '').lower()
    host, port = _host_port(netloc, defaults.get(scheme))
    return scheme, host, port


def _endpoint(role: str, host: str, port: int, tls: bool = False, **extra) -> dict[str, Any]:
    return {'role': role, 'host': host, 'port': port, 'tls': tls, **extra}


def _http(config: dict, role: str = 'server', key: str = 'baseUrl') -> list[dict]:
    text = _text(config.get(key))
    if not text:
        if not _text(config.get('host')):
            raise Unresolved('No base URL is configured')
        secure = _yes(config.get('tlsEnabled')) or _text(config.get('scheme')).lower() == 'https'
        text = f'{"https" if secure else "http"}://{config["host"]}' + (f':{_text(config.get("port"))}' if _text(config.get('port')) else '')
    proxy = _text(config.get('proxyUrl')) or (f'http://{config["proxyHost"]}:{_text(config.get("proxyPort")) or 8080}'
                                              if _text(config.get('proxyHost')) else '')
    scheme, host, port = _url(text, {'http': 80, 'https': 443, '': 80})
    if proxy:
        # Only the proxy is reachable from here; it opens the connection to the server.
        secure, host, port = _url(proxy, {'http': 80, 'https': 443, '': 8080})
        return [_endpoint('proxy', host, port, secure == 'https')]
    return [_endpoint(role, host, port, scheme == 'https')]


def _database(config: dict) -> list[dict]:
    driver = _text(config.get('driver')).lower()
    url = _text(config.get('url'))
    if driver == 'databricks' or _text(config.get('serverHostname')):
        host, port = _host_port(_text(config.get('serverHostname') or config.get('host')), 443)
        return [_endpoint('database', host, port, True)]
    text = url.removeprefix('jdbc:')
    if driver.startswith('sqlite') or text.lower().startswith(('sqlite', ':memory:')) or text.lower().endswith(('.db', '.sqlite', '.sqlite3')):
        raise Unresolved('A SQLite database is a local file')
    kind = next((name for name in DATABASE_PORTS if driver.startswith(name) or text.lower().startswith(name)), '')
    default = DATABASE_PORTS.get(kind)
    if text.lower().startswith('oracle:') and '@' in text:
        address = text.split('@', 1)[1]
        if address.startswith('('):  # a full TNS descriptor
            hosts = re.findall(r'(?i)\(\s*HOST\s*=\s*([^)\s]+)\s*\)\s*\(\s*PORT\s*=\s*(\d+)', address)
            if not hosts:
                raise Unresolved('The Oracle descriptor names no host and port')
            return [_endpoint('database', host, _port(port, 1521), group='database') for host, port in hosts]
        address = address.removeprefix('tcp:').removeprefix('//')
        address = re.split(r'[/?]', address, maxsplit=1)[0]
        parts = address.split(':')
        return [_endpoint('database', *_host_port(':'.join(parts[:2]), 1521))]
    if '://' in text:
        netloc = re.split(r'[/;?]', text.split('://', 1)[1], maxsplit=1)[0]
        if netloc:
            found = []
            for part in netloc.rsplit('@', 1)[-1].split(','):
                part = part.split('\\', 1)[0]  # sqlserver://host\instance
                host, port = _host_port(part, default)
                if part.count(':') == 0:
                    named = re.search(r'(?i);port(?:number)?=(\d+)', text)
                    port = _port(named[1], port) if named else port
                found.append(_endpoint('database', host, port, group='database'))
            return found
    if not _text(config.get('host')):
        raise Unresolved('No database host is configured')
    return [_endpoint('database', *_host_port(_text(config['host']), _port(config.get('port'), default) if default or _text(config.get('port')) else None))]


def _brokers(text: str, default: int | None, tls: bool, role: str = 'broker') -> list[dict]:
    servers = [part for part in re.split(r'[,;\s]+', text) if part]
    if not servers:
        raise Unresolved('No broker address is configured')
    return [_endpoint(role, *_host_port(server.split('://', 1)[-1].split('/', 1)[0], default), tls, group='broker') for server in servers]


def _kafka(config: dict) -> list[dict]:
    found = _brokers(_text(config.get('bootstrapServers')), 9092, _text(config.get('securityProtocol')).upper() in ('SSL', 'SASL_SSL'))
    if _text(config.get('schemaRegistryUrl')):
        found += _http({'baseUrl': config['schemaRegistryUrl'].split(',')[0]}, 'schema registry')
    if 'OAUTH' in _text(config.get('authenticationType') or config.get('saslMechanism')).upper() and _text(config.get('oauthTokenUrl')):
        found += _http({'baseUrl': config['oauthTokenUrl']}, 'token server')
    return found


def _jms(config: dict) -> list[dict]:
    jndi = _text(config.get('connectionFactoryType')).lower() == 'jndi' or 'jboss' in _text(config.get('provider')).lower()
    url = _text(config.get('jndiProviderUrl') if jndi else config.get('serverUrl')) or _text(config.get('serverUrl') or config.get('jndiProviderUrl'))
    failover = re.fullmatch(r'(?i)failover:(?://)?\(?(.*?)\)?(?:\?[^)]*)?', url)
    if failover:
        url = failover[1]
    if url.lower().startswith('vm:'):
        raise Unresolved('The broker runs inside the application')
    defaults = {'tcp': 7222 if 'tibjmsnaming' in url.lower() or not config.get('provider') else 61616, 'ssl': 7243, 'http': 8080, 'https': 8443,
                'remote+http': 8080, 'http-remoting': 8080, 'https-remoting': 8443, 'remote+https': 8443, 'jnp': 1099, 'remote': 4447,
                'tibjmsnaming': 7222}
    found = []
    for part in (item.strip() for item in url.split(',')):
        if part:
            scheme = part.split('://', 1)[0].lower() if '://' in part else 'tcp'
            address = re.split(r'[/?]', part.split('://', 1)[-1], maxsplit=1)[0]
            # TLS of a JMS client uses the Java trust store: only the port is checked here.
            found.append(_endpoint('broker', *_host_port(address, defaults.get(scheme)), group='broker'))
    if not found:
        raise Unresolved('No broker address is configured')
    return found


def _amqp(config: dict) -> list[dict]:
    connection = re.search(r'(?i)Endpoint\s*=\s*\w+://([^/;\s]+)', _text(config.get('connectionString')))
    secure = _yes(config.get('sslEnabled'))
    if connection:
        host, _ = _host_port(connection[1], 5671)
        return [_endpoint('broker', host, 5671, True)]
    text = _text(config.get('hostPort') or config.get('host'))
    azure = 'azure' in _text(config.get('brokerType')).lower() or _host_name(text).endswith('.servicebus.windows.net')
    if azure:
        host, _ = _host_port(re.split(r'[/,]', text.split('://', 1)[-1], maxsplit=1)[0], 5671)
        return [_endpoint('broker', host, 5671, True)]
    first = text.split(',')[0].strip()
    secure = secure or first.lower().startswith('amqps://')
    return _brokers(first, _port(config.get('port'), 5671 if secure else 5672), secure)


def _host_name(text: str) -> str:
    return text.split('://', 1)[-1].split('/', 1)[0].split(':', 1)[0].lower()


def _sap(config: dict, listens: bool) -> list[dict]:
    number = _text(config.get('systemNumber')).zfill(2)
    router = _text(config.get('sapRouter') or config.get('saprouter'))
    if router:
        hops = re.findall(r'(?i)/H/([^/]+)(?:/S/([^/]+))?', router)
        if not hops:
            raise Unresolved('The SAP router string has no /H/ host')
        return [_endpoint('SAP router', *_host_port(hops[0][0], _sap_port(hops[0][1], 3299)))]
    found = []
    if _text(config.get('messageServerHost')):
        system = _text(config.get('systemId')).upper()
        try:
            port = socket.getservbyname(f'sapms{system}') if system else 3600
        except OSError:
            port = 3600
        found.append(_endpoint('message server', *_host_port(_text(config['messageServerHost']), port)))
    elif _text(config.get('applicationServerHost')):
        if not re.fullmatch(r'\d\d', number):
            raise Unresolved('The SAP system number must have two digits')
        found.append(_endpoint('application server', *_host_port(_text(config['applicationServerHost']), 3300 + int(number))))
    if listens and _text(config.get('gatewayHost')):
        found.append(_endpoint('gateway', *_host_port(_text(config['gatewayHost']),
                                                      _sap_port(config.get('gatewayService'), 3300 + int(number) if number.isdigit() else 3300))))
    if not found:
        raise Unresolved('No SAP server is configured')
    return found


def _sap_port(value: Any, default: int) -> int:
    """A SAP service: a number, or a name such as sapgw00 or sapdp99."""
    text = _text(value).lower()
    named = re.fullmatch(r'sap(gw|dp)(\d\d)', text)
    if named:
        return (3300 if named[1] == 'gw' else 3200) + int(named[2])
    return _port(text, default)


def _pubsub(config: dict) -> list[dict]:
    if _text(config.get('emulatorHost')):
        return [_endpoint('emulator', *_host_port(_text(config['emulatorHost']).split('://', 1)[-1].rstrip('/'), 8085))]
    text = _text(config.get('endpoint')) or 'pubsub.googleapis.com:443'
    return [_endpoint('server', *_host_port(text.split('://', 1)[-1].split('/', 1)[0], 443), True)]


def _snowflake(config: dict) -> list[dict]:
    account = re.sub(r'(?i)\.snowflakecomputing\.com.*$', '', _text(config.get('account')).split('://', 1)[-1])
    if not account:
        raise Unresolved('No Snowflake account is configured')
    return [_endpoint('server', f'{account.lower()}.snowflakecomputing.com', 443, True)]


def _mail(kind: str, config: dict) -> list[dict]:
    security = _text(config.get('security')).lower() or ('ssl' if kind == 'imap' else 'starttls')
    default = {'ssl': 993}.get(security, 143) if kind == 'imap' else {'ssl': 465, 'none': 25}.get(security, 587)
    if not _text(config.get('host')):
        raise Unresolved('No mail server is configured')
    return [_endpoint('server', *_host_port(_text(config['host']), _port(config.get('port'), default)), security == 'ssl')]


def _directory(config: dict) -> list[dict]:
    urls = _text(config.get('url')).split()
    if not urls:
        raise Unresolved('No LDAP URL is configured')
    found = []
    for url in urls:
        scheme, host, port = _url(url, {'ldap': 389, 'ldaps': 636, '': 389})
        found.append(_endpoint('directory', host, port, scheme == 'ldaps', group='directory'))
    return found


def _files(kind: str, config: dict) -> list[dict]:
    if not _text(config.get('host')):
        raise Unresolved('No server is configured')
    implicit = kind == 'ftp' and _yes(config.get('implicitTls'))
    default = 22 if kind == 'sftp' else 990 if implicit else 21
    return [_endpoint('server', *_host_port(_text(config['host']), _port(config.get('port'), default)), implicit)]


def endpoints(kind: str, config: dict, *, listens: bool = False) -> list[dict[str, Any]]:
    """Servers a connection opens, or ``Unresolved`` with the reason there is none to check.

    Endpoints that share a ``group`` stand in for each other: one that answers
    is enough (Kafka bootstrap servers, a fault-tolerant EMS pair)."""
    if _text(config.get('mode')).lower() == 'memory':
        raise Unresolved('Runs in memory')
    if kind == 'http':
        found = _http(config)
    elif kind == 'jdbc':
        found = _database(config)
    elif kind == 'kafka':
        found = _kafka(config)
    elif kind in ('ems', 'jms'):
        found = _jms(config)
    elif kind == 'amqp':
        found = _amqp(config)
    elif kind == 'sap':
        found = _sap(config, listens)
    elif kind == 'pubsub':
        found = _pubsub(config)
    elif kind == 'snowflake':
        found = _snowflake(config)
    elif kind in ('smtp', 'imap'):
        found = _mail(kind, config)
    elif kind == 'ldap':
        found = _directory(config)
    elif kind in ('ftp', 'sftp'):
        found = _files(kind, config)
    elif kind == 'trading_partner':
        if not _text(config.get('endpointUrl')):
            raise Unresolved('No partner URL is configured')
        found = _http({'baseUrl': config['endpointUrl']}, 'partner')
    else:
        raise Unresolved('Opens no network connection')
    for item in found:
        if '${' in item['host'] or not item['host'].strip('.'):
            raise Unresolved('The address is not known before a task runs')
    return found


def _certificate(host: str, port: int, timeout: float, ca_file: str | None, verify: bool, raw: socket.socket) -> dict[str, Any]:
    context = ssl.create_default_context(cafile=ca_file or None)
    if not verify:
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    raw.settimeout(timeout)
    with context.wrap_socket(raw, server_hostname=host) as secure:
        result = {'tlsVersion': secure.version()}
        until = (secure.getpeercert() or {}).get('notAfter')
        if until:
            expires = ssl.cert_time_to_seconds(until)
            result['certificateExpires'] = time.strftime('%Y-%m-%d', time.gmtime(expires))
            result['certificateDaysLeft'] = int((expires - time.time()) // 86400)
        return result


def probe(endpoint: dict[str, Any], timeout: float = 5.0, *, ca_file: str | None = None, verify: bool = True) -> dict[str, Any]:
    """Connect once. The result never contains anything but the address and the outcome."""
    host, port = endpoint['host'], endpoint['port']
    report = {'role': endpoint['role'], 'host': host, 'port': port}
    started = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout) as raw:
            report['connectMs'] = round((time.perf_counter() - started) * 1000, 1)
            if endpoint['tls']:
                report.update(_certificate(host, port, timeout, ca_file, verify, raw))
        return {**report, 'status': 'reachable'}
    except ssl.SSLCertVerificationError as error:
        return {**report, 'status': 'certificate_rejected', 'message': error.verify_message or 'The certificate is not trusted'}
    except ssl.SSLError as error:
        return {**report, 'status': 'tls_failed', 'message': f'The TLS handshake failed: {error.reason or "protocol error"}'}
    except socket.gaierror:
        return {**report, 'status': 'unknown_host', 'message': f'The host name {host} cannot be resolved'}
    except TimeoutError:
        return {**report, 'status': 'timed_out', 'message': f'No answer within {timeout:g} seconds; a firewall may block the port'}
    except ConnectionRefusedError:
        return {**report, 'status': 'refused', 'message': 'The host answers but nothing listens on this port'}
    except UnicodeError:
        return {**report, 'status': 'unknown_host', 'message': 'The host name is not valid'}
    except OSError as error:
        # A truncated handshake or a dropped connection arrives here too.
        return {**report, 'status': 'failed', 'message': error.strerror or type(error).__name__}


def _mentions(value: Any, text: str) -> bool:
    if isinstance(value, dict):
        return any(_mentions(item, text) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_mentions(item, text) for item in value)
    return isinstance(value, str) and (value == text or value.strip('"\'') == text)


def usage(project, properties: dict[str, Any], starter_event) -> dict[str, dict[str, Any]]:
    """Per connection id: the tasks that use it, and whether a starter or an activity does."""
    from .engine.mapper import fill_properties

    def filled(value):
        if isinstance(value, dict):
            return {key: filled(item) for key, item in value.items()}
        if isinstance(value, list):
            return [filled(item) for item in value]
        return fill_properties(value, properties) if isinstance(value, str) and '${' in value else value

    found = {resource.id: {'tasks': [], 'listens': False, 'calls': False} for resource in project.resources}
    for task in project.tasks:
        event = starter_event(task) if task.kind == 'starter' else None
        for item in [*task.activities, *(getattr(task, 'groups', None) or [])]:
            config = filled(getattr(item, 'config', None) or {})
            for identity, row in found.items():
                if _mentions(config, identity):
                    if task.name not in row['tasks']:
                        row['tasks'].append(task.name)
                    answers = item is event or getattr(item, 'type', '') in ('http_listener', 'http_response')
                    row['listens' if answers else 'calls'] = True
    # A connection used only through another one (a TID manager, an HTTP connection's sign-in) counts as used.
    for resource in project.resources:
        for identity, row in found.items():
            if identity != resource.id and found[resource.id]['tasks'] and not row['tasks'] and _mentions(filled(resource.config), identity):
                row['tasks'].append(f'connection {resource.name}')
                row['calls'] = True
    return found


def check_connections(project, properties: dict[str, Any], starter_event, *, timeout: float = 5.0, prober=probe) -> dict[str, Any]:
    from .engine.mapper import fill_properties

    def filled(value):
        if isinstance(value, dict):
            return {key: filled(item) for key, item in value.items()}
        if isinstance(value, list):
            return [filled(item) for item in value]
        return fill_properties(value, properties) if isinstance(value, str) and '${' in value else value

    uses = usage(project, properties, starter_event)
    rows, jobs = [], []
    for resource in project.resources:
        row = {'id': resource.id, 'name': resource.name, 'type': resource.type, 'usedBy': uses[resource.id]['tasks'], 'endpoints': []}
        rows.append(row)
        config = filled(resource.config)
        used = uses[resource.id]
        try:
            if not used['tasks']:
                raise Unresolved('No packaged task uses this connection')
            if resource.type == 'http' and (_text(config.get('connectorMode')).lower() == 'server' or used['listens'] and not used['calls']):
                raise Unresolved('The application listens here itself')
            if resource.type == 'http' and used['calls'] and not _text(config.get('baseUrl')) and used['listens']:
                raise Unresolved('The application listens here itself')
            targets = endpoints(resource.type, config, listens=used['listens'])
        except Unresolved as reason:
            row.update(status='skipped', message=str(reason))
            continue
        ca_file = next((_text(config.get(key)) for key in ('caFile', 'tlsCaFile', 'certificateAuthorityFile', 'sslCaLocation', 'schemaRegistryCaLocation',
                                                           'caCertificateFile') if _text(config.get(key))), None)
        if ca_file and ca_file.startswith('project:/'):  # a file of the project (Resources > Files)
            from .engine.project_files import resolve_file
            try:
                ca_file = resolve_file(ca_file, project)
            except ValueError as error:
                row.update(status='unreachable', message=str(error))
                continue
        verify = _text(config.get('verifyTls')).lower() not in ('false', '0', 'no', 'off')
        jobs += [(row, target, ca_file, verify) for target in targets]
    if jobs:
        with ThreadPoolExecutor(max_workers=min(16, len(jobs))) as pool:
            results = list(pool.map(lambda job: prober(job[1], timeout, ca_file=job[2], verify=job[3]), jobs))
        groups: dict[int, dict[Any, list[bool]]] = {}
        for index, ((row, target, _, _), result) in enumerate(zip(jobs, results)):
            row['endpoints'].append(result)
            groups.setdefault(id(row), {}).setdefault(target.get('group') or index, []).append(result['status'] == 'reachable')
        for row in rows:
            if row['endpoints']:
                answers = groups[id(row)].values()
                everyone = all(all(group) for group in answers)
                row['status'] = 'reachable' if everyone else 'degraded' if all(any(group) for group in answers) else 'unreachable'
    counts = {name: sum(row['status'] == name for row in rows) for name in ('reachable', 'degraded', 'unreachable', 'skipped')}
    return {'ready': not counts['unreachable'], 'environment': project.active_environment, **counts, 'connections': rows}


# ------------------------------------------------------------- configuration

def masked(key: str, value: Any, *, secret: bool = False) -> Any:
    if isinstance(value, dict):
        return {name: masked(str(name), item, secret=secret) for name, item in value.items()}
    if isinstance(value, list):
        return [masked(key, item, secret=secret) for item in value]
    if value in (None, ''):
        return value
    if secret or _SECRET_KEY.search(key):
        # A reference names a property and gives nothing away.
        return value if isinstance(value, str) and _REFERENCE.fullmatch(value) else MASK
    if isinstance(value, str):
        if value.lstrip()[:1] in ('{', '['):  # headers and settings kept as JSON text
            try:
                document = json.loads(value)
                hidden = masked(key, document)
            except (ValueError, RecursionError):
                pass
            else:
                return value if hidden == document else json.dumps(hidden, ensure_ascii=False)
        value = _ORACLE_LOGIN.sub(rf'\g<1>{MASK}', _URL_LOGIN.sub(MASK, value))
        return _URL_SECRET.sub(rf'\g<1>{MASK}', value)
    return value


def _paths(value: Any, path: str):
    yield path
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _paths(item, f'{path}.{key}')
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _paths(item, f'{path}[{index}]')


def show_config(project, packaged, overrides, environ) -> dict[str, Any]:
    """Effective properties and connection settings with the place each value came from.

    ``packaged`` is the project before overrides, ``overrides`` the merged
    environment and secret values that ``prepare`` applied."""
    from .deployment_values import PROPERTY_ENV_PREFIX
    environment = project.active_environment

    def source(key: str) -> str:
        if key in overrides.command:
            return 'command line'
        if key in overrides.secrets:
            return 'secret'
        return 'environment' if key in overrides.env else 'packaged'

    before = {item.key: item.value for item in packaged.properties[environment]}
    properties, known = [], set()
    for item in project.properties[environment]:
        known.add(item.key)
        origin = source(item.key)
        secret = item.data_type == 'password' or origin == 'secret' or bool(_SECRET_PROPERTY.search(item.key))
        row = {'key': item.key, 'type': item.data_type, 'value': masked(item.key.rsplit('.', 1)[-1], item.value, secret=secret), 'source': origin}
        if origin != 'packaged' and not secret and before.get(item.key) != item.value:
            row['packagedValue'] = masked(item.key.rsplit('.', 1)[-1], before.get(item.key))
        properties.append(row)
    connections = []
    for resource in project.resources:
        changed = {}
        original = next((item.config for item in packaged.resources if item.id == resource.id), resource.config)
        for field, value in original.items():
            for path in _paths(value, f'resources.{resource.id}.config.{field}'):
                known.add(path)
                if path in overrides:
                    changed[path.split('.config.', 1)[1]] = source(path)
        secrets = {path.split('.')[0].split('[')[0] for path, origin in changed.items() if origin == 'secret'}
        connections.append({'id': resource.id, 'name': resource.name, 'type': resource.type,
                            'config': {key: masked(key, value, secret=key in secrets) for key, value in resource.config.items() if value not in (None, '')},
                            **({'overridden': changed} if changed else {})})
    # Only deliberate names: a misspelled MINA_PROP_ or secret name is otherwise silently ignored.
    folded = {name.casefold() for name in known} if getattr(overrides.env, 'folded', None) is not None else set()
    names = [name[len(PROPERTY_ENV_PREFIX):] for name in environ if name.startswith(PROPERTY_ENV_PREFIX)]
    unused = sorted({PROPERTY_ENV_PREFIX + name for name in names if name and name not in known and name.casefold() not in folded}
                    | {name for name in overrides.secrets if name not in known})
    return {'environment': environment, 'properties': properties, 'connections': connections, 'unusedOverrides': unused}


def as_text(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, ensure_ascii=False, default=str)
