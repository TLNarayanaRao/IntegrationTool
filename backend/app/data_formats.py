"""Shared XML, JSON and delimited/fixed data activities for every runtime."""
import base64, codecs, csv, io, json, re, math, asyncio, unicodedata
from decimal import Decimal, InvalidOperation
from .json_exact import dumps_exact, exact_float, scalar_text
from itertools import islice, takewhile
import threading
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from lxml import etree
from .faults import MinaFault
from .input_report import (INCOMPLETE, LIMIT, SCHEMA_LATER, InputErrors, json_reader, json_value_errors, report, xml_reader,
                           xml_value_errors, xsd_errors)
from .xml_names import XML_ORDER, has_xml_order, legacy_name, ordered_xml_children, xml_mapping_field
from .text_safety import (decode_received, escape_xml_value, named_xml_errors, reference_illegal, stand_in_value, tolerant_xml,
                          unescape_xml_value, xml_problem, xml_source_text)

@lru_cache(maxsize=8)
def compiled_xsd(schema, bundle=()):
    from .xsd_catalog import SchemaGraph
    path, assets = bundle or ('', ())
    return SchemaGraph(schema, path, assets, DataFormats.safe_xml).compile(), threading.Lock()


@lru_cache(maxsize=8)
def mapping_xsd_catalog(schema, bundle):
    from .xsd_catalog import SchemaGraph
    from .xsd_openapi import XsdProjection

    path, assets = bundle
    graph = SchemaGraph(schema, path, assets, DataFormats.safe_xml)
    return XsdProjection(graph.root, graph, max_depth=64)


@lru_cache(maxsize=16)
def xsd_shape(schema, name='', bundle=()):
    from .xsd_catalog import SchemaGraph
    from .xsd_openapi import XsdProjection
    path, assets = bundle or ('', ())
    try:
        graph = SchemaGraph(schema, path, assets, DataFormats.safe_xml)
        projection = XsdProjection(graph.root, graph, max_depth=64).describe()
    except (ValueError, etree.Error) as error:
        raise MinaFault('XSD dependency resolution failed: ' + str(error), fault_type='ValidationException') from error
    if not projection:
        raise MinaFault('A valid XSD with a global root element is required', fault_type='ValidationException')
    shape = projection[0]
    roots = shape.get('oneOf', [shape])
    if not name:
        return roots[0]
    local = name.rsplit('}', 1)[-1]
    for root in roots:
        xml = root.get('xml', {})
        if xml.get('name') == local and (not name.startswith('{') or xml.get('namespace') == name[1:].partition('}')[0]):
            return root
    raise MinaFault(f'XSD has no global root named {local}', fault_type='ValidationException')


def xml_document(value):
    from lxml import etree
    return etree.fromstring(DataFormats.safe_xml(value), etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True, strip_cdata=False))


def format_xml(content, pretty, default_namespace, cdata_paths):
    from lxml import etree
    root = xml_document(content)
    selectors = [part.strip() for part in (cdata_paths.split(',') if isinstance(cdata_paths, str) else cdata_paths or []) if part.strip()]
    names = {part.removeprefix('{}') for part in selectors if part.startswith('{')}
    paths = {part.strip('/').replace('/', '.') for part in selectors if not part.startswith('{')}
    if default_namespace and etree.QName(root).namespace:
        ns = etree.QName(root).namespace
        def clone(node, inherited=None, is_root=False):
            uri = etree.QName(node).namespace
            default = ns if is_root else None if uri is None else ns if uri == ns else inherited
            nsmap = ({None: default or ''} if default != inherited else {})
            result = etree.Element(node.tag, nsmap=nsmap)
            result.attrib.update(node.attrib)
            result.text, result.tail = node.text, node.tail
            for child in node:
                if isinstance(child.tag, str): result.append(clone(child, default))
                else:
                    from copy import deepcopy
                    result.append(deepcopy(child))
            return result
        root = clone(root, is_root=True)
    def cdata(node, parent=''):
        path = parent + etree.QName(node).localname
        # CDATA cannot carry a carriage return: it would be read back as a line feed.
        if (path in paths or node.tag in names) and node.text is not None and '\r' not in node.text:
            node.text = etree.CDATA(node.text)
        for child in node:
            if isinstance(child.tag, str): cdata(child, path + '.')
    if paths or names: cdata(root)
    return etree.tostring(root, encoding='unicode', pretty_print=pretty).rstrip('\n') if pretty else etree.tostring(root, encoding='unicode')


def reading_encoding(name):
    """The codec that reads a text file: UTF-8, however it is written, also accepts a byte order mark."""
    name = str(name or '').strip() or 'utf-8'
    try:
        return 'utf-8-sig' if codecs.lookup(name).name == 'utf-8' else name
    except LookupError:
        return name  # opening the file words the error


def encode_xml(content, encoding):
    def cdata(match):
        body = match.group(1)
        if body is None: return match.group(0)  # Comments and processing instructions.
        try:
            body.encode(encoding)
            return match.group(0)
        except UnicodeEncodeError:
            replacements = {}
            for char in set(body):
                try: char.encode(encoding)
                except UnicodeEncodeError:
                    # References inside CDATA would become literal text.
                    replacements[ord(char)] = f']]>&#{ord(char)};<![CDATA['
            return '<![CDATA[' + body.translate(replacements) + ']]>'
    content = re.sub(r'<!--.*?-->|<\?.*?\?>|<!\[CDATA\[(.*?)\]\]>', cdata, content, flags=re.S)
    return content.encode(encoding, errors='xmlcharrefreplace')


XSI_NIL = '{http://www.w3.org/2001/XMLSchema-instance}nil'
JSON_KIND = '{urn:mina:json-conversion}kind'
FORMAT_FIELDS = frozenset('format delimiter separatorRule lineSeparator lineEnding header fields fieldTypes widths fieldOffsets lineLength fillCharacter strictColumns trimValues skipBlankLines blankLinePolicy includeFinalLineSeparator rootElement recordElement schemaId fileEncoding nestedRecords fieldPaths maxRecordLines quoteRecovery groupRecords recordLayouts wholeFileValidation wholeFileXsd wholeFileRules'.split())
FORMAT_INPUT_OPTIONS = FORMAT_FIELDS - {'schemaId'} | frozenset(
    'forceEncoding encoding cdataElements validateInput validateOutput suppressXmlDeclaration prettyPrint disablePrettyPrint '
    'formatUsingDefaultNamespacePrefix jsonStyle rootStyle badgerfish useNullForEmptyValues useEmptyValuesForNull '
    'emptyToNull inferPrimitiveTypes ignoreAdditionalJsonFields duplicateKeyPolicy omitNulls indent asciiOnly '
    'invalidCharacters manualStartRecord continueOnError nestedRecords fieldPaths streaming streamBatchSize streamMaxBatchBytes '
    'streamMaxRecordBytes maxRecordLines quoteRecovery groupRecords recordLayouts wholeFileValidation wholeFileXsd wholeFileRules'.split())


def xml_text(value):
    """XML text of one value: xs:boolean, xs:decimal, xs:dateTime and xs:base64Binary spelling."""
    if isinstance(value, str): return value
    if isinstance(value, bool): return 'true' if value else 'false'
    if isinstance(value, Decimal) and value.is_finite(): return format(value, 'f')
    if isinstance(value, float) and 1e-20 < abs(value) < 1e21: return format(Decimal(str(value)), 'f')  # xs:decimal has no 1e-05
    text = scalar_text(value)
    return str(value) if text is None else text


def element_place(path, line):
    """Where an error is in a document that MINA wrote itself: it has no lines the sender knows."""
    return path


@named_xml_errors
def xml_from_value(name, value, shape=None, *, badger=False, ignore=False, namespaces=None, tree_input=False, generic=False, nil_for_null=True):
    namespaces = dict(namespaces or {})
    declarations = (value.get('@xmlns') or {}) if badger and isinstance(value, dict) else {}
    if not isinstance(declarations, dict): raise ValueError('Badgerfish @xmlns must be an object')
    local_ns = {(None if key == '$' else key): uri for key, uri in declarations.items()}
    namespaces.update(local_ns)
    xml = (shape or {}).get('xml', {})
    def tag(key, definition=None, attribute=False):
        if definition and definition.get('name') and key.startswith('Q~'):
            key = definition['name']
        if key.startswith('{'): return key
        prefix, sep, local = key.partition(':')
        if sep:
            if prefix not in namespaces: raise ValueError(f'Undeclared XML namespace prefix: {prefix}')
            return '{' + namespaces[prefix] + '}' + local
        uri = definition.get('namespace') if definition is not None else (None if attribute else namespaces.get(None))
        return '{' + uri + '}' + key if uri else key
    element = etree.Element(tag(name, xml if shape else None), nsmap=local_ns or None)
    if value is None:
        if nil_for_null:
            element.set(XSI_NIL, 'true')
    elif isinstance(value, dict):
        fields = (shape or {}).get('properties', {})
        ranks = {field: rank for rank, field in enumerate(fields)}
        if generic and not value: element.set(JSON_KIND, 'object')
        entries = []
        ordered_content = tree_input and '#content' in value
        for key, item in value.items():
            if key == XML_ORDER or key == '@xmlns' and badger: continue
            if key in ('#text', '$') and (tree_input or badger or key == '$'):
                if item is not None and not ordered_content:
                    element.text = xml_text(item)
                continue
            if key == '#content' and ordered_content:
                last = None
                for part in item:
                    for child, text in part.items():
                        if child == '#text':
                            if last is None: element.text = (element.text or '') + xml_text(text)
                            else: last.tail = (last.tail or '') + xml_text(text)
                        else:
                            field = (xml_mapping_field(fields, child)[1] if child.startswith('{') else fields.get(child)) or None
                            if field and field.get('type') == 'array':
                                field = field.get('items')
                            last = xml_from_value(child, text, field, badger=badger, namespaces=namespaces,
                                                  tree_input=True, nil_for_null=nil_for_null)
                            element.append(last)
                continue
            raw_key = key.removeprefix('@')
            local = etree.QName(raw_key).localname if raw_key.startswith('{') else raw_key.rsplit(':', 1)[-1]
            field_key = ('@' if key.startswith('@') else '') + local
            if raw_key.startswith('{'):
                field_key, field = xml_mapping_field(fields, raw_key, attribute=key.startswith('@'))
                field = field or None
            else:
                field = fields.get(key, fields.get(field_key))
            attr = key.startswith('@') and (badger or tree_input)
            if field is None and not attr: field = fields.get('@' + local)
            if shape and field is None and ignore: continue
            attr = attr or bool((field or {}).get('xml', {}).get('attribute'))
            if attr:
                if item is not None:
                    element.set(tag(key.removeprefix('@'), field.get('xml') if field else None, attribute=True), xml_text(item))
                continue
            order_key = key if key in fields else field_key if field_key in fields else key
            rank = ranks.get(order_key, len(fields))
            entries.append((rank, key, order_key, item, field))
        if ordered_content:
            return element
        children = []
        for _, key, order_key, item, field in sorted(entries, key=lambda entry: entry[0]):
            is_array = isinstance(item, list)
            if generic and is_array and not item:
                child = xml_from_value(key, '', field, badger=badger, namespaces=namespaces, generic=True)
                child.set(JSON_KIND, 'empty-array')
                children.append((order_key, child))
            for entry in item if is_array else [item]:
                child_shape = field.get('items') if field and field.get('type') == 'array' else field
                child = xml_from_value(key, entry, child_shape, badger=badger, ignore=ignore, namespaces=namespaces, tree_input=tree_input, generic=generic, nil_for_null=nil_for_null)
                if generic and is_array and len(item) == 1: child.set(JSON_KIND, 'array-item')
                children.append((order_key, child))
        order = value.get(XML_ORDER)
        if shape and isinstance(order, list):
            order = [xml_mapping_field(fields, key)[0] if isinstance(key, str) and key.startswith('{') else key for key in order]
        element.extend(child for _, child in ordered_xml_children(children, order, shape))
    elif isinstance(value, list):
        element.set(JSON_KIND, 'array')
        for item in value: element.append(xml_from_value('item', item, badger=badger, namespaces=namespaces, generic=True, nil_for_null=nil_for_null))
    else:
        element.text = xml_text(value)
    return element


