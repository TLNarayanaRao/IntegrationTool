"""Parse YAML text into data and render data as YAML.

Only the safe YAML subset is read and written: plain mappings, sequences and
scalars. Tags that construct Python objects are rejected, so a document from a
partner cannot run code or create arbitrary types.
"""
from __future__ import annotations

import base64
import datetime as _datetime
import json
from decimal import Decimal

import yaml

from .faults import RuntimeFault

OPERATIONS = frozenset({'yaml_parse', 'yaml_render'})
MAX_YAML_BYTES = 20 * 1024 * 1024


class YamlFault(RuntimeFault):
    def __init__(self, message, fault_type, details=None):
        super().__init__(message, fault_type=fault_type, details=details or {})


def _flag(value, default=False):
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('true', '1', 'yes', 'on')


def _text(cfg, payload):
    value = cfg.get('yamlText')
    if value in (None, ''):
        value = payload.get('text', payload.get('content')) if isinstance(payload, dict) else payload
    if isinstance(value, (bytes, bytearray)):
        try:
            value = bytes(value).decode('utf-8-sig')
        except UnicodeDecodeError as error:
            raise YamlFault(f'YAML must be UTF-8 text: {error}', 'YAML_PARSE') from None
    if not isinstance(value, str):
        raise YamlFault('Supply YAML text to parse', 'YAML_PARSE')
    if len(value.encode('utf-8')) > MAX_YAML_BYTES:
        raise YamlFault('The YAML document is larger than 20 MB', 'YAML_PARSE')
    return value.lstrip('\ufeff')


def _plain(value):
    """JSON-compatible data: dates become ISO text and binary becomes base64."""
    if isinstance(value, dict):
        return {str(key) if not isinstance(key, str) else key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(item) for item in value]
    if isinstance(value, (_datetime.date, _datetime.datetime)):
        return value.isoformat()
    if isinstance(value, bytes):
        return base64.b64encode(value).decode('ascii')
    if isinstance(value, float) and value != value:  # NaN is not JSON
        return None
    return value


def parse(cfg, payload):
    text = _text(cfg, payload)
    multi = _flag(cfg.get('yamlMultiDocument'))
    try:
        documents = [_plain(item) for item in yaml.safe_load_all(text)] if multi else [_plain(yaml.safe_load(text))]
    except yaml.YAMLError as error:
        mark = getattr(error, 'problem_mark', None)
        where = f' at line {mark.line + 1}, column {mark.column + 1}' if mark is not None else ''
        problem = getattr(error, 'problem', None) or str(error).splitlines()[0]
        raise YamlFault(f'Invalid YAML{where}: {problem}', 'YAML_PARSE',
                        {'line': mark.line + 1, 'column': mark.column + 1} if mark is not None else {}) from None
    return {'data': documents if multi else documents[0], 'documentCount': len(documents)}


class _Dumper(yaml.SafeDumper):
    pass


_Dumper.add_representer(Decimal, lambda dumper, value: dumper.represent_scalar(
    'tag:yaml.org,2002:float' if value.as_tuple().exponent < 0 else 'tag:yaml.org,2002:int', str(value)))


def render(cfg, payload):
    data = cfg['yamlData'] if cfg.get('yamlData') not in (None, '') else payload
    if isinstance(data, str) and _flag(cfg.get('yamlDataIsJson')):
        try:
            data = json.loads(data)
        except ValueError as error:
            raise YamlFault(f'Data is not valid JSON: {error}', 'YAML_RENDER') from None
    try:
        indent = int(cfg.get('yamlIndent') or 2)
    except (TypeError, ValueError):
        raise YamlFault('Indent must be a whole number from 2 to 9', 'YAML_RENDER') from None
    if not 2 <= indent <= 9:
        raise YamlFault('Indent must be a whole number from 2 to 9', 'YAML_RENDER')
    multi = _flag(cfg.get('yamlMultiDocument'))
    if multi and not isinstance(data, list):
        raise YamlFault('Several documents are rendered from a list, one item per document', 'YAML_RENDER')
    options = dict(Dumper=_Dumper, sort_keys=_flag(cfg.get('yamlSortKeys')), indent=indent, allow_unicode=True,
                   default_flow_style=False, explicit_start=_flag(cfg.get('yamlExplicitStart')) or multi)
    try:
        text = yaml.dump_all(data, **options) if multi else yaml.dump(data, **options)
    except yaml.representer.RepresenterError as error:
        raise YamlFault(f'This value cannot be written as YAML: {error}', 'YAML_RENDER') from None
    return {'text': text, 'bytes': len(text.encode('utf-8'))}


def execute(operation, cfg, payload):
    if operation == 'yaml_parse':
        return parse(cfg, payload)
    if operation == 'yaml_render':
        return render(cfg, payload)
    raise YamlFault(f'Unknown YAML operation {operation!r}', 'YAML_CONFIG')
