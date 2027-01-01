from __future__ import annotations
import codecs, copy, hashlib, json, marshal, os, re, uuid, time, threading
from collections import OrderedDict
from functools import lru_cache
from xml.etree import ElementTree as ET
from typing import Any
from xml.sax.saxutils import escape
from .text_safety import element_tree, unencodable
from .xml_names import legacy_name
from .faults import RuntimeFault
from .retry_policy import retry_boolean as flag
from .json_exact import loads_exact
from .java_bridge import JavaBridgeError, invoke as invoke_java, start_sap_listener, start_sap_worker, SapJcoListener, SapJcoWorker, flatten_sap_parameter, flatten_sap_rows


# Documented SAP fault types. Every SAP activity failure raised by this module
# is a SapFault with one of these types; the original exception class name is
# kept in `cause` (and as __cause__) so retry rules written for RuntimeError,
# ValueError or JavaBridgeError keep matching.
SAP_FAULT_TYPES = (
    'SAP_CONFIGURATION',   # missing/invalid activity or connection settings, JCo/Java not installed
    'SAP_CONNECTION',      # the JCo worker/listener process could not be started or reached
    'SAP_LOGON',           # SAP rejected the logon (user, password, client, SNC)
    'SAP_COMMUNICATION',   # network, gateway or RFC protocol failure
    'SAP_TIMEOUT',         # the call did not answer within the activity timeout
    'SAP_ABAP_EXCEPTION',  # the function raised a classic/class-based ABAP exception; code = exception key
    'SAP_RFC_ERROR',       # any other RFC failure (system failure, conversion, ABAP dump)
    'SAP_BAPI_RETURN',     # opt-in: BAPI RETURN contains an E or A message; code = ID/NUMBER
    'SAP_SESSION',         # Dynamic Connection session missing, expired, duplicate or over the limit
    'SAP_LISTENER',        # RFC/BAPI reply outside a listener flow, duplicate reply, lost listener
    'SAP_IDOC_PARSE',      # IDoc parser/converter input cannot be decoded
    'SAP_IDOC_RENDER',     # IDoc renderer/post input cannot be rendered into EDI_DC40/EDI_DD40
)


class SapFault(RuntimeFault):
    """A documented SAP fault; existing `except RuntimeError` callers still catch it."""
    def __init__(self, message: str, *, fault_type: str = 'SAP_RFC_ERROR', code: str = '', details=None, cause=None):
        super().__init__(message, fault_type=fault_type, code=code, details=details, cause=cause)


class SapConfigurationError(SapFault, ValueError):
    """SAP_CONFIGURATION; also a ValueError for callers that validated settings with ValueError."""
    def __init__(self, message: str, *, code: str = '', details=None, cause='ValueError'):
        super().__init__(message, fault_type='SAP_CONFIGURATION', code=code, details=details, cause=cause)


_JCO_MESSAGE_GROUP = re.compile(r'^\s*\((\d+)\)\s+([A-Z][A-Z0-9_]+)\s*:?\s*(.*)$', re.S)
_JCO_LIBRARY_ERRORS = {'ClassNotFoundException', 'NoClassDefFoundError', 'UnsatisfiedLinkError', 'ExceptionInInitializerError'}


def sap_fault_from_bridge(exc: BaseException, message: str | None = None, *, tid: str = '', cause: str = 'RuntimeError') -> SapFault:
    """Map a Java bridge/JCo failure to a documented SAP fault.

    The bridge reports JCo's exception group (JCoException.getGroup) and key
    (getKey; for an AbapException the ABAP exception name). Older bridges only
    report the class name and JCo's "(group) NAME: text" message, which is
    parsed as a fallback. `cause` is the class these failures were raised as
    before typed faults (RuntimeError); raise the result `from exc` so the
    JavaBridgeError is also kept as __cause__ for retry matching.
    """
    text = str(exc)
    response = getattr(exc, 'response', None)
    details: dict[str, Any] = {}
    if tid: details['TID'] = tid
    if not isinstance(response, dict):
        lowered = text.lower()
        if 'java runtime is unavailable' in lowered:
            fault_type, code = 'SAP_CONFIGURATION', 'JAVA_RUNTIME'
        elif 'no vendor jars were found' in lowered or 'java bridge classes are missing' in lowered:
            fault_type, code = 'SAP_CONFIGURATION', 'JCO_LIBRARY'  # a retry cannot help
        elif 'startup' in lowered or 'did not become ready' in lowered:
            fault_type, code = 'SAP_CONNECTION', 'WORKER_STARTUP'
        elif getattr(exc, 'timed_out', False) or 'timed out' in lowered:
            fault_type, code = 'SAP_TIMEOUT', 'CALL_TIMEOUT'
        else:
            fault_type, code = 'SAP_CONNECTION', 'BRIDGE_UNAVAILABLE'
        return SapFault(message or text, fault_type=fault_type, code=code, details=details, cause=cause)
    error_type = str(response.get('errorType') or '')
    simple = error_type.rsplit('.', 1)[-1].rsplit('$', 1)[-1]
    group = str(response.get('sapErrorGroup') or '').strip().upper()
    key = str(response.get('sapErrorKey') or '').strip()
    parsed = _JCO_MESSAGE_GROUP.match(str(response.get('message') or text))
    if not group and parsed: group = parsed.group(2).upper()
    for name, value in (('jcoGroup', group), ('jcoKey', key), ('errorType', error_type),
                        ('messageClass', response.get('sapMessageClass')), ('messageNumber', response.get('sapMessageNumber')),
                        ('messageType', response.get('sapMessageType'))):
        if value not in (None, ''): details[name] = value
    if simple in _JCO_LIBRARY_ERRORS:
        fault_type, code = 'SAP_CONFIGURATION', 'JCO_LIBRARY'
    elif simple in ('AbapException', 'AbapClassException') or any(token in group for token in ('ABAP_EXCEPTION', 'APPLICATION_EXCEPTION', 'ABAP_CLASS_EXCEPTION')):
        fault_type = 'SAP_ABAP_EXCEPTION'
        code = key
        if not code and parsed and re.fullmatch(r'[A-Z][A-Z0-9_/]*', parsed.group(3).strip().split(' ', 1)[0] or '-'):
            code = parsed.group(3).strip().split(' ', 1)[0]
        code = code or 'ABAP_EXCEPTION'
    elif 'LOGON' in group:
        fault_type, code = 'SAP_LOGON', group
    elif 'TIMEOUT' in group:
        fault_type, code = 'SAP_TIMEOUT', group
    elif any(token in group for token in ('COMMUNICATION', 'PROTOCOL', 'NETWORK', 'CANCELLED', 'CPIC')):
        fault_type, code = 'SAP_COMMUNICATION', group
    elif any(token in group for token in ('CONFIGURATION', 'DESTINATION', 'FUNCTION_NOT_FOUND', 'FIELD_NOT_FOUND', 'NOT_SUPPORTED')):
        fault_type, code = 'SAP_CONFIGURATION', group
    elif simple == 'IllegalArgumentException' and re.search(r'function was not found|has no .*parameter list|structure parameter was not found', text, re.I):
        fault_type, code = 'SAP_CONFIGURATION', 'FUNCTION_METADATA'
    else:
        fault_type, code = 'SAP_RFC_ERROR', group or simple or 'RFC_ERROR'
    return SapFault(message or text, fault_type=fault_type, code=code, details=details, cause=cause)


def _bapi_return_errors(result: Any) -> list[dict]:
    """E/A messages in a BAPI RETURN export structure or RETURN table (BAPIRET2/BAPIRETURN)."""
    if not isinstance(result, dict): return []
    rows: list = []
    for section in ('exports', 'tables', 'changing'):
        container = result.get(section)
        if not isinstance(container, dict): continue
        value = next((item for name, item in container.items() if str(name).upper() == 'RETURN'), None)
        if isinstance(value, dict): rows.append(value)
        elif isinstance(value, list): rows.extend(item for item in value if isinstance(item, dict))
    errors = []
    for row in rows:
        fields = {str(name).upper(): item for name, item in row.items()}
        if str(fields.get('TYPE') or '').strip().upper() in ('E', 'A'):
            errors.append({'type': str(fields.get('TYPE') or '').strip().upper(),
                           'id': str(fields.get('ID') or '').strip(),
                           'number': str(fields.get('NUMBER') or '').strip(),
                           'message': str(fields.get('MESSAGE') or '').strip(),
                           **({'code': str(fields['CODE']).strip()} if str(fields.get('CODE') or '').strip() else {})})
    return errors


def _bapi_return_fault(function_name: str, errors: list[dict]) -> SapFault:
    first = errors[0]
    code = '/'.join(part for part in (first['id'], first['number']) if part) or first.get('code') or first['type']
    text = first['message'] or f"{first['type']} message {code}"
    return SapFault(f'{function_name} RETURN reported {first["type"]}: {text}', fault_type='SAP_BAPI_RETURN', code=code,
                    details={'functionName': function_name, 'id': first['id'], 'number': first['number'],
                             'message': first['message'], 'messageType': first['type'], 'messages': errors})


def _call_timeout(cfg: dict) -> float:
    """Seconds to wait for one JCo call.

    The activity editor's `timeout` is in milliseconds and wins; the older
    `timeoutSeconds` key keeps its historic 5-second bridge margin.
    """
    raw = cfg.get('timeout')
    if raw not in (None, ''):
        try: milliseconds = float(raw)
        except (TypeError, ValueError):
            raise SapConfigurationError(f'SAP timeout must be a number of milliseconds, not {raw!r}', code='TIMEOUT') from None
        if milliseconds < 0 or milliseconds != milliseconds or milliseconds == float('inf'):
            raise SapConfigurationError('SAP timeout must be a positive number of milliseconds', code='TIMEOUT')
        # 0 keeps the connection default, as an unset field does.
        if milliseconds: return milliseconds / 1000
    try: return float(cfg.get('timeoutSeconds') or 30) + 5
    except (TypeError, ValueError):
        raise SapConfigurationError(f"SAP timeoutSeconds must be a number, not {cfg.get('timeoutSeconds')!r}", code='TIMEOUT') from None


@lru_cache(maxsize=64)
def _character_positions(encoding: str) -> bool:
    """SAP Unicode systems count SDATA offsets in characters; code pages count bytes.

    A UTF-8/UTF-16 IDoc comes from a Unicode SAP system, where a field such
    as NAME1 (CHAR 35) holds 35 characters however many bytes they encode to.
    A legacy single/double-byte code page (windows-1252, Shift_JIS, ...) is
    the non-Unicode byte layout.
    """
    try: return codecs.lookup(encoding).name.startswith('utf')
    except LookupError: return False


def _units(text: str) -> str:
    """SAP and Java count UTF-16 units: an emoji takes two positions in SDATA. Written here as its two halves."""
    return text if text.isascii() else re.sub('[\U00010000-\U0010ffff]', lambda found: chr(0xD7C0 + (ord(found[0]) >> 10)) + chr(0xDC00 + (ord(found[0]) & 0x3FF)), text)


def _characters(text: str) -> str:
    """The reverse of :func:`_units`."""
    return text if text.isascii() else text.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'surrogatepass')


_CONTROL_LAYOUT = [
    ('TABNAM',10),('MANDT',3),('DOCNUM',16),('DOCREL',4),('STATUS',2),('DIRECT',1),('OUTMOD',1),('EXPRSS',1),('TEST',1),
    ('IDOCTYP',30),('CIMTYP',30),('MESTYP',30),('MESCOD',3),('MESFCT',3),('STD',1),('STDVRS',6),('STDMES',6),
    ('SNDPOR',10),('SNDPRT',2),('SNDPFC',2),('SNDPRN',10),('SNDSAD',21),('SNDLAD',70),('RCVPOR',10),('RCVPRT',2),
    ('RCVPFC',2),('RCVPRN',10),('RCVSAD',21),('RCVLAD',70),('CREDAT',8),('CRETIM',6),('REFINT',14),('REFGRP',14),
    ('REFMES',14),('ARCKEY',70),('SERIAL',20),
]


class _LongValues:
    """Values that are longer than their SAP field. Names and lengths only: a value can be business data."""

    def __init__(self):
        self.found: dict[tuple[str, str], list[int]] = {}
        self.unknown: dict[tuple[str, str], int] = {}  # values without a place in the IDoc definition

    def add_unknown(self, segment: str, field: str) -> None:
        self.unknown[(segment, field)] = self.unknown.get((segment, field), 0) + 1

    def _report_unknown(self, cfg: dict, operation: str, policy: str) -> None:
        if not self.unknown:
            return
        parts = [f'segment {segment}, field {field}' + (f' ({count} times)' if count > 1 else '') for (segment, field), count in self.unknown.items()]
        text = '; '.join(parts[:10]) + (f'; and {len(parts) - 10} more fields' if len(parts) > 10 else '')
        done = 'rendered' if operation == 'idoc_renderer' else 'sent'
        hint = 'Check the names, or fetch the IDoc definition again with its extension type.'
        if policy == 'fail':
            raise SapFault(f'The IDoc was not {done}, because a value has no field in the IDoc definition. {text}. {hint}',
                           fault_type='SAP_IDOC_RENDER', code='UNKNOWN_FIELD', cause='ValueError',
                           details={'unknownFields': [{'segment': segment, 'field': field, 'count': count}
                                                      for (segment, field), count in list(self.unknown.items())[:100]]})
        if isinstance(warnings := cfg.get('_activityWarnings'), list):
            warnings.append(f'A value was not {done}, because it has no field in the IDoc definition. {text}. {hint}')

    def add(self, segment: str, field: str, length: int, maximum: int) -> None:
        entry = self.found.setdefault((segment, field), [0, 0, maximum])
        entry[0] += 1
        entry[1] = max(entry[1], length)

    def report(self, cfg: dict, operation: str) -> None:
        """Raise when the activity asks for it; otherwise leave one warning for the job log."""
        policy = str(cfg.get('longValuePolicy') or 'Cut and warn').strip().lower()
        self._report_unknown(cfg, operation, policy)
        if not self.found:
            return
        parts = [f'segment {segment}{f", field {field}" if field else ""}: {length} characters or bytes, SAP keeps {maximum}'
                 + (f' ({count} times)' if count > 1 else '') for (segment, field), (count, length, maximum) in self.found.items()]
        text = '; '.join(parts[:10]) + (f'; and {len(parts) - 10} more fields' if len(parts) > 10 else '')
        details = {'longValues': [{'segment': segment, 'field': field, 'count': count, 'length': length, 'maximum': maximum}
                                  for (segment, field), (count, length, maximum) in list(self.found.items())[:100]]}
        if policy == 'fail':
            raise SapFault(f'The IDoc was not {"rendered" if operation == "idoc_renderer" else "sent"}, because a value is longer than its SAP field. {text}',
                           fault_type='SAP_IDOC_RENDER', code='VALUE_TOO_LONG', details=details, cause='ValueError')
        if policy != 'cut and warn':
            raise SapConfigurationError('Value longer than its SAP field must be "Cut and warn" or "Fail"', code='LONG_VALUE_POLICY')
        if isinstance(warnings := cfg.get('_activityWarnings'), list):
            warnings.append(f'A value was cut, because it is longer than its SAP field. {text}')


_LISTENER_OVERRIDES = {'programId', 'gatewayHost', 'gatewayService', 'maximumConnections', 'maxPendingEvents', 'ackTimeoutSeconds'}


def sap_settings(connection: dict, activity: dict) -> dict:
    """The activity's settings on top of its connection; a blank listener override keeps the connection's value."""
    return {**connection, **{key: value for key, value in activity.items()
                             if key not in _LISTENER_OVERRIDES or value not in (None, '')}}


def sap_listener_owner(project_id: Any, task_id: Any, activity_id: Any) -> str:
    """The starter that receives the events of a listener; two starters must not share one."""
    return f'{project_id}/{task_id}/{activity_id}'


def _session_idle_seconds(cfg: dict) -> float:
    return max(1, int(float(cfg.get('commitExpiry') or cfg.get('contextTimeout') or 600000))) / 1000


def _worker_busy(worker) -> bool:
    """The worker runs a call now."""
    return bool(getattr(getattr(worker, '_lock', None), 'locked', lambda: False)())


def _worker_alive(worker) -> bool:
    """A pooled JCo worker can still take calls (not closed/evicted, JVM running)."""
    closed = getattr(worker, '_closed', None)
    if isinstance(closed, threading.Event) and closed.is_set():
        return False
    process = getattr(worker, 'process', None)
    import subprocess
    if isinstance(process, subprocess.Popen) and process.poll() is not None:
        return False
    return True


def idoc_delivery_details(output: dict) -> dict:
    control = output.get('controlRecord') or {}
    return {'documentNumber': control.get('DOCNUM'), 'transactionId': output.get('TID'),
            'packageSize': output.get('packageSize')}


def _idoc_control_records(value, idoc_type):
    if not isinstance(value, dict):
        return
    if 'IDOC' not in value and 'EDI_DC40' not in value:
        wrapped = value.get(idoc_type)
        if isinstance(wrapped, dict):
            value = wrapped
        elif len(value) == 1:
            wrapped = next(iter(value.values()))
            if isinstance(wrapped, dict) and 'IDOC' in wrapped:
                value = wrapped
    envelope = value.get('IDOC', value)
    for record in envelope if isinstance(envelope, list) else (envelope,):
        if isinstance(record, dict) and isinstance(record.get('EDI_DC40'), dict):
            yield record['EDI_DC40']

_XML_DECLARATIONS = re.compile(r'<!\s*(?:DOCTYPE|ENTITY)\b', re.I)


def _idoc_xml(text: str, fault_type: str = 'SAP_IDOC_PARSE') -> ET.Element:
    """Parse IDoc XML with DTDs and entity declarations disabled.

    The standard parser expands internal entities; IDoc XML never needs a DTD,
    so reject it like every other XML activity instead of expanding it.
    """
    text = text.removeprefix('\ufeff')
    if _XML_DECLARATIONS.search(text):
        raise SapFault('IDoc XML must not contain a DTD or entity declarations', fault_type=fault_type,
                       code='XML_DTD_NOT_ALLOWED', cause='ValueError')
    return element_tree(text)


@lru_cache(maxsize=16)
def _idoc_schema_root(schema: str) -> ET.Element:
    """Share immutable schema trees across documents using the same XSD."""
    return ET.fromstring(schema)