def render_xsd_value(shape, value, *, pretty=False, default_namespace=False, nil_for_null=False):
    """Render a mapped XSD object using the same names and order as its contract."""
    element = xml_from_value(shape['xml']['name'], value, shape, tree_input=True, nil_for_null=nil_for_null)
    if default_namespace:
        content = etree.tostring(element, encoding='unicode')
        return format_xml(content, pretty, True, None)
    return etree.tostring(element, encoding='unicode', pretty_print=pretty).rstrip('\n')


_INTEGER_TEXT = re.compile(r'\s*[+-]?\d+\s*')
# ASCII-only numeric field syntax. Python's int()/float() also accept "1_000"
# and non-ASCII digits, which silently changed values in Parse Data.
_FIELD_INTEGER = re.compile(r'[+-]?[0-9]+')
_FIELD_NUMBER = re.compile(r'[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')
TYPED_KINDS = frozenset(('integer','int','long','decimal','number','float','double','boolean','bool','json'))
_BOOLEAN_TEXT = {'true': True, '1': True, 'yes': True, 'y': True, 'false': False, '0': False, 'no': False, 'n': False}


def typed_value(value, kind):
    """Convert one non-empty Parse Data field; raises ValueError naming the problem."""
    if kind in ('integer','int','long'):
        text = value.strip()
        if not _FIELD_INTEGER.fullmatch(text): raise ValueError(f'invalid integer {value!r}')
        return int(text)
    if kind in ('decimal','number','float','double'):
        text = value.strip()
        if not _FIELD_NUMBER.fullmatch(text):
            try: special = not math.isfinite(float(text))
            except ValueError: special = False
            raise ValueError('Non-finite numeric field' if special else f'invalid {kind} {value!r}')
        number = float(text)
        if not math.isfinite(number): raise ValueError('Non-finite numeric field')
        # Decimal fields keep their exact value (no binary rounding).
        return exact_number(text, number) if kind in ('decimal','number') else number
    if kind in ('boolean','bool'):
        flag = _BOOLEAN_TEXT.get(value.strip().lower())
        if flag is None: raise ValueError(f'invalid boolean {value!r} (use true/false, yes/no, y/n or 1/0)')
        return flag
    from .data_stream import json_value
    return json_value(value)


def _finite_text(value):
    if not math.isfinite(value): raise ValueError('Render Data cannot write a non-finite number')
    text = str(value)
    # Other systems read 1e-05 in a data file as text: write the digits.
    return format(Decimal(text), 'f') if 'e' in text else text


def _decimal_text(value):
    if not value.is_finite(): raise ValueError('Render Data cannot write a non-finite number')
    return format(value, 'f')


_FIELD_TEXT = {str: str, int: str, float: _finite_text, Decimal: _decimal_text, type(None): lambda value: '',
               bool: lambda value: 'true' if value else 'false'}


def _kind(value):
    return 'empty' if value is None else 'text' if isinstance(value, str) else 'a list' if isinstance(value, (list, tuple)) else f'{value!r}'[:60]


