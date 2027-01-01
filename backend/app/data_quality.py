"""Data-quality activities: PII/PCI masking and document validation.

Data Mask returns a new payload and never mutates its input. Its report counts
matches per detector and never contains original values. Validate Document
collects every schema and business-rule error up to a cap and either faults
with VALIDATION or reports the errors with the unchanged payload.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import re
from bisect import bisect_left
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from .faults import MinaFault
from .json_exact import dumps_exact, jsonable, loads_exact
from .text_safety import decode_received

OPERATIONS = frozenset({'data_mask', 'validate_document'})
MASK_CONFIGURATION = 'DATA_MASK_CONFIGURATION'
VALIDATION_CONFIGURATION = 'VALIDATION_CONFIGURATION'
DETECTORS = ('card', 'iban', 'ssn', 'email', 'ipv6', 'ipv4', 'phone')
DETECTOR_ALIASES = {'ip': ('ipv4', 'ipv6'), 'pci': ('card',), 'national_id': ('ssn',), 'nationalid': ('ssn',)}
MASK_MODES = ('mask', 'redact', 'remove', 'hash', 'tokenize')
MAX_DEPTH = 256
MAX_NODES = 1_000_000
MAX_PATH_MATCHES = 100_000
_REMOVE = object()


def execute(operation, config, payload, schemas=(), raw_config=None):
    if operation == 'data_mask':
        if raw_config is not None:
            _check_secret_binding(raw_config)
        return mask_payload(config, payload)
    if operation == 'validate_document':
        return validate_document(config, payload, schemas)
    raise MinaFault(f'Unsupported data-quality operation {operation}', fault_type=VALIDATION_CONFIGURATION)


def _check_secret_binding(raw_config):
    """maskSecret must come from a protected property, never inline or a recorded input."""
    if 'maskSecret' in (raw_config.get('inputMappings') or {}):
        raise MinaFault('maskSecret must be set in Configuration, not Input: mapped inputs are recorded with the activity',
                        fault_type=MASK_CONFIGURATION)
    value = raw_config.get('maskSecret')
    if value not in (None, '') and (not isinstance(value, str) or '${' not in value):
        raise MinaFault('Bind maskSecret to a protected environment property such as ${properties.name}; '
                        'inline secrets are not accepted', fault_type=MASK_CONFIGURATION)


# ---------------------------------------------------------------- paths

def parse_path(text, fault_type=MASK_CONFIGURATION):
    """Parse $.a.b[0].c, a[*].b, *.c and **.ssn into tokens."""
    source = str(text or '').strip()
    rest = source[1:] if source.startswith('$') else source
    tokens, index = [], 0
    if not rest.strip('.'):
        return tokens
    while index < len(rest):
        char = rest[index]
        if char == '.':
            index += 1
            if index < len(rest) and rest[index] == '.':  # $..name is a recursive descent
                tokens.append(('deep',))
                index += 1
            continue
        if char == '[':
            end = rest.find(']', index)
            if end < 0:
                raise MinaFault(f'Invalid path {source}: missing ]', fault_type=fault_type)
            inner = rest[index + 1:end].strip()
            if inner == '*':
                tokens.append(('any',))
            elif re.fullmatch(r'-?\d+', inner):
                tokens.append(('index', int(inner)))
            elif len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in '\'"':
                tokens.append(('key', inner[1:-1]))
            else:
                raise MinaFault(f'Invalid path {source}: use [n], [*] or ["name"]', fault_type=fault_type)
            index = end + 1
            continue
        match = re.compile(r'[^.\[\]]+').match(rest, index)
        name = match.group(0).strip()
        tokens.append(('deep',) if name == '**' else ('any',) if name == '*' else ('key', name))
        index = match.end()
    if len(tokens) > 64:
        raise MinaFault(f'Invalid path {source}: too many segments', fault_type=fault_type)
    return tokens


def _children(value):
    if isinstance(value, dict):
        return list(value.items())
    if isinstance(value, list):
        return list(enumerate(value))
    return []


def resolve_paths(value, tokens, prefix=(), depth=0, found=None):
    """Concrete paths (tuples of keys and indexes) matched by tokens.

    A key segment applied to an array matches that key in each element.
    """
    found = [] if found is None else found
    if len(found) > MAX_PATH_MATCHES or depth > MAX_DEPTH:
        return found
    if not tokens:
        found.append(prefix)
        return found
    token, rest = tokens[0], tokens[1:]
    if token[0] == 'deep':
        resolve_paths(value, rest, prefix, depth + 1, found)
        for key, child in _children(value):
            resolve_paths(child, tokens, prefix + (key,), depth + 1, found)
    elif token[0] == 'any':
        for key, child in _children(value):
            resolve_paths(child, rest, prefix + (key,), depth + 1, found)
    elif token[0] == 'index':
        if isinstance(value, list) and -len(value) <= token[1] < len(value):
            position = token[1] % len(value)
            resolve_paths(value[position], rest, prefix + (position,), depth + 1, found)
    elif isinstance(value, dict):
        if token[1] in value:
            resolve_paths(value[token[1]], rest, prefix + (token[1],), depth + 1, found)
    elif isinstance(value, list):
        for position, child in enumerate(value):
            if isinstance(child, dict) and token[1] in child:
                resolve_paths(child[token[1]], rest, prefix + (position, token[1]), depth + 1, found)
    return found


def _unique(paths):
    return list(dict.fromkeys(paths))


def path_text(path):
    text = '$'
    for part in path:
        if isinstance(part, int):
            text += f'[{part}]'
        elif re.fullmatch(r'[A-Za-z_][\w-]*', part):
            text += '.' + part
        else:
            text += '[' + json.dumps(part, ensure_ascii=False) + ']'
    return text


def _value_at(value, path):
    for part in path:
        value = value[part]
    return value


def _list(value):
    if value in (None, ''):
        return []
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in re.split(r'[\r\n,]+', str(value)) if item.strip()]


# ---------------------------------------------------------------- detectors

def _luhn(digits):
    total = 0
    for position, char in enumerate(reversed(digits)):
        number = int(char)
        if position % 2:
            number = number * 2 - 9 if number > 4 else number * 2
        total += number
    return total % 10 == 0


def valid_card(text):
    digits = re.sub(r'[ -]', '', text)
    return 13 <= len(digits) <= 19 and digits.isdigit() and len(set(digits)) > 1 and _luhn(digits)


# Registered IBAN lengths (ISO 13616 registry). Unlisted countries accept 15-34.
IBAN_LENGTHS = {
    'AD': 24, 'AE': 23, 'AL': 28, 'AT': 20, 'AZ': 28, 'BA': 20, 'BE': 16, 'BG': 22, 'BH': 22, 'BR': 29, 'CH': 21,
    'CR': 22, 'CY': 28, 'CZ': 24, 'DE': 22, 'DK': 18, 'DO': 28, 'EE': 20, 'EG': 29, 'ES': 24, 'FI': 18, 'FO': 18,
    'FR': 27, 'GB': 22, 'GE': 22, 'GI': 23, 'GL': 18, 'GR': 27, 'GT': 28, 'HR': 21, 'HU': 28, 'IE': 22, 'IL': 23,
    'IS': 26, 'IT': 27, 'JO': 30, 'KW': 30, 'KZ': 20, 'LB': 28, 'LI': 21, 'LT': 20, 'LU': 20, 'LV': 21, 'MC': 27,
    'MD': 24, 'ME': 22, 'MK': 19, 'MR': 27, 'MT': 31, 'MU': 30, 'NL': 18, 'NO': 15, 'PK': 24, 'PL': 28, 'PS': 29,
    'PT': 25, 'QA': 29, 'RO': 24, 'RS': 22, 'SA': 24, 'SE': 24, 'SI': 19, 'SK': 24, 'SM': 27, 'TN': 24, 'TR': 26,
    'UA': 29, 'VG': 24, 'XK': 20,
}


def valid_iban(text):
    compact = text.replace(' ', '').upper()
    if not re.fullmatch(r'[A-Z]{2}\d{2}[A-Z0-9]{11,30}', compact):
        return False
    if IBAN_LENGTHS.get(compact[:2], len(compact)) != len(compact):
        return False
    rearranged = compact[4:] + compact[:4]
    return int(''.join(str(int(char, 36)) for char in rearranged)) % 97 == 1


def _valid_ip(text, version):
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    return address.version == version and (version == 4 or re.search(r'[0-9A-Fa-f]', text) is not None)


def _valid_phone(text):
    digits = re.sub(r'\D', '', text)
    return 7 <= len(digits) <= 15 and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', text)


_PATTERNS = {
    'card': (re.compile(r'(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])'), valid_card),
    'iban': (re.compile(r'(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}(?![A-Za-z0-9])'), None),
    'ssn': (re.compile(r'(?<![\d-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![\d-])'), None),
    'email': (re.compile(r'(?<![\w.%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![\w-])'), None),
    'ipv6': (re.compile(r'(?<![\w:.])[0-9A-Fa-f:]*:[0-9A-Fa-f:]*:[0-9A-Fa-f:]*(?![\w:])'), lambda text: _valid_ip(text, 6)),
    'ipv4': (re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])'), lambda text: _valid_ip(text, 4)),
    'phone': (re.compile(r'(?<![\w+])(?:\+\d[\d ().-]{5,22}\d|\(\d{3}\) ?\d{3}[ .-]\d{4}|\d{3}[ .-]\d{3}[ .-]\d{4})(?![\w])'), _valid_phone),
}


def _iban_span(text, match):
    """Drop trailing space-separated groups from a greedy IBAN candidate until it validates.

    Only whole groups are dropped, so a following word can be excluded without
    testing arbitrary prefixes against the checksum.
    """
    value = match.group(0)
    ends = [index for index, char in enumerate(value) if char == ' ' and index] + [len(value)]
    for end in sorted(set(ends), reverse=True):
        if valid_iban(value[:end]):
            return match.start(), match.start() + end
    return None


def detect(text, detectors):
    """Non-overlapping (start, end, detector) spans; earlier detectors win."""
    spans, starts = [], []
    for name in DETECTORS:
        if name not in detectors:
            continue
        pattern, check = _PATTERNS[name]
        for match in pattern.finditer(text):
            if name == 'iban':
                span = _iban_span(text, match)
            else:
                span = (match.start(), match.end()) if check is None or check(match.group(0)) else None
            if not span:
                continue
            # The spans found so far are sorted and apart, so only the two neighbours can overlap.
            place = bisect_left(starts, span[0])
            if (place and spans[place - 1][1] > span[0]) or (place < len(starts) and starts[place] < span[1]):
                continue
            starts.insert(place, span[0])
            spans.insert(place, (*span, name))
    return spans


# ---------------------------------------------------------------- masking

class _Masker:
    def __init__(self, config):
        self.mode = str(config.get('maskMode') or 'mask').strip().lower()
        if self.mode not in MASK_MODES:
            raise MinaFault(f'maskMode must be one of {", ".join(MASK_MODES)}', fault_type=MASK_CONFIGURATION)
        try:
            keep = config.get('keepLast')
            self.keep = 4 if keep in (None, '') else int(Decimal(str(keep)))
        except (InvalidOperation, ValueError):
            raise MinaFault('keepLast must be a whole number', fault_type=MASK_CONFIGURATION) from None
        if not 0 <= self.keep <= 64:
            raise MinaFault('keepLast must be between 0 and 64', fault_type=MASK_CONFIGURATION)
        self.character = str(config.get('maskCharacter') or '*')
        if len(self.character) != 1:
            raise MinaFault('maskCharacter must be one character', fault_type=MASK_CONFIGURATION)
        # A cleared editor field saves "": blank means the documented default.
        redaction, prefix = config.get('redactionText'), config.get('tokenPrefix')
        self.redaction = '[REDACTED]' if redaction is None or not str(redaction).strip() else str(redaction)
        self.prefix = 'tok_' if prefix is None or not str(prefix).strip() else str(prefix)
        secret = config.get('maskSecret')
        self.secret = secret if isinstance(secret, bytes) else str(secret or '').encode('utf-8')
        if self.mode in ('hash', 'tokenize') and len(self.secret) < 16:
            raise MinaFault('hash and tokenize modes require maskSecret of at least 16 bytes bound to a protected '
                            'environment property', fault_type=MASK_CONFIGURATION)
        detectors = []
        for item in _list(config.get('detectors')):
            name = item.lower().replace('-', '_')
            names = DETECTOR_ALIASES.get(name, (name,))
            if any(entry not in DETECTORS for entry in names):
                raise MinaFault(f'Unknown detector {item}; use email, phone, card, iban, ssn or ip',
                                fault_type=MASK_CONFIGURATION)
            detectors.extend(names)
        self.detectors = set(detectors)
        self.paths = [parse_path(item) for item in _list(config.get('maskPaths'))]
        if not self.paths and not self.detectors:
            raise MinaFault('Configure maskPaths, detectors or both', fault_type=MASK_CONFIGURATION)
        self.counts, self.removed, self.nodes, self.unread = {}, 0, 0, 0

    def replace(self, text):
        if self.mode == 'redact':
            return self.redaction
        if self.mode == 'hash':
            return 'sha256:' + hashlib.sha256(self.secret + text.encode('utf-8')).hexdigest()
        if self.mode == 'tokenize':
            return self.prefix + hmac.new(self.secret, text.encode('utf-8'), hashlib.sha256).hexdigest()[:32]
        alphanumeric = [index for index, char in enumerate(text) if char.isalnum()]
        keep = set(alphanumeric[max(0, len(alphanumeric) - self.keep):]) if self.keep else set()
        if len(keep) >= len(alphanumeric):
            keep = set()  # Never return a value unchanged.
        return ''.join(char if index in keep or not char.isalnum() else self.character for index, char in enumerate(text))

    def whole(self, value):
        self.counts['path'] = self.counts.get('path', 0) + 1
        if self.mode == 'remove':
            self.removed += 1
            return _REMOVE
        if self.mode == 'redact':
            return self.redaction
        text = value if isinstance(value, str) else dumps_exact(value, sort_keys=True, separators=(',', ':'),
                                                                 ensure_ascii=False)
        return self.replace(text)

    def text(self, value):
        spans = detect(value, self.detectors)
        if not spans:
            return value
        for _, _, name in spans:
            self.counts[name] = self.counts.get(name, 0) + 1
        if self.mode == 'remove':
            self.removed += 1
            return _REMOVE
        output, cursor = [], 0
        for start, end, _ in spans:
            output += [value[cursor:start], self.replace(value[start:end])]
            cursor = end
        return ''.join(output + [value[cursor:]])

    def rebuild(self, value, path, targets, depth=0):
        self.nodes += 1
        if self.nodes > MAX_NODES or depth > MAX_DEPTH:
            raise MinaFault('Payload exceeds the Data Mask size or nesting limit', fault_type=MASK_CONFIGURATION)
        if path in targets:
            return self.whole(value)
        if isinstance(value, dict):
            result = {}
            for key, child in value.items():
                item = self.rebuild(child, path + (key,), targets, depth + 1)
                if item is not _REMOVE:
                    result[key] = item
            return result
        if isinstance(value, list):
            items = (self.rebuild(child, path + (index,), targets, depth + 1) for index, child in enumerate(value))
            return [item for item in items if item is not _REMOVE]
        if isinstance(value, str) and self.detectors:
            return self.text(value)
        if isinstance(value, (bytes, bytearray)) and self.detectors:
            try:
                text = bytes(value).decode('utf-8')
            except UnicodeDecodeError:
                self.unread += 1  # A picture or archive: reported, never changed.
                return value
            masked = self.text(text)
            return value if masked is text else masked if masked is _REMOVE else masked.encode('utf-8')
        if 'card' in self.detectors and isinstance(value, (int, Decimal)) and not isinstance(value, bool):
            # A card number sent as a JSON number. A masked one can only be text.
            text = str(value)
            if text.isdecimal() and valid_card(text):
                return self.text(text)
        return value


def mask_payload(config, payload):
    masker = _Masker(config)
    targets = set()
    for tokens in masker.paths:
        targets.update(resolve_paths(payload, tokens))
    result = masker.rebuild(payload, (), targets)
    if result is _REMOVE:
        result = None
    counts = {name: masker.counts[name] for name in sorted(masker.counts)}
    return {'payload': result, 'report': {'total': sum(counts.values()), 'byDetector': counts,
                                          'removedFields': masker.removed, 'mode': masker.mode,
                                          **({'binaryNotChecked': masker.unread} if masker.unread else {})}}


# ---------------------------------------------------------------- validation

def _config_fault(message):
    return MinaFault(message, fault_type=VALIDATION_CONFIGURATION)


def _schema_source(config, schemas):
    from .models import find_schema
    reference = str(config.get('schemaId') or '').strip()
    if reference:
        asset = find_schema(schemas or (), reference)
        if asset is None or not asset.content:
            raise _config_fault(f'Selected project schema {reference} was not found')
        return asset.content, asset.source_path or asset.name, asset
    text = config.get('schemaText')
    if isinstance(text, (dict, bool)):
        return json.dumps(text), 'inline.json', None
    return str(text or '').strip(), 'inline', None


def _is_xsd(text):
    return isinstance(text, str) and text.lstrip('\ufeff \t\r\n').startswith('<')


def _xsd_errors(value, schema, bundle, limit):
    from lxml import etree
    from .data_formats import DataFormats, compiled_xsd
    try:
        validator, lock = compiled_xsd(schema, bundle)
    except (ValueError, etree.Error, MinaFault) as error:
        raise _config_fault(f'XSD could not be compiled: {error}') from None
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True, huge_tree=False)
    try:
        document = etree.fromstring(DataFormats.safe_xml(value), parser)
    except (ValueError, etree.XMLSyntaxError) as error:
        return [{'path': '/', 'message': f'XML is not well-formed: {error}', 'rule': 'xml'}]
    with lock:
        validator.validate(document)
        entries = list(validator.error_log)[:limit]
    return [{'path': entry.path or '/', 'line': entry.line, 'message': entry.message, 'rule': 'xsd'} for entry in entries]


def _xsd_bundle(schema, filename, schemas):
    if not re.search(r'<(?:[\w.-]+:)?(?:import|include|redefine|override)\b', schema):
        return ()
    documents = tuple((item.source_path or item.name, item.content) for item in schemas or ()
                      if (item.source_path or item.name).lower().endswith('.xsd'))
    return filename, documents


def _json_contract(schema, filename, asset, schemas):
    from .schema_validation import project_json_schema_catalog
    if asset is not None:
        from .schema_import import activity_schema_document
        try:
            schema = activity_schema_document(schema, filename, 'native', sample=getattr(asset, 'sample', False))
        except ValueError as error:
            raise _config_fault(f'Schema {asset.name} is not a JSON Schema or sample: {error}') from None
    try:
        contract = json.loads(schema)
    except ValueError:
        raise _config_fault('schemaText must be a JSON Schema or an XSD') from None
    registry = None
    if asset is not None and re.search(r'"\$(?:ref|dynamicRef|recursiveRef)"', schema):
        documents = tuple((item.source_path or item.name, item.content) for item in schemas or ()
                          if (item.source_path or item.name).lower().endswith(('.json', '.schema'))
                          and not getattr(item, 'sample', False))
        contract, registry = project_json_schema_catalog(contract, filename, documents)
    return contract, registry


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, str)):
        return None
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


_OPERATORS = {'==': lambda a, b: a == b, '!=': lambda a, b: a != b, '<': lambda a, b: a < b,
              '<=': lambda a, b: a <= b, '>': lambda a, b: a > b, '>=': lambda a, b: a >= b}


def _comparable(left, right):
    a, b = _number(left), _number(right)
    if a is not None and b is not None and not isinstance(left, str) and not isinstance(right, str):
        return a, b
    if isinstance(left, str) and isinstance(right, str):
        return left, right
    return None


def _rules(config):
    rules = config.get('rules')
    if rules in (None, ''):
        return []
    if isinstance(rules, str):
        try:
            rules = loads_exact(rules)
        except ValueError:
            raise _config_fault('rules must be a JSON array') from None
    if not isinstance(rules, list) or not all(isinstance(rule, dict) for rule in rules):
        raise _config_fault('rules must be a JSON array of rule objects')
    if len(rules) > 500:
        raise _config_fault('At most 500 business rules are supported')
    return rules


@lru_cache(maxsize=512)
def _rule_path(text):
    """Parsed rule path; DataCompose validateRecords applies the same rules to every record."""
    return tuple(parse_path(text, VALIDATION_CONFIGURATION))


@lru_cache(maxsize=256)
def _rule_pattern(pattern):
    import regex
    return regex.compile(pattern)


def _rule_errors(document, rules, limit):
    import regex
    errors = []

    def add(path, rule, message, custom):
        if len(errors) < limit + 1:
            errors.append({'path': path, 'message': str(custom or message), 'rule': rule})

    for number, rule in enumerate(rules, 1):
        kind = str(rule.get('rule') or ('required' if rule.get('required') else '')).strip().lower()
        raw_path = rule.get('path')
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise _config_fault(f'Rule {number} needs a path')
        tokens = _rule_path(raw_path)
        custom = rule.get('message')
        if kind == 'required':
            parents = _unique(resolve_paths(document, tokens[:-1])) if tokens and tokens[-1][0] == 'key' else None
            if parents is None:
                if not resolve_paths(document, tokens):
                    add(path_text(()) if not tokens else str(raw_path), kind, f'{raw_path} is required', custom)
                continue
            if not parents:
                add(str(raw_path), kind, f'{raw_path} is required', custom)
            for parent in parents:
                container = _value_at(document, parent)
                items = [(parent, container)] if isinstance(container, dict) else [
                    (parent + (index,), item) for index, item in enumerate(container)] if isinstance(container, list) else []
                if not items:
                    add(path_text(parent + (tokens[-1][1],)), kind, f'{tokens[-1][1]} is required', custom)
                for location, item in items:
                    value = item.get(tokens[-1][1]) if isinstance(item, dict) else None
                    if value is None or value == '' or value == [] or value == {}:
                        add(path_text(location + (tokens[-1][1],)), kind, f'{tokens[-1][1]} is required', custom)
            continue
        matches = _unique(resolve_paths(document, tokens))
        if kind == 'pattern':
            pattern = rule.get('pattern')
            if not isinstance(pattern, str):
                raise _config_fault(f'Rule {number} needs a pattern')
            try:
                compiled = _rule_pattern(pattern)
            except regex.error as error:
                raise _config_fault(f'Rule {number} pattern is invalid: {error}') from None
            for path in matches:
                value = _value_at(document, path)
                if value is None:
                    continue
                if not isinstance(value, str):
                    add(path_text(path), kind, 'Value must be text to match a pattern', custom)
                    continue
                try:
                    matched = compiled.fullmatch(value, timeout=.1) is not None
                except TimeoutError:
                    raise _config_fault(f'Rule {number} pattern exceeded its time limit') from None
                if not matched:
                    add(path_text(path), kind, f'Value does not match {pattern}', custom)
        elif kind == 'range':
            low, high = _number(rule.get('min')), _number(rule.get('max'))
            if low is None and high is None:
                raise _config_fault(f'Rule {number} needs min, max or both')
            for path in matches:
                value = _value_at(document, path)
                if value is None:
                    continue
                current = _number(value) if not isinstance(value, str) else None
                if current is None:
                    add(path_text(path), kind, 'Value must be a number', custom)
                elif low is not None and current < low or high is not None and current > high:
                    bounds = ' and '.join(item for item in (f'>= {low}' if low is not None else '',
                                                            f'<= {high}' if high is not None else '') if item)
                    add(path_text(path), kind, f'Value must be {bounds}', custom)
        elif kind == 'allowed':
            allowed = rule.get('values')
            if not isinstance(allowed, list) or not allowed:
                raise _config_fault(f'Rule {number} needs a values array')
            for path in matches:
                value = _value_at(document, path)
                if value is not None and not any(type(value) is type(item) and value == item or
                                                 _number(value) is not None and not isinstance(value, (str, bool))
                                                 and not isinstance(item, (str, bool)) and _number(value) == _number(item)
                                                 for item in allowed):
                    add(path_text(path), kind, 'Value is not one of the allowed values', custom)
        elif kind == 'compare':
            operator = str(rule.get('operator') or '')
            if operator not in _OPERATORS or not isinstance(rule.get('otherPath'), str):
                raise _config_fault(f'Rule {number} needs operator (==, !=, <, <=, >, >=) and otherPath')
            others = _unique(resolve_paths(document, _rule_path(rule['otherPath'])))
            if not matches or not others:
                continue
            if len(others) not in (1, len(matches)):
                add(str(raw_path), kind, 'otherPath must resolve to one value or one value per match', custom)
                continue
            for index, path in enumerate(matches):
                other = others[0] if len(others) == 1 else others[index]
                pair = _comparable(_value_at(document, path), _value_at(document, other))
                if pair is None:
                    add(path_text(path), kind, f'Value cannot be compared with {path_text(other)}', custom)
                elif not _OPERATORS[operator](*pair):
                    add(path_text(path), kind, f'Value must be {operator} {path_text(other)}', custom)
        else:
            raise _config_fault(f'Rule {number} has unknown rule {kind or "(blank)"}; '
                                'use required, pattern, range, allowed or compare')
        if len(errors) > limit:
            break
    return errors


def validate_document(config, payload, schemas=()):
    from .schema_validation import schema_errors
    mode = str(config.get('validationMode') or 'fail').strip().lower()
    if mode not in ('fail', 'report'):
        raise _config_fault('validationMode must be fail or report')
    # Blank uses the default of 100. 0 is refused rather than silently becoming 100.
    raw_limit = config.get('maxErrors')
    try:
        if isinstance(raw_limit, bool):
            raise ValueError(raw_limit)
        if raw_limit is None or (isinstance(raw_limit, str) and not raw_limit.strip()):
            limit = 100
        else:
            number = Decimal(str(raw_limit).strip())
            if not number.is_finite() or number != number.to_integral_value():
                raise ValueError(raw_limit)
            limit = int(number)
    except (TypeError, ValueError, InvalidOperation):
        raise _config_fault('maxErrors must be a whole number') from None
    if not 1 <= limit <= 1000:
        raise _config_fault('maxErrors must be between 1 and 1000')
    document_type = str(config.get('documentType') or 'auto').strip().lower()
    if document_type not in ('auto', 'json', 'xml'):
        raise _config_fault('documentType must be auto, json or xml')
    document = payload if config.get('document') in (None, '') else config.get('document')
    schema, filename, asset = _schema_source(config, schemas)
    rules = _rules(config)
    raw = decode_received(document) if isinstance(document, (bytes, bytearray)) else document
    xml = document_type == 'xml' or document_type == 'auto' and (
        _is_xsd(schema) or isinstance(raw, str) and raw.lstrip('\ufeff \t\r\n').startswith('<'))
    errors = []
    if xml:
        if rules:
            raise _config_fault('Business rules apply to JSON documents; parse XML to JSON before rule checks')
        if schema and not _is_xsd(schema):
            raise _config_fault('XML documents require an XSD schema')
        if not isinstance(document, (str, bytes, bytearray)):
            errors.append({'path': '/', 'message': 'Expected XML text', 'rule': 'xml'})
        elif schema:
            errors += _xsd_errors(document, schema, _xsd_bundle(schema, filename, schemas), limit + 1)
        else:
            from lxml import etree
            from .data_formats import DataFormats
            try:
                etree.fromstring(DataFormats.safe_xml(document), etree.XMLParser(
                    resolve_entities=False, load_dtd=False, no_network=True, huge_tree=False))
            except (ValueError, etree.XMLSyntaxError) as error:
                errors.append({'path': '/', 'message': f'XML is not well-formed: {error}', 'rule': 'xml'})
        kind = 'xml'
    else:
        if _is_xsd(schema):
            raise _config_fault('JSON documents require a JSON Schema')
        value = jsonable(raw)  # dates of a database row are checked as the text they are sent as
        parsed = True
        if isinstance(raw, str) and (document_type == 'json' or raw.lstrip('\ufeff \t\r\n')[:1] in ('{', '[')):
            try:
                value = loads_exact(raw.lstrip('\ufeff'))
            except ValueError as error:
                errors.append({'path': '$', 'message': f'Invalid JSON: {error}', 'rule': 'json'})
                parsed = False
        if parsed and schema:
            contract, registry = _json_contract(schema, filename, asset, schemas)
            try:
                messages = schema_errors(value, contract, registry=registry, batch=True)
            except ValueError as error:
                raise _config_fault(str(error)) from None
            for message in messages:
                location, _, text = message.partition(': ')
                path = '$' if location == '$' else path_text(tuple(int(part) if part.isdigit() else part
                                                                    for part in location.split('.')))
                errors.append({'path': path, 'message': text or message, 'rule': 'schema'})
        if parsed and rules:
            errors += _rule_errors(value, rules, limit)
        kind = 'json'
    truncated = len(errors) > limit
    errors = errors[:limit]
    if errors and mode == 'fail':
        summary = f'Document validation failed with {len(errors)}{"+" if truncated else ""} error(s): ' \
                  f'{errors[0]["path"]} {errors[0]["message"]}'
        raise MinaFault(summary, fault_type='VALIDATION',
                        details={'errors': errors, 'errorCount': len(errors), 'truncated': truncated, 'documentType': kind})
    return {'valid': not errors, 'errors': errors, 'errorCount': len(errors), 'truncated': truncated,
            'documentType': kind, 'payload': payload if config.get('document') in (None, '') else document}