class _IdocMapping(dict):
    """Serialize one schema branch; retain historic paths as lookup-only aliases."""
    def __init__(self, value, aliases):
        super().__init__(value)
        self._aliases = aliases

    def __missing__(self, key):
        return self._aliases[key]

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def __deepcopy__(self, memo):
        """Copy like copy.deepcopy, but plain JSON content in C.

        Every step of a job keeps a snapshot of the parsed IDoc, and walking
        thousands of fields in Python for each was a large part of the time an
        IDoc took. The aliases share their branch with the content, before and
        after the copy.
        """
        nested = {key: (dict(value), value._aliases) for key, value in self.items() if type(value) is _IdocMapping}
        plain = {key: None if key in nested else value for key, value in self.items()}
        try:
            plain, nested, aliases = marshal.loads(marshal.dumps((plain, nested, self._aliases)))
        except (ValueError, TypeError, RecursionError):
            # Something else than JSON values inside: the generic walk.
            result = memo[id(self)] = _IdocMapping({}, None)
            for key, value in self.items(): result[key] = copy.deepcopy(value, memo)
            result._aliases = copy.deepcopy(self._aliases, memo)
            return result
        for key, (value, value_aliases) in nested.items(): plain[key] = _IdocMapping(value, value_aliases)
        return _IdocMapping(plain, aliases)

def _idoc_text(root: ET.Element) -> str:
    """ET.tostring(root, encoding='unicode') for the namespace-free tree the listener builds."""
    parts: list[str] = []
    def write(node):
        tag, text = node.tag, node.text
        attributes = ''.join(f' {key}="{value}"' for key, value in node.items())  # SEGMENT="1" only
        if not text and not len(node):
            parts.append(f'<{tag}{attributes} />')
            return
        if text and ('&' in text or '<' in text or '>' in text):
            text = text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        if not len(node):
            parts.append(f'<{tag}{attributes}>{text}</{tag}>')
            return
        parts.append(f'<{tag}{attributes}>{text or ""}')
        for child in node: write(child)
        parts.append(f'</{tag}>')
    write(root)
    return ''.join(parts)


class _IdocIntegrityError(SapFault):
    def __init__(self, message: str):
        super().__init__(message, fault_type='SAP_IDOC_PARSE', code='IDOC_INTEGRITY')


def uses_jidoc_library(cfg: dict) -> bool:
    return str(cfg.get('parserEngine') or '').strip().lower().startswith('sap jidoc')


def _connection_idoc(config: dict, idoc_type: str = '') -> dict | None:
    """The fetched definition of one SAP connection (of idoc_type, when given)."""
    selected = config.get('selectedIdoc') if isinstance(config.get('selectedIdoc'), dict) else None
    catalog = config.get('idocCatalog') if isinstance(config.get('idocCatalog'), list) else []
    if not idoc_type: return selected
    return next((item for item in [*catalog, selected] if isinstance(item, dict) and item.get('idocType') == idoc_type), None)


def idoc_parser_config(cfg: dict, activities, resources: dict, schemas=()) -> dict:
    """Give an IDoc Parser its IDoc definition; it needs no SAP connection of its own.

    The XSD selected from the project's Schemas decides the structure. Without
    one, the definition of the task's IDoc Listener is used, or the one a
    connection of the project fetched for the parser's IDoc type.
    """
    from .models import find_schema
    from .xsd_catalog import inherit_schema_selection
    connections = [resource for resource in resources.values() if resource.type == 'sap']
    schema = cfg.get('schemaText')
    if cfg.get('schemaId'):
        asset = find_schema(schemas, cfg['schemaId'])
        if not asset or not asset.content:
            raise SapConfigurationError('The IDoc schema selected in the IDoc Parser was not found in Schemas', code='IDOC_SCHEMA', cause='ValueError')
        schema = inherit_schema_selection(asset.content, schema)
    if isinstance(schema, str) and schema.strip():
        idoc_type = SapAdapter.schema_idoc_type(schema)
        definition = {'idocType': idoc_type, 'schema': schema}
        if not SapAdapter._schema_metadata(schema)[0]:
            # Without field lengths in the XSD, flat records need a fetched definition.
            fetched = next(filter(None, (_connection_idoc(item.config, idoc_type) for item in connections)), None) or {}
            definition.update({key: fetched[key] for key in ('fields', 'segments') if fetched.get(key)})
        result = {key: value for key, value in cfg.items() if key not in ('idocCatalog', 'extensionType', 'release')}
        return {**result, 'idocType': idoc_type, 'selectedIdoc': definition, 'idocSchema': schema}
    if cfg.get('selectedIdoc') or cfg.get('idocCatalog'): return cfg
    listeners = [item for item in activities if item.type == 'sap' and item.config.get('operation') == 'idoc_listener']
    idoc_type = str(cfg.get('idocType') or '')
    for listener in listeners:
        connection = resources.get(listener.config.get('resourceId'))
        shared = connection.config if connection else {}
        wanted = idoc_type or str(listener.config.get('idocType') or '')
        found = _connection_idoc({**shared, **{key: listener.config[key] for key in ('selectedIdoc', 'idocCatalog') if listener.config.get(key)}}, wanted)
        if found: return {**cfg, 'selectedIdoc': found, 'idocType': idoc_type or found.get('idocType')}
        idoc_type = wanted or str(shared.get('idocType') or '')
    if idoc_type:
        found = next(filter(None, (_connection_idoc(item.config, idoc_type) for item in connections)), None)
        return {**cfg, 'idocType': idoc_type, **({'selectedIdoc': found} if found else {})}
    return cfg


def _carries_idoc(value: Any) -> bool:
    if isinstance(value, bytes): value = value[:64].decode('latin-1')
    if isinstance(value, str): return value.lstrip('\ufeff \r\n\t').startswith(('<', '{', 'EDI_DC'))
    if not isinstance(value, dict): return False
    if 'control' in value or 'IDOC' in value or isinstance(value.get('SAPIDoc'), dict) and value['SAPIDoc']: return True
    return any(_carries_idoc(value.get(key)) for key in ('payload', 'IDocXML', 'rawIDoc', 'IDoc')) \
        or any(isinstance(item, dict) and 'IDOC' in item for item in value.values())


def idoc_parser_input(configured: dict, cfg: dict, payload: Any, activities, outputs: dict) -> tuple[dict, Any]:
    """The IDoc to parse: the mapped one, else the previous output, else what the IDoc Listener received."""
    names = ('IDoc', 'RawIDoc', 'rawIDoc')
    bindings = configured.get('inputMappings') if isinstance(configured.get('inputMappings'), dict) else {}
    previous = lambda value: value is None or isinstance(value, str) and value.strip() in ('', '${last}')
    if not all(previous(source.get(key)) for source in (configured, bindings) for key in (*names, 'payload')):
        return cfg, payload
    if not _carries_idoc(payload):
        payload = next((outputs[item.id].get('output') for item in activities if item.type == 'sap'
                        and item.config.get('operation') == 'idoc_listener' and item.id in outputs), payload)
    return {key: value for key, value in cfg.items() if key not in names}, payload