def render_field_text(value):
    """Text for one delimited/fixed field: JSON spelling for booleans and containers."""
    convert = _FIELD_TEXT.get(value.__class__)
    if convert is not None: return convert(value)
    if value is None: return ''
    if isinstance(value, bool): return 'true' if value else 'false'
    if isinstance(value, (dict, list, tuple)):
        return dumps_exact(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    if isinstance(value, (bytes, bytearray, memoryview)): return scalar_text(value)
    finite = value.is_finite() if isinstance(value, Decimal) else math.isfinite(value) if isinstance(value, float) else True
    if not finite: raise ValueError('Render Data cannot write a non-finite number')
    return str(value)


_XML_NAME_START_CHARS = ':A-Z_a-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u02FF\u0370-\u037D\u037F-\u1FFF\u200C-\u200D\u2070-\u218F\u2C00-\u2FEF\u3001-\uD7FF\uF900-\uFDCF\uFDF0-\uFFFD\U00010000-\U000EFFFF'
_XML_NAME = re.compile('(?:\\{[^{}]*\\})?[' + _XML_NAME_START_CHARS + '][' + _XML_NAME_START_CHARS + '\\-.0-9\u00B7\u0300-\u036F\u203F-\u2040]*')
_FIELD_SPACE = ' \t\r\n'  # Trim values keeps a no-break space or another Unicode space: it is part of the text.


@lru_cache(maxsize=4096)
def xml_element_name(name, kind='element'):
    """Return ``name`` if it is a valid XML (or Clark ``{uri}local``) name; else a clear ValueError."""
    name = str(name)
    if not _XML_NAME.fullmatch(name):
        raise ValueError(f'Invalid XML {kind} name {name!r}; names must start with a letter or underscore and contain no spaces')
    return name


_NO_FIELD = {}  # Read-only "no schema field" marker shared by XML converters.
# Characters an XML name cannot have. Letters of every script and emojis past U+FFFF are allowed.
_XML_NAME_UNSAFE = re.compile('[^' + _XML_NAME_START_CHARS.replace(':', '', 1) + '\\-.0-9\u00B7\u0300-\u036F\u203F-\u2040]+')
_XML_NAME_START = re.compile('[' + _XML_NAME_START_CHARS.replace(':', '', 1) + ']')


def _joins_previous(text, index):
    # True when the character at index belongs to the one before it: an accent, a skin tone,
    # the parts of a family, or the second letter of a flag.
    char, before = text[index], text[index - 1]
    if before == '\u200d' or char == '\u200d' or unicodedata.category(char) in ('Mn', 'Me', 'Mc') or '\U0001f3fb' <= char <= '\U0001f3ff' or '\U000e0020' <= char <= '\U000e007f':
        return True
    if '\U0001f1e6' <= char <= '\U0001f1ff':
        start = index
        while start and '\U0001f1e6' <= text[start - 1] <= '\U0001f1ff': start -= 1
        return (index - start) % 2 == 1
    return False


def cut_text(text, width):
    # The first ``width`` characters without cutting an emoji or an accented letter in half.
    if len(text) <= width: return text
    end = width
    while end and _joins_previous(text, end): end -= 1
    return text[:end] if end else text[:width]


# A raw carriage return is read back as a line feed.
_XML_TEXT_ESCAPES = str.maketrans({'&': '&amp;', '<': '&lt;', '>': '&gt;', '\r': '&#13;'})


def simple_records_xml(root_name, record_name, records, field_name):
    """Serialize flat records exactly as ElementTree.tostring(encoding='unicode') would,
    without building an element tree (Parse Data returns this for every parse)."""
    if not records: return f'<{root_name} />'
    parts = [f'<{root_name}>']
    append = parts.append
    tags = {}
    for record in records:
        if not record:
            append(f'<{record_name} />'); continue
        append(f'<{record_name}>')
        for key, value in record.items():
            tag = tags.get(key)
            if tag is None: tag = tags[key] = field_name(key)
            if value is None: append(f'<{tag} />'); continue
            text = (dumps_exact(value, ensure_ascii=False, separators=(',', ':')) if isinstance(value, (dict, list))
                    else xml_text(value))
            if not text: append(f'<{tag} />'); continue
            if '&' in text or '<' in text or '>' in text or '\r' in text: text = text.translate(_XML_TEXT_ESCAPES)
            append(f'<{tag}>{text}</{tag}>')
        append(f'</{record_name}>')
    append(f'</{root_name}>')
    return ''.join(parts)


def exact_number(text, value=None):
    """Convert numeric text (xs:decimal, xs:double, ...) without losing precision.

    Integers stay ``int``. Other values are ``float`` when the float holds the
    written decimal exactly (12.34, 0.5, 1e3), and ``Decimal`` otherwise
    (e.g. 12345678901234567.89), so financial amounts are never rounded.
    """
    text = str(text).strip()
    if _INTEGER_TEXT.fullmatch(text):
        return int(text)
    value = float(text) if value is None else value
    try:
        exact = Decimal(text)
    except InvalidOperation:
        return value
    if not math.isfinite(value) or Decimal(repr(value)) == exact:
        return value
    return exact



def without_comments(element):
    """The element without comments and processing instructions; a copy only when there are any.

    lxml keeps the text after a comment on the comment, so skipping the comment lost that text."""
    try: found = next(element.iter(etree.Comment, etree.ProcessingInstruction), None)
    except TypeError: return element  # xml.etree drops comments while it parses
    if found is None: return element
    element = deepcopy(element)
    etree.strip_tags(element, etree.Comment, etree.ProcessingInstruction)
    return element


def json_from_xml(element, shape=None, **options):
    return _json_from_xml(without_comments(element), shape, **options)


def _json_from_xml(element, shape=None, *, badger=False, infer=False, empty=None, inherited=None, tree_input=False):
    def cast(text, field=None):
        kind = (field or {}).get('type')
        if kind == 'integer': return int(text)
        if kind == 'number':
            value = float(text)
            if not math.isfinite(value):
                return text if tree_input else value
            return exact_number(text, value)
        if kind == 'boolean':
            text = text.strip()
            if text not in ('true','false','1','0'): raise ValueError('Invalid XML boolean: ' + text)
            return text in ('true','1')
        if infer and not field:
            try: value = json.loads(text)
            except ValueError: return text
            if isinstance(value, (bool, int, float)) and (not isinstance(value, float) or math.isfinite(value)): return value
        return text
    def name(node):
        local = etree.QName(node).localname
        return f'{node.prefix}:{local}' if badger and node.prefix else local
    if element.get(XSI_NIL) in ('true', '1'):
        if empty == '' and shape:
            # Empty-value substitution applies to containers, never to a nil
            # primitive (including a nil item in a repeating primitive field).
            return {} if shape.get('type') == 'object' else [] if shape.get('type') == 'array' else None
        return empty
    fields = (shape or {}).get('properties', {})
    result = {}
    if badger:
        declared = {prefix or '$': uri for prefix, uri in element.nsmap.items()
                    if prefix != 'xml' and uri != 'urn:mina:json-conversion' and (inherited or {}).get(prefix) != uri}
        if declared: result['@xmlns'] = declared
    for key, item in element.attrib.items():
        if key in (JSON_KIND, XSI_NIL): continue
        qname = etree.QName(key)
        local = qname.localname
        prefix = next((prefix for prefix, uri in element.nsmap.items() if prefix and uri == qname.namespace), None)
        field_key, field = xml_mapping_field(fields, key, attribute=True)
        output_key = ('@' + (f'{prefix}:{local}' if prefix else local) if badger
                      else field_key if tree_input else field_key.removeprefix('@'))
        result[output_key] = cast(item, field)
    children = [child for child in element if isinstance(child.tag, str)]
    def convert(child, field=None):
        return _json_from_xml(child, field, badger=badger, infer=infer, empty=empty, inherited=element.nsmap, tree_input=tree_input)
    if element.get(JSON_KIND) == 'array': return [convert(child) for child in children]
    counts = {}
    mixed = tree_input and children and (bool((element.text or '').strip()) or any((child.tail or '').strip() for child in children))
    ordered = [{'#text': element.text}] if mixed and element.text else []
    entries = []
    for child in children:
        field_key, field = xml_mapping_field(fields, child.tag) if fields else (child.tag.rpartition('}')[2], _NO_FIELD)
        key = name(child) if badger else field_key
        counts[key] = counts.get(key, 0) + 1
        entries.append((child, key, field))
    for child, key, field in entries:
        array = counts[key] > 1 or field.get('type') == 'array' or child.get(JSON_KIND) in ('array-item','empty-array')
        item = convert(child, field.get('items') if field.get('type') == 'array' else field)
        if mixed:
            ordered.append({key: item})
            if child.tail:
                ordered.append({'#text': child.tail})
        if array:
            if key in result and not isinstance(result[key], list): result[key] = [result[key]]
            if child.get(JSON_KIND) == 'empty-array': result.setdefault(key, [])
            else: result.setdefault(key, []).append(item)
        elif key in result: result[key] = [result[key], item]
        else: result[key] = item
    if not children and not result and not (shape or {}).get('type') == 'object' and element.get(JSON_KIND) != 'object' and not badger:
        return cast(element.text or '', shape)
    value = ''.join(element.itertext()) if not children else (element.text or '') + ''.join(child.tail or '' for child in children)
    if value.strip() or badger and not children and not result or not children and (shape or {}).get('x-mina-textSchema'):
        text = (element.text or '') if mixed else value
        result['#text' if tree_input else '$'] = cast(text, (shape or {}).get('x-mina-textSchema') or (shape if not children else None))
    if mixed:
        result['#content'] = ordered
    if not badger:
        keys = [key for _, key, _ in entries]
        if has_xml_order(keys, shape):
            result[XML_ORDER] = keys
    return result


class DataFormats:
    def run_format(self,kind,operation,cfg,ctx):
        if kind == 'avro':
            from .avro_activity import run_avro
            return run_avro(operation, cfg, ctx)
        try:
            options = cfg.get('formatOptions')
            if options is not None:
                if not isinstance(options, dict): raise ValueError('Format options must be an object')
                cfg = {**cfg, **{key: value for key, value in options.items() if key in FORMAT_INPUT_OPTIONS and value is not None}}
            if kind=='json':return self.json_activity(cfg,ctx)
            if kind=='flat':return self.flat_data(cfg,ctx)
            return self.parse_xml_activity(cfg,ctx) if operation=='parse' else self.render_xml_activity(cfg,ctx)
        except MinaFault:raise
        except (ValueError,TypeError,SyntaxError,UnicodeError,LookupError,OSError,csv.Error,etree.Error,OverflowError,RecursionError) as error:
            names={'xml':('XMLParseException','XMLRenderException'),'json':('JSONParserException','JSONRenderException'),'flat':('ParseDataException','RenderDataException')}
            raise MinaFault(str(error),fault_type=names[kind][operation!='parse'],cause=type(error).__name__) from error

    @staticmethod
    def safe_xml(value):
        if isinstance(value, str):
            # A decoded string already has an encoding. Its declaration only applies to bytes.
            value = re.sub(r"""^(\ufeff?<\?xml\s+[^?]*?\bencoding\s*=\s*)(['"])[^'"]+\2""",
                           r'\1"UTF-8"', value, count=1)
            raw = value.encode('utf-8')
        elif isinstance(value, (bytes, bytearray)):
            raw = bytes(value)
        else:
            raise ValueError('XML input must be text or bytes')
        if len(raw)>64*1024**2:raise ValueError('XML exceeds the 64 MiB input limit')
        if re.search(br'<!\s*(DOCTYPE|ENTITY)\b',raw.replace(b'\x00',b''),re.I):raise ValueError('XML DTDs and entity declarations are disabled')
        return raw

    @staticmethod
    def validate_xml_document(value,schema,bundle=(), *, expected_root=None, complete=False, place=None):
        """``complete`` reports every error of the document, as the parse and render activities do."""
        from lxml import etree
        from .xsd_catalog import schema_selection
        try:
            validator,lock=compiled_xsd(schema,bundle)
            parser=etree.XMLParser(resolve_entities=False,load_dtd=False,no_network=True,huge_tree=False)
            document=etree.fromstring(DataFormats.safe_xml(value),parser)
            selected=expected_root or schema_selection(schema)[1]
            if selected and document.tag!=(selected[2:] if selected.startswith('{}') else selected):
                raise ValueError('Expected selected XSD root '+selected+'; found '+document.tag)
            with lock:
                if not validator.validate(document):
                    if complete:
                        errors,whole=xsd_errors(document,validator,place)
                        if errors:raise report('XSD validation failed',errors,fault_type='ValidationException',cause='ValueError',note='' if whole else INCOMPLETE)
                        validator.validate(document)
                    raise ValueError('; '.join(str(error.message) for error in list(validator.error_log)[:10]))
            return document
        except (ValueError,etree.Error) as error:raise MinaFault('XSD validation failed: '+str(error),fault_type='ValidationException') from error
    @staticmethod
    def escapes_characters(cfg):
        choice = str(cfg.get('invalidCharacters') or 'Error').strip().lower()
        if choice not in ('error', 'escape'): raise ValueError('Characters not allowed in XML must be Error or Escape')
        return choice == 'escape'

    @staticmethod
    def as_bool(value,default=False):
        return default if value is None or value == '' else str(value).strip().lower() in ('true','1','yes','on')

    @staticmethod
    def delimited_rows(text,delimiter,any_character=False):
        row=[];field=[];quoted=False;closed=False;index=0
        while index<len(text):
            char=text[index]
            if quoted:
                if char=='"':
                    if index+1<len(text) and text[index+1]=='"':field.append('"');index+=2;continue
                    quoted=False;closed=True
                else:field.append(char)
                index+=1;continue
            width=1 if any_character and char in delimiter else len(delimiter) if not any_character and text.startswith(delimiter,index) else 0
            if width:row.append(''.join(field));field=[];closed=False;index+=width;continue
            if char in '\r\n':
                blank=not row and not field and not closed
                row.append(''.join(field));yield [] if blank else row;row=[];field=[];closed=False
                index+=2 if char=='\r' and text[index:index+2]=='\r\n' else 1;continue
            if closed:raise ValueError('Unexpected data after a quoted field')
            if char=='"' and not field:quoted=True
            else:field.append(char)
            index+=1
        if quoted:raise ValueError('Unterminated quoted field')
        if row or field or closed:row.append(''.join(field));yield row

    @staticmethod
    def schema_content(schema_id, ctx):
        project = ctx.get('project')
        from .models import find_schema
        schema = find_schema(getattr(project, 'schemas', ()), schema_id)
        return schema.content if schema else ''

    def configured_schema(self, cfg, ctx):
        source = self.schema_content(cfg.get('schemaId'),ctx)
        if source:
            from .xsd_catalog import inherit_schema_selection
            schema=inherit_schema_selection(source,cfg.get('schemaText'))
        else:schema=cfg.get('schemaText') or ''
        if cfg.get('schemaId') and not schema:
            raise MinaFault('Selected project schema was not found', fault_type='ValidationException')
        return schema

    @staticmethod
    def schema_bundle(cfg, ctx, schema):
        if not isinstance(schema, str) or not re.search(r'<(?:[\w.-]+:)?(?:import|include|redefine|override)\b', schema):
            return ()
        project = ctx.get('project')
        assets = getattr(project, 'schemas', ())
        from .models import find_schema
        selected = find_schema(assets, cfg.get('schemaId'))
        path = cfg.get('_formatSchemaPath') or ((selected.source_path or selected.name) if selected else '')
        documents = cfg.get('_formatSchemaAssets')
        if documents is None:
            documents = [(asset.source_path or asset.name, asset.content) for asset in assets if (asset.source_path or asset.name).lower().endswith('.xsd')]
        return path, tuple((name, text) for name, text in documents)

    @staticmethod
    def schema_root_name(schema, bundle=()):
        if not schema: return ''
        if isinstance(schema,str) and schema.lstrip().startswith('<'):
            from .xsd_catalog import schema_selection
            _,selected=schema_selection(schema)
            if selected:return selected.rsplit('}',1)[-1]
        try:
            document = schema if isinstance(schema,dict) else json.loads(schema)
            return document.get('title') or next(iter((document.get('properties') or {}).keys()), '')
        except (ValueError, TypeError):
            pass
        from xml.etree import ElementTree
        try: root = ElementTree.fromstring(schema)
        except (ElementTree.ParseError, TypeError): return ''
        name = next((item.attrib.get('name') for item in list(root) if item.tag.rsplit('}', 1)[-1] == 'element' and item.attrib.get('name')), '')
        return name or (xsd_shape(schema, bundle=bundle)['xml']['name'] if bundle else '')

    @staticmethod
    def schema_leaf_fields(schema, bundle=(), root_name=''):
        if not schema: return [], []
        try:
            document = schema if isinstance(schema,dict) else json.loads(schema); fields = []
            def walk(node):
                if isinstance(node, dict) and node.get('type') == 'array':
                    walk(node.get('items'))
                    return
                properties = node.get('properties', {}) if isinstance(node, dict) else {}
                for name, child in properties.items():
                    if isinstance(child, dict) and (child.get('properties') or child.get('type') == 'array' and isinstance(child.get('items'), dict) and child['items'].get('properties')): walk(child)
                    else: fields.append((name, child.get('type', 'string') if isinstance(child, dict) else 'string'))
            walk(document)
            return [item[0] for item in fields], [item[1] for item in fields]
        except (ValueError, TypeError):
            pass
        fields = {}
        def walk(shape, name=''):
            if shape.get('type') == 'array': walk(shape.get('items', {}), name)
            elif shape.get('properties'):
                for child, definition in shape['properties'].items(): walk(definition, child)
            elif name: fields.setdefault(name, shape.get('type', 'string'))
        shape = xsd_shape(schema, root_name, bundle)
        walk(shape, shape.get('xml', {}).get('name', ''))
        return list(fields), list(fields.values())

    def parse_xml_activity(self, cfg, ctx):
        style = str(cfg.get('inputStyle', 'Text')).lower()
        if style not in ('text', 'binary', 'dynamic'): raise ValueError('Unknown XML input style')
        payload = cfg.get('source', ctx['last'])
        inputs = payload if isinstance(payload, dict) else {}
        binary = cfg.get('xmlBinary', inputs.get('xmlBinary'))
        encoding = cfg.get('forceEncoding') or cfg.get('encoding')
        source = cfg.get('xmlString', inputs.get('xmlString', payload))
        is_binary = style == 'binary' or (style == 'dynamic' and binary is not None)
        if is_binary:
            source = binary if binary is not None else payload
            if isinstance(source, dict):
                encoding = source.get('forceEncoding') or encoding
                count = source.get('byteCount')
                source = source.get('bytes', source.get('binaryContent'))
            else: count = None
            if isinstance(source, str): source = base64.b64decode(source, validate=True)
            if count is not None and (not isinstance(source, (bytes, bytearray)) or int(count) != len(source)):
                raise MinaFault('XML byte count does not match the supplied bytes', fault_type='MissingByteCountException')
        if isinstance(source, (bytes, bytearray)) and encoding:
            try: source = bytes(source).decode(encoding)
            except LookupError as error: raise MinaFault(str(error), fault_type='UnsupportedEncodingException') from error
        schema = self.configured_schema(cfg, ctx)
        bundle = self.schema_bundle(cfg, ctx, schema)
        include_document = self.as_bool(cfg.get('includeStructuredDocument'))
        document = None
        if self.as_bool(cfg.get('validateOutput', False)):
            if not schema: raise MinaFault('Validate Output requires a project or inline XSD in Output Editor', fault_type='ValidationException')
            try: document = self.validate_xml_document(source,schema,bundle,complete=True)
            except MinaFault as error:
                if isinstance(error.__cause__, SyntaxError): self.refuse_xml(source, error, 'ValidationException', schema, bundle, cfg.get('rootElement'))
                raise
        try:
            result = self.parse_xml(source, schema=schema, bundle=bundle, nil_as_null=self.as_bool(cfg.get('nilAsNull')),
                                    include_document=include_document, validated_document=document)
        except (SyntaxError, UnicodeError) as error:
            self.refuse_xml(source, error, 'XMLParseException', root=cfg.get('rootElement'))
            raise
        if self.escapes_characters(cfg):
            result = {key: item if key in ('xml', 'xmlString') else unescape_xml_value(item) for key, item in result.items()}
        if cfg.get('rootElement') and result['root'] != cfg['rootElement']:
            raise MinaFault(f'Expected XML root {cfg["rootElement"]}; found {result["root"]}', fault_type='ValidationException')
        return result

    def refuse_xml(self, source, error, fault_type, schema='', bundle=(), root='', strict=False):
        """Raise the report of everything that is wrong in XML text a parser refused. Returns when there is nothing to add."""
        try: reader = xml_reader(xml_source_text(source), strict=strict)
        except (TypeError, UnicodeError, LookupError): return
        if reader is None or not reader.errors: return
        errors, note = list(reader.errors), ''
        if root and reader.root and '{' not in root and root.rsplit(':', 1)[-1] != reader.root.rsplit(':', 1)[-1]:
            errors.append(f'Expected XML root {root}; found {reader.root}')
        if schema:
            more = None if reader.repaired is None else self.more_errors(
                lambda: self.validate_xml_document(reader.repaired, schema, bundle, complete=True))
            if more is None: note = SCHEMA_LATER
            else: errors.extend('Schema: ' + item for item in more)
        raise report('The input is not valid XML', errors, fault_type=fault_type, cause=type(error).__name__, note=note) from error

    @staticmethod
    def more_errors(check):
        """The errors ``check`` finds in an input that was already refused; None when it could not look."""
        try: check()
        except InputErrors as error: return error.errors
        except (MinaFault, ValueError, TypeError, SyntaxError, LookupError, OverflowError, RecursionError, etree.Error): return None
        return []

    def refuse_value(self, name, source, error, title, fault_type, check=None, lists=True):
        """Raise the report of everything in a mapped value that XML cannot hold, and what ``check`` finds in the rest."""
        errors, cleaned = xml_value_errors(name, source, lists)
        if not errors: raise error
        more = self.more_errors(lambda: check(cleaned)) if check and cleaned is not None else [] if not check else None
        raise report(title, errors + ['Schema: ' + item for item in more or []], fault_type=fault_type,
                     cause=type(error).__name__, note=SCHEMA_LATER if more is None else '') from error

    def render_xml_activity(self, cfg, ctx):
        if cfg.get('bwRenderInput') is not None:
            wrapper = xml_document(cfg['bwRenderInput'])
            encoding = wrapper.find('byteEncoding')
            documents = [child for child in wrapper if isinstance(child.tag, str) and child.tag != 'byteEncoding']
            if not legacy_name(wrapper.tag, 'xmlInput', '/namespaces/tnt/plugins/xmlpallete') or len(documents) != 1:
                raise MinaFault('Expected one XML document in the render input wrapper', fault_type='ValidationException')
            cfg = {**cfg, 'xmlString': etree.tostring(documents[0], encoding='unicode', with_tail=False)}
            if encoding is not None and encoding.text:
                cfg['byteEncoding'] = encoding.text
        schema = self.configured_schema(cfg, ctx)
        bundle = self.schema_bundle(cfg, ctx, schema)
        root_name = cfg.get('rootElement') or self.schema_root_name(schema, bundle) or 'root'
        source = cfg.get(root_name, cfg.get('value', cfg.get('source', ctx['last'])))
        root_field = root_name if isinstance(source, dict) and root_name in source else root_name.rsplit('}', 1)[-1]
        if isinstance(source, dict) and root_field in source and not ('root' in source and 'value' in source):
            source = source[root_field]
        if self.as_bool(cfg.get('validateInput', False)):
            if not schema: raise MinaFault('Validate Input requires a project or inline XSD in Input Editor', fault_type='ValidationException')
        if self.escapes_characters(cfg): source = escape_xml_value(source)
        style = str(cfg.get('outputStyle', 'Text')).lower()
        if style not in ('text', 'binary'): raise ValueError('Unknown XML output style')
        binary = style == 'binary'
        encoding = str((cfg.get('byteEncoding') if binary else None) or cfg.get('encoding') or 'UTF-8')
        try:
            if not re.fullmatch(r'[A-Za-z][A-Za-z0-9._-]*', encoding): raise LookupError(f'Invalid XML encoding: {encoding}')
            codecs.lookup(encoding)
        except LookupError as error: raise MinaFault(str(error), fault_type='UnsupportedEncodingException') from error
        pretty = not self.as_bool(cfg.get('disablePrettyPrint')) if 'disablePrettyPrint' in cfg else self.as_bool(cfg.get('prettyPrint', False))
        if cfg.get('xmlString') is not None:
            try: document = xml_document(cfg['xmlString'])
            except etree.XMLSyntaxError as error:
                self.refuse_xml(cfg['xmlString'], error, 'XMLRenderException', schema if self.as_bool(cfg.get('validateInput', False)) else '', bundle,
                                cfg.get('rootElement'), strict=True)
                raise
            if cfg.get('rootElement') and document.tag != cfg['rootElement']:
                raise MinaFault(f'Expected XML root {cfg["rootElement"]}; found {document.tag}', fault_type='ValidationException')
            content = etree.tostring(document, encoding='unicode')
        elif schema and not (isinstance(source, dict) and 'root' in source and 'value' in source):
            shape = xsd_shape(schema, root_name, bundle)
            def written(value): return etree.tostring(xml_from_value(root_name, value, shape, tree_input=True), encoding='unicode')
            try: content = written(source)
            except ValueError as error:
                self.refuse_value(root_name, source, error, 'The input cannot be written as XML', 'XMLRenderException',
                                  (lambda value: self.validate_xml_document(written(value), schema, bundle, complete=True, place=element_place))
                                  if self.as_bool(cfg.get('validateInput', False)) else None)
        else:
            # format_xml below re-parses the content, so skip render_xml's own check.
            try: content = self.render_xml(source, root_name, verify=False)
            except ValueError as error:
                name, value = (source['root'], source['value']) if isinstance(source, dict) and 'root' in source and 'value' in source else (root_name, source)
                self.refuse_value(name, value, error, 'The input cannot be written as XML', 'XMLRenderException', lists=False, check=(
                    (lambda item: self.validate_xml_document(self.render_xml(item, name, verify=False), schema, bundle, complete=True, place=element_place))
                    if schema and self.as_bool(cfg.get('validateInput', False)) else None))
        if self.as_bool(cfg.get('validateInput', False)):
            self.validate_xml_document(content,schema,bundle,complete=True,place=None if cfg.get('xmlString') is not None else element_place)
        content = format_xml(content, pretty, self.as_bool(cfg.get('formatUsingDefaultNamespacePrefix')), cfg.get('cdataElements'))
        if not self.as_bool(cfg.get('suppressXmlDeclaration', False)): content = f'<?xml version="1.0" encoding="{encoding}"?>\n{content}'
        if binary:
            # XML serializers represent characters outside the chosen byte
            # encoding as character references, preserving their values.
            raw = encode_xml(content, encoding)
            data = {'bytes': base64.b64encode(raw).decode(), 'byteCount': len(raw)}
            result = {**data, 'binaryContent': data['bytes'], 'xmlBytes': data['bytes'], 'xmlBinary': data, 'encoding': encoding, 'content': None}
            if cfg.get('bwOutputEnvelope'): result['bwXml'] = self.render_xml({'xmlBytes': data['bytes']}, 'Output')
            return result
        result = {'content': content, 'xmlString': content, 'encoding': encoding}
        if cfg.get('bwOutputEnvelope'): result['bwXml'] = self.render_xml({'xmlString': content}, 'Output')
        return result

    @staticmethod
    def validate_xml_root(root_name, schema):
        from xml.etree import ElementTree
        try: schema_root = ElementTree.fromstring(schema)
        except ElementTree.ParseError as exc: raise MinaFault(f'Selected XSD is invalid: {exc}', fault_type='ValidationException') from exc
        expected = next((item.attrib.get('name') for item in list(schema_root) if item.tag.rsplit('}',1)[-1] == 'element' and item.attrib.get('name')), None)
        actual = str(root_name or '').rsplit('}',1)[-1]
        if expected and actual != expected: raise MinaFault(f'XML root {actual!r} does not match XSD root {expected!r}', fault_type='ValidationException', details={'expectedRoot':expected,'actualRoot':actual})

    @staticmethod
    def xml_element_value(root, *, local_names=False, shape=None, nil_as_null=False):
        root = without_comments(root)
        def convert(element, current):
            if nil_as_null and element.get(XSI_NIL) in ('true', '1'):
                return None
            children = list(element)
            fields = (current or {}).get('properties', {})
            result = {(xml_mapping_field(fields, key, attribute=True)[0] if local_names else '@' + key): value
                      for key, value in element.attrib.items()}
            if not children:
                text = element.text or ''
                if result or (current or {}).get('type') == 'object':
                    if text: result['#text'] = text
                    return result
                return text
            mixed=bool(element.text and element.text.strip() or any(child.tail and child.tail.strip() for child in children))
            ordered=[{'#text':element.text}] if mixed and element.text else []
            order, shape_keys = [], []
            for child in children:
                if not isinstance(child.tag, str): continue
                # Without a schema every child maps to its local name (fast path).
                field_key, definition = xml_mapping_field(fields, child.tag) if fields else (child.tag.rpartition('}')[2], _NO_FIELD)
                name = field_key if local_names else child.tag
                order.append(name)
                shape_keys.append(field_key)
                repeated = definition.get('type') == 'array'
                value = convert(child, definition.get('items') if repeated else definition)
                if mixed:
                    ordered.append({name:value})
                    if child.tail:ordered.append({'#text':child.tail})
                if name in result:
                    if not isinstance(result[name], list): result[name] = [result[name]]
                    result[name].append(value)
                else:
                    result[name] = [value] if repeated else value
            if element.text and element.text.strip(): result['#text'] = element.text.strip()
            if mixed:result['#content']=ordered
            if has_xml_order(shape_keys if current else order, current): result[XML_ORDER] = order
            return result
        return convert(root, shape)

    def parse_xml(self, source, *, schema=None, bundle=(), nil_as_null=False, include_document=False, validated_document=None):
        from xml.etree import ElementTree
        if isinstance(source, dict): source = source.get('content') or source.get('body') or ''
        raw, tolerant = self.safe_xml(source), None
        try:
            if include_document:
                root = validated_document if validated_document is not None else xml_document(source)
                xml = etree.tostring(root, encoding='unicode')
            else:
                root = ElementTree.fromstring(raw)
                xml = ElementTree.tostring(root, encoding='unicode').replace('\r', '&#13;')
        except (ElementTree.ParseError, etree.XMLSyntaxError, ValueError):
            # Control characters or Windows-1252 bytes that the sender should not have put in XML.
            tolerant = tolerant_xml(source)
            if tolerant is None: raise
            root = xml_document(tolerant.text) if include_document else ElementTree.fromstring(self.safe_xml(tolerant.text))
            xml = (etree if include_document else ElementTree).tostring(root, encoding='unicode').replace('\r', '&#13;')
        shape = xsd_shape(schema, root.tag, bundle) if schema else None
        value = self.xml_element_value(root, shape=shape, nil_as_null=nil_as_null)
        result = {
            'mediaType': 'application/xml',
            'xml': xml,
            'xmlString': xml,
            'root': root.tag,
            'value': value,
        }
        alias = root.tag.rsplit('}', 1)[-1]
        if alias not in result:
            result[alias] = self.xml_element_value(root, local_names=True, shape=shape, nil_as_null=nil_as_null) if schema else value
        if include_document:
            result['structuredDocument'] = {alias: json_from_xml(root, shape, tree_input=True)}
        if tolerant is not None:
            result = {key: tolerant.xml(item) if key in ('xml', 'xmlString') else tolerant.value(item) for key, item in result.items()}
        return result

    def render_xml(self, source, root_name='root', encoding='unicode', pretty=False, verify=True):
        from xml.etree import ElementTree
        if isinstance(source, dict) and 'root' in source and 'value' in source: root_name, source = source['root'], source['value']
        def text(value, owner):
            value = xml_text(value)
            if problem := xml_problem(value, owner): raise ValueError(problem)
            return value
        def build(name, value):
            name = xml_element_name(name)
            element = ElementTree.Element(name)
            if isinstance(value, dict):
                if '#content' in value:
                    for key,item in value.items():
                        key = str(key)
                        if key.startswith('@'):element.set(xml_element_name(key[1:], 'attribute'),text(item, f'attribute {key[1:]!r}'))
                    last=None
                    for part in value['#content']:
                        for key,item in part.items():
                            if key=='#text':
                                if last is None:element.text=(element.text or '')+text(item, f'element {name!r}')
                                else:last.tail=(last.tail or '')+text(item, f'element {name!r}')
                            else:last=build(key,item);element.append(last)
                    return element
                children = []
                for key, item in value.items():
                    key = str(key)
                    if key.startswith('@'): element.set(xml_element_name(key[1:], 'attribute'), text(item, f'attribute {key[1:]!r}'))
                    elif key == '#text': element.text = text(item, f'element {name!r}')
                    elif key != XML_ORDER:
                        children.extend((key, build(key, entry)) for entry in (item if isinstance(item, list) else [item]))
                element.extend(child for _, child in ordered_xml_children(children, value.get(XML_ORDER)))
            elif isinstance(value, (list, tuple)):
                raise ValueError(f'element {name!r} holds one value, but it received a list of {len(value)}. '
                                 'Map the list to a field below it, for example order')
            elif value is not None: element.text = text(value, f'element {name!r}')
            return element
        root = build(root_name, source)
        # Names and characters are checked above with clear messages; this
        # re-parse catches what remains (e.g. an undeclared prefix). Callers
        # that re-parse the result anyway skip it.
        if verify: ElementTree.fromstring(ElementTree.tostring(root,encoding='utf-8'))
        if pretty: ElementTree.indent(root, space='  ')
        content = ElementTree.tostring(root, encoding=encoding).decode(encoding) if encoding != 'unicode' else ElementTree.tostring(root, encoding='unicode')
        return content.replace('\r', '&#13;')  # a raw carriage return is read back as a line feed

    def json_activity(self, cfg, ctx):
        operation = cfg.get('operation', 'parse')
        mode = str(cfg.get('schemaType') or 'Native JSON').lower()
        if mode not in ('native json', 'generic', 'xsd'): raise ValueError('Unknown JSON schema type')
        source=cfg.get('jsonString',cfg.get('value',cfg.get('source',ctx['last']))) if operation=='parse' else cfg.get('xmlString',cfg.get('value',cfg.get('source',ctx['last'])))
        if isinstance(source, dict) and operation == 'parse' and self.as_bool(cfg.get('unwrapDocumentEnvelope'), True):
            source = next((source[key] for key in ('jsonString','content','body') if key in source and source[key] is not None), source)
        if operation == 'parse':
            if not isinstance(source, (str, bytes, bytearray)): value = source
            else:
                policy = str(cfg.get('duplicateKeyPolicy', 'Last wins')).lower()
                if policy not in ('last wins','first wins','error'):raise ValueError('Unknown duplicate key policy')
                def pairs(items):
                    result = {}
                    for key, value in items:
                        if key in result and policy == 'error': raise ValueError(f'Duplicate JSON key: {key}')
                        if key not in result or policy != 'first wins': result[key] = value
                    return result
                def invalid_number(value):raise ValueError('Non-finite JSON numbers are not permitted')
                def finite_float(value):
                    number = float(value)
                    # Keep decimals a float would round (12345678901234567.89).
                    return exact_float(value, number) if math.isfinite(number) else invalid_number(value)
                if isinstance(source, str): source = source.removeprefix('\ufeff')
                try:
                    try: value = json.loads(source, object_pairs_hook=pairs,parse_constant=invalid_number,parse_float=finite_float)
                    except UnicodeDecodeError:  # an old program that sends Windows-1252
                        value = json.loads(decode_received(source), object_pairs_hook=pairs,parse_constant=invalid_number,parse_float=finite_float)
                except ValueError as error: self.refuse_json(source, error, policy, mode, cfg, ctx)
            if mode != 'native json': return self.parse_bw_json(value, cfg, ctx, mode)
            self.validate_json_if_requested(value, cfg, ctx, 'validateOutput')
            return value
        mapped_input = {key:value for key,value in (cfg.get('_mappedInput') or {}).items() if key != 'formatOptions'}
        if mapped_input and not any(key in mapped_input for key in ('xmlString','value','source')):
            # Explicit schema-tree mappings override a predecessor's serialized
            # XML wrapper. Formatting-only mappings never become the payload.
            source = mapped_input
        if mode != 'native json':
            value = self.render_bw_json(source, cfg, ctx, mode)
            return self.serialize_json(value, cfg, pretty_default=False)
        schema = self.configured_schema(cfg, ctx); root_name = self.schema_root_name(schema)
        if mapped_input and not any(key in mapped_input for key in ('value', 'source')):
            source = mapped_input
            if str(cfg.get('rootStyle', 'With root')).lower() == 'anonymous' and len(source) == 1:
                source = next(iter(source.values()))
        elif root_name and root_name in cfg:
            source = {root_name: cfg[root_name]} if str(cfg.get('rootStyle', 'With root')).lower() != 'anonymous' else cfg[root_name]
        try: self.validate_json_if_requested(source, cfg, ctx, 'validateInput')
        except InputErrors as error:
            if extra := json_value_errors(source):  # a number such as NaN fits the schema but has no JSON form
                raise report('JSON schema validation failed', error.errors + extra, fault_type='ValidationException', cause=error.cause) from error
            raise
        if self.as_bool(cfg.get('omitNulls', False)):
            def without_nulls(value):
                if isinstance(value, dict): return {key: without_nulls(item) for key, item in value.items() if item is not None}
                if isinstance(value, list): return [without_nulls(item) for item in value]
                return value
            source = without_nulls(source)
        return self.serialize_json(source, cfg)

    def refuse_json(self, source, error, policy, mode, cfg, ctx):
        """Raise the report of everything that is wrong in JSON text the parser refused."""
        if isinstance(source, (bytes, bytearray)):
            try: source = bytes(source).decode(json.detect_encoding(source))
            except UnicodeDecodeError: source = decode_received(source)
        source = source.removeprefix('\ufeff')
        if not source.strip():
            raise report('', ['The JSON input is empty'], fault_type='JSONParserException', cause=type(error).__name__) from error
        reader = json_reader(source, duplicates=policy, number=exact_float)
        errors, note = list(reader.errors) if reader else [], ''
        if not errors: errors = [str(error)]
        elif mode == 'native json' and self.as_bool(cfg.get('validateOutput', False)) or mode == 'xsd' and self.as_bool(cfg.get('validateOutput'), True):
            more = None
            if reader.certain and mode == 'native json':
                more = self.more_errors(lambda: self.validate_json_if_requested(reader.value, cfg, ctx, 'validateOutput', unknown=reader.unknown))
            elif reader.certain and not reader.unknown:
                more = self.more_errors(lambda: self.parse_bw_json(reader.value, cfg, ctx, mode))
            if more is None: note = SCHEMA_LATER
            else: errors.extend('Schema: ' + item for item in more)
        raise report('The input is not valid JSON', errors, fault_type='JSONParserException', cause=type(error).__name__, note=note) from error

    def serialize_json(self, source, cfg, pretty_default=True):
        try: indent = int(2 if cfg.get('indent') in (None, '') else cfg['indent']) if self.as_bool(cfg.get('prettyPrint'), pretty_default) else None
        except (TypeError, ValueError): raise ValueError('JSON indent must be an integer between 0 and 16') from None
        if indent is not None and not 0<=indent<=16:raise ValueError('JSON indent must be between 0 and 16')
        try: content = dumps_exact(source, indent=indent, allow_nan=False,ensure_ascii=self.as_bool(cfg.get('asciiOnly', False)), separators=None if indent is not None else (',', ':'))
        except (ValueError, TypeError) as error:
            if not (errors := json_value_errors(source)): raise
            raise report('The input cannot be written as JSON', errors, fault_type='JSONRenderException', cause=type(error).__name__) from error
        result = {'content': content, 'jsonString': content}
        if cfg.get('bwOutputEnvelope'): result['bwXml'] = self.render_xml({'jsonString': content}, 'Output')
        return result

    @staticmethod
    def json_root_style(cfg):
        style = str(cfg.get('jsonStyle') or cfg.get('rootStyle') or 'None').lower()
        if style not in ('none', 'with root', 'json with root', 'anonymous', 'anonymous array'): raise ValueError('Unknown JSON root style')
        return style

    @staticmethod
    def array_field(shape):
        fields = {name: field for name, field in shape.get('properties', {}).items() if not name.startswith('@')}
        if len(fields) != 1 or next(iter(fields.values())).get('type') != 'array':
            raise ValueError('Anonymous Array requires exactly one repeating child in the XSD root')
        return next(iter(fields))

    def parse_bw_json(self, value, cfg, ctx, mode):
        from lxml import etree
        schema = self.configured_schema(cfg, ctx) if mode == 'xsd' else None
        bundle = self.schema_bundle(cfg, ctx, schema)
        if mode == 'xsd' and not schema: raise MinaFault('XSD mode requires an output XSD', fault_type='ValidationException')
        style = self.json_root_style(cfg)
        root_name = cfg.get('rootElement') or self.schema_root_name(schema, bundle) or 'root'
        escapes = self.escapes_characters(cfg)
        if escapes: value = escape_xml_value(value)
        if style in ('with root','json with root'):
            if not isinstance(value, dict) or len(value) != 1: raise ValueError('JSON with Root requires a single root property')
            incoming, value = next(iter(value.items()))
            if schema and cfg.get('rootElement') and not self.as_bool(cfg.get('badgerfish')):
                if incoming != etree.QName(root_name).localname: raise ValueError(f'Unexpected JSON root {incoming!r}')
            else:
                root_name = incoming
        shape = xsd_shape(schema, root_name, bundle) if schema else None
        if style in ('anonymous','anonymous array'):
            if not isinstance(value, list): raise ValueError('Anonymous Array requires a JSON array')
            if shape: value = {self.array_field(shape): value}
        if self.as_bool(cfg.get('useNullForEmptyValues')):
            def null_empty(item, field=None):
                if item == {}: return None
                if isinstance(item, dict):
                    fields = (field or {}).get('properties', {})
                    return {key: null_empty(entry, fields.get(key)) for key, entry in item.items()}
                if isinstance(item, list):
                    # Unwrapped XSD arrays have no distinct container to mark nil.
                    if not item and not field: return None
                    return [null_empty(entry, (field or {}).get('items')) for entry in item]
                return item
            value = null_empty(value, shape)
        validate = bool(schema) and self.as_bool(cfg.get('validateOutput'), True)
        badger = self.as_bool(cfg.get('badgerfish'))
        tree_output = bool(schema) and self.as_bool(cfg.get('xsdTreeOutput'))
        def build(item):
            return xml_from_value(root_name, item, shape, badger=badger, generic=not schema, tree_input=tree_output,
                                  ignore=validate and self.as_bool(cfg.get('ignoreAdditionalJsonFields')))
        def check(tree):
            self.validate_xml_document(etree.tostring(tree, encoding='unicode'), schema, bundle, complete=True, place=element_place)
        try: root = build(value)
        except ValueError as error:
            if badger: raise
            self.refuse_value(root_name, value, error, 'The JSON cannot be written as XML', 'JSONParserException',
                              (lambda item: check(build(item))) if validate else None)
        xml = etree.tostring(root, encoding='unicode')
        if validate: check(root)
        if mode == 'generic':
            return {'xmlString': xml, 'xml': xml, 'root': root.tag, 'value': unescape_xml_value(value) if escapes else value}
        tree = json_from_xml(root, shape, tree_input=tree_output)
        if escapes: tree = unescape_xml_value(tree)
        result = self.parse_xml(xml)
        result['value'] = tree
        alias = etree.QName(root).localname
        if alias not in {'mediaType', 'xml', 'xmlString', 'root', 'value'}: result[alias] = tree
        if self.as_bool(cfg.get('includeStructuredDocument')):
            result['structuredDocument'] = {alias: tree}
        return result

    def render_bw_json(self, source, cfg, ctx, mode):
        from lxml import etree
        schema = self.configured_schema(cfg, ctx) if mode == 'xsd' else None
        bundle = self.schema_bundle(cfg, ctx, schema)
        if mode == 'xsd' and not schema: raise MinaFault('XSD mode requires an input XSD', fault_type='ValidationException')
        shape = None
        if isinstance(source, dict) and any(key in source for key in ('xmlString','xml')):
            source = source.get('xmlString') or source.get('xml')
        validate = bool(schema) and self.as_bool(cfg.get('validateInput'), True)
        text = isinstance(source, (str, bytes, bytearray))
        if text:
            try: root = xml_document(source)
            except etree.XMLSyntaxError as error:
                self.refuse_xml(source, error, 'JSONRenderException', schema if validate else '', bundle, strict=True)
                raise
        else:
            root_name = cfg.get('rootElement') or self.schema_root_name(schema, bundle) or 'root'
            if isinstance(source, dict) and 'root' in source and 'value' in source:
                root_name, source = source['root'], source['value']
            elif isinstance(source, dict) and root_name in source:
                source = source[root_name]
            shape = xsd_shape(schema, root_name, bundle) if schema else None
            def build(item): return xml_from_value(root_name, item, shape, tree_input=True, generic=not schema)
            try: root = build(source)
            except ValueError as error:
                self.refuse_value(root_name, source, error, 'The input cannot be written as JSON through XML', 'JSONRenderException',
                                  (lambda item: self.validate_xml_document(etree.tostring(build(item)), schema, bundle, complete=True, place=element_place))
                                  if validate else None)
        if schema:
            shape = shape or xsd_shape(schema, root.tag, bundle)
            if validate: self.validate_xml_document(etree.tostring(root), schema, bundle, complete=True, place=None if text else element_place)
        badger = self.as_bool(cfg.get('badgerfish'))
        empty = '' if self.as_bool(cfg.get('useEmptyValuesForNull')) else None
        value = json_from_xml(root, shape, badger=badger, infer=not schema and self.as_bool(cfg.get('inferPrimitiveTypes')), empty=empty)
        if self.escapes_characters(cfg): value = unescape_xml_value(value)
        if self.as_bool(cfg.get('emptyToNull')):
            def empty_to_null(item):
                if item == '' or item == {}: return None
                if isinstance(item, dict): return {key: empty_to_null(entry) for key, entry in item.items()}
                if isinstance(item, list): return [empty_to_null(entry) for entry in item]
                return item
            value = empty_to_null(value)
        style = self.json_root_style(cfg)
        if style in ('with root','json with root'):
            local = etree.QName(root).localname
            return {f'{root.prefix}:{local}' if badger and root.prefix else local: value}
        if style in ('anonymous','anonymous array'):
            if isinstance(value, list) and not shape: return value
            key = self.array_field(shape) if shape else next(iter(value), None) if isinstance(value, dict) and len(value) == 1 else None
            if key is None or not isinstance(value, dict) or not isinstance(value.get(key, []), list):
                raise ValueError('Anonymous Array requires one repeating child or an array')
            return value.get(key, [])
        return value

    def validate_json_if_requested(self, value, cfg, ctx, flag, unknown=()):
        if not self.as_bool(cfg.get(flag, False)): return
        content = self.configured_schema(cfg, ctx)
        if not content: raise MinaFault(f'{flag} requires a project or inline schema in the schema editor', fault_type='ValidationException')
        from .schema_validation import schema_errors
        try:schema=json.loads(content) if isinstance(content,str) else content
        except ValueError as error:raise MinaFault('A valid JSON Schema is required',fault_type='ValidationException') from error
        errors=schema_errors(value,schema,batch=True,limit=LIMIT,unknown=unknown)
        if errors: raise report('JSON schema validation failed', errors, fault_type='ValidationException')

    def flat_data(self, cfg, ctx):
        if cfg.get('dataFormatId'):
            resource = cfg.get('_dataFormatText') or self.schema_content(cfg['dataFormatId'], ctx)
            try:
                shared = json.loads(resource)['dataFormat']
                if not isinstance(shared, dict): raise ValueError()
            except (ValueError, TypeError, KeyError) as error:
                raise MinaFault('Select a Data Format JSON asset with a dataFormat object', fault_type='BadDataFormatException') from error
            cfg = {**{key: value for key, value in shared.items() if key in FORMAT_FIELDS}, **cfg}
        from .data_stream import execute_stream, paths_for, nest_record, flatten_record, logical_rows, integer, json_value, schema_columns
        if cfg.get('delimiter') in ('\\t', 'Tab', 'TAB', 'tab'):  # a tab cannot be typed in the Studio field
            cfg = {**cfg, 'delimiter': '\t'}
        if not self.as_bool(cfg.get('streaming')) and not cfg.get('_inStream') and any(self.as_bool(cfg.get(key)) for key in ('groupRecords','wholeFileValidation','wholeFileXsd')):
            raise ValueError('Grouping and whole-file validation require streaming mode')
        if self.as_bool(cfg.get('streaming')): return execute_stream(self,cfg,ctx)
        source, delimiter = cfg.get('text', cfg.get('Text', cfg.get('records', cfg.get('Rows', cfg.get('source', ctx['last']))))), str(cfg.get('delimiter', ','))
        parsing = cfg.get('operation') == 'parse'
        nested = self.as_bool(cfg.get('nestedRecords'))
        fixed = str(cfg.get('format', 'delimited')).lower() in ('fixed', 'fixed width')
        if str(cfg.get('format', 'delimited')).lower() not in ('delimited', 'fixed', 'fixed width'):
            raise ValueError('Unknown Data format; select delimited or fixed')
        if str(cfg.get('separatorRule', 'single')).lower() not in ('single', 'any-character'):
            raise ValueError('Unknown column separator rule')
        if not fixed and (not delimiter or any(char in delimiter for char in '\r\n"')): raise ValueError('Invalid column separator')
        fields = [item.strip() for item in str(cfg.get('fields') or '').split(',') if item.strip()]
        if len(set(fields)) != len(fields): raise ValueError('Data field names must be unique')
        if cfg.get('fields') and any(not item.strip() for item in str(cfg['fields']).split(',')):
            raise ValueError('Data field names must not be empty')
        schema = self.configured_schema(cfg, ctx)
        bundle = self.schema_bundle(cfg, ctx, schema)
        types = [item.strip().lower() for item in str(cfg.get('fieldTypes', '')).split(',') if item.strip()]
        if schema and (not fields or not types):
            if nested:
                shape = cfg.get('_recordShape') or (xsd_shape(schema,cfg.get('rootElement') or '',bundle) if isinstance(schema,str) and schema.lstrip().startswith('<') else json.loads(schema) if isinstance(schema,str) else schema)
                schema_fields,schema_types,schema_paths = schema_columns(shape,'' if cfg.get('_recordShape') else cfg.get('recordElement') or '',unwrap=not bool(cfg.get('_recordShape')))
                if not cfg.get('fieldPaths'): cfg={**cfg,'fieldPaths':{name:path for name,path in schema_paths.items() if not fields or name in fields}}
            else: schema_fields, schema_types = self.schema_leaf_fields(cfg.get('_recordShape') or schema, bundle, cfg.get('rootElement') or '')
            fields = fields or schema_fields
            if not types and schema_types:
                lookup = dict(zip(schema_fields, schema_types))
                types = [lookup.get(field, 'string').lower() for field in fields]
        field_type_indexes = {name: index for index, name in enumerate(fields)}
        line_ending = {'lf':'\n','crlf':'\r\n','cr':'\r','auto':'\n'}.get(str(cfg.get('lineSeparator', cfg.get('lineEnding', 'Auto'))).lower(), str(cfg.get('lineEnding', '\n')))
        if cfg.get('lineSeparator') not in (None, '') and str(cfg['lineSeparator']).lower() not in ('lf','crlf','cr','auto'):
            raise ValueError('Unknown line separator; select Auto, LF, CRLF or CR')
        if line_ending not in ('\n', '\r\n', '\r'): raise ValueError('Unsupported data line ending')
        trim_values = self.as_bool(cfg.get('trimValues'), True)
        kind_cache = {}  # column index -> type; names are fixed for one parse
        def typed(value, index, name=None):
            if trim_values: value = value.strip(_FIELD_SPACE)
            kind = kind_cache.get(index)
            if kind is None:
                type_index = field_type_indexes.get(name, index)
                kind = kind_cache[index] = types[type_index] if type_index < len(types) else 'string'
            if kind == 'string': return value
            if value == '' or kind in TYPED_KINDS and not value.strip(): return '' if kind == 'text' else None
            if kind not in TYPED_KINDS: return value
            try:
                return typed_value(value, kind)
            except ValueError as error:
                raise ValueError(f'field {name!r}: {error}') from None
        def problem_count(problems):
            return sum(map(len, problems))
        def add_schema_errors(problems, records, names, numbers):
            """The XSD errors of the records that could be read, next to the errors found so far."""
            if self.as_bool(cfg.get('validateOutput' if parsing else 'validateInput')) and records and problem_count(problems) < LIMIT:
                problems.append(self.more_errors(lambda: parsed_xml_result(records, names, [], True, 0, numbers)) or [])
        def refuse(problems, error=None):
            raise report('', [text for group in problems for text in group], cause='ValueError',
                         fault_type='ParseDataException' if parsing else 'RenderDataException') from error
        def parsed_xml_result(records, names, errors, done, next_record, numbers=None):
            if cfg.get('_streamRecordsOnly') and not self.as_bool(cfg.get('validateOutput' if parsing else 'validateInput')):
                return {'records':records,'ErrorRows':{'error':errors},'done':done,'nextRecord':next_record,'fields':names}
            xml_names, used_names = {}, set()
            def xml_name(value, fallback):
                text = str(value or fallback)
                name = xml_names.get(text)
                if name is None:
                    normalized = _XML_NAME_UNSAFE.sub('_', text)
                    name = normalized if _XML_NAME_START.match(normalized) else f'_{normalized}'
                    if not nested:  # Two columns such as a+b and a*b stay two elements.
                        base, number = name, 2
                        while name in used_names: name, number = f'{base}_{number}', number + 1
                        used_names.add(name)
                    xml_names[text] = name
                return name
            root_name = xml_name(cfg.get('rootElement') or self.schema_root_name(schema, bundle), 'records')
            schema_record_name = None
            shape = None
            if schema:
                if isinstance(schema, str) and schema.lstrip().startswith('<'):
                    shape = xsd_shape(schema, root_name, bundle)
                    schema_record_name = next((name for name, field in shape.get('properties', {}).items()
                                               if field.get('type') == 'array'), None)
            record_name = xml_name(cfg.get('recordElement') or schema_record_name, 'record')
            if shape and schema_record_name == record_name and shape.get('xml', {}).get('name') == root_name:
                content, masked = stand_in_value({record_name: records})
                xml = masked.xml(etree.tostring(xml_from_value(root_name, content, shape, tree_input=True), encoding='unicode'))
            else:
                if nested:
                    def xml_safe(value):
                        if isinstance(value,dict):
                            mapped={}
                            for key,child in value.items():
                                name=xml_name(key,'field')
                                if name in mapped: raise ValueError('Nested JSON keys collide after XML name normalization')
                                mapped[name]=xml_safe(child)
                            return mapped
                        if isinstance(value,list): return [xml_safe(child) for child in value]
                        return value
                    content, masked = stand_in_value({record_name:xml_safe(records)})
                    xml = masked.xml(etree.tostring(xml_from_value(root_name,content,tree_input=True),encoding='unicode'))
                else:
                    xml = reference_illegal(simple_records_xml(root_name, record_name, records, lambda key: xml_name(key, 'field')))
            flag = 'validateOutput' if parsing else 'validateInput'
            if self.as_bool(cfg.get(flag)):
                if not isinstance(schema, str) or not schema.lstrip().startswith('<'):
                    raise MinaFault('Data record validation requires a selected XSD', fault_type='ValidationException')
                def place(path, line):
                    found = re.match(r'[^/]+/' + re.escape(record_name) + r'(?:\[(\d+)\])?(?:/(.+))?$', path)
                    if not found: return path
                    index = int(found[1] or 1) - 1
                    label = numbers[index] if numbers and index < len(numbers) else index + 1
                    return f'Record {label}' + (f', field {found[2]!r}' if found[2] else '')
                self.validate_xml_document(xml, schema, bundle, complete=True, place=place)
            return {
                'mediaType': 'application/xml', 'xml': xml, 'xmlString': xml,
                'root': root_name, 'value': {record_name: records},
                'records': records, 'recordCount': len(records),
                'Rows': {'schema': {record_name: records}},
                'ErrorRows': {'error': errors}, 'done': done, 'nextRecord': next_record,
                **({'fields': names} if names else {}),
            }
        if fixed:
            fill_value = str(cfg.get('fillCharacter',' ') or ' ')
            if len(fill_value)!=1 or fill_value in '\r\n': raise ValueError('Fixed fill character must be one non-newline character')
            if cfg.get('fieldOffsets'):
                try: offsets = [tuple(map(int, part.split(':'))) for part in str(cfg['fieldOffsets']).split(',')]
                except ValueError: raise ValueError(f'Field offsets must be comma-separated start:end integers; got {cfg["fieldOffsets"]!r}') from None
            else:
                offsets, start = [], 0
                for part in str(cfg.get('widths') or '').split(','):
                    if part.strip():
                        try: end = start + int(part)
                        except ValueError: raise ValueError(f'Fixed widths must be comma-separated integers; got {part.strip()!r}') from None
                        offsets.append((start, end))
                        start = end
            if (not fields or len(fields) != len(offsets)
                    or any(len(span) != 2 or span[0] < 0 or span[0] >= span[1] for span in offsets)
                    or any(before[1] > after[0] for before, after in zip(sorted(offsets), sorted(offsets)[1:]))):
                raise ValueError('Fixed-width data requires a positive width or a nonoverlapping start:end offset for each field')
            width_total = max(end for _, end in offsets)
            if cfg.get('lineLength') not in (None, ''):
                # The shared format length includes its configured record separator.
                width_configured = int(cfg['lineLength']) - len(line_ending)
                if width_configured < width_total: raise ValueError('Fixed line length is shorter than the configured field offsets plus separator')
                width_total = width_configured
        if parsing:
            file_mode = str(cfg.get('inputSource', 'String')).lower() in ('file', 'file path', 'filepath')
            inputs = source if isinstance(source, dict) else {}
            file_path = cfg.get('fileName') or cfg.get('filePath') or inputs.get('fileName') or inputs.get('filePath') or inputs.get('path') or (source if isinstance(source, str) else '')
            file_encoding = reading_encoding(cfg.get('fileEncoding') or cfg.get('encoding'))
            content = inputs.get('text', inputs.get('Text', inputs.get('content', source))) if isinstance(source, dict) else source
            header_chars = int(cfg.get('skipHeaderCharacters') or cfg.get('SkipHeaderCharacters') or 0)
            limit = int(cfg.get('noOfRecords') if cfg.get('noOfRecords') not in (None,'') else -1)
            if header_chars < 0 or limit < -1: raise ValueError('Header characters and record count must be nonnegative (-1 reads all records)')
            if file_mode and not file_path: raise MinaFault('Parse Data requires a file name', fault_type='FileNotFoundException')
            if not file_mode and isinstance(content, (bytes, bytearray)):
                # Binary payloads (HTTP bodies, message bytes) decode like a file would.
                content = bytes(content).decode(file_encoding) if cfg.get('fileEncoding') or cfg.get('encoding') else decode_received(content)
            if not file_mode and not isinstance(content, str):
                raise ValueError('Parse Data requires text input; received ' + ('nothing' if content is None else type(content).__name__))
            state = ctx.get('formatCursors')
            activity = ctx.get('context', {}).get('activityId')
            automatic = state is not None and activity and cfg.get('startRecord') in (None,'') and not self.as_bool(cfg.get('manualStartRecord')) and limit >= 0
            start = int(cfg.get('startRecord') or 0)
            if start < 0: raise ValueError('Start record must be a zero-based nonnegative record offset')
            blank_policy = str(cfg.get('blankLinePolicy') or ('Skip' if self.as_bool(cfg.get('skipBlankLines'), True) else 'Stop')).lower()
            if blank_policy not in ('skip', 'stop', 'keep'): raise ValueError('Unknown blank line policy')
            try:
                if file_mode:
                    path = Path(str(file_path)).expanduser()
                    info = path.stat()
                    identity = (str(path), file_encoding, info.st_size, info.st_mtime_ns)
                    handle = path.open(encoding=file_encoding, newline='')
                else:
                    # File input decodes with utf-8-sig; strip the same BOM from text.
                    content = content.removeprefix('\ufeff')
                    identity, handle = content, io.StringIO(content, newline='')
            except FileNotFoundError as error: raise MinaFault(str(error), fault_type='FileNotFoundException') from error
            header = not fixed and self.as_bool(cfg.get('header'), True)
            key = (identity, fixed, delimiter, cfg.get('separatorRule'), header_chars, header, blank_policy, tuple(fields),
                   tuple(types), tuple(offsets) if fixed else (), width_total if fixed else 0, line_ending,
                   self.as_bool(cfg.get('trimValues'), True), cfg.get('fillCharacter'), self.as_bool(cfg.get('strictColumns')),
                   self.as_bool(cfg.get('continueOnError')), self.as_bool(cfg.get('validateOutput')), schema,
                   nested,json.dumps(cfg.get('fieldPaths'),sort_keys=True),cfg.get('quoteRecovery'),cfg.get('maxRecordLines'),cfg.get('streamMaxRecordBytes'))
            previous = state.get(activity) if automatic else None
            if previous and previous[0] != key: previous = None
            if previous: start = previous[1]
            seekable = True
            with handle:
                if previous and previous[4]:
                    return parsed_xml_result([], previous[3], [], True, start)
                # Chunk skipping to avoid allocating the skipped portion of a large file.
                resume = seekable and previous and previous[2] is not None
                if resume: handle.seek(previous[2])
                remaining = 0 if resume else header_chars
                while remaining:
                    chunk = handle.read(min(remaining, 65536))
                    if not chunk: break
                    remaining -= len(chunk)
                continue_on_error = self.as_bool(cfg.get('continueOnError'))
                # A stream that stops on errors still reads all batches and collects what is wrong.
                collect = bool(cfg.get('_collectErrors'))
                recovery = str(cfg.get('quoteRecovery') or 'bounded').lower()
                if recovery not in ('bounded','physical-line'): raise ValueError('Unknown quote recovery mode')
                maximum = integer(cfg.get('streamMaxRecordBytes'),64*1024**2,64*1024**2)
                rows = logical_rows(handle,delimiter,str(cfg.get('separatorRule','single')).lower()=='any-character',fixed,maximum,
                                    integer(cfg.get('maxRecordLines'),1000,10000),recovery,True,self.delimited_rows,
                                    first_line=0 if resume or header_chars else 1, positions=bool(automatic))
                if blank_policy == 'skip': rows = (row for row in rows if row.error or row.values)
                elif blank_policy == 'stop': rows = takewhile(lambda row: bool(row.error or row.values), rows)
                position = handle.tell()
                if resume: names = previous[3]
                elif header:
                    head = next(rows,None)
                    if head and head.error:
                        where = f'Line {head.line}: ' if head.line and not continue_on_error else ''
                        raise ValueError(where+head.error if where else 'Invalid Data header: '+head.error)
                    names = head.values if head else fields
                    if head: position = head.position
                else: names = fields
                if not names: raise ValueError('Parse Data requires header fields or configured field names')
                if len(names)>10000: raise ValueError('Data layout exceeds 10000 columns')
                if header and not resume and not self.as_bool(cfg.get('strictColumns')):
                    # Many exports end every line with a separator ("id,name,"): that is no column.
                    while len(names) > 1 and not str(names[-1]).strip(): names = names[:-1]
                problems = []  # one list of texts for each record with errors
                header_errors = [f'Data header field names must not be empty (column {number})' for number, name in enumerate(names, 1) if not str(name).strip()]
                repeated = list(dict.fromkeys(name for name in names if str(name).strip() and names.count(name) > 1)) if len(set(names)) != len(names) else []
                header_errors += [f'Data field names must be unique: {name!r} is there {names.count(name)} times' for name in repeated]
                if header and fields and self.as_bool(cfg.get('strictColumns')) and set(names) != set(fields):
                    missing, extra = [name for name in fields if name not in names], [name for name in dict.fromkeys(names) if name not in fields and str(name).strip()]
                    header_errors.append('Header fields do not match configured field names' + (f'; missing: {", ".join(missing)}' if missing else '')
                                         + (f'; not expected: {", ".join(extra)}' if extra else ''))
                if header_errors:
                    problems.append(header_errors)
                    if continue_on_error or nested: refuse(problems)
                    used = set()  # the records are still checked, so every column needs a name of its own
                    for index, name in enumerate(names := list(names)):
                        if not str(name).strip() or name in used: names[index] = f'column {index + 1}'
                        used.add(names[index])
                if not resume: rows = islice(rows, start, None)
                paths = paths_for(names,cfg.get('fieldPaths')) if nested else None
                records, errors, consumed, used_bytes, numbers = [], [], 0, 0, []
                strict = self.as_bool(cfg.get('strictColumns'))
                done = False
                max_batch = cfg.get('_maxBatchBytes')
                cancelled = ctx.get('_formatCancelled') if callable(ctx.get('_formatCancelled')) else None
                # Upper bound of a record's JSON size beyond 6 bytes per input
                # character: quoted names plus a widened number per field.
                name_overhead = sum(6 * len(str(name).encode('utf-8')) + 32 for name in names) + 2
                def record_errors(token, error):
                    """All errors of one record: the normal path stops at its first field."""
                    row, texts = token.values, []
                    if token.error: return [token.error]
                    if strict and len(row) != (width_total if fixed else len(names)): texts.append(str(error))
                    for index, name in enumerate(fields if fixed else names):
                        if fixed:
                            value = row[slice(*offsets[index])]; fill = str(cfg.get('fillCharacter',' ') or ' ')[0]
                            value = value.lstrip(fill) if index < len(types) and types[index] in ('integer','int','long','decimal','number','float','double') else value.rstrip(fill)
                        else: value = row[index] if index < len(row) else ''
                        try: typed(value, index, name)
                        except ValueError as problem:
                            reader = json_reader(value) if kind_cache.get(index) == 'json' else None
                            texts += [f'field {name!r}: {text}' for text in reader.errors] if reader and len(reader.errors) > 1 else [str(problem)]
                    return texts or [str(error)]
                for token in (rows if limit == -1 else islice(rows, limit)):
                    if cancelled and cancelled(): raise ValueError('Data processing cancelled')
                    size = len(token.raw.encode('utf-8')) if max_batch else 0
                    if consumed and max_batch and used_bytes+size > max_batch:
                        break
                    used_bytes += size
                    consumed += 1
                    previous_position = position
                    position = token.position
                    row = token.values
                    try:
                        if token.error: raise ValueError(token.error)
                        if fixed:
                            if strict and len(row) != width_total: raise ValueError(f'Fixed-width line length {len(row)} does not match {width_total}')
                            record = {}
                            for index, (name, (begin, end)) in enumerate(zip(fields, offsets)):
                                value=row[begin:end];fill=str(cfg.get('fillCharacter',' ') or ' ')[0]
                                if index<len(types) and types[index] in ('integer','int','long','decimal','number','float','double'):
                                    value=value.lstrip(fill) or ('0' if fill=='0' else '')
                                else:value=value.rstrip(fill)
                                record[name]=typed(value,index,name)
                        else:
                            if strict and len(row) != len(names): raise ValueError(f'Column count {len(row)} does not match schema field count {len(names)}')
                            record = {name: typed(row[index] if index < len(row) else '', index, name) for index, name in enumerate(names)}
                        record = nest_record(record,paths) if nested else record
                        if max_batch or nested or 6*len(token.raw) + name_overhead > maximum:
                            record_size = len(dumps_exact(record,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8'))
                            if record_size>maximum: raise ValueError('Parsed record exceeds byte limit')
                            used_bytes+=max(0,record_size-size)
                            if consumed>1 and max_batch and used_bytes>max_batch:
                                consumed-=1;position=previous_position;break
                        records.append(record); numbers.append(start + consumed)
                    except ValueError as error:
                        line = getattr(token, 'line', 0)
                        texts = record_errors(token, error)
                        if collect or not continue_on_error:
                            where = f'Line {line}' if token.error and line else f'Record {start + consumed}' + (f' (line {line})' if line else '')
                            located = [f'{where}: {text}' for text in texts]
                        if not continue_on_error:
                            problems.append(located)
                            if problem_count(problems) >= LIMIT: break
                            continue
                        errors.append({'recordNumber': start + consumed, 'message': '; '.join(texts), 'raw': token.raw,
                                       **({'lineNumber': line} if line else {}), **({'_located': located} if collect else {})})
                else:
                    try: done = next(rows, None) is None
                    except ValueError:
                        if limit < 0 or consumed != limit: raise
                        done = False
            if problems:
                add_schema_errors(problems, records, names, numbers)
                refuse(problems)
            result = parsed_xml_result(records, names, errors, done, start + consumed, numbers)
            if collect: result['_numbers'] = numbers
            if automatic: state[activity] = (key, start + consumed, position, names, done)
            return result
        if isinstance(source, dict):
            if 'records' in source: source = source['records']
            elif 'Rows' in source or 'Rows' in cfg:
                source = source.get('Rows', source)
                if isinstance(source, dict): source = source.get('schema', source)
            if isinstance(source, dict) and len(source) == 1:
                wrapped = next(iter(source.values()))
                if isinstance(wrapped, list): source = wrapped
        records = source if isinstance(source, list) else [source]
        numbers = cfg.get('_recordNumbers') or list(range(1, len(records) + 1))  # a stream counts over its batches
        strangers = {number: [f'Record {number}: Render Data requires record objects; this is {_kind(record)}'] for number, record in zip(numbers, records)
                     if not isinstance(record, dict)}
        if strangers:
            numbers = [number for number, record in zip(numbers, records) if isinstance(record, dict)]
            records = [record for record in records if isinstance(record, dict)]
        if fields: names = fields
        else:
            # Every key of every record becomes a column (first-appearance
            # order); taking only the first record's keys silently dropped data.
            names = list(dict.fromkeys(key for record in records for key in record))
        paths = paths_for(names,cfg.get('fieldPaths')) if nested else None
        strict = self.as_bool(cfg.get('strictColumns'))
        mapped = records
        def check_all(error=None):
            """Report everything that is wrong in all records: the normal path stops at the first error."""
            found = dict(strangers)
            for number, record in zip(numbers, mapped):
                texts = []
                if nested:
                    try: record = flatten_record(record, paths, strict)
                    except ValueError as problem:
                        texts += str(problem).split('; ')
                        record = flatten_record(record, paths)
                if strict and set(record) != set(names):
                    missing, extra = [name for name in names if name not in record], [str(name) for name in record if name not in names]
                    texts.append('Rendered record fields do not match configured field names' + (f'; missing: {", ".join(missing)}' if missing else '')
                                 + (f'; not expected: {", ".join(extra)}' if extra else ''))
                for index, name in enumerate(columns):
                    try:
                        value = cell(name, record)
                        if fixed: fixed_field(value, name, offsets[index][1] - offsets[index][0], index, record.get(name))
                    except (ValueError, TypeError) as problem:
                        text = str(problem)
                        texts.append(text if text.startswith('Value exceeds') else f'field {name!r}: {text}')
                if texts: found[number] = [f'Record {number}: {text}' for text in texts]
                if problem_count(found.values()) >= LIMIT: break
            if not found: raise error
            problems = [found[number] for number in sorted(found)]
            add_schema_errors(problems, mapped, names, numbers)
            refuse(problems, error)
        # Text cells per record, aligned with the output columns. Booleans
        # render as true/false and objects/arrays as JSON (not Python repr);
        # fields absent from a record are empty.
        columns = fields if fixed else names
        json_fields = {name for name, index in field_type_indexes.items() if index < len(types) and types[index] == 'json'}
        def cell(name, record):
            if name in json_fields: return dumps_exact(record.get(name),ensure_ascii=False,allow_nan=False,separators=(',',':'))
            return render_field_text(record.get(name))
        if fixed:
            fill = str(cfg.get('fillCharacter', ' ') or ' ')[0]
            strict_width = self.as_bool(cfg.get('strictColumns',False))
            def fixed_field(value, name, width, index, source):
                if '\r' in value or '\n' in value: raise ValueError('Fixed-width fields cannot contain line breaks')
                numeric = index < len(types) and types[index] in ('integer','int','long','decimal','number','float','double')
                number = numeric or isinstance(source, (int, float, Decimal)) and not isinstance(source, bool)
                # Text may be cut to the field. A number may not: 12345 would become 1234.
                if len(value)>width and (strict_width or number):raise ValueError(f'Value exceeds fixed field width: {name} has {len(value)} characters, {width} fit')
                value = cut_text(value, width)
                if numeric:
                    return value.zfill(width) if fill == '0' and value else value.rjust(width, fill)
                return value.ljust(width, fill)
            def fixed_line(record, values):
                line = [fill] * width_total
                for index, (name, (begin, end)) in enumerate(zip(fields, offsets)):
                    line[begin:end] = fixed_field(values[index], name, end - begin, index, record.get(name))
                return ''.join(line)
        if strangers: check_all()
        try:
            if nested: records = [flatten_record(record,paths,strict) for record in records]
            if strict and any(set(record) != set(names) for record in records):
                raise ValueError('Rendered record fields do not match configured field names')
            if json_fields: rows_text = [[cell(name, record) for name in columns] for record in records]
            else: rows_text = [[render_field_text(record.get(name)) for name in columns] for record in records]
            if fixed: content = line_ending.join(map(fixed_line, records, rows_text))
        except (ValueError, TypeError) as error: check_all(error)
        if self.as_bool(cfg.get('validateInput')): parsed_xml_result(mapped, names, [], True, len(mapped), numbers)
        if fixed:
            if self.as_bool(cfg.get('includeFinalLineSeparator', False)): content += line_ending
            return {'content': content, 'text':content, 'Text':content, 'recordCount': len(records)}
        if len(delimiter) == 1:
            # Extra record fields are rejected only by strictColumns (checked above),
            # matching multi-character and fixed-width rendering.
            output = io.StringIO(); writer = csv.writer(output, delimiter=delimiter, lineterminator=line_ending)
            if self.as_bool(cfg.get('header'), True): writer.writerow(names)
            writer.writerows(rows_text); content = output.getvalue()
            if not self.as_bool(cfg.get('includeFinalLineSeparator'), True): content = content.removesuffix(line_ending)
        else:
            any_character=str(cfg.get('separatorRule','single')).lower()=='any-character'
            separator=delimiter[0] if any_character and not cfg.get('dataFormatId') else delimiter
            single=len(names)==1
            def quote(value):
                value='' if value is None else str(value)
                # "a|" before the separator "||" would be read as "a" and "|...". The only column of an empty
                # record is written "", as csv does, or the line would be skipped as blank.
                needs_quote='"' in value or '\r' in value or '\n' in value or (single and not value) or (
                    any(char in value for char in delimiter) if any_character else (value+separator).find(separator)!=len(value))
                return '"'+value.replace('"','""')+'"' if needs_quote else value
            rows = ([separator.join(quote(name) for name in names)] if self.as_bool(cfg.get('header'), True) else []) + [separator.join(quote(value) for value in values) for values in rows_text]
            content = line_ending.join(rows) + (line_ending if self.as_bool(cfg.get('includeFinalLineSeparator', False)) else '')
        if not names: content = ''  # No records and no configured fields: no header line either.
        return {'content': content,'text':content, 'Text':content, 'recordCount': len(records), 'fields':names}


async def run_format_async(kind,operation,cfg,ctx):
    cancelled = threading.Event()
    local = {**ctx,'_formatCancelled':cancelled.is_set}
    try: return await asyncio.to_thread(DataFormats().run_format,kind,operation,cfg,local)
    except asyncio.CancelledError:
        cancelled.set()
        raise


def execute_format(kind,operation,cfg,payload,cursors=None,activity_id=None):
    formats=DataFormats();cfg={**cfg,'operation':operation}
    ctx={'last':payload, 'formatCursors':cursors, 'context':{'activityId':activity_id}}
    return formats.run_format(kind,operation,cfg,ctx)