class SapAdapter:
    """SAP ECC adapter. External mode uses SAP's separately licensed Java Connector (JCo)."""
    def __init__(self):
        self.sessions: dict[str, dict[str, Any]] = {}
        self.listeners: dict[str, SapJcoListener] = {}
        self.client_pools: dict[str, list[SapJcoWorker]] = {}
        self._pool_cursor: dict[str, int] = {}
        self._pool_last_used: dict[str, float] = {}
        # Workers being started outside _state_lock, per pool key.
        self._pool_starting: dict[str, int] = {}
        # tRFC/qRFC TIDs of failed calls, reused when the same message is retried.
        self._pending_tids: dict[str, tuple[str, float]] = {}
        # RFC/BAPI listener deliveries waiting for a reply: deliveryId -> monotonic
        # deadline (the bridge's ack timeout). A later reply never reaches SAP.
        self._reply_deadlines: dict[str, float] = {}
        self._state_lock = threading.RLock()
        self._listener_start_lock = __import__('asyncio').Lock()
        self._listener_owners: dict[str, str] = {}  # listener key -> the starter that receives its events
        # Per pool: its outboundPoolIdleSeconds. The idle rule used to apply only
        # when another SAP call came in, so the JVM pool (and SAP logons) of a
        # stopped application stayed until Studio or the worker exited.
        self._pool_idle_limit: dict[str, float] = {}
        self._pool_sweeper: tuple[threading.Thread, threading.Event] | None = None
        self._pool_sweep_seconds = 30.0

    def _ensure_pool_sweeper(self) -> None:
        """Start the idle-pool cleanup thread; it ends when no pool is left. Call with _state_lock held."""
        if self._pool_sweeper is not None and self._pool_sweeper[0].is_alive():
            return
        stop = threading.Event()
        thread = threading.Thread(target=self._sweep_idle_pools, args=(stop,), name='mina-sap-pool-idle-cleanup', daemon=True)
        self._pool_sweeper = (thread, stop)
        thread.start()

    def _sweep_idle_pools(self, stop: threading.Event) -> None:
        while not stop.wait(self._pool_sweep_seconds):
            with self._state_lock:
                if self._pool_sweeper is None or self._pool_sweeper[1] is not stop:
                    return
                if not self.client_pools and not self.sessions:
                    self._pool_sweeper = None
                    return
            self.retire_idle_pools()
            self._prune_sessions()  # an abandoned session keeps its SAP locks

    def retire_idle_pools(self) -> int:
        """Close outbound JCo pools idle longer than their outboundPoolIdleSeconds; return how many."""
        retired: list[SapJcoWorker] = []
        count = 0
        with self._state_lock:
            now = time.monotonic()
            for pool_key in list(self.client_pools):
                # Never close a pool that is starting a JVM or running a call.
                if self._pool_starting.get(pool_key) or any(map(_worker_busy, self.client_pools[pool_key])):
                    continue
                limit = self._pool_idle_limit.get(pool_key, 1800.0)
                if now - self._pool_last_used.get(pool_key, now) > limit:
                    retired.extend(self.client_pools.pop(pool_key, []))
                    self._pool_cursor.pop(pool_key, None); self._pool_last_used.pop(pool_key, None)
                    self._pool_idle_limit.pop(pool_key, None)
                    count += 1
        for worker in retired:
            try: worker.close()
            except Exception: pass
        return count

    def _prune_sessions(self) -> None:
        now = time.monotonic()
        with self._state_lock:
            expired = [self.sessions.pop(key) for key, value in list(self.sessions.items())
                       if float(value.get('expiresAt') or 0) <= now and not _worker_busy(value.get('worker'))]
        for session in expired:
            worker = session.get('worker')
            if worker:
                try: worker.request('rollback' if session.get('transactional') else 'end', timeout=5)
                except Exception: pass
                worker.close()

    def close_all(self) -> None:
        """Close every native listener and discard expiring logical sessions."""
        with self._state_lock:
            listeners = list(self.listeners.values())
            workers = [worker for pool in self.client_pools.values() for worker in pool]
            workers.extend(value.get('worker') for value in self.sessions.values() if value.get('worker'))
            self.listeners.clear()
            self.client_pools.clear(); self._pool_cursor.clear(); self._pool_last_used.clear()
            self._pool_idle_limit.clear()
            sweeper, self._pool_sweeper = self._pool_sweeper, None
            self.sessions.clear()
        if sweeper is not None:
            sweeper[1].set()
        for listener in listeners:
            listener.close()
        for worker in workers: worker.close()

    @staticmethod
    def _mode(cfg: dict) -> str:
        return str(cfg.get('mode') or 'external').strip().lower()

    @staticmethod
    def _connection_type(cfg: dict) -> str:
        return str(cfg.get('connectionType') or 'dedicated').strip().lower()

    @staticmethod
    def _xml_name(tag: str) -> str:
        return tag.rsplit('}', 1)[-1]

    @staticmethod
    def _leaf_text(element: ET.Element) -> str:
        """Leading blanks belong to a value (indented text lines); the line breaks of pretty-printed XML do not."""
        text = element.text or ''
        return text.strip() if text[:1] in ('\n', '\r', '\t') or not text.strip() else text.rstrip()

    @classmethod
    def _xml_to_json(cls, element: ET.Element) -> Any:
        if not len(element):
            return cls._leaf_text(element)
        result: dict[str, Any] = {}
        for child in element:
            name = child.tag
            if '}' in name: name = cls._xml_name(name)
            value = cls._xml_to_json(child) if len(child) else cls._leaf_text(child)
            if name in result: result[name] = result[name] if isinstance(result[name], list) else [result[name]]; result[name].append(value)
            else: result[name] = value
        if element.attrib: result['_attributes'] = dict(element.attrib)
        return result

    @classmethod
    def _normalize_idoc_arrays(cls, value: Any, cfg: dict) -> Any:
        """Preserve XSD cardinality, independently of the observed record count.

        Work by schema path (not segment name globally). Do not invent absent
        optional segments or turn singleton/control-record structures into lists.
        """
        selected = cfg.get('selectedIdoc') or {}
        schema = cfg.get('idocSchema') or selected.get('schema')
        if not schema and selected.get('segments'):
            idoc_type = str(cfg.get('idocType') or selected.get('idocType') or 'IDoc')
            schemas = cls._definition_index(selected.get('fields'), selected['segments'])['schemas']
            schema = schemas.get(idoc_type)
            if schema is None:
                schema = schemas[idoc_type] = cls._schema(idoc_type, '', '', selected['segments'], selected.get('fields'))
        if not isinstance(schema, str) or not schema.strip(): return value
        try: elements, plan = cls._idoc_array_plan(schema)
        except ET.ParseError: return value
        def normalize(data, declaration):
            child_declarations = plan[declaration]
            if not child_declarations: return data
            if isinstance(data, list): return [normalize(item, declaration) for item in data]
            if not isinstance(data, dict): return data
            result = dict(data)
            for name, child, repeated in child_declarations:
                if name not in result: continue
                item = result[name]
                if repeated and not isinstance(item, list): item = [item]
                result[name] = normalize(item, child)
            return result
        name = str(cfg.get('idocType') or selected.get('idocType') or '')
        declaration = elements.get(name)
        if declaration is None and len(elements) == 1: declaration = next(iter(elements.values()))
        if declaration is None: return value
        if isinstance(value, dict) and declaration.get('name') in value:
            name = declaration.get('name')
            return {**value, name: normalize(value[name], declaration)}
        return normalize(value, declaration)

    @classmethod
    @lru_cache(maxsize=16)
    def _idoc_array_plan(cls, schema: str):
        """Compile immutable cardinality rules once per XSD."""
        root = _idoc_schema_root(schema)
        local = lambda name: name.rsplit(':', 1)[-1]
        types = {node.get('name'): node for node in root if cls._xml_name(node.tag) == 'complexType'}
        elements = {node.get('name'): node for node in root if cls._xml_name(node.tag) == 'element'}
        groups = {node.get('name'): node for node in root if cls._xml_name(node.tag) == 'group'}
        child_declarations = {}
        def repeats(node):
            count = node.get('maxOccurs', '1')
            return count == 'unbounded' or (count.isdigit() and int(count) > 1)
        def children(node, inherited=False, seen=frozenset()):
            if id(node) in seen: return
            seen = seen | {id(node)}
            for child in node:
                kind = cls._xml_name(child.tag)
                repeated = inherited or repeats(child)
                if kind == 'element': yield child, repeated
                elif kind in ('sequence', 'choice', 'all', 'complexContent', 'extension', 'group'):
                    if kind == 'extension' and local(child.get('base', '')) in types:
                        yield from children(types[local(child.get('base'))], inherited, seen)
                    if kind == 'group' and local(child.get('ref', '')) in groups:
                        yield from children(groups[local(child.get('ref'))], repeated, seen)
                    yield from children(child, repeated, seen)
        def complex_type_for(declaration):
            node = elements.get(local(declaration.get('ref', '')), declaration)
            inline = next((item for item in node if cls._xml_name(item.tag) == 'complexType'), None)
            return inline if inline is not None else types.get(local(node.get('type', '')))

        def compile_declaration(declaration):
            if declaration in child_declarations: return
            complex_type = complex_type_for(declaration)
            rules = tuple(
                (child.get('name') or local(child.get('ref', '')), child, repeated)
                for child, repeated in children(complex_type)
                if repeated or complex_type_for(child) is not None
            ) if complex_type is not None else ()
            child_declarations[declaration] = rules
            for _, child, _ in rules:
                compile_declaration(child)

        for declaration in elements.values():
            compile_declaration(declaration)
        return elements, child_declarations

    @staticmethod
    def _json_to_xml(value: Any, root: str = 'IDoc') -> str:
        def build(parent: ET.Element, name: str, item: Any) -> None:
            node = ET.SubElement(parent, re.sub(r'[^A-Za-z0-9_.-]', '_', str(name)) or 'item')
            if isinstance(item, dict):
                for key, child in item.items():
                    if key != '_attributes': build(node, key, child)
                for key, attr in (item.get('_attributes') or {}).items(): node.set(str(key), str(attr))
            elif isinstance(item, list):
                parent.remove(node)
                for child in item: build(parent, name, child)
            elif item is not None: node.text = str(item)
        container = ET.Element(root)
        if isinstance(value, dict):
            for key, item in value.items(): build(container, key, item)
        else: container.text = '' if value is None else str(value)
        return ET.tostring(container, encoding='unicode')

    _definition_cache: 'OrderedDict[tuple, dict]' = OrderedDict()
    _definition_cache_lock = threading.Lock()

    @classmethod
    def _definition_index(cls, fields: list[dict] | None, segments: list[dict] | None) -> dict:
        """What every IDoc of one type needs from its definition, built once.

        An IDoc type has thousands of fields and a starter keeps the same definition
        for all its messages. The entry holds the two lists, so their ids stay theirs.
        """
        key = (id(fields), len(fields or ()), id(segments), len(segments or ()))
        with cls._definition_cache_lock:
            entry = cls._definition_cache.get(key)
            if entry is not None:
                cls._definition_cache.move_to_end(key)
                return entry
        entry = {'source': (fields, segments), 'fields': cls._segment_field_definitions(fields, segments),
                 'names': cls._segment_logical_names(segments), 'layouts': {}, 'schemas': {}}
        with cls._definition_cache_lock:
            cls._definition_cache[key] = entry
            while len(cls._definition_cache) > 32: cls._definition_cache.popitem(last=False)
        return entry

    @classmethod
    def _segment_field_definitions(cls, fields: list[dict] | None, segments: list[dict] | None) -> dict[str, list[dict]]:
        """Index SAP field metadata by both segment type and segment definition.

        IDOC_DATA_REC_40 uses the segment definition name (for example
        E2BPE1MATHEAD002), while IDOCTYPE_READ_COMPLETE field rows commonly
        use the logical segment type (E1BPE1MATHEAD). Supporting both names is
        required across ECC releases.
        """
        aliases: dict[str, set[str]] = {}
        for segment in segments or []:
            if not isinstance(segment, dict):
                continue
            logical = str(segment.get('SEGMENTTYP') or segment.get('SEGMENTTYPE') or '').strip().upper()
            definition = str(segment.get('SEGMENTDEF') or segment.get('SEGMENTDEFN') or '').strip().upper()
            names = {name for name in (logical, definition) if name}
            for name in names:
                aliases.setdefault(name, set()).update(names)
        indexed: dict[str, list[dict]] = {}
        for field in fields or []:
            if not isinstance(field, dict):
                continue
            segment = str(field.get('SEGMENTTYP') or field.get('SEGMENTTYPE') or field.get('SEGMENT') or '').strip().upper()
            name = str(field.get('FIELDNAME') or field.get('FIELDNAM') or field.get('FIELD') or '').strip()
            if not segment or not name:
                continue
            for alias in aliases.get(segment, {segment}):
                indexed.setdefault(alias, []).append(field)
        for name in indexed:
            indexed[name].sort(key=lambda item: int(str(item.get('FIELD_POS') or '0').strip() or 0))
        return indexed

    @staticmethod
    def _segment_logical_names(segments: list[dict] | None) -> dict[str, str]:
        names: dict[str, str] = {}
        for segment in segments or []:
            if not isinstance(segment, dict):
                continue
            logical = str(segment.get('SEGMENTTYP') or segment.get('SEGMENTTYPE') or '').strip()
            definition = str(segment.get('SEGMENTDEF') or segment.get('SEGMENTDEFN') or '').strip()
            if logical:
                names[logical.upper()] = logical
            if definition and logical:
                names[definition.upper()] = logical
        return names

    @staticmethod
    def _segment_field_layout(definitions: list[dict]) -> tuple[tuple[str, int, int], ...]:
        layout = []
        for field in definitions:
            name = re.sub(r'[^A-Za-z0-9_.-]', '_', str(field.get('FIELDNAME') or field.get('FIELDNAM') or field.get('FIELD') or '').strip())
            if not name:
                continue
            try:
                # SAP BYTE_FIRST/BYTE_LAST are 1-based positions in the full
                # IDoc record; the SDATA value begins at full-record byte 64.
                start = max(0, int(str(field.get('BYTE_FIRST') or '').strip()) - 64)
                end = int(str(field.get('BYTE_LAST') or '').strip()) - 63
                if end <= start:
                    continue
                # BYTE_FIRST/BYTE_LAST are authoritative.  INTLEN/EXTLEN is
                # retained as a second guard for older metadata exports that
                # contain an inconsistent byte range.
                try:
                    declared_length = int(str(field.get('INTLEN') or field.get('EXTLEN') or '').strip())
                    if declared_length > 0:
                        end = min(end, start + declared_length)
                except (TypeError, ValueError):
                    pass
                layout.append((name, start, end))
            except (TypeError, ValueError):
                continue
        return tuple(layout)

    @classmethod
    def _decode_segment_fields(cls, segment_name: str, sdata: Any, row: dict, field_index: dict[str, list[dict]],
                               layouts: dict[str, tuple], encoding: str = 'utf-8') -> dict[str, str]:
        key = segment_name.strip().upper()
        layout = layouts.get(key)
        if layout is None:
            layout = layouts[key] = cls._segment_field_layout(field_index.get(key, []))
        if not layout:
            return {}
        if _character_positions(encoding):
            # Unicode SAP: offsets count characters (see _character_positions).
            raw: Any = _units(sdata.decode(encoding, errors='strict') if isinstance(sdata, bytes) else ('' if sdata is None else str(sdata)))
            docnum_value: Any = str(row.get('DOCNUM') or '').strip()
            space: Any = ' '
        else:
            raw = sdata if isinstance(sdata, bytes) else ('' if sdata is None else str(sdata)).encode(encoding, errors='strict')
            docnum_value = str(row.get('DOCNUM') or '').strip().encode(encoding, errors='strict')
            space = b' '
        # Strip a separately supplied DOCNUM only. Numeric field values can
        # legitimately start at the first byte of SDATA.
        # Only text that is too long for its segment can hold such an extra number.
        if docnum_value and len(raw.rstrip()) > max(end for _, _, end in layout):
            leading = len(raw) - len(raw.lstrip())
            if raw[leading:].startswith(docnum_value):
                raw = raw[leading + len(docnum_value):]
            if raw[3:21] == docnum_value:
                raw = raw[:3] + raw[21:]
        values: dict[str, str] = {}
        for name, start, end in layout:
            try:
                # Empty fields remain addressable in mappings.
                value = raw[start:end].rstrip(space)
                values[name] = _characters(value) if isinstance(value, str) else value.decode(encoding, errors='strict')
            except UnicodeDecodeError:
                # A field boundary inside a double-byte character: show the bytes, do not drop the field.
                values[name] = value.decode(encoding, errors='backslashreplace')
        return values

    @staticmethod
    def _escaped_delimiter(value: Any, encoding: str = 'utf-8') -> bytes:
        text = str(value or '')
        if not text:
            return b''
        try: text = bytes(text, 'utf-8').decode('unicode_escape')
        except UnicodeDecodeError: pass
        return text.encode(encoding, errors='strict')

    @staticmethod
    def _looks_like_record(record: bytes) -> bool:
        """A line starts a control, status or data record (its name, and digits where the numbers are)."""
        name = record[:10].rstrip(b' ').upper()
        return (name in (b'EDI_DC40', b'EDI_DC30', b'EDI_DS40', b'EDI_DS30')
                or len(record) >= 63 and bool(re.fullmatch(rb'[A-Za-z/][A-Za-z0-9_/]* *', record[:30]))
                and bool(re.fullmatch(rb'[0-9 ]*', record[49:63])))

    @classmethod
    def _parse_flat_idoc(cls, value: str | bytes, cfg: dict, fields: list[dict], segments: list[dict]) -> dict:
        """Parse EDI_DC40/EDI_DD40 flat records without corrupting SDATA.

        With a legacy code page, record positions are byte positions; with a
        UTF encoding (SAP Unicode system) they are character positions. A
        configured record delimiter is authoritative and therefore permits
        embedded CR/LF characters inside SDATA. With no delimiter, canonical
        1063-byte EDI_DD40 records are split by width before line fallback.
        EDI_DS40 status records are returned separately, never as segments.
        """
        encoding = str(cfg.get('idocEncoding') or cfg.get('encoding') or 'utf-8').strip() or 'utf-8'
        errors = 'replace' if str(cfg.get('invalidCharacterPolicy') or 'strict').lower() == 'replace' else 'strict'
        raw = value if isinstance(value, bytes) else str(value).removeprefix('\ufeff').encode(encoding, errors=errors)
        if codecs.lookup(encoding).name in ('utf-8', 'utf-8-sig'):
            # A UTF-8 byte order mark would shift every fixed record position.
            raw = raw.removeprefix(codecs.BOM_UTF8)
        delimiter = cls._escaped_delimiter(cfg.get('idocRecordDelimiter') or cfg.get('customDelimiter'), encoding)
        if delimiter:
            records = [record for record in raw.split(delimiter) if record]
        elif len(lines := [record for record in raw.splitlines() if record]) > 1 and all(map(cls._looks_like_record, lines)):
            records = lines  # also when the size happens to be a multiple of the record width
        elif raw[:10].rstrip(b' ').upper() in (b'EDI_DC40', b'EDI_DC30') and len(raw) >= 524 and (len(raw) - 524) % 1063 == 0:
            records = [raw[:524], *(raw[offset:offset + 1063] for offset in range(524, len(raw), 1063))]
        elif len(raw) >= 1063 and len(raw) % 1063 == 0:
            records = [raw[offset:offset + 1063] for offset in range(0, len(raw), 1063)]
        else:
            records = [record for record in raw.splitlines() if record]
        control_names = _CONTROL_LAYOUT
        status_names = [('TABNAM',10),('MANDT',3),('DOCNUM',16),('LOGDAT',8),('LOGTIM',6),('COUNTR',16),('CREDAT',8),('CRETIM',6),('STATUS',2)]
        characters = _character_positions(encoding)
        control: dict[str, str] = {}
        rows: list[dict[str, Any]] = []
        status_records: list[dict[str, str]] = []
        def fields_of(record: bytes, layout: list[tuple[str, int]]) -> dict[str, str]:
            text: Any = _units(record.decode(encoding, errors=errors)) if characters else record
            offset, values = 0, {}
            for name, width in layout:
                value = text[offset:offset + width].rstrip(' ' if characters else b' ')
                values[name] = _characters(value) if characters else value.decode(encoding, errors=errors)
                offset += width
            return values
        for index, record in enumerate(records):
            tabnam = record[:10].rstrip(b' ').upper()
            if tabnam in (b'EDI_DC40', b'EDI_DC30'):
                if control:
                    raise _IdocIntegrityError('Flat IDoc input contains multiple control records; provide one IDoc per call')
                control = fields_of(record, control_names)
                continue
            if tabnam in (b'EDI_DS40', b'EDI_DS30'):
                status_records.append(fields_of(record, status_names))
                continue
            if len(record) < 63:
                raise SapFault(f'Flat IDoc record {index + 1} is only {len(record)} bytes; EDI_DD40 requires a 63-byte header',
                               fault_type='SAP_IDOC_PARSE', code='RECORD_TOO_SHORT', cause='RuntimeError')
            row = fields_of(record, [('SEGNAM',30),('MANDT',3),('DOCNUM',16),('SEGNUM',6),('PSGNUM',6),('HLEVEL',2),('SDATA',1000)])
            if not row['SEGNAM']:
                raise SapFault(f'Flat IDoc record {index + 1} has no segment name', fault_type='SAP_IDOC_PARSE',
                               code='SEGMENT_NAME', cause='RuntimeError')
            rows.append(row)
        if not rows:
            raise SapFault('Flat IDoc payload contains no EDI_DD40 data records', fault_type='SAP_IDOC_PARSE',
                           code='NO_DATA_RECORDS', cause='RuntimeError')
        if not control:
            supplied = cfg.get('controlRecord') or cfg.get('SAPIDoc') or {}
            control = dict(supplied) if isinstance(supplied, dict) else {}
        document_numbers = {str(row['DOCNUM']).strip().lstrip('0') or '0' for row in rows if str(row['DOCNUM']).strip()}
        if len(document_numbers) > 1:
            raise _IdocIntegrityError('Flat IDoc data records contain different document numbers; provide one IDoc per call')
        control_number = str(control.get('DOCNUM') or '').strip()
        if control_number and document_numbers and (control_number.lstrip('0') or '0') not in document_numbers:
            raise _IdocIntegrityError('Flat IDoc control and data document numbers do not match')
        parsed = {'control': control, 'data': rows, 'encoding': encoding, 'recordCount': len(records)}
        if status_records: parsed['status'] = status_records
        names = cls._definition_index(fields, segments)['names'] if segments else {}
        if names:
            for row in rows: row['SEGNAM'] = cls._logical_segment(row['SEGNAM'], names)
        return parsed

    @classmethod
    def schema_idoc_type(cls, schema: str) -> str:
        """The IDoc type an XSD describes: its root element (the one that holds IDOC)."""
        try: elements, plan = cls._idoc_array_plan(schema)
        except ET.ParseError as exc:
            raise SapConfigurationError(f'The IDoc schema is not a well-formed XSD: {exc}', code='IDOC_SCHEMA', cause='ParseError') from exc
        roots = [name for name, node in elements.items() if any(child == 'IDOC' for child, _, _ in plan[node])] or list(elements)
        if not roots or not roots[0]:
            raise SapConfigurationError('The IDoc schema declares no root element; select the XSD of an IDoc type', code='IDOC_SCHEMA', cause='ValueError')
        return roots[0]

    @classmethod
    def _nested_schema_metadata(cls, root: ET.Element) -> tuple[list[dict], list[dict]]:
        """Read the XSD SAP exports from WE60: nested segment elements that carry a SEGMENT attribute."""
        xs = '{http://www.w3.org/2001/XMLSchema}'
        local = lambda name: str(name or '').rsplit(':', 1)[-1]
        types = {node.get('name'): node for node in root if node.tag in (xs + 'complexType', xs + 'simpleType')}
        segments: list[dict] = []
        fields: list[dict] = []
        seen: set[str] = set()
        def walk(node: ET.Element, parent: str):
            for element in node:
                if element.tag != xs + 'element':
                    if element.tag != xs + 'annotation': walk(element, parent)
                    continue
                name = str(element.get('name') or '')
                content = element.find(xs + 'complexType')
                if content is None: content = types.get(local(element.get('type')))
                if content is None or content.tag != xs + 'complexType' or not name or name in seen: continue
                seen.add(name)
                segment = name != 'EDI_DC40' and any(item.get('name') == 'SEGMENT' for item in content.findall(xs + 'attribute'))
                if segment:
                    segments.append({'SEGMENTTYP': name, 'PARSEG': parent})
                    offset = 64
                    for position, field in enumerate(content.findall(f'{xs}sequence/{xs}element'), 1):
                        simple = field.find(xs + 'simpleType')
                        if simple is None: simple = types.get(local(field.get('type')))
                        length = simple.find(f'.//{xs}maxLength') if simple is not None and simple.tag == xs + 'simpleType' else None
                        width = str(length.get('value')) if length is not None else ''
                        if not width.isdigit() or int(width) < 1: continue
                        fields.append({'SEGMENTTYP': name, 'FIELDNAME': field.get('name'), 'FIELD_POS': str(position), 'BYTE_FIRST': str(offset),
                                       'BYTE_LAST': str(offset + int(width) - 1), 'INTLEN': width})
                        offset += int(width)
                walk(content, name if segment else parent)
        walk(root, '')
        return fields, segments

    @staticmethod
    def _logical_segment(name: str, names: dict[str, str]) -> str:
        """E2EDKA1003 is version 003 of segment E1EDKA1: an XSD names only the segment."""
        upper = name.upper()
        if upper in names or upper[1:2] != '2': return name
        candidate = upper[0] + '1' + upper[2:]
        return names.get(candidate) or (names.get(candidate[:-3]) if candidate[-3:].isdigit() else None) or name

    @classmethod
    @lru_cache(maxsize=16)
    def _schema_metadata(cls, schema: str | None) -> tuple[list[dict], list[dict]]:
        """Derive field offsets from a fetched XSD when RFC metadata is absent.

        SAP's RFC metadata is preferred. The XSD fallback keeps older/imported
        projects parseable and uses each xsd:maxLength, so values can never
        spill into the following field.
        """
        if not schema or not isinstance(schema, str):
            return [], []
        try:
            root = _idoc_schema_root(schema)
        except ET.ParseError:
            return [], []
        xs = 'http://www.w3.org/2001/XMLSchema'
        local = lambda tag: cls._xml_name(tag)
        types = {str(node.get('name')): node for node in root.findall(f'{{{xs}}}complexType') if node.get('name')}
        segment_defs: dict[str, str] = {}
        for node in root.iter(f'{{{xs}}}element'):
            logical = next((value for name, value in node.attrib.items()
                            if legacy_name(name, 'segmentType', '/xmlns/sapscalar/2015/05')), None)
            type_name = str(node.get('type') or '').rsplit('}', 1)[-1].removesuffix('_Type')
            if logical and type_name:
                segment_defs[str(logical)] = type_name
        segments = [{'SEGMENTTYP': logical, 'SEGMENTDEF': definition} for logical, definition in segment_defs.items()]
        fields: list[dict] = []
        for logical, definition in segment_defs.items():
            type_node = types.get(definition + '_Type') or types.get(definition)
            if type_node is None:
                continue
            sequence = type_node.find(f'{{{xs}}}sequence')
            if sequence is None:
                continue
            offset = 64
            field_pos = 1
            for element in list(sequence):
                if local(element.tag) != 'element' or not element.get('name'):
                    continue
                name = str(element.get('name'))
                if name == 'EDI_DD40' or element.get('type'):
                    continue
                restriction = element.find(f'.//{{{xs}}}restriction')
                max_length = restriction.find(f'{{{xs}}}maxLength') if restriction is not None else None
                try:
                    length = int(max_length.get('value')) if max_length is not None else 0
                except (TypeError, ValueError):
                    length = 0
                if length <= 0:
                    continue
                fields.append({'SEGMENTTYP': logical, 'FIELDNAME': name, 'FIELD_POS': f'{field_pos:06d}', 'BYTE_FIRST': f'{offset:06d}', 'BYTE_LAST': f'{offset + length - 1:06d}', 'INTLEN': f'{length:06d}'})
                offset += length
                field_pos += 1
        return (fields, segments) if segments else cls._nested_schema_metadata(root)

    @classmethod
    def _metadata_for_idoc(cls, selected_idoc: dict) -> tuple[list[dict], list[dict]]:
        selected_idoc = selected_idoc if isinstance(selected_idoc, dict) else {}
        fields = selected_idoc.get('fields') or []
        segments = selected_idoc.get('segments') or []
        if fields and segments:
            return fields, segments
        schema_fields, schema_segments = cls._schema_metadata(selected_idoc.get('schema') or selected_idoc.get('idocSchema'))
        return fields or schema_fields, segments or schema_segments

    @classmethod
    def _expand_sdata_tree(cls, root: ET.Element, fields: list[dict] | None, segments: list[dict] | None,
                           schema: str | None = None, encoding: str = 'utf-8') -> None:
        """Upgrade an older XML IDoc containing SDATA into named fields in place."""
        if not fields or not segments:
            schema_fields, schema_segments = cls._schema_metadata(schema)
            fields, segments = fields or schema_fields, segments or schema_segments
        logical_names = {name: logical for name, logical in cls._segment_logical_names(segments).items()
                         if name != logical.upper()}
        # Legacy captured JSON sometimes repeats the same DOCNUM inside every
        # SDATA row. Only treat a numeric prefix as DOCNUM when the same value
        # is observed in multiple segments; a single numeric field must never
        # be guessed or shifted.
        sdata_nodes = []
        names = cls._definition_index(fields, segments)['names']
        for node in root.iter():
            if len(node):
                for child in node:
                    if child.tag == 'SDATA' or child.tag.endswith('}SDATA'):
                        sdata_nodes.append((node, cls._xml_name(node.tag), child))
                        break
            if names:
                tag = cls._xml_name(node.tag)
                logical_name = logical_names.get(tag.upper()) or cls._logical_segment(tag, names)
                if logical_name != tag:
                    node.tag = re.sub(r'[^A-Za-z0-9_.-]', '_', logical_name)
        if not sdata_nodes:
            return
        field_index = cls._definition_index(fields, segments)['fields']
        layouts: dict[str, tuple] = {}
        document = next((str(node.text).strip() for node in root.iter() if cls._xml_name(node.tag) == 'DOCNUM' and node.text), '')
        candidates: list[tuple[str, int]] = []
        for _, _, sdata_node in sdata_nodes:
            raw = str(sdata_node.text or '')
            if len(raw) >= 18 and raw[:18].isdigit(): candidates.append((raw[:18], 0))
            if len(raw) >= 21 and raw[3:21].isdigit(): candidates.append((raw[3:21], 3))
        repeated = {}
        for candidate in candidates: repeated[candidate] = repeated.get(candidate, 0) + 1
        repeated_after_function = {key: count for key, count in repeated.items() if key[1] == 3 and count > 1}
        repeated_at_start = {key: count for key, count in repeated.items() if key[1] == 0 and count > 1}
        if repeated_after_function:
            legacy_docnum = max(repeated_after_function.items(), key=lambda item: item[1])[0]
        elif repeated_at_start:
            legacy_docnum = max(repeated_at_start.items(), key=lambda item: item[1])[0]
        else:
            legacy_docnum = None
        for node, original_name, sdata_node in sdata_nodes:
            row = {}
            raw = str(sdata_node.text or '')
            if legacy_docnum and (raw.startswith(legacy_docnum[0]) if legacy_docnum[1] == 0 else raw[3:21] == legacy_docnum[0]):
                row['DOCNUM'] = legacy_docnum[0]
            row.setdefault('DOCNUM', document)
            segment_name = original_name if original_name.upper() in field_index else cls._logical_segment(original_name, names)
            decoded = cls._decode_segment_fields(segment_name, sdata_node.text, row, field_index, layouts, encoding)
            if decoded:
                node.remove(sdata_node)
                for field_name, value in decoded.items():
                    child = ET.SubElement(node, field_name)
                    child.text = value

    @classmethod
    def _xml_to_raw_idoc(cls, value: Any, idoc_type: str, fields: list[dict] | None, segments: list[dict] | None, schema: str | None = None, encoding: str = 'utf-8',
                         long_values: _LongValues | None = None) -> dict:
        """Render named XML/JSON fields back into SAP fixed-width IDoc rows.

        The renderer is deliberately metadata-driven.  A field is truncated
        to its SAP byte range and a segment is padded to its declared length;
        no value can overwrite the next field or grow an SDATA record.
        ``long_values`` collects the fields that lose text that way.
        """
        if long_values is None: long_values = _LongValues()
        if not fields or not segments:
            schema_fields, schema_segments = cls._schema_metadata(schema)
            fields, segments = fields or schema_fields, segments or schema_segments
        field_index = cls._definition_index(fields, segments)['fields']
        logical_names = cls._segment_logical_names(segments)
        definition_lengths: dict[str, int] = {}
        physical_names: dict[str, str] = {}
        for segment in segments or []:
            if not isinstance(segment, dict):
                continue
            logical = str(segment.get('SEGMENTTYP') or segment.get('SEGMENTTYPE') or '').strip().upper()
            physical = str(segment.get('SEGMENTDEF') or segment.get('SEGMENTDEFN') or '').strip()
            if logical and physical:
                physical_names.setdefault(logical, physical)
            names = [str(segment.get(key) or '').strip().upper() for key in ('SEGMENTTYP', 'SEGMENTTYPE', 'SEGMENTDEF', 'SEGMENTDEFN')]
            try:
                length = int(str(segment.get('SEGLEN') or segment.get('SEGMENT_LENGTH') or '').strip())
            except (TypeError, ValueError):
                length = 0
            if length > 0:
                for name in names:
                    if name:
                        definition_lengths[name] = length

        # An XML element cannot hold the slashes of an SAP namespace: _ABC_E1HEAD is segment /ABC/E1HEAD.
        namespaced = {re.sub(r'[^A-Za-z0-9_.-]', '_', name): name for name in {*field_index, *logical_names} if '/' in name}

        def segment_name(node: ET.Element) -> str:
            tag = cls._xml_name(node.tag)
            return tag if tag.upper() in field_index or tag.upper() in logical_names else namespaced.get(tag.upper(), tag)
        xml_document = None
        if isinstance(value, str):
            try:
                xml_document = _idoc_xml(value, 'SAP_IDOC_RENDER')
            except ET.ParseError as exc:
                if value.lstrip('\ufeff \t\r\n').startswith('<'):
                    # Malformed IDoc XML must not pass through as a "raw" IDoc.
                    raise SapFault(f'Malformed SAP IDoc XML: {exc}', fault_type='SAP_IDOC_RENDER', code='MALFORMED_XML',
                                   cause='ParseError') from exc
                try:
                    value = json.loads(value)
                except ValueError:
                    return {'control': {}, 'data': [], 'rawIDoc': value}
        if isinstance(value, dict) and ('control' in value or 'data' in value):
            document = value
        elif xml_document is not None:
            document = {'xml': xml_document}
        else:
            if isinstance(value, dict) and idoc_type in value:
                value = value[idoc_type]
            document = {'xml': element_tree(cls._json_to_xml(value, idoc_type or 'IDoc'))}
        if isinstance(document, dict) and 'xml' in document:
            xml_root = document['xml']
            idoc_nodes = [node for node in xml_root.iter() if cls._xml_name(node.tag) == 'IDOC']
            if len(idoc_nodes) > 1:
                raise SapFault('IDoc renderer and posting require one IDOC document per call', fault_type='SAP_IDOC_RENDER',
                               code='MULTIPLE_IDOCS', cause='RuntimeError')
            idoc_node = idoc_nodes[0] if idoc_nodes else xml_root
            control_node = next((node for node in list(idoc_node) if cls._xml_name(node.tag) == 'EDI_DC40'), None)
            control = {cls._xml_name(child.tag): (child.text or '') for child in (list(control_node) if control_node is not None else [])}
            # EDI_DD40 HLEVEL: the control record is level 01, so a top-level
            # data segment is 02 (as in SAP's IDOCSYN/PT_SEGMENTS metadata).
            # Fetched segment metadata, when it carries HLEVEL, is authoritative.
            metadata_levels: dict[str, int] = {}
            for segment in segments or []:
                if not isinstance(segment, dict): continue
                level_text = str(segment.get('HLEVEL') or segment.get('HIERARCHY_LEVEL') or '').strip()
                if not level_text.isdigit() or not 1 <= int(level_text) <= 99: continue
                for key in ('SEGMENTTYP', 'SEGMENTTYPE', 'SEGMENTDEF', 'SEGMENTDEFN'):
                    name = str(segment.get(key) or '').strip().upper()
                    if name: metadata_levels.setdefault(name, int(level_text))
            segment_nodes = []
            def walk(parent: ET.Element, parent_number: str = '0', depth: int = 1) -> None:
                for child in list(parent):
                    name = segment_name(child)
                    if name.upper() in ('EDI_DC40', 'SDATA'):
                        continue
                    if depth > 1 and not (child.get('SEGMENT') == '1' or name.upper() in logical_names
                                          or name.upper() in field_index or len(child)):
                        continue
                    if depth > 98:
                        raise SapFault('IDoc segment hierarchy exceeds the two-digit HLEVEL limit', fault_type='SAP_IDOC_RENDER',
                                       code='HIERARCHY_DEPTH', cause='RuntimeError')
                    number = str(len(segment_nodes) + 1)
                    segment_nodes.append((number, parent_number, depth, child))
                    walk(child, number, depth + 1)
            walk(idoc_node)
            characters = _character_positions(encoding)
            unit = 'character' if characters else 'byte'
            def fit(text: str, width: int) -> Any:
                """Truncate to the SAP field width (characters or code-page bytes) without splitting a character."""
                if characters:
                    units = _units(text)
                    return units[:width - 1] if len(units) > width > 0 and '\ud800' <= units[width - 1] <= '\udbff' else units[:width]
                encoded = text.encode(encoding, errors='strict')[:width]
                while encoded:
                    try: encoded.decode(encoding, errors='strict'); break
                    except UnicodeDecodeError: encoded = encoded[:-1]
                return encoded
            def check(segment: str, field: str, text: str, kept: Any, maximum: int) -> None:
                supplied = _units(text) if characters else text.encode(encoding, errors='strict')
                if len(supplied) > len(kept) and supplied[len(kept):].strip():
                    long_values.add(segment, field, len(supplied.rstrip()), maximum)
            rows = []
            for number, parent_number, depth, node in segment_nodes:
                logical = segment_name(node)
                physical = physical_names.get(logical.upper(), logical)
                level = metadata_levels.get(logical.upper()) or metadata_levels.get(physical.upper()) or depth + 1
                definitions = field_index.get(logical.upper()) or field_index.get(physical.upper()) or []
                max_end = max([int(str(field.get('BYTE_LAST') or '0')) - 63 for field in definitions if str(field.get('BYTE_LAST') or '').isdigit()] or [0])
                supplied_sdata = next((child.text or '' for child in list(node) if cls._xml_name(child.tag) == 'SDATA'), '')
                supplied_length = len(_units(supplied_sdata)) if characters else len(supplied_sdata.encode(encoding, errors='strict'))
                segment_length = definition_lengths.get(physical.upper()) or definition_lengths.get(logical.upper()) or max_end or supplied_length
                if segment_length > 1000:
                    raise SapFault(f'IDoc segment {logical} exceeds the 1000-{unit} SDATA limit', fault_type='SAP_IDOC_RENDER',
                                   code='SDATA_LENGTH', cause='RuntimeError')
                buffer: Any = list(' ' * segment_length) if characters else bytearray(b' ' * segment_length)
                if supplied_sdata:
                    supplied = fit(supplied_sdata, segment_length)
                    buffer[:len(supplied)] = supplied
                    check(logical, '', supplied_sdata, supplied, segment_length)
                child_values = {cls._xml_name(child.tag).upper(): (child.text or '') for child in list(node) if cls._xml_name(child.tag) != 'SDATA'}
                unplaced = {cls._xml_name(child.tag).upper(): cls._xml_name(child.tag) for child in list(node)
                            if cls._xml_name(child.tag) != 'SDATA' and not len(child) and child.get('SEGMENT') != '1' and (child.text or '').strip()
                            and segment_name(child).upper() not in logical_names and segment_name(child).upper() not in field_index}
                for field in definitions:
                    name = str(field.get('FIELDNAME') or field.get('FIELDNAM') or field.get('FIELD') or '').strip()
                    supplied_name = name.upper()
                    if supplied_name not in child_values: supplied_name = re.sub(r'[^A-Z0-9_.-]', '_', supplied_name)
                    if not name or supplied_name not in child_values:
                        continue
                    try:
                        start = max(0, int(str(field.get('BYTE_FIRST') or '64')) - 64)
                        end = int(str(field.get('BYTE_LAST') or '63')) - 63
                    except (TypeError, ValueError):
                        continue
                    if end <= start or start >= len(buffer):
                        continue
                    unplaced.pop(supplied_name, None)
                    width = min(end, len(buffer)) - start
                    try: encoded = fit(child_values[supplied_name], width)
                    except UnicodeEncodeError as exc:
                        raise SapFault(unencodable(exc.object, encoding, exc, f'IDoc field {logical}-{name}'), fault_type='SAP_IDOC_RENDER',
                                       code='CHARACTER', cause='UnicodeEncodeError') from None
                    check(logical, name, child_values[supplied_name], encoded, width)
                    buffer[start:start + width] = encoded.ljust(width, ' ' if characters else b' ')
                for name in unplaced.values(): long_values.add_unknown(logical, name)
                rows.append({'SEGNAM': physical, 'SEGNUM': number, 'PSGNUM': parent_number, 'HLEVEL': f'{level:02d}',
                             **{key: control[key] for key in ('MANDT', 'DOCNUM') if control.get(key)},
                             'SDATA': _characters(''.join(buffer)) if characters else bytes(buffer).decode(encoding, errors='strict')})
            for name, maximum in _CONTROL_LAYOUT:
                if len(text := _units(str(control.get(name) or '')).rstrip()) > maximum:
                    long_values.add('EDI_DC40', name, len(text), maximum)
            return {'control': control, 'data': rows}
        return {'control': document.get('control') or {}, 'data': document.get('data') or []}

    @classmethod
    def _idoc_structured_tree(cls, structured: dict, idoc_type: str, fields, segments, schema, encoding) -> ET.Element:
        """Build the IDoc tree from the JCo IDOC_INBOUND_ASYNCHRONOUS result.

        JCo exposes an inbound IDoc as an import structure plus rows in
        IDOC_DATA_REC_40/30.  That is an RFC representation, not the XML
        representation expected by the IDoc parser and mapping canvas.  Keep
        the segment hierarchy from PSGNUM/SEGNUM and retain SDATA when field
        offsets are not available.  This produces stable, parseable XML
        without pretending that the fixed-width SDATA can safely be split
        into fields without the matching SAP segment definition.
        """
        root_name = re.sub(r'[^A-Za-z0-9_.-]', '_', str(idoc_type or 'IDoc')) or 'IDoc'
        root = ET.Element(root_name)
        idoc_node = ET.SubElement(root, 'IDOC')

        control = structured.get('control') or {}
        if isinstance(control, dict) and control:
            control_node = ET.SubElement(idoc_node, 'EDI_DC40')
            for key, value in control.items():
                if value is not None and str(value) != '':
                    child = ET.SubElement(control_node, re.sub(r'[^A-Za-z0-9_.-]', '_', str(key)) or 'field')
                    child.text = str(value)

        rows = structured.get('data') or []
        if not isinstance(rows, list):
            rows = [rows]
        nodes: dict[str, ET.Element] = {}
        parents: dict[str, str] = {}
        level_stack: list[str] = []
        if not fields or not segments:
            schema_fields, schema_segments = cls._schema_metadata(schema)
            fields, segments = fields or schema_fields, segments or schema_segments
        field_index = cls._definition_index(fields, segments)['fields']
        logical_names = cls._definition_index(fields, segments)['names']
        layouts = cls._definition_index(fields, segments)['layouts']
        # SAP numbers top-level data segments HLEVEL 02 (the control record
        # is level 01); some producers start at 01. The first segment is
        # always top-level, so its level (01 or 02) is the base.
        base_level = 1
        for row in rows:
            if isinstance(row, dict):
                first_level = str(row.get('HLEVEL') or '').strip().lstrip('0')
                if first_level == '2': base_level = 2
                break
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            name = str(row.get('SEGNAM') or row.get('SEGMENT') or row.get('SEGMENTNAME') or 'SEGMENT').strip()
            logical_name = logical_names.get(name.upper()) or cls._logical_segment(name, logical_names)
            tag = re.sub(r'[^A-Za-z0-9_.-]', '_', logical_name) or 'SEGMENT'
            number = str(row.get('SEGNUM') or '').strip().lstrip('0') or str(index + 1)
            if number in nodes:
                raise _IdocIntegrityError(f'IDoc contains duplicate segment number {number}')
            parent_value = row.get('PSGNUM')
            parent = '' if parent_value is None else str(parent_value).strip()
            level_text = str(row.get('HLEVEL') or '').strip().lstrip('0')
            level = int(level_text) - base_level + 1 if re.fullmatch(r'[0-9]{1,2}', level_text) else None
            if level is not None and level < 1:
                raise _IdocIntegrityError(f'IDoc segment {number} has hierarchy level {level_text} above the first segment')
            if not parent and level and level > 1:
                if level > len(level_stack) + 1:
                    raise _IdocIntegrityError(f'IDoc segment {number} has no preceding level {int(level_text) - 1} parent')
                parent = level_stack[level - 2]
            if level and level <= len(level_stack) + 1:
                level_stack[level - 1:] = [number]
            else:
                level_stack.clear()
            node = ET.Element(tag, {'SEGMENT': '1'})
            sdata = row.get('SDATA')
            decoded = cls._decode_segment_fields(name if name.upper() in field_index else logical_name, sdata, row, field_index, layouts, encoding)
            if decoded:
                for field_name, value in decoded.items():
                    child = ET.SubElement(node, field_name)
                    child.text = value
            elif sdata is not None and str(sdata) != '':
                data_node = ET.SubElement(node, 'SDATA')
                data_node.text = str(sdata)
            nodes[number] = node
            parents[number] = parent.lstrip('0') or '0'
        verified = {'0'}
        for number in parents:
            chain: set[str] = set()
            parent = number
            while parent not in verified:
                if parent in chain:
                    raise _IdocIntegrityError(f'IDoc segment hierarchy contains a cycle at segment {parent}')
                if parent not in parents:
                    raise _IdocIntegrityError(f'IDoc segment hierarchy references missing parent {parent}')
                chain.add(parent)
                parent = parents[parent]
            verified.update(chain)
        for number, node in nodes.items():
            nodes.get(parents[number], idoc_node).append(node)
        return root

    @staticmethod
    def _read_table_options(clauses: list) -> list[str]:
        """Split ABAP WHERE clauses into RFC_READ_TABLE OPTIONS lines (CHAR 72).

        A longer line would be truncated by SAP. Break only between tokens,
        never inside a quoted literal; each line boundary separates tokens.
        """
        lines: list[str] = []
        for clause in clauses or []:
            original = str(clause if clause is not None else '')
            text = original.strip()
            if not text: continue
            if len(original) <= 72:
                lines.append(original); continue
            tokens = re.findall(r"(?:'(?:''|[^'])*'|`(?:``|[^`])*`|[^\s'`])+", text)
            current = ''
            for token in tokens:
                if len(token) > 72:
                    raise SapConfigurationError(f'Read Table WHERE token exceeds the 72-character RFC_READ_TABLE line limit: {token[:40]}...',
                                                code='WHERE_TOKEN', cause='RuntimeError')
                candidate = f'{current} {token}' if current else token
                if len(candidate) <= 72: current = candidate
                else: lines.append(current); current = token
            if current: lines.append(current)
        return lines

    @staticmethod
    def _read_table_value(text: str, abap_type: str, name: str = '') -> Any:
        """Convert one RFC_READ_TABLE text value by its ABAP type (convertTypes).

        D → ISO date (initial 00000000 → None), T → HH:MM:SS, I/b/s/8 → int,
        P/F/a/e → int or float when written with a '.' decimal point. RFC_READ_TABLE
        writes packed numbers with the SAP user's decimal notation, so a value
        with a decimal comma or digit grouping stays text rather than being
        guessed. N (NUMC) keeps its leading zeros; C/X stay text.
        """
        value = str(text if text is not None else '').strip()
        kind = (abap_type or '').strip()
        if kind == 'D':
            if not value or set(value) <= {'0'}: return None
            return f'{value[:4]}-{value[4:6]}-{value[6:8]}' if re.fullmatch(r'\d{8}', value) else value
        if kind == 'T':
            if not value: return None
            return f'{value[:2]}:{value[2:4]}:{value[4:6]}' if re.fullmatch(r'\d{6}', value) else value
        if kind in ('I', 'b', 's', '8', 'P', 'F', 'a', 'e'):
            if not value: return None
            negative = value.endswith('-') or value.startswith('-')
            number = value.strip('-').strip()
            if re.fullmatch(r'\d+', number):
                return -int(number) if negative else int(number)
            if kind not in ('I', 'b', 's', '8') and re.fullmatch(r'\d*\.\d+(?:[Ee][+-]?\d+)?|\d+[Ee][+-]?\d+', number):
                return -float(number) if negative else float(number)
            return text.rstrip() if isinstance(text, str) else value
        return text

    @staticmethod
    def _release(value: Any) -> str:
        release = str(value or '').strip().lower().replace('.', '')
        if release in ('', 'current', 'latest', 'auto', 'autodetect'): return ''
        if release not in ('720', '730'): raise SapConfigurationError('SAP release must be current, 720, or 730', code='RELEASE')
        return release

    def _params(self, cfg: dict) -> dict:
        connection_type = self._connection_type(cfg)
        params = {
            'client': cfg.get('client'), 'user': cfg.get('username') or cfg.get('user'),
            'passwd': cfg.get('password') or cfg.get('passwd'), 'lang': cfg.get('language') or 'EN',
            'saprouter': cfg.get('sapRouter') or cfg.get('saprouter'),
            # Non-Unicode SAP systems: the logon code page JCo converts with
            # (for example 1100 Latin-1, 8000 Shift_JIS). Unicode systems need none.
            'codepage': cfg.get('codePage') or cfg.get('codepage'),
        }
        if connection_type in ('logongroup', 'sncwithlogongroup'):
            params.update({'mshost': cfg.get('messageServerHost') or cfg.get('mshost'),
                           'sysid': cfg.get('systemId') or cfg.get('sysid'),
                           'group': cfg.get('logonGroup') or cfg.get('group')})
        else:
            params.update({'ashost': cfg.get('applicationServerHost') or cfg.get('ashost'),
                           'sysnr': cfg.get('systemNumber') or cfg.get('sysnr')})
        if connection_type in ('snc', 'sncwithlogongroup') or cfg.get('sncMode'):
            params.update({'snc_mode': cfg.get('sncMode') or '1',
                           'snc_partnername': cfg.get('sncPartnerName') or cfg.get('snc_partnername'),
                           'snc_lib': cfg.get('sncLibraryPath') or cfg.get('snc_lib'),
                           'snc_myname': cfg.get('sncMyName') or cfg.get('snc_myname'),
                           'snc_qop': cfg.get('sncQop') or cfg.get('snc_qop')})
        return {key: value for key, value in params.items() if value not in (None, '')}

    def _validate_config(self, cfg: dict) -> None:
        if self._mode(cfg) == 'mock': return
        connection_type = self._connection_type(cfg)
        common = {'Client number': cfg.get('client'), 'Username': cfg.get('username') or cfg.get('user'),
                  'Password': cfg.get('password') or cfg.get('passwd')}
        if connection_type in ('logongroup', 'sncwithlogongroup'):
            common.update({'Message server host': cfg.get('messageServerHost') or cfg.get('mshost'),
                           'System ID': cfg.get('systemId') or cfg.get('sysid'),
                           'Logon group': cfg.get('logonGroup') or cfg.get('group')})
        else:
            common.update({'Application server host': cfg.get('applicationServerHost') or cfg.get('ashost'),
                           'System number': cfg.get('systemNumber') or cfg.get('sysnr')})
        if connection_type in ('snc', 'sncwithlogongroup'):
            common.update({'SNC partner name': cfg.get('sncPartnerName') or cfg.get('snc_partnername'),
                           'SNC library path': cfg.get('sncLibraryPath') or cfg.get('snc_lib')})
        missing = [label for label, value in common.items() if not str(value or '').strip()]
        if missing: raise SapConfigurationError(f"Required SAP connection values are missing: {', '.join(missing)}", code='MISSING_CONNECTION_VALUES')

    def _jco_values(self, cfg: dict) -> dict:
        self._validate_config(cfg)
        params = self._params(cfg)
        try:
            return {'destinationName': str(cfg.get('destinationName') or 'mina-sap'),
                    **{f'jco.client.{key}': value for key, value in params.items()},
                    'jco.destination.pool_capacity': max(1, int(cfg.get('poolCapacity') or cfg.get('maximumConnections') or 8)),
                    'jco.destination.peak_limit': max(1, int(cfg.get('peakLimit') or cfg.get('maximumConnections') or 8)),
                    'jco.destination.expiration_time': max(1000, int(cfg.get('connectionExpirationMilliseconds') or 600000))}
        except (TypeError, ValueError) as exc:
            raise SapConfigurationError(f'SAP connection pool settings must be whole numbers: {exc}', code='POOL_SETTINGS') from exc

    def _jco_call(self, cfg: dict, function_name: str, arguments: dict | None = None, tables: dict | None = None, changing: dict | None = None) -> dict:
        protocol = str(cfg.get('transactionProtocol') or cfg.get('idocInputMode') or '').strip().lower()
        if protocol.replace('-', '') == 'bgrfc':
            # JCo bgRFC needs a background unit and SAP-side queue/destination
            # setup that the bridge does not implement. Never run it as sRFC.
            raise SapConfigurationError('bgRFC is not supported by the MINA SAP bridge; select Request/Reply (sRFC), tRFC or qRFC',
                                        code='BGRFC_UNSUPPORTED')
        transactional = flag(cfg.get('transactional')) or protocol in ('trfc', 'qrfc', 't-rfc', 'q-rfc')
        if protocol in ('qrfc', 'q-rfc') and not str(cfg.get('queueName') or '').strip():
            raise SapConfigurationError('qRFC IDoc delivery requires a SAP queue name', code='QUEUE_NAME')
        values = {
            **self._jco_values(cfg),
            'functionName': function_name,
            'transactional': str(transactional).lower(),
            'transactionProtocol': protocol or 'srfc',
            'autoCommit': str(flag(cfg.get('autoCommit'))).lower(),
            'contextEnd': str(flag(cfg.get('contextEnd'))).lower(),
        }
        if cfg.get('queueName'): values['queueName'] = cfg.get('queueName')
        if flag(cfg.get('failOnBapiReturnError')):
            # The bridge then rolls back instead of auto-committing an LUW whose RETURN failed.
            values['failOnBapiReturnError'] = 'true'
        table_values = dict(tables or {})
        for group, parameters in (('argument', arguments), ('changing', changing)):
            for key, value in (parameters or {}).items():
                if group == 'argument' and isinstance(value, list) and all(isinstance(row, dict) for row in value):
                    table_values[str(key)] = value
                else:
                    flatten_sap_parameter(values, group, str(key), value)
        for table_name, rows in table_values.items():
            flatten_sap_rows(values, 'readTable' if function_name == 'RFC_READ_TABLE' else 'tableArg',
                             str(table_name), rows if isinstance(rows, list) else [rows])
        async_tid, tid_key = '', ''
        if protocol in ('trfc', 'qrfc', 't-rfc', 'q-rfc'):
            # Supply the TID so a retry of the same message reuses it and SAP
            # discards the duplicate instead of posting the IDoc twice.
            async_tid, tid_key = self._transaction_id(cfg, values)
            values['tid'] = async_tid
        try:
            result = self._jco_execute(cfg, values)
        except JavaBridgeError as exc:
            if async_tid:
                tid = str((getattr(exc, 'response', None) or {}).get('TID') or async_tid)
                self._remember_tid(tid_key, tid)
                error = sap_fault_from_bridge(exc, f'SAP JCo call failed (TID {tid}; a retry of this message reuses it): {exc}', tid=tid)
                error.sap_tid = tid
                raise error from exc
            raise sap_fault_from_bridge(exc, f'SAP JCo call failed: {exc}') from exc
        except BaseException:
            if async_tid: self._remember_tid(tid_key, async_tid)
            raise
        self._forget_tid(tid_key)
        return result

    def _jco_execute(self, cfg: dict, values: dict, attempt: int = 1) -> dict:
        # Deterministic mock/unit-test calls remain single-shot and never
        # require an installed SAP runtime. External calls use the pool.
        call_timeout = _call_timeout(cfg)
        if self._mode(cfg) == 'mock':
            return invoke_java('sap.call', cfg, values, family='sap', timeout=call_timeout)
        session_worker = cfg.get('__sessionWorker')
        if isinstance(session_worker, SapJcoWorker):
            try:
                # A stateful context commits only at its explicit boundary;
                # individual activities must not commit the shared LUW.
                values['autoCommit'] = 'false'
                result = session_worker.request('call', values, call_timeout)
                with self._state_lock:
                    session = self.sessions.get(str(cfg.get('sessionID') or ''))
                    if session: session['expiresAt'] = time.monotonic() + _session_idle_seconds(cfg)  # idle from now on
                if flag(cfg.get('contextEnd')):
                    commit = flag(cfg.get('autoCommit'))
                    if commit and flag(cfg.get('failOnBapiReturnError')) and _bapi_return_errors(result):
                        # Never commit a logical unit of work whose BAPI reported E/A.
                        commit = False
                        result.update(session_worker.request('rollback', timeout=15)); result['committed'] = False
                    else:
                        result.update(session_worker.request('commit' if commit else 'end', timeout=15))
                    with self._state_lock: self.sessions.pop(str(cfg.get('sessionID') or ''), None)
                    session_worker.close()
                return result
            except Exception:
                session_id = str(cfg.get('sessionID') or '')
                with self._state_lock: session = self.sessions.pop(session_id, None) if session_id else None
                if session and session.get('transactional'):
                    try: session_worker.request('rollback', timeout=15)
                    except Exception: pass
                if session: session_worker.close()
                raise
        # Never retain plaintext credentials in the pool index, but include
        # their fingerprint so distinct users/passwords cannot share a JVM.
        identity = {**self._jco_values(cfg), 'driverDirectory': str(cfg.get('driverDirectory') or '')}
        key = hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode('utf-8')).hexdigest()
        size = max(1, min(16, int(cfg.get('outboundWorkerCount') or 2)))
        retired: list[SapJcoWorker] = []
        with self._state_lock:
            now = time.monotonic()
            idle_seconds = max(60, int(cfg.get('outboundPoolIdleSeconds') or 1800))
            maximum_pools = max(1, min(128, int(cfg.get('maximumOutboundPools') or 16)))
            for pool_key in list(self.client_pools):
                alive = []
                for candidate in self.client_pools[pool_key]:
                    if candidate.process.poll() is None: alive.append(candidate)
                    else: retired.append(candidate)
                self.client_pools[pool_key] = alive
                if self._pool_starting.get(pool_key) or any(map(_worker_busy, alive)): continue  # never stop a running call
                if not alive or (pool_key != key and now - self._pool_last_used.get(pool_key, now) > idle_seconds):
                    retired.extend(self.client_pools.pop(pool_key, [])); self._pool_cursor.pop(pool_key, None); self._pool_last_used.pop(pool_key, None)
                    self._pool_idle_limit.pop(pool_key, None)
            idle_pools = [item for item, workers in self.client_pools.items()
                          if not self._pool_starting.get(item) and not any(map(_worker_busy, workers))]
            if key not in self.client_pools and len(self.client_pools) >= maximum_pools and idle_pools:
                oldest = min(idle_pools, key=lambda item: self._pool_last_used.get(item, 0))
                retired.extend(self.client_pools.pop(oldest)); self._pool_cursor.pop(oldest, None); self._pool_last_used.pop(oldest, None)
                self._pool_idle_limit.pop(oldest, None)
            pool = self.client_pools.setdefault(key, [])
            self._pool_idle_limit[key] = float(idle_seconds)
            starting = self._pool_starting.get(key, 0)
            to_start = max(0, size - len(pool) - starting)
            # Workers started by another caller are not usable yet; never wait on them under the lock.
            if not pool and not to_start: to_start = 1
            self._pool_starting[key] = starting + to_start
            self._pool_last_used[key] = now
        for old_worker in retired: old_worker.close()
        # Start JVMs outside the global lock so one slow SAP system cannot stall every SAP call.
        started: list[SapJcoWorker] = []
        surplus: list[SapJcoWorker] = []
        try:
            for _ in range(to_start):
                worker_values = {**self._jco_values(cfg), 'destinationName': f"{values['destinationName']}-{uuid.uuid4().hex[:12]}"}
                started.append(start_sap_worker(cfg, worker_values))
        finally:
            with self._state_lock:
                remaining = self._pool_starting.get(key, 0) - to_start
                if remaining > 0: self._pool_starting[key] = remaining
                else: self._pool_starting.pop(key, None)
                pool = self.client_pools.setdefault(key, [])
                for new_worker in started:
                    (pool if len(pool) < size else surplus).append(new_worker)
                # Drop workers another caller evicted/closed since they were pooled.
                pool[:] = [item for item in pool if _worker_alive(item)]
                if pool:
                    cursor = self._pool_cursor.get(key, 0) % len(pool)
                    order = [(cursor + step) % len(pool) for step in range(len(pool))]
                    cursor = next((index for index in order if not _worker_busy(pool[index])), cursor)
                    worker = pool[cursor]; self._pool_cursor[key] = cursor + 1
                    self._pool_last_used[key] = time.monotonic()
                    self._ensure_pool_sweeper()
                else:
                    self.client_pools.pop(key, None)
            for extra in surplus: extra.close()
        if not pool: raise JavaBridgeError('No SAP JCo worker is available')
        try:
            return worker.request('call', values, call_timeout)
        except JavaBridgeError as exc:
            if getattr(exc, 'unsent', False):
                if exc.timed_out or attempt >= 3: raise  # all workers are busy; they are healthy
                return self._jco_execute(cfg, values, attempt + 1)  # the worker was stopped while this call waited for it
            if getattr(exc, 'response', None) is None:
                # Timed out or exited without answering: the JVM may still be busy
                # with the call, so never hand it to another caller.
                self._evict_worker(key, worker)
            raise

    def _evict_worker(self, key: str, worker: SapJcoWorker) -> None:
        with self._state_lock:
            pool = self.client_pools.get(key)
            if pool and worker in pool:
                pool.remove(worker)
                if not pool:
                    self.client_pools.pop(key, None); self._pool_cursor.pop(key, None)
        try: worker.close()
        except Exception: pass
        if worker.process.poll() is None:
            try: worker.process.kill()
            except OSError: pass

    _TID_RETENTION_SECONDS = 24 * 3600
    _MAXIMUM_PENDING_TIDS = 10000

    def _tid_key(self, cfg: dict, values: dict) -> str:
        """Identify one message within one execution so its retries reuse a TID."""
        scope = str(cfg.get('_executionScope') or '').strip()
        if not scope: return ''
        message = {key: value for key, value in values.items() if not key.startswith('jco.') and key != 'destinationName'}
        return hashlib.sha256(json.dumps([scope, message], sort_keys=True, default=str).encode('utf-8')).hexdigest()

    def _transaction_id(self, cfg: dict, values: dict) -> tuple[str, str]:
        supplied = str(cfg.get('tid') or cfg.get('TID') or cfg.get('transactionId') or '').strip()
        if supplied:
            if len(supplied) > 24: raise ValueError('SAP tRFC/qRFC TID must be at most 24 characters')
            return supplied, ''
        key = self._tid_key(cfg, values)
        now = time.monotonic()
        with self._state_lock:
            for stale in [item for item, (_, created) in self._pending_tids.items() if now - created > self._TID_RETENTION_SECONDS]:
                self._pending_tids.pop(stale, None)
            if key and key in self._pending_tids: return self._pending_tids[key][0], key
        return uuid.uuid4().hex[:24].upper(), key

    def _remember_tid(self, key: str, tid: str) -> None:
        if not key: return
        with self._state_lock:
            if key not in self._pending_tids and len(self._pending_tids) >= self._MAXIMUM_PENDING_TIDS:
                self._pending_tids.pop(next(iter(self._pending_tids)), None)
            self._pending_tids[key] = (tid, time.monotonic())

    def _forget_tid(self, key: str) -> None:
        if not key: return
        with self._state_lock: self._pending_tids.pop(key, None)

    @staticmethod
    def _listener_key(cfg: dict) -> str:
        listener_function = cfg.get('listenerFunction') or cfg.get('functionName') or ('IDOC_INBOUND_ASYNCHRONOUS' if cfg.get('operation') == 'idoc_listener' else '')
        return '|'.join([*(str(cfg.get(key) or '').strip().lower() for key in ('gatewayHost', 'gatewayService', 'programId', 'driverDirectory')), str(listener_function).strip().lower()])

    @staticmethod
    def _idoc_response_parts(payload: dict) -> tuple[dict, list]:
        """Extract IDoc control/data defensively across JCo response variants."""
        if not isinstance(payload, dict):
            return {}, []
        containers = [payload.get('imports') or {}, payload.get('exports') or {}]
        control: dict = {}
        for container in containers:
            if not isinstance(container, dict):
                continue
            for key, value in container.items():
                normalized = re.sub(r'[^A-Z0-9]', '', str(key).upper())
                if 'IDOCCONTROLREC' in normalized and isinstance(value, dict):
                    control = value
                    break
            if control:
                break
        tables = payload.get('tables') or {}
        data: list = []
        if isinstance(tables, dict):
            for key, value in tables.items():
                normalized = re.sub(r'[^A-Z0-9]', '', str(key).upper())
                if 'IDOCCONTROLREC' in normalized:
                    if isinstance(value, list) and value and isinstance(value[0], dict):
                        if len(value) > 1:
                            raise ValueError('SAP bridge returned multiple IDoc control rows in one delivery. Rebuild the Java bridge so it emits one delivery per IDoc.')
                        control = value[0]
                    elif isinstance(value, dict):
                        control = value
                if 'IDOCDATAREC' in normalized and isinstance(value, list):
                    data = value
        return control, data

    def _listener_values(self, cfg: dict) -> dict:
        destination_name = str(cfg.get('destinationName') or 'mina-sap-listener')
        program_id = str(cfg.get('programId') or cfg.get('progid') or 'sap-listener')
        default_tid_store = os.path.join(os.getenv('MINA_DATA_DIR', os.getcwd()), 'sap-tids-' + re.sub(r'[^A-Za-z0-9_.-]', '_', program_id) + '.properties')
        tid_management = str(cfg.get('tidManagement') or 'active').strip().lower()
        values = {
            'destinationName': destination_name,
            **{f'jco.client.{key}': value for key, value in self._params(cfg).items()},
            'jco.server.gwhost': cfg.get('gatewayHost') or cfg.get('gwhost'),
            'jco.server.gwserv': cfg.get('gatewayService') or cfg.get('gwserv'),
            'jco.server.saprouter': cfg.get('sapRouter') or cfg.get('saprouter'),
            'jco.server.progid': program_id,
            'jco.server.repository_destination': destination_name,
            'jco.server.tid_store': cfg.get('tidStorePath') or default_tid_store,
            # JCo doubles its wait up to this many seconds. Its own default of an hour leaves
            # the program ID unregistered long after SAP is back.
            'jco.server.max_startup_delay': max(1, int(float(cfg.get('maxStartupDelay') or 30))),
            'jco.server.connection_count': int(cfg.get('maximumConnections') or cfg.get('connectionCount') or 8),
            'jco.server.ack_timeout_seconds': max(1, int(float(cfg.get('ackTimeoutSeconds') or cfg.get('sapAckTimeoutSeconds') or 300))),
            'jco.server.max_pending_events': max(2, min(4096, int(cfg.get('maxPendingEvents') or int(cfg.get('maximumConnections') or cfg.get('connectionCount') or 8) * 2))),
            'listenerFunction': str(cfg.get('listenerFunction') or cfg.get('functionName') or 'IDOC_INBOUND_ASYNCHRONOUS').strip(),
        }
        # Preserve the existing durable default, while allowing an explicitly
        # disabled SAP TIDManager resource to opt out for non-transactional
        # test flows. The Java bridge still receives a deterministic property.
        if tid_management in ('disabled', 'none', 'off', 'false', '0'):
            values['jco.server.tid_management'] = 'disabled'
        else:
            values['jco.server.tid_management'] = 'active'
        return values

    async def receive_idoc(self, cfg: dict) -> dict:
        """Receive an IDoc or RFC/BAPI request from a persistent JCo server."""
        listener_operation = str(cfg.get('operation') or 'idoc_listener').strip().lower()
        rfc_listener = listener_operation == 'rfc_bapi_listener'
        if rfc_listener:
            function_name = str(cfg.get('functionName') or cfg.get('listenerFunction') or '').strip()
            if not function_name:
                raise SapConfigurationError('RFC/BAPI Listener requires a fetched function module name', code='FUNCTION_NAME', cause='RuntimeError')
            if str(cfg.get('invocationProtocol') or '').strip().lower().replace('-', '') == 'bgrfc':
                # Inbound bgRFC needs a JCo unit handler that the bridge does not register.
                raise SapConfigurationError('bgRFC is not supported by the MINA SAP listener; select Request/Reply, tRFC or qRFC',
                                            code='BGRFC_UNSUPPORTED')
            cfg = {**cfg, 'listenerFunction': function_name}
        else:
            cfg = {**cfg, 'listenerFunction': 'IDOC_INBOUND_ASYNCHRONOUS'}
        if self._mode(cfg) == 'mock':
            if rfc_listener:
                request = cfg.get('mockInput') or {'imports': {'REQUEST': 'MINA mock RFC'}, 'tables': {}}
                return {'RfcRequest': request, 'functionName': cfg.get('listenerFunction'), 'invocationProtocol': cfg.get('invocationProtocol', 'Request/Reply'), 'received': True, 'mock': True, 'jcoDiagnostics': []}
            idoc_type = str(cfg.get('idocType') or (cfg.get('selectedIdoc') or {}).get('idocType') or 'MOCKIDOC')
            xml_payload = f'<{re.sub(r"[^A-Za-z0-9_.-]", "_", idoc_type)}><IDOC><EDI_DC40><TABNAM>EDI_DC40</TABNAM><IDOCTYP>{idoc_type}</IDOCTYP></EDI_DC40></IDOC></{re.sub(r"[^A-Za-z0-9_.-]", "_", idoc_type)}>'
            parsed = self._normalize_idoc_arrays(self._xml_to_json(ET.fromstring(xml_payload)), cfg)
            return {'SAPIDoc': parsed, 'controlRecord': parsed.get('IDOC', {}).get('EDI_DC40', {}), 'payload': xml_payload, 'IDocXML': xml_payload, 'format': 'XML', 'received': True, 'mock': True, 'jcoDiagnostics': []}
        for label, key in (('Program ID', 'programId'), ('Gateway host', 'gatewayHost'), ('Gateway service', 'gatewayService')):
            if not str(cfg.get(key) or '').strip():
                raise SapConfigurationError(f'{label} is required for an SAP IDoc listener', code='LISTENER_SETTINGS', cause='RuntimeError')
        listener_key = self._listener_key(cfg)
        listener = self.listeners.get(listener_key)
        starting_listener = listener is None or listener.process.poll() is not None
        owner = str(cfg.get('_listenerOwner') or '')
        if owner and not starting_listener and self._listener_owners.get(listener_key, owner) != owner:
            raise SapConfigurationError(f'Another starter task already listens with SAP program ID {cfg.get("programId")!r}. SAP delivers every message of '
                                        'a program ID to one listener: use one starter task, or give each starter its own program ID', code='LISTENER_IN_USE')
        if listener is None or listener.process.poll() is not None:
            async with self._listener_start_lock:
                listener = self.listeners.get(listener_key)
                if listener is None or listener.process.poll() is not None:
                    if listener: listener.close()
                    try: listener = start_sap_listener(cfg, self._listener_values(cfg))
                    except JavaBridgeError as exc: raise sap_fault_from_bridge(exc, f'SAP JCo listener failed to start: {exc}') from exc
                    self.listeners[listener_key] = listener
                    if owner: self._listener_owners[listener_key] = owner
                    starting_listener = True
                else:
                    starting_listener = False
        delivery_id = None
        try:
            # The timeout is only for initial listener registration. Once the
            # JCo server is established, waiting for the next IDoc is a normal
            # long-running state; an idle SAP gateway must not be treated as a
            # broken listener and closed after 30 seconds.
            startup_timeout = float(cfg.get('timeoutMilliseconds') or cfg.get('timeoutMs') or 30000) / 1000
            diagnostics = []
            diagnostic_fields = ('level', 'phase', 'message', 'serverName', 'programId', 'gatewayHost',
                                 'gatewayService', 'repositoryDestination', 'tidStore', 'functionName',
                                 'connectionCount', 'TID', 'CPIC_ID', 'packageSize', 'errorType', 'error')
            gateway = {}
            while True:
                event = await listener.next_event(timeout=startup_timeout if starting_listener else None)
                if event.get('event') == 'jco_log':
                    diagnostics.append({key: event[key] for key in diagnostic_fields if key in event})
                    if event.get('phase') == 'gateway_state' and event.get('state') in ('DEAD', 'ALIVE'):
                        gateway = {'gatewayState': 'connected'} if event['state'] == 'ALIVE' else {
                            'gatewayState': 'lost', 'gatewayMessage': f"the SAP gateway {cfg.get('gatewayHost')} cannot be reached; SAP JCo registers the program ID again by itself"}
                    if event.get('level') == 'ERROR' or not starting_listener and str(event.get('phase')).startswith('gateway_'):
                        return {'received': False, 'jcoDiagnostics': diagnostics, **gateway}
                elif event.get('event') != 'listening':
                    break
                elif starting_listener:
                    diagnostics.append({'level': 'INFO', 'phase': 'listening', 'message': 'SAP JCo RFC server is listening for IDocs', 'serverName': event.get('serverName'), 'programId': event.get('programId'), 'gatewayHost': event.get('gatewayHost'), 'gatewayService': event.get('gatewayService'), 'repositoryDestination': event.get('repositoryDestination'), 'jcoServerClass': event.get('jcoServerClass')})
                    return {'listening': True, 'received': False, 'format': 'XML', 'jcoDiagnostics': diagnostics, **gateway}
            payload = event.get('payload') or {}
            delivery_id = str(event.get('deliveryId') or '').strip() or None
            if rfc_listener:
                if delivery_id:
                    try: reply_window = max(1.0, float(cfg.get('ackTimeoutSeconds') or cfg.get('sapAckTimeoutSeconds') or 300))
                    except (TypeError, ValueError): reply_window = 300.0
                    now = time.monotonic()
                    with self._state_lock:
                        for stale in [key for key, deadline in self._reply_deadlines.items() if deadline + 3600 < now]:
                            self._reply_deadlines.pop(stale, None)
                        self._reply_deadlines[delivery_id] = now + reply_window
                return {
                    'RfcRequest': payload,
                    'imports': payload.get('imports', {}) if isinstance(payload, dict) else {},
                    'changing': payload.get('changing', {}) if isinstance(payload, dict) else {},
                    'tables': payload.get('tables', {}) if isinstance(payload, dict) else {},
                    'functionName': event.get('functionName') or cfg.get('listenerFunction'),
                    'invocationProtocol': cfg.get('invocationProtocol', 'Request/Reply'),
                    'TID': event.get('TID'),
                    'CPIC_ID': event.get('CPIC_ID'),
                    'received': True,
                    'jcoDiagnostics': diagnostics,
                    '_sapDeliveryId': delivery_id,
                    '_sapListenerKey': listener_key,
                }
            intake_started = time.perf_counter() if cfg.get('_captureReceiveTiming') else None
            # IDOC_INBOUND_ASYNCHRONOUS carries control data as an import
            # structure and IDoc segments as table rows.
            control, data = self._idoc_response_parts(payload)
            structured = {'control': control, 'data': data, 'raw': payload}
            # JCo returns RFC structures/tables.  Publish XML as the canonical
            # listener payload so downstream IDoc Parser and Log activities do
            # not receive an implementation-specific JSON envelope.
            idoc_type = cfg.get('idocType') or (cfg.get('selectedIdoc') or {}).get('idocType') or 'IDoc'
            selected_idoc = cfg.get('selectedIdoc') or {}
            metadata_fields, metadata_segments = self._metadata_for_idoc(selected_idoc)
            idoc_root = self._idoc_structured_tree(
                structured,
                str(idoc_type),
                metadata_fields,
                metadata_segments,
                selected_idoc.get('schema'),
                str(cfg.get('idocEncoding') or cfg.get('encoding') or 'utf-8'),
            )
            # Expose the same named-field representation in both formats.  The
            # raw RFC rows remain available separately for low-level JCo
            # diagnostics, but must not be the primary JSON IDoc payload.
            xml_payload = _idoc_text(idoc_root)
            parsed_payload = self._normalize_idoc_arrays(self._xml_to_json(idoc_root), cfg)
            idoc_record = parsed_payload.get('IDOC', {}) if isinstance(parsed_payload, dict) else {}
            if isinstance(idoc_record, list): idoc_record = idoc_record[0] if idoc_record else {}
            control_record = idoc_record.get('EDI_DC40', {}) if isinstance(idoc_record, dict) else {}
            if not control_record:
                control_record = control
            # Keep the named SAPIDoc JSON view for mappings/debugging, while
            # `payload` is deliberately XML because that is the listener
            # contract. The raw RFC representation is retained separately.
            result = {'SAPIDoc': parsed_payload, 'controlRecord': control_record, 'rawSAPIDoc': structured, 'payload': xml_payload, 'IDocXML': xml_payload, 'format': 'XML', 'received': True, 'TID': event.get('TID'), 'CPIC_ID': event.get('CPIC_ID'), 'packageSize': event.get('packageSize'), 'jcoDiagnostics': diagnostics, '_sapDeliveryId': delivery_id, '_sapListenerKey': listener_key}
            if intake_started is not None:
                result['_sapIntakeMs'] = (time.perf_counter() - intake_started) * 1000
            return result
        except JavaBridgeError as exc:
            if delivery_id:
                try: listener.acknowledge(delivery_id, False)
                except Exception: pass
            self.listeners.pop(listener_key, None)
            listener.close()
            raise sap_fault_from_bridge(exc) from exc
        except Exception:
            if delivery_id:
                try: listener.acknowledge(delivery_id, False)
                except Exception: pass
            raise

    def acknowledge_idoc(self, listener_key: str, delivery_id: str, success: bool, response: dict | None = None) -> None:
        with self._state_lock: self._reply_deadlines.pop(str(delivery_id), None)
        listener = self.listeners.get(listener_key)
        if not listener:
            raise RuntimeError(f'SAP JCo listener is unavailable for delivery {delivery_id}')
        listener.acknowledge(delivery_id, success, response)

    def reply_rfc(self, transport: dict, response: Any) -> dict:
        """Send the Reply from RFC/BAPI for the request that started this flow (once)."""
        delivery_id, listener_key = transport.get('deliveryId'), transport.get('listenerKey')
        if not delivery_id or not listener_key:
            raise SapFault('Reply from RFC/BAPI must run in the flow started by an RFC/BAPI Listener request',
                           fault_type='SAP_LISTENER', code='NO_LISTENER_REQUEST', cause='RuntimeError')
        if transport.get('completed'):
            # SAP has already received the response (or the request was confirmed
            # early); a second reply on another branch cannot reach the caller.
            raise SapFault(f'The RFC/BAPI request {delivery_id} has already been replied to', fault_type='SAP_LISTENER',
                           code='ALREADY_REPLIED', cause='RuntimeError')
        if not isinstance(response, dict):
            response = {'RESULT': response}
        with self._state_lock: deadline = self._reply_deadlines.get(str(delivery_id))
        if deadline is not None and time.monotonic() > deadline:
            with self._state_lock: self._reply_deadlines.pop(str(delivery_id), None)
            transport['completed'] = True
            raise SapFault(f'Reply from RFC/BAPI arrived after the listener reply timeout (ackTimeoutSeconds); SAP has already '
                           f'received an error for request {delivery_id}', fault_type='SAP_TIMEOUT', code='REPLY_TIMEOUT', cause='RuntimeError')
        try:
            self.acknowledge_idoc(listener_key, delivery_id, True, response)
        except Exception as exc:
            # The listener stopped or SAP gave up waiting (ackTimeoutSeconds).
            raise SapFault(f'Reply from RFC/BAPI could not be delivered to SAP: {exc}', fault_type='SAP_LISTENER',
                           code='REPLY_FAILED', cause=type(exc).__name__) from exc
        transport['completed'] = True
        return response

    def stop_listener(self, cfg: dict, owner: str = '') -> None:
        """Close the listener of these settings; with an owner only the one that this owner started."""
        key = self._listener_key(cfg)
        if owner and self._listener_owners.get(key, owner) != owner: return
        self._listener_owners.pop(key, None)
        listener = self.listeners.pop(key, None)
        if listener: listener.close()

    def test(self, cfg: dict) -> dict:
        release = self._release(cfg.get('release'))
        release_label = f'7.{release[-2:]}' if release else 'current / auto-detect'
        if self._mode(cfg) == 'mock': return {'ok':True,'message':f'SAP ECC {release_label} mock connection is ready for design-time execution'}
        try:
            result = invoke_java('sap.test', cfg, self._jco_values(cfg), family='sap', timeout=float(cfg.get('timeoutSeconds') or 30) + 5)
            return {
                'ok': True,
                'message': result.get('message', 'SAP JCo connection succeeded'),
                'destination': result.get('destination'),
                'jcoVersion': result.get('jcoVersion'),
                'javaVersion': result.get('javaVersion'),
                'architecture': result.get('architecture'),
                'loadedJars': result.get('loadedJars', []),
            }
        except JavaBridgeError as exc:
            fault = sap_fault_from_bridge(exc)
            return {'ok': False, 'message': f'SAP JCo connection failed: {exc}', 'faultType': fault.fault_type, 'code': fault.code}

    @staticmethod
    def _mock_idocs() -> list[dict]:
        return [
            {'idocType':'ORDERS05','description':'Sales order / purchase order','release':'750','extensionType':''},
            {'idocType':'INVOIC02','description':'Invoice document','release':'750','extensionType':''},
            {'idocType':'DELVRY07','description':'Delivery document','release':'750','extensionType':''},
            {'idocType':'MATMAS05','description':'Material master','release':'750','extensionType':''},
        ]

    @staticmethod
    def _schema(idoc_type: str, release: str, extension: str, segments: list[dict], fields: list[dict] | None = None) -> str:
        fields = fields or []
        records: dict[str, dict] = {}

        def value(item: dict, *names: str) -> str:
            """Read SAP JCo row values defensively across ECC releases."""
            lowered = {str(key).upper(): item_value for key, item_value in item.items()}
            for name in names:
                item_value = lowered.get(name.upper())
                if item_value is not None and str(item_value).strip():
                    return str(item_value).strip()
            return ''

        def key(name: str) -> str:
            return re.sub(r'[^A-Z0-9_]', '', name.upper())

        def max_occurs(item: dict) -> str:
            # SAP's complete IDoc metadata reports OCCMAX for a segment
            # occurrence within its parent. The generated IDoc schema follows
            # the IDoc envelope convention: the envelope/header and
            # level-1 segments occur once, top-level level-2 business segments
            # may repeat, and nested segments use their declared OCCMAX.
            try:
                level = int(value(item, 'HLEVEL', 'HIERARCHY_LEVEL') or '0')
            except ValueError:
                level = 0
            if level <= 1:
                return '1'
            if level == 2:
                return 'unbounded'
            try:
                maximum = int(value(item, 'OCCMAX', 'MAXOCCURS', 'MAX_OCCURS') or '1')
            except ValueError:
                maximum = 1
            return 'unbounded' if maximum > 1 else '1'

        for item in segments:
            name = value(item, 'SEGMENTTYPE', 'SEGMENTTYP', 'SEGTYP', 'SEGMENT', 'SEGTYP30', 'SEGTYP2')
            if name:
                records.setdefault(name, {'parent': value(item, 'PARSEG', 'PARENT', 'PARENTSEGMENT'), 'fields': [], 'maxOccurs': max_occurs(item)})
        # EDI_DC40 is part of every IDoc envelope but is not returned as a
        # business segment by every SAP release. Keep its standard control
        # fields in the generated mapping schema regardless.
        control_fields = (
            'TABNAM', 'MANDT', 'DOCNUM', 'DOCREL', 'STATUS', 'DIRECT',
            'OUTMOD', 'EXPRSS', 'TEST', 'IDOCTYP', 'CIMTYP', 'MESTYP',
            'MESCOD', 'MESFCT', 'STD', 'STDVRS', 'STDMES', 'SNDPOR',
            'SNDPRT', 'SNDPFC', 'SNDPRN', 'RCVPOR', 'RCVPRT',
            'RCVPFC', 'RCVPRN', 'CREDAT', 'CRETIM', 'REFINT', 'REFGRP',
            'REFMES', 'ARCKEY', 'SERIAL',
        )
        records.setdefault('EDI_DC40', {'parent': '', 'fields': list(control_fields), 'maxOccurs': '1'})
        for item in fields:
            segment = value(item, 'SEGMENTTYP', 'SEGMENTTYPE', 'SEGTYP', 'SEGMENT', 'SEGTYP30', 'SEGTYP2')
            name = value(item, 'FIELDNAME', 'FIELDNAM', 'FIELD', 'FNAME')
            if not segment or not name:
                continue
            matching_segment = next((existing for existing in records if key(existing) == key(segment)), None)
            if matching_segment is None:
                # Some SAP releases return field rows for a segment that is
                # omitted from PT_SEGMENTS. Keep the field rather than losing
                # it, so the generated schema remains useful for mapping.
                matching_segment = segment
                records[matching_segment] = {'parent': '', 'fields': [], 'maxOccurs': '1'}
            records[matching_segment]['fields'].append(name)
        if not records:
            records = {'EDI_DC40': {'parent': '', 'fields': []}, f'E1{re.sub("[^A-Z0-9]", "", idoc_type.upper())[:12]}': {'parent': '', 'fields': []}}
        def safe(value: str) -> str: return re.sub(r'[^A-Za-z0-9_.-]', '_', value) or 'Segment'
        children = {name: [] for name in records}
        roots = []
        for name, item in records.items():
            parent = item['parent']
            if parent in records: children[parent].append(name)
            else: roots.append(name)
        types = []
        for name, item in records.items():
            elements = ''.join(f'<xs:element name="{escape(safe(field))}" minOccurs="0" type="xs:string"/>' for field in dict.fromkeys(item['fields']))
            elements += ''.join(f'<xs:element name="{escape(child)}" minOccurs="0" maxOccurs="{records[child].get("maxOccurs", "1")}" type="{escape(safe(child))}Type"/>' for child in children[name])
            if not elements: elements = '<xs:sequence/>'
            types.append(f'<xs:complexType name="{escape(safe(name))}Type"><xs:sequence>{elements}</xs:sequence></xs:complexType>')
        root_segments = [name for name in roots if name != 'EDI_DC40']
        idoc_elements = '<xs:element name="EDI_DC40" minOccurs="0" type="EDI_DC40Type"/>'
        idoc_elements += ''.join(f'<xs:element name="{escape(name)}" minOccurs="0" maxOccurs="{records[name].get("maxOccurs", "1")}" type="{escape(safe(name))}Type"/>' for name in root_segments)
        types.append(f'<xs:complexType name="IDOCType"><xs:sequence>{idoc_elements}</xs:sequence></xs:complexType>')
        return f'''<?xml version="1.0" encoding="UTF-8"?>
<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:sap-com:document:sap:idoc:{escape(idoc_type)}" elementFormDefault="qualified">
  <xs:annotation><xs:documentation>SAP IDoc {escape(idoc_type)} release {escape(release or '')} extension {escape(extension or '')}</xs:documentation></xs:annotation>
  {''.join(types)}
  <xs:element name="{escape(idoc_type)}"><xs:complexType><xs:sequence><xs:element name="IDOC" minOccurs="0" type="IDOCType"/></xs:sequence></xs:complexType></xs:element>
</xs:schema>'''

    def list_idocs(self, cfg: dict, search: str = '', limit: int = 250) -> list[dict]:
        configured_release = self._release(cfg.get('release'))
        if self._mode(cfg) == 'mock':
            term = search.lower().strip()
            return [{**item, 'release':configured_release or item['release']} for item in self._mock_idocs() if not term or term in (item['idocType']+' '+item['description']).lower()]
        # SAP's IDoc API provides the type catalog directly. This avoids
        # querying EDBAS through RFC_READ_TABLE, which is intended for the
        # explicit Read Table activity and varies across ECC installations.
        result = self._jco_call(cfg, 'IDOCTYPES_LIST_WITH_MESSAGES',
                                {'PI_RELEASE': configured_release} if configured_release else {})
        found = []
        term = search.lower().strip()
        for row in result.get('tables', {}).get('PT_IDOCTYPES', []):
            idoc_type = str(row.get('IDOCTYP') or row.get('IDOCTYPE') or '').strip()
            description = str(row.get('DESCRIPT') or row.get('DESCRIPTION') or row.get('DESCRP') or '').strip()
            extension = str(row.get('EXTTYPE') or row.get('CIMTYP') or '').strip()
            if idoc_type and (not term or term in f'{idoc_type} {description}'.lower()) and not any((item['idocType'], item['extensionType']) == (idoc_type, extension) for item in found):
                found.append({'idocType': idoc_type, 'release': configured_release or str(row.get('RELEASE') or '').strip(), 'extensionType': extension, 'description': description or 'SAP IDoc basic type'})
            if len(found) >= int(limit): break
        return found

    def idoc_metadata(self, cfg: dict, idoc_type: str, extension: str = '', release: str = '') -> dict:
        effective_release = self._release(release or cfg.get('release'))
        fields: list[dict] = []
        if self._mode(cfg) == 'mock':
            found = next((item for item in self._mock_idocs() if item['idocType'] == idoc_type), {'idocType':idoc_type,'description':'Mock SAP IDoc','release':'750','extensionType':extension})
            base = {**found, 'release':effective_release or found.get('release','750'), 'extensionType':extension or found.get('extensionType','')}
            segments = [{'SEGMENTTYPE':'EDI_DC40'},{'SEGMENTTYPE':f'E1{idoc_type[:12]}'}]
        else:
            result = self._jco_call(cfg, 'IDOCTYPE_READ_COMPLETE', {'PI_IDOCTYP': idoc_type, 'PI_CIMTYP': extension or '', 'PI_RELEASE': effective_release, 'PI_VERSION': '3'})
            tables = result.get('tables', {})
            segments = tables.get('PT_SEGMENTS') or tables.get('IDOC_STRUCT') or tables.get('PT_IDOC_STRUCT') or tables.get('SEGMENTS') or []
            fields = tables.get('PT_FIELDS') or tables.get('FIELDS') or []
            base = {'idocType': idoc_type, 'description': 'SAP IDoc metadata', 'release': effective_release or 'current', 'extensionType': extension}
        return {**base, 'segments': segments, 'fields': fields, 'schema': self._schema(idoc_type, base.get('release',''), base.get('extensionType',''), segments, fields), 'fetched': True}

    _IDOC_FAULTS = {'idoc_parser': 'SAP_IDOC_PARSE', 'idoc_converter': 'SAP_IDOC_PARSE', 'idoc_renderer': 'SAP_IDOC_RENDER',
                    'post_idoc': 'SAP_IDOC_RENDER', 'idoc_reader': 'SAP_IDOC_RENDER'}

    def execute(self, operation: str, cfg: dict, payload: Any) -> dict:
        """Run one SAP activity; every failure is a documented SapFault (see SAP_FAULT_TYPES)."""
        try:
            return self._execute(operation, cfg, payload)
        except SapFault:
            raise
        except JavaBridgeError as exc:
            raise sap_fault_from_bridge(exc, cause='JavaBridgeError') from exc
        except LookupError as exc:
            # An unknown idocEncoding/encoding codec name.
            raise SapConfigurationError(f'Unknown SAP IDoc character encoding: {exc}', code='ENCODING', cause=type(exc).__name__) from exc
        except (ET.ParseError, UnicodeError, ValueError, RuntimeError) as exc:
            idoc_fault = self._IDOC_FAULTS.get(operation)
            if idoc_fault:
                code = ('MALFORMED_XML' if isinstance(exc, ET.ParseError) else 'ENCODING' if isinstance(exc, UnicodeError)
                        else 'IDOC_TYPE_MISMATCH' if 'mismatch' in str(exc) else '')
                raise SapFault(str(exc), fault_type=idoc_fault, code=code, cause=type(exc).__name__) from exc
            if isinstance(exc, ValueError):
                raise SapConfigurationError(str(exc), cause=type(exc).__name__) from exc
            raise SapFault(str(exc), fault_type='SAP_RFC_ERROR', cause=type(exc).__name__) from exc

    def _execute(self, operation: str, cfg: dict, payload: Any) -> dict:
        if operation == 'idoc_listener': return payload if isinstance(payload, dict) else {'payload':payload}
        if operation == 'rfc_bapi_listener': return payload if isinstance(payload, dict) else {'payload':payload}
        if operation == 'dynamic_connection':
            self._prune_sessions()
            closing = flag(cfg.get('terminateConnection'))
            session_id = cfg.get('sessionID') or (payload.get('sessionID') if closing and isinstance(payload, dict) else None)
            if closing and not session_id:
                raise SapFault('Map the session ID of the SAP dynamic connection to close', fault_type='SAP_SESSION',
                               code='SESSION_NOT_FOUND', cause='RuntimeError')
            session_id = str(session_id or uuid.uuid4())
            if closing:
                with self._state_lock: session = self.sessions.pop(session_id, None)
                if session is None and flag(cfg.get('commitOnTerminate')):
                    raise SapFault(f'SAP dynamic connection session {session_id!r} is missing or expired; nothing was committed',
                                   fault_type='SAP_SESSION', code='SESSION_NOT_FOUND', cause='RuntimeError')
                if session and session.get('worker'):
                    action = 'commit' if flag(cfg.get('commitOnTerminate')) and session.get('transactional') else ('rollback' if session.get('transactional') else 'end')
                    try: session['worker'].request(action, timeout=15)
                    finally: session['worker'].close()
                return {'sessionID':session_id,'terminated':True,'transactional':bool(session and session.get('transactional')),
                        'committed': bool(session and session.get('transactional') and flag(cfg.get('commitOnTerminate')))}
            timeout_ms = max(1000, int(float(cfg.get('contextTimeout') or cfg.get('timeout') or 600000)))
            maximum_sessions = max(1, min(10000, int(cfg.get('maximumDynamicSessions') or 1024)))
            def session_fault(message: str, code: str) -> SapFault:
                return SapFault(message, fault_type='SAP_SESSION', code=code, cause='RuntimeError')
            with self._state_lock:
                # Fail before starting a JVM for a session that cannot be registered.
                if session_id in self.sessions:
                    raise session_fault(f'SAP dynamic connection session {session_id!r} already exists', 'SESSION_EXISTS')
                if len(self.sessions) >= maximum_sessions:
                    raise session_fault(f'SAP dynamic connection limit ({maximum_sessions}) has been reached', 'SESSION_LIMIT')
            worker = None
            if self._mode(cfg) != 'mock':
                worker_values = {**self._jco_values(cfg), 'destinationName': f"dynamic-{session_id}"}
                worker = start_sap_worker(cfg, worker_values)
                try:
                    worker.request('ping', timeout=_call_timeout(cfg))
                    if flag(cfg.get('transactional')): worker.request('begin', timeout=10)
                except Exception:
                    worker.close(); raise
            with self._state_lock:
                if session_id in self.sessions:
                    if worker: worker.close()
                    raise session_fault(f'SAP dynamic connection session {session_id!r} already exists', 'SESSION_EXISTS')
                if session_id not in self.sessions and len(self.sessions) >= maximum_sessions:
                    if worker: worker.close()
                    raise session_fault(f'SAP dynamic connection limit ({maximum_sessions}) has been reached', 'SESSION_LIMIT')
                self.sessions[session_id] = {'config': dict(cfg), 'worker':worker, 'transactional': flag(cfg.get('transactional')), 'expiresAt': time.monotonic() + timeout_ms / 1000}
                self._ensure_pool_sweeper()
            return {'sessionID':session_id,'connected':True,'transactional':flag(cfg.get('transactional'))}
        session_id = cfg.get('sessionID')
        if not session_id and isinstance(payload, dict) and not flag(payload.get('terminated')):
            # The default payload is ${last}; the output of a Dynamic Connection
            # *close* also carries sessionID and must not route the next call
            # into the session it just ended.
            session_id = payload.get('sessionID')
        if session_id:
            self._prune_sessions()
            with self._state_lock: session = self.sessions.get(str(session_id))
            if not session:
                raise SapFault(f'SAP dynamic connection session {session_id!r} is missing or expired', fault_type='SAP_SESSION',
                               code='SESSION_NOT_FOUND', cause='RuntimeError')
            cfg = {**session['config'], **cfg, 'sessionID': str(session_id), '__sessionWorker':session.get('worker')}
            session['expiresAt'] = time.monotonic() + _session_idle_seconds(cfg)
        if operation in ('idoc_converter','idoc_parser'):
            # Prefer explicit parser input mappings when present. This makes
            # the Input tab contract executable instead of merely visual,
            # while retaining the normal listener -> parser previous-output
            # shortcut for existing projects.
            mapped_raw = next((cfg[key] for key in ('IDoc', 'RawIDoc', 'rawIDoc') if cfg.get(key) is not None), None)
            mapped_control = cfg.get('SAPIDoc')
            if mapped_raw is None and _carries_idoc(mapped_control):
                payload, mapped_control = mapped_control, None  # a whole IDoc was mapped there, not only its control record
            raw = mapped_raw if mapped_raw is not None else (payload.get('payload', payload.get('IDocXML', payload.get('SAPIDoc', payload.get('rawIDoc', payload.get('IDoc', payload))))) if isinstance(payload,dict) else payload)
            if mapped_control is not None and isinstance(raw, dict) and 'control' not in raw and isinstance(mapped_control, dict):
                raw = {**raw, 'control': mapped_control}
            mode = str(cfg.get('idocOutputMode') or cfg.get('outputFormat') or 'JSON').strip().upper()
            if mode not in ('JSON', 'XML', 'RAW'): mode = 'JSON'
            encoding = str(cfg.get('idocEncoding') or cfg.get('encoding') or 'utf-8').strip() or 'utf-8'
            invalid_policy = 'replace' if str(cfg.get('invalidCharacterPolicy') or 'strict').lower() == 'replace' else 'strict'
            if raw is None or mapped_raw is None and isinstance(raw, dict) and not raw:
                raise SapFault('IDoc Parser received no IDoc; map the IDoc XML, flat records or JSON to the IDoc input',
                               fault_type='SAP_IDOC_PARSE', code='MISSING_IDOC', cause='ValueError')
            xml_text = raw.decode(encoding, errors=invalid_policy) if isinstance(raw, bytes) else str(raw or '') if isinstance(raw, str) else ''
            # A byte order mark from a file is not part of the document.
            xml_text = xml_text.removeprefix('\ufeff')
            xml_root = None
            expanded_xml = False
            if uses_jidoc_library(cfg):
                if not xml_text.lstrip().startswith('<'):
                    raise SapConfigurationError('SAP JIDocLib validates IDoc XML; select the built-in byte parser for flat EDI_DC40/EDI_DD40 records',
                                                code='PARSER_ENGINE', cause='RuntimeError')
                try:
                    invoke_java('sap.idoc_validate', cfg, {**self._jco_values(cfg), 'idocXml': xml_text}, family='sap', timeout=_call_timeout(cfg))
                except JavaBridgeError as exc:
                    fault = sap_fault_from_bridge(exc, f'SAP JIDocLib validation failed: {exc}')
                    if fault.fault_type == 'SAP_RFC_ERROR':
                        # The IDoc library rejected the document itself.
                        fault = SapFault(str(fault), fault_type='SAP_IDOC_PARSE', code='JIDOC_VALIDATION', details=fault.details, cause=fault.cause)
                    raise fault from exc
            json_value: Any
            if isinstance(raw, (str, bytes)) and xml_text.lstrip()[:1] == '{':
                try: document = loads_exact(xml_text)
                except ValueError: document = None
                if isinstance(document, dict) and isinstance(document.get('data'), list): raw = document  # IDoc rows as JSON text
            if isinstance(raw, (str, bytes)):
                textual = xml_text
                try: json_value = json.loads(textual)
                except ValueError:
                    try:
                        selected_idoc = cfg.get('selectedIdoc') or {}
                        metadata_fields, metadata_segments = self._metadata_for_idoc(selected_idoc)
                        xml_root = _idoc_xml(textual)
                        self._expand_sdata_tree(xml_root, metadata_fields, metadata_segments, selected_idoc.get('schema'), encoding)
                        expanded_xml = True
                        json_value = self._xml_to_json(xml_root)
                    except ET.ParseError as exc:
                        if textual.lstrip().startswith('<'):
                            raise SapFault(f'Malformed SAP IDoc XML: {exc}', fault_type='SAP_IDOC_PARSE', code='MALFORMED_XML',
                                           cause='ParseError') from exc
                        try:
                            flat = self._parse_flat_idoc(raw, cfg, metadata_fields, metadata_segments)
                            xml_root = self._idoc_structured_tree(flat, str(cfg.get('idocType') or selected_idoc.get('idocType') or 'IDoc'), metadata_fields, metadata_segments, selected_idoc.get('schema'), encoding)
                            expanded_xml = True
                            json_value = self._xml_to_json(xml_root)
                        except _IdocIntegrityError:
                            raise
                        except RuntimeError:
                            if self._mode(cfg) != 'mock': raise
                            json_value = {'rawIDoc': textual, 'segments': [line for line in textual.splitlines() if line]}
            else:
                json_value = raw
                if isinstance(raw, dict) and ('control' in raw or 'data' in raw):
                    idoc_type_hint = cfg.get('idocType') or (cfg.get('selectedIdoc') or {}).get('idocType') or 'IDoc'
                    selected_idoc = cfg.get('selectedIdoc') or {}
                    metadata_fields, metadata_segments = self._metadata_for_idoc(selected_idoc)
                    xml_root = self._idoc_structured_tree(
                        raw,
                        str(idoc_type_hint),
                        metadata_fields,
                        metadata_segments,
                        selected_idoc.get('schema'),
                        encoding,
                    )
                    expanded_xml = True
                    json_value = self._xml_to_json(xml_root)
                elif isinstance(raw, dict) and any(isinstance(item, (dict, list)) and ('SDATA' in item or (isinstance(item, list) and any(isinstance(row, dict) and 'SDATA' in row for row in item))) for item in raw.values()):
                    # Captured listener payloads and older projects may store
                    # the IDoc as a named JSON object keyed by physical E2
                    # segment definitions. Convert that representation to XML
                    # first so the exact same XSD/byte-offset decoder is used
                    # as for a live JCo delivery.
                    idoc_type_hint = cfg.get('idocType') or (cfg.get('selectedIdoc') or {}).get('idocType') or 'IDoc'
                    selected_idoc = cfg.get('selectedIdoc') or {}
                    metadata_fields, metadata_segments = self._metadata_for_idoc(selected_idoc)
                    xml_text = self._json_to_xml(raw, str(idoc_type_hint))
                    try:
                        xml_root = element_tree(xml_text)
                        self._expand_sdata_tree(xml_root, metadata_fields, metadata_segments, selected_idoc.get('schema'), encoding)
                        expanded_xml = True
                        json_value = self._xml_to_json(xml_root)
                    except ET.ParseError:
                        json_value = raw
            idoc_type = cfg.get('idocType') or cfg.get('selectedIdoc',{}).get('idocType')
            validate_type = cfg.get('validateIdocType', True)
            # A saved "false" string disables the check like the boolean does.
            if idoc_type and (validate_type in (None, '') or flag(validate_type)):
                for control_record in _idoc_control_records(json_value, idoc_type):
                    actual_type = str(control_record.get('IDOCTYP') or '').strip()
                    actual_extension = str(control_record.get('CIMTYP') or '').strip()
                    expected_extension = str(cfg.get('extensionType') or cfg.get('selectedIdoc',{}).get('extensionType') or '').strip()
                    if actual_type and actual_type.upper() != str(idoc_type).strip().upper():
                        raise SapFault(f'IDoc type mismatch: parser expects {idoc_type}, received {actual_type}', fault_type='SAP_IDOC_PARSE',
                                       code='IDOC_TYPE_MISMATCH', details={'expected': str(idoc_type), 'received': actual_type}, cause='RuntimeError')
                    if expected_extension and actual_extension.upper() != expected_extension.upper():
                        raise SapFault(f'IDoc extension mismatch: parser expects {expected_extension}, received {actual_extension or "none"}',
                                       fault_type='SAP_IDOC_PARSE', code='IDOC_EXTENSION_MISMATCH',
                                       details={'expected': expected_extension, 'received': actual_extension}, cause='RuntimeError')
            if not idoc_type and xml_root is not None:
                idoc_type = self._xml_name(xml_root.tag)
            json_value = self._normalize_idoc_arrays(json_value, {**cfg, 'idocType': idoc_type})
            # Match the output schema without serializing the same IDoc twice.
            # Historic direct paths remain available to runtime mappings, but
            # are not extra JSON keys in a publisher's wire payload.
            sap_idoc_value = json_value
            if idoc_type and isinstance(json_value, dict) and idoc_type not in json_value:
                sap_idoc_value = _IdocMapping({idoc_type: json_value}, json_value)
            if mode == 'XML':
                if expanded_xml:
                    output = ET.tostring(xml_root, encoding='unicode')
                else:
                    output = xml_text if xml_text.lstrip().startswith('<') else self._json_to_xml(json_value)
                # `payload` is the canonical downstream value for listener,
                # parser, mapper, and log activities. Keep the structured
                # JSON view for compatibility, but never make consumers know
                # which internal field contains the XML representation.
                result = {
                    # XML mode is a parser result: expose the parsed XML
                    # object for mappings and downstream activities. Keep the
                    # serialized document separately for explicit wire-format
                    # use (for example a publisher or file writer).
                    'xmlObject': json_value,
                    'SAPIDoc': sap_idoc_value,
                    'payload': output,
                    'IDocXML': output,
                    'format': 'XML',
                    'contentType': 'application/xml',
                    'idocType': idoc_type,
                    'schema': cfg.get('idocSchema') or cfg.get('selectedIdoc',{}).get('schema'),
                }
            elif mode == 'RAW': result = {'SAPIDoc': raw, 'format': 'RAW', 'idocType': idoc_type, 'schema': cfg.get('idocSchema') or cfg.get('selectedIdoc',{}).get('schema')}
            else: result = {'SAPIDoc': sap_idoc_value, 'format': 'JSON', 'idocType': idoc_type, 'schema': cfg.get('idocSchema') or cfg.get('selectedIdoc',{}).get('schema')}
            # The Input tree displays the selected basic type (for example
            # ARTMAS05) as its root. Publish that same key at runtime so a
            # mapping to the visible root does not resolve to an empty value.
            if idoc_type and idoc_type not in result:
                result = _IdocMapping(result, {idoc_type: json_value})
            return result
        if operation == 'idoc_renderer':
            selected_idoc = cfg.get('selectedIdoc') or {}
            metadata_fields, metadata_segments = self._metadata_for_idoc(selected_idoc)
            idoc_type = str(cfg.get('idocType') or selected_idoc.get('idocType') or 'IDoc')
            long_values = _LongValues()
            rendered = self._xml_to_raw_idoc(payload, idoc_type, metadata_fields, metadata_segments, selected_idoc.get('schema'),
                                             str(cfg.get('idocEncoding') or cfg.get('encoding') or 'utf-8'), long_values)
            long_values.report(cfg, operation)
            return {'rawIDoc': rendered, 'SAPIDoc': rendered, 'format': 'RAW', 'idocType': idoc_type, 'schema': selected_idoc.get('schema')}
        if operation not in ('post_idoc', 'idoc_reader'):
            # Every new SAP activity is created with idocInputMode=tRFC, but that
            # field belongs to IDoc delivery. A synchronous RFC (Invoke, Read
            # Table, acknowledgement) must not silently become a tRFC call that
            # returns no exports or tables; Invoke follows its own protocol field.
            cfg = {key: value for key, value in cfg.items() if key != 'idocInputMode'}
            invocation = str(cfg.get('invocationProtocol') or '').strip().lower().replace('-', '')
            if operation == 'invoke_rfc_bapi' and invocation == 'bgrfc':
                # Never silently run a saved bgRFC activity as synchronous RFC (mock included).
                raise SapConfigurationError('bgRFC is not supported by the MINA SAP bridge; select Request/Reply (sRFC), tRFC or qRFC',
                                            code='BGRFC_UNSUPPORTED')
            if operation == 'invoke_rfc_bapi' and not cfg.get('transactionProtocol') and invocation in ('trfc', 'qrfc'):
                cfg['transactionProtocol'] = invocation
        if operation in ('idoc_acknowledgment','idoc_confirmation'):
            if self._mode(cfg) == 'mock':
                return {'acknowledged':True,'status':cfg.get('status') or cfg.get('idocStatus','39'),'idocNumber':cfg.get('idocNumber') or (payload.get('idocNumber') if isinstance(payload,dict) else None)}
            function_name = str(cfg.get('functionName') or '').strip()
            if not function_name:
                raise SapConfigurationError(f'{operation} requires the SAP acknowledgment RFC function configured by the SAP system',
                                            code='FUNCTION_NAME', cause='RuntimeError')
            # Mapped RFC parameters win over the default ${last} payload, whose
            # unrelated keys (for example a parser's SAPIDoc) are not parameters.
            mapped = {key: cfg[key] for key in ('importParameters', 'changingParameters', 'tableParameters') if isinstance(cfg.get(key), dict)}
            if mapped:
                result = self._jco_call(cfg, function_name, mapped.get('importParameters') or {}, mapped.get('tableParameters') or {},
                                        mapped.get('changingParameters') or {})
            else:
                arguments = ({key: value for key, value in payload.items() if key not in ('sessionID', 'timeout', 'terminated', 'connected', 'transactional')}
                             if isinstance(payload, dict) else {'DATA': payload})
                result = self._jco_call(cfg, function_name, arguments)
            return {**result, 'acknowledged': True, 'status': cfg.get('status') or cfg.get('idocStatus'), 'idocNumber': cfg.get('idocNumber') or (payload.get('idocNumber') if isinstance(payload,dict) else None)}
        if operation == 'reply_rfc_bapi': return {'replied':True,'response':payload}
        if self._mode(cfg) == 'mock':
            return cfg.get('mockOutput') or {'operation':operation,'function':cfg.get('functionName'),'table':cfg.get('tableName'),'input':payload,'successful':True}
        if operation == 'read_table':
            table_name = str(cfg.get('tableName') or '').strip()
            if not table_name: raise SapConfigurationError('Read Table requires an SAP table or view name', code='TABLE_NAME', cause='RuntimeError')
            requested_fields = cfg.get('fields', [])
            if isinstance(requested_fields, str): requested_fields = [item.strip() for item in requested_fields.split(',') if item.strip()]
            where = cfg.get('where', [])
            if isinstance(where, str): where = [where] if where.strip() else []
            delimiter = '|' if cfg.get('delimiter') is None else str(cfg.get('delimiter'))
            if len(delimiter) > 1:
                # DELIMITER is CHAR 1 in RFC_READ_TABLE: SAP would keep only the
                # first character while MINA split by the whole string.
                raise SapConfigurationError(f'Read Table delimiter must be a single character, not {delimiter!r}', code='DELIMITER')
            try: row_count, row_skip = int(cfg.get('rowCount') or 0), int(cfg.get('rowSkip') or 0)
            except (TypeError, ValueError) as exc:
                raise SapConfigurationError('Read Table rowCount and rowSkip must be whole numbers', code='ROW_LIMITS', cause=type(exc).__name__) from exc
            if row_count < 0 or row_skip < 0:
                raise SapConfigurationError('Read Table rowCount and rowSkip cannot be negative', code='ROW_LIMITS')
            # RFC_READ_TABLE (default) or a compatible copy with the same
            # signature, such as BBP_RFC_READ_TABLE or a customer Z function.
            read_function = str(cfg.get('readTableFunction') or 'RFC_READ_TABLE').strip().upper()
            if not re.fullmatch(r'[A-Z0-9_/]{1,30}', read_function):
                raise SapConfigurationError(f'Invalid Read Table function name {read_function!r}', code='FUNCTION_NAME')
            try:
                result = self._jco_call(cfg, read_function, {'QUERY_TABLE': table_name, 'DELIMITER': delimiter, 'ROWCOUNT': row_count, 'ROWSKIPS': row_skip},
                                        {'OPTIONS': [{'TEXT': x} for x in self._read_table_options(where)], 'FIELDS': [{'FIELDNAME': x} for x in requested_fields]})
            except SapFault as fault:
                if fault.fault_type == 'SAP_ABAP_EXCEPTION' and fault.code == 'DATA_BUFFER_EXCEEDED':
                    # DATA-WA is CHAR 512: the selected fields plus delimiters are wider.
                    fault.args = (f'{fault} — the selected fields of {table_name} exceed the 512-character RFC_READ_TABLE row; '
                                  'select fewer or narrower fields or read the table in several field groups',)
                raise
            data = result.get('tables', {})
            metadata = data.get('FIELDS', [])
            names = [str(field.get('FIELDNAME') or '').strip() for field in metadata if isinstance(field, dict)] or list(requested_fields)
            # RFC_READ_TABLE reports each field's OFFSET/LENGTH within WA (the
            # offsets include delimiter widths). Slice by them when there is no
            # delimiter or a value contains it; splitting would misalign columns.
            try: spans = [(int(str(field['OFFSET']).strip()), int(str(field['LENGTH']).strip())) for field in metadata]
            except (KeyError, TypeError, ValueError): spans = None
            if spans is not None and len(spans) != len(names): spans = None
            if not delimiter and spans is None:
                raise SapFault('Read Table without a delimiter requires SAP FIELDS OFFSET/LENGTH metadata', fault_type='SAP_RFC_ERROR',
                               code='FIELD_METADATA', cause='RuntimeError')
            # Opt-in typing by the ABAP type RFC_READ_TABLE reports for each
            # field; the default keeps every value as the text SAP returned.
            types = ([str(field.get('TYPE') or '').strip() for field in metadata if isinstance(field, dict)]
                     if flag(cfg.get('convertTypes')) else [])
            rows = []
            for row in data.get('DATA', []):
                raw = str(row.get('WA', '')) if isinstance(row, dict) else str(row)
                values = raw.split(delimiter) if delimiter else []
                if spans is not None and (not delimiter or len(values) != len(names)):
                    values = [raw[offset:offset + length] for offset, length in spans]
                record = {name: values[index].rstrip() if index < len(values) else '' for index, name in enumerate(names)}
                if types:
                    for index, name in enumerate(names):
                        if index < len(types): record[name] = self._read_table_value(record[name], types[index], name)
                rows.append(record)
            return {'rows': rows, 'fields': metadata, 'rowCount': len(rows), 'tableName': table_name}
        function = cfg.get('functionName') or ('IDOC_INBOUND_ASYNCHRONOUS' if operation in ('post_idoc', 'idoc_reader') else '')
        if not function: raise SapConfigurationError(f'{operation} requires a functionName', code='FUNCTION_NAME', cause='RuntimeError')
        args = payload if isinstance(payload, dict) else {'DATA': payload}
        changing = {}
        tables = {}
        if operation == 'invoke_rfc_bapi':
            # The Input tab maps importParameters/changingParameters/tableParameters
            # into the activity configuration; they take precedence over the
            # default ${last} payload (the previous activity's output).
            mapped = {key: cfg[key] for key in ('importParameters', 'changingParameters', 'tableParameters') if isinstance(cfg.get(key), dict)}
            if mapped: payload = mapped
        if operation == 'invoke_rfc_bapi' and isinstance(payload, dict):
            args = payload.get('importParameters') if isinstance(payload.get('importParameters'), dict) else {key: value for key, value in payload.items() if key not in ('changingParameters', 'tableParameters', 'sessionID', 'timeout')}
            changing = payload.get('changingParameters') if isinstance(payload.get('changingParameters'), dict) else {}
            tables = payload.get('tableParameters') if isinstance(payload.get('tableParameters'), dict) else {}
        call_cfg = dict(cfg)
        if operation in ('post_idoc', 'idoc_reader'):
            # IDOC_INBOUND_ASYNCHRONOUS does not accept an arbitrary DATA
            # string.  SAP expects EDI_DC40 rows in IDOC_CONTROL_REC_40 and
            # EDI_DD40 rows in IDOC_DATA_REC_40. Convert XML/named input with
            # the fetched IDoc metadata and preserve an already-rendered
            # control/data envelope without modification.
            selected_idoc = cfg.get('selectedIdoc') or {}
            metadata_fields, metadata_segments = self._metadata_for_idoc(selected_idoc)
            source = payload
            if isinstance(source, dict):
                for wrapper in ('ProcessInput', 'IDocReaderInput', 'PostIDocInput', 'SAPIDoc'):
                    if wrapper in source and len(source) == 1:
                        source = source[wrapper]
                        break
                # The default payload is ${last}: the whole IDoc Renderer output
                # (rawIDoc) or IDoc Parser JSON output (SAPIDoc), not one value.
                if isinstance(source, dict) and isinstance(source.get('rawIDoc'), dict) and not ('control' in source or 'data' in source):
                    source = source['rawIDoc']
                elif (isinstance(source, dict) and source.get('format') == 'JSON' and isinstance(source.get('SAPIDoc'), dict)
                      and not ('control' in source or 'data' in source or 'payload' in source)):
                    source = source['SAPIDoc']
                if isinstance(source, dict) and 'payload' in source and not ('control' in source or 'data' in source):
                    source = source['payload']
            idoc_type = str(cfg.get('idocType') or selected_idoc.get('idocType') or 'IDoc')
            long_values = _LongValues()
            rendered = self._xml_to_raw_idoc(
                source,
                idoc_type,
                metadata_fields,
                metadata_segments,
                selected_idoc.get('schema'),
                str(cfg.get('idocEncoding') or cfg.get('encoding') or 'utf-8'),
                long_values,
            )
            long_values.report(cfg, operation)
            control = rendered.get('control') or {}
            data = rendered.get('data') or []
            if not isinstance(control, dict) or not control:
                raise SapFault('Post IDoc requires an EDI_DC40 control record', fault_type='SAP_IDOC_RENDER', code='CONTROL_RECORD', cause='RuntimeError')
            if not isinstance(data, list) or not data:
                raise SapFault('Post IDoc requires at least one EDI_DD40 data segment', fault_type='SAP_IDOC_RENDER', code='NO_DATA_RECORDS', cause='RuntimeError')
            # IDOC_INBOUND_ASYNCHRONOUS receives an inbound IDoc: complete the
            # record type and direction (2 = inbound) only when they are absent.
            control = {**control}
            if not str(control.get('TABNAM') or '').strip(): control['TABNAM'] = 'EDI_DC40'
            if not str(control.get('DIRECT') or '').strip(): control['DIRECT'] = '2'
            # This standard RFC uses table parameters for both the control
            # record and data records. qRFC ordering is selected on the JCo
            # execute overload; the function signature remains unchanged.
            args = {}
            tables = {
                'IDOC_CONTROL_REC_40': [control],
                'IDOC_DATA_REC_40': data,
            }
            # Post IDoc uses transactional RFC by default;
            # IDoc Reader defaults to queued RFC so ordering can be retained.
            call_cfg.setdefault('transactional', True)
            configured_protocol = str(call_cfg.get('transactionProtocol') or call_cfg.get('idocInputMode') or '').strip().lower()
            if configured_protocol not in ('trfc', 't-rfc', 'qrfc', 'q-rfc'):
                configured_protocol = 'qrfc' if operation == 'idoc_reader' else 'trfc'
            call_cfg['transactionProtocol'] = configured_protocol
        else:
            # failOnBapiReturnError belongs to Invoke RFC/BAPI only.
            if operation != 'invoke_rfc_bapi': call_cfg.pop('failOnBapiReturnError', None)
        result = self._jco_call(call_cfg, function, args, tables, changing)
        if operation == 'invoke_rfc_bapi' and flag(call_cfg.get('failOnBapiReturnError')):
            errors = _bapi_return_errors(result)
            if errors: raise _bapi_return_fault(str(function), errors)
        return result

sap_adapter = SapAdapter()
