"""WSDL 1.1 contracts: operations, endpoints, message validation and sample messages; MTOM requests."""
from __future__ import annotations

import base64
import copy
import functools
import posixpath
import re
import threading
import urllib.parse
import uuid
from pathlib import Path

from lxml import etree

from .text_safety import xml_source_text

WSDL = 'http://schemas.xmlsoap.org/wsdl/'
WSDL20 = 'http://www.w3.org/ns/wsdl'
BINDINGS = {'http://schemas.xmlsoap.org/wsdl/soap/': '1.1', 'http://schemas.xmlsoap.org/wsdl/soap12/': '1.2'}
ENVELOPES = {'1.1': 'http://schemas.xmlsoap.org/soap/envelope/', '1.2': 'http://www.w3.org/2003/05/soap-envelope'}
XS = 'http://www.w3.org/2001/XMLSchema'
BASE = 'https://mina.invalid/wsdl/'
LIMIT = 16 * 1024 ** 2


class ContractError(ValueError):
    """The WSDL cannot be read or lacks what the activity asks for."""


def _parse(source):
    from .data_formats import DataFormats
    try:
        raw = DataFormats.safe_xml(source)
        if len(raw) > LIMIT:
            raise ContractError('The WSDL is larger than 16 MiB')
        return etree.fromstring(raw, etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True, remove_comments=True))
    except etree.XMLSyntaxError as error:
        raise ContractError(f'The WSDL is not well-formed XML: {error}') from None


def _qname(element, value):
    prefix, _, local = str(value or '').strip().rpartition(':')
    return element.nsmap.get(prefix or None) or '', local


def _tag(namespace, local):
    return f'{{{namespace}}}{local}' if namespace else local


class Contract:
    def __init__(self, source, folder=None):
        self.folder = Path(folder).resolve() if folder else None
        self.documents, self.schemas, self.definitions = {}, [], []
        self._validator, self._lock = None, threading.Lock()
        self._read(_parse(source), 'service.wsdl')
        self.library = self._all_schemas()
        self._collect()

    # Documents ---------------------------------------------------------------
    def _load(self, location, base):
        """Read one referenced document. Only files next to a WSDL file are read, never URLs."""
        path = posixpath.normpath(posixpath.join(posixpath.dirname(base), urllib.parse.unquote(location)))
        if urllib.parse.urlsplit(location).scheme or path.startswith(('/', '..')) or self.folder is None:
            raise ContractError(f'The WSDL refers to {location}. Use a WSDL that contains its schemas, or a WSDL file with the referenced files in its folder')
        file = (self.folder / path).resolve()
        if self.folder not in file.parents:
            raise ContractError(f'The WSDL refers to a file outside its folder: {location}')
        try:
            return _parse(file.read_bytes()), path
        except OSError:
            raise ContractError(f'The WSDL refers to a missing file: {location}') from None

    def _read(self, root, name):
        name_of = etree.QName(root)
        if name_of.namespace == WSDL20:
            raise ContractError('WSDL 2.0 is not supported; use the WSDL 1.1 document of the service')
        if root.tag == _tag(XS, 'schema'):
            self._schema(root, name)
            return
        if root.tag != _tag(WSDL, 'definitions'):
            raise ContractError('The document is not a WSDL: its root element must be definitions')
        self.definitions.append(root)
        for item in root.findall(_tag(WSDL, 'import')):
            location = item.get('location')
            if location:
                document, path = self._load(location, name)
                if not any(path == known for known in self.documents):
                    self.documents[path] = b''
                    self._read(document, path)
        for index, schema in enumerate(root.findall(f'{_tag(WSDL, "types")}/{_tag(XS, "schema")}')):
            # Serializing the element keeps the namespace prefixes declared around it.
            self._schema(etree.fromstring(etree.tostring(schema, with_tail=False)), f'{name}.{index}.xsd')

    def _all_schemas(self):
        """Embedded and referenced schemas with their target namespace, for sample messages."""
        found = [(schema, schema.get('targetNamespace') or '', name.rsplit('.', 2)[0]) for schema, name in self.schemas]
        seen = set()
        for schema, namespace, base in found:  # grows while referenced files are read
            for node in schema:
                location = node.get('schemaLocation')
                if not location or node.tag not in (_tag(XS, 'import'), _tag(XS, 'include'), _tag(XS, 'redefine')):
                    continue
                try:
                    document, path = self._load(location, base)
                except ValueError:
                    continue  # validation reports a missing schema
                space = document.get('targetNamespace') or ('' if node.tag == _tag(XS, 'import') else namespace)
                if (path, space) not in seen:
                    seen.add((path, space))
                    found.append((document, space, path))
        return [(schema, space) for schema, space, _ in found]

    def _schema(self, schema, name):
        self.schemas.append((schema, name))

    # Operations --------------------------------------------------------------
    def _collect(self):
        messages, port_types, bindings, services = {}, {}, {}, []
        for root in self.definitions:
            namespace = root.get('targetNamespace') or ''
            for kind, target in (('message', messages), ('portType', port_types), ('binding', bindings)):
                for item in root.findall(_tag(WSDL, kind)):
                    target[(namespace, item.get('name'))] = item
            services += root.findall(_tag(WSDL, 'service'))

        def message(reference, binding, style, operation, body_namespace):
            if reference is None:
                return None
            item = messages.get(_qname(reference, reference.get('message')))
            if item is None:
                raise ContractError(f'The WSDL does not define the message {reference.get("message")}')
            parts = item.findall(_tag(WSDL, 'part'))
            wanted = (binding.get('parts') or '').split() if binding is not None and binding.get('parts') is not None else None
            headers = {_qname(node, node.get('message'))[1] + ':' + (node.get('part') or '') for node in (binding.getparent() if binding is not None else ())
                       if isinstance(node.tag, str) and etree.QName(node).localname == 'header'}
            parts = [part for part in parts if (part.get('name') in wanted if wanted is not None
                                                else item.get('name') + ':' + str(part.get('name')) not in headers)]
            if style == 'rpc':
                return {'namespace': body_namespace, 'element': operation,
                        'parts': [{'name': part.get('name'), 'type': part.get('type') or part.get('element') or ''} for part in parts]}
            for part in parts:
                if part.get('element'):
                    space, local = _qname(part, part.get('element'))
                    return {'namespace': space, 'element': local}
            return {'namespace': '', 'element': None}

        self.operations = []
        for service in services:
            for port in service.findall(_tag(WSDL, 'port')):
                address = next((child for child in port if isinstance(child.tag, str) and etree.QName(child).namespace in BINDINGS), None)
                if address is None:
                    continue  # HTTP GET/POST ports have no SOAP messages
                binding = bindings.get(_qname(port, port.get('binding')))
                if binding is None:
                    raise ContractError(f'The WSDL does not define the binding {port.get("binding")}')
                soap = etree.QName(address).namespace
                details = binding.find(_tag(soap, 'binding'))
                port_type = port_types.get(_qname(binding, binding.get('type')))
                if port_type is None:
                    raise ContractError(f'The WSDL does not define the port type {binding.get("type")}')
                for item in binding.findall(_tag(WSDL, 'operation')):
                    name = item.get('name')
                    declared = [entry for entry in port_type.findall(_tag(WSDL, 'operation')) if entry.get('name') == name]
                    if not declared:
                        continue
                    action = item.find(_tag(soap, 'operation'))
                    style = (action.get('style') if action is not None else None) or (details.get('style') if details is not None else None) or 'document'
                    entry = {'service': service.get('name'), 'port': port.get('name'), 'endpoint': address.get('location') or '',
                             'soapVersion': BINDINGS[soap], 'name': name, 'style': style,
                             'soapAction': (action.get('soapAction') if action is not None else None) or '',
                             'documentation': ' '.join(''.join(declared[0].find(_tag(WSDL, 'documentation')).itertext()).split())[:500]
                             if declared[0].find(_tag(WSDL, 'documentation')) is not None else ''}
                    for side in ('input', 'output'):
                        body = item.find(f'{_tag(WSDL, side)}/{_tag(soap, "body")}')
                        entry[side] = message(declared[0].find(_tag(WSDL, side)), body, style,
                                              name if side == 'input' else name + 'Response', body.get('namespace') or '' if body is not None else '')
                    self.operations.append(entry)
        if not self.operations:
            raise ContractError('The WSDL has no SOAP service with operations')

    def select(self, *, service=None, operation=None, version=None):
        """The operation to call: SOAP 1.1 ports first unless a version is given."""
        found = [item for item in self.operations if (not service or item['service'] == service) and (not operation or item['name'] == operation)]
        if not found:
            names = ', '.join(sorted({item['name'] for item in self.operations}))
            raise ContractError(f'The WSDL has no operation {operation or ""}{" in service " + service if service else ""}. Available: {names}')
        if not operation and len({item['name'] for item in found}) > 1:
            return None
        return next((item for item in found if item['soapVersion'] == version), None) or min(found, key=lambda item: item['soapVersion'])

    def resolve(self, namespace, element, action=None):
        """The operation a received body element (or SOAP action) belongs to."""
        found = [item for item in self.operations if item['input'] and (item['input']['namespace'], item['input']['element'] or '') == (namespace or '', element or '')]
        if action:
            found = [item for item in found or self.operations if item['soapAction'] == action] or found
        return found[0] if found else None

    # Validation --------------------------------------------------------------
    def _schema_set(self):
        """Link the schemas of the WSDL by namespace so an import without a location resolves."""
        documents, spaces, queue = {}, {}, list(self.schemas)
        for schema, name in self.schemas:
            spaces.setdefault(schema.get('targetNamespace') or '', []).append(name)
        combined = {}
        for index, (space, names) in enumerate(spaces.items()):
            combined[space] = names[0] if len(names) == 1 else f'combined-{index}.xsd'
            if len(names) > 1:
                root = etree.Element(_tag(XS, 'schema'), nsmap={'xs': XS})
                if space:
                    root.set('targetNamespace', space)
                for name in names:
                    etree.SubElement(root, _tag(XS, 'include'), schemaLocation=BASE + urllib.parse.quote(name))
                documents[combined[space]] = etree.tostring(root)
        embedded = {id(schema) for schema, _ in self.schemas}
        seen = {name for _, name in self.schemas}
        while queue:
            original, name = queue.pop()
            schema = copy.deepcopy(original)
            for node in schema:
                if node.tag not in (_tag(XS, 'import'), _tag(XS, 'include'), _tag(XS, 'redefine')):
                    continue
                location, space = node.get('schemaLocation'), node.get('namespace') or ''
                if node.tag == _tag(XS, 'import') and space in combined:
                    node.set('schemaLocation', BASE + urllib.parse.quote(combined[space]))
                elif location:
                    document, path = self._load(location, name if id(original) not in embedded else name.rsplit('.', 2)[0])
                    node.set('schemaLocation', BASE + urllib.parse.quote(path))
                    if path not in seen:
                        seen.add(path)
                        queue.append((document, path))
                elif node.tag == _tag(XS, 'import') and space != 'http://www.w3.org/XML/1998/namespace':
                    raise ContractError(f'The WSDL imports the namespace {space} without its schema')
            documents[name] = etree.tostring(schema)
        root = etree.Element(_tag(XS, 'schema'), nsmap={'xs': XS})
        root.set('targetNamespace', 'urn:mina:wsdl-set')
        for space, name in combined.items():
            item = etree.SubElement(root, _tag(XS, 'import'), schemaLocation=BASE + urllib.parse.quote(name))
            if space:
                item.set('namespace', space)
        return documents, etree.tostring(root)

    def validator(self):
        with self._lock:
            if self._validator is None:
                if not self.schemas:
                    raise ContractError('The WSDL has no schemas to validate messages with')
                documents, root = self._schema_set()

                class Resolver(etree.Resolver):
                    def resolve(self, url, public_id, context):
                        name = urllib.parse.unquote(str(url or '')).removeprefix(BASE)
                        if name not in documents:
                            raise ContractError(f'The WSDL refers to a missing schema: {name}')
                        return self.resolve_string(documents[name], context, base_url=BASE + urllib.parse.quote(name))
                parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
                parser.resolvers.add(Resolver())
                try:
                    self._validator = etree.XMLSchema(etree.fromstring(root, parser, base_url=BASE + 'set.xsd'))
                except (etree.XMLSchemaParseError, etree.XMLSyntaxError) as error:
                    raise ContractError(f'The schemas of the WSDL are not valid: {error}') from None
            return self._validator

    def errors(self, envelope, side='input', operation=None):
        """Problems of one message against the contract; an empty list means it conforms."""
        try:
            root = _parse(envelope)
        except ValueError:
            return ['The message is not well-formed XML']
        space = etree.QName(root).namespace
        if etree.QName(root).localname != 'Envelope' or space not in ENVELOPES.values():
            return ['The message is not a SOAP envelope']
        body = root.find(_tag(space, 'Body'))
        children = [item for item in body if isinstance(item.tag, str)] if body is not None else []
        if side == 'output' and children and children[0].tag == _tag(space, 'Fault'):
            return []
        name = etree.QName(children[0]) if children else None
        candidates = [item for item in self.operations if operation is None or item['name'] == operation]
        expected = [item for item in candidates if item[side] and ((item[side]['namespace'], item[side]['element'] or '')
                    == ((name.namespace or '', name.localname) if name else ('', '')))]
        if not expected:
            wanted = sorted({item[side]['element'] or '(empty)' for item in candidates if item[side]})
            return [f'The SOAP Body contains {name.localname if name else "nothing"}, but the WSDL expects {" or ".join(wanted) or "nothing"}']
        if expected[0]['style'] == 'rpc' or not children:
            return []
        if len(children) > 1:
            return ['The SOAP Body must contain one element']
        validator = self.validator()
        document = etree.fromstring(etree.tostring(children[0], with_tail=False))
        with self._lock:  # an XMLSchema keeps its last errors
            if validator.validate(document):
                return []
            return [f'Line {item.line}: {item.message}' for item in list(validator.error_log)[:20]]

    # Sample messages ---------------------------------------------------------
    def _declaration(self, kind, namespace, local):
        for schema, space in self.library:
            if space == namespace:
                for node in schema.findall(_tag(XS, kind)):
                    if node.get('name') == local:
                        return node
        return None

    def qualified(self, namespace):
        return any(schema.get('elementFormDefault') == 'qualified' for schema, space in self.library if space == namespace)

    def _sample_text(self, node, space, local, depth=0):
        if space != XS:
            simple = self._declaration('simpleType', space, local)
            restriction = simple.find(_tag(XS, 'restriction')) if simple is not None else None
            if restriction is None or depth > 8:
                return '?'
            choice = restriction.find(_tag(XS, 'enumeration'))
            return choice.get('value') if choice is not None else self._sample_text(restriction, *_qname(restriction, restriction.get('base')), depth + 1)
        return {'boolean': 'true', 'date': '2026-01-01', 'dateTime': '2026-01-01T00:00:00Z', 'time': '00:00:00', 'decimal': '1.0', 'double': '1.0',
                'float': '1.0', 'base64Binary': 'AA==', 'hexBinary': '00', 'anyURI': 'https://example.com', 'duration': 'P1D',
                **dict.fromkeys(('int', 'integer', 'long', 'short', 'byte', 'positiveInteger', 'nonNegativeInteger', 'unsignedInt', 'unsignedLong', 'unsignedShort', 'unsignedByte'), '1')}.get(local, '?')

    def _fill(self, target, node, namespace, depth, budget):
        """Add sample content for a type, model group or extension to an element."""
        for child in node:
            local = etree.QName(child).localname if isinstance(child.tag, str) else ''
            if local in ('sequence', 'all', 'complexContent', 'simpleContent'):
                self._fill(target, child, namespace, depth, budget)
            elif local == 'choice':
                first = next((item for item in child if isinstance(item.tag, str) and etree.QName(item).localname != 'annotation'), None)
                if first is not None:
                    holder = etree.Element(_tag(XS, 'sequence'), nsmap=child.nsmap)
                    holder.append(copy.deepcopy(first))
                    self._fill(target, holder, namespace, depth, budget)
            elif local in ('extension', 'restriction'):
                space, base = _qname(child, child.get('base'))
                parent = self._declaration('complexType', space, base) if local == 'extension' else None
                if parent is not None and depth < 12:
                    self._fill(target, parent, space, depth + 1, budget)
                elif space == XS or parent is None and local == 'extension':
                    target.text = self._sample_text(child, space, base)
                self._fill(target, child, namespace, depth, budget)
            elif local == 'group' and child.get('ref') and depth < 12:
                space, name = _qname(child, child.get('ref'))
                group = self._declaration('group', space, name)
                if group is not None:
                    self._fill(target, group, space, depth + 1, budget)
            elif local == 'attribute' and child.get('use') == 'required' and child.get('name'):
                target.set(child.get('name'), child.get('fixed') or child.get('default') or self._sample_text(child, *_qname(child, child.get('type'))))
            elif local == 'element':
                self._element(target, child, namespace, depth + 1, budget)

    def _element(self, parent, node, namespace, depth, budget, top=False):
        budget[0] -= 1
        if budget[0] < 0 or depth > 12:
            return None
        if node.get('ref'):
            namespace, local = _qname(node, node.get('ref'))
            node = self._declaration('element', namespace, local)
            if node is None:
                return None
            qualified = True
        else:
            form = node.get('form')
            qualified = top or (form == 'qualified' if form else self.qualified(namespace))
        tag = _tag(namespace if qualified else '', node.get('name'))
        element = etree.Element(tag, nsmap={'ns': namespace} if namespace else None) if parent is None else etree.SubElement(parent, tag)
        if node.get('type'):
            space, local = _qname(node, node.get('type'))
            definition = self._declaration('complexType', space, local) if space != XS else None
            if definition is not None:
                self._fill(element, definition, space, depth, budget)
            else:
                element.text = node.get('fixed') or node.get('default') or self._sample_text(node, space, local)
        else:
            for child in node.findall(_tag(XS, 'complexType')):
                self._fill(element, child, namespace, depth, budget)
            simple = node.find(f'{_tag(XS, "simpleType")}/{_tag(XS, "restriction")}')
            if simple is not None:
                choice = simple.find(_tag(XS, 'enumeration'))
                element.text = choice.get('value') if choice is not None else self._sample_text(simple, *_qname(simple, simple.get('base')))
        return element

    def sample(self, entry, side='input'):
        """An example envelope for one operation."""
        space, message = ENVELOPES[entry['soapVersion']], entry[side]
        root = etree.Element(_tag(space, 'Envelope'), nsmap={'soap': space})
        body = etree.SubElement(root, _tag(space, 'Body'))
        if message and message['element']:
            if entry['style'] == 'rpc':
                call = etree.SubElement(body, _tag(message['namespace'], message['element']), nsmap={'ns': message['namespace']} if message['namespace'] else None)
                for part in message['parts']:
                    etree.SubElement(call, part['name']).text = '?'
            else:
                node = self._declaration('element', message['namespace'], message['element'])
                element = self._element(None, node, message['namespace'], 0, [500], top=True) if node is not None else None
                body.append(element if element is not None else etree.Element(_tag(message['namespace'], message['element'])))
        etree.indent(root)
        return etree.tostring(root, encoding='unicode')

    def describe(self):
        return {'operations': [{**{key: item[key] for key in ('service', 'port', 'endpoint', 'soapVersion', 'name', 'style', 'soapAction', 'documentation')},
                                'sampleRequest': self.sample(item), 'sampleResponse': self.sample(item, 'output') if item['output'] else ''}
                               for item in self.operations]}


@functools.lru_cache(maxsize=32)
def _cached(source, folder, stamp):
    return Contract(source, folder)


def contract(cfg):
    """The contract of an activity, or None when it has no WSDL."""
    text, source = cfg.get('wsdlContent'), str(cfg.get('wsdl') or '').strip()
    if not text and source.startswith('<'):
        text = source
    if text:
        return _cached(str(text), None, 0)
    if not source:
        return None
    path = Path(source).expanduser()
    try:
        return _cached(path.read_bytes(), str(path.resolve().parent), path.stat().st_mtime_ns)
    except OSError:
        raise ContractError(f'The WSDL file cannot be read: {path.name}') from None


# Outbound requests -----------------------------------------------------------

def wrap(value, version, target=None, qualified=True):
    """Put a message that is not an envelope into a SOAP Body."""
    space = ENVELOPES[version]
    root = etree.Element(_tag(space, 'Envelope'), nsmap={'soap': space})
    body = etree.SubElement(root, _tag(space, 'Body'))
    child = _parse(value)
    if target and target.get('namespace') and not etree.QName(child).namespace:
        name = _tag(target['namespace'], etree.QName(child).localname)
        if qualified:
            for node in child.iter(etree.Element):
                if not etree.QName(node).namespace:
                    node.tag = _tag(target['namespace'], etree.QName(node).localname)
        else:
            child.tag = name
    body.append(child)
    etree.cleanup_namespaces(root)
    return etree.tostring(root, encoding='unicode')


def is_envelope(value):
    from .http_messages import _soap_root
    root = _soap_root(value)
    return root is not None and root.tag.rsplit('}', 1)[-1] == 'Envelope'


def mtom_request(envelope, attachments, soap_headers):
    """(body, content type) of an MTOM or SOAP-with-attachments message."""
    if not isinstance(attachments, list):
        attachments = [attachments]
    if len(attachments) > 255:
        raise ValueError('A SOAP message can have up to 255 attachments')
    key = next(name for name in soap_headers if name.lower() == 'content-type')
    media = str(soap_headers[key])
    base = media.split(';', 1)[0].strip()
    text = xml_source_text(envelope) if isinstance(envelope, bytes) else str(envelope)
    text = re.sub(r'^\ufeff?\s*<\?xml[^>]*\?>', '', text, count=1)
    optimized = 'http://www.w3.org/2004/08/xop/include' in text
    boundary, start = 'mina-' + uuid.uuid4().hex, 'envelope-' + uuid.uuid4().hex + '@mina'
    def safe(value, label):
        value = str(value or '').strip()
        if any(ord(char) < 33 or ord(char) == 127 or char in '<>"' for char in value) or not value.isascii():
            raise ValueError(f'The attachment {label} contains characters that are not allowed')
        return value
    root_type = f'application/xop+xml; charset=UTF-8; type="{base}"' if optimized else f'{base}; charset=UTF-8'
    chunks = [f'--{boundary}\r\nContent-Type: {root_type}\r\nContent-Transfer-Encoding: binary\r\nContent-ID: <{start}>\r\n\r\n'.encode(), text.encode('utf-8')]
    for index, item in enumerate(attachments, 1):
        if not isinstance(item, dict):
            raise ValueError('Each attachment needs binaryContent and usually a contentId')
        content = item.get('binaryContent')
        try:
            content = bytes(content) if isinstance(content, (bytes, bytearray, memoryview)) else base64.b64decode(str(content or ''), validate=True)
        except ValueError:
            raise ValueError(f'The binaryContent of attachment {index} is not Base64') from None
        lines = [f'Content-Type: {safe(re.sub(r";.*", "", str(item.get("contentType") or "application/octet-stream")), "content type")}',
                 'Content-Transfer-Encoding: binary', f'Content-ID: <{safe(item.get("contentId") or f"attachment-{index}", "ID").removeprefix("cid:")}>']
        if item.get('fileName'):
            name = re.sub(r'[\x00-\x1f\x7f"\\]', '_', str(item['fileName']))
            lines.append(f'Content-Disposition: attachment; filename="{name}"' if name.isascii()
                         else "Content-Disposition: attachment; filename*=UTF-8''" + urllib.parse.quote(name, safe=''))
        chunks.append(('\r\n--' + boundary + '\r\n' + '\r\n'.join(lines) + '\r\n\r\n').encode())
        chunks.append(content)
    chunks.append(f'\r\n--{boundary}--\r\n'.encode())
    action = re.search(r';\s*action\s*=\s*("[^"]*")', media, re.I)
    content_type = (f'multipart/related; type="{"application/xop+xml" if optimized else base}"; start="<{start}>"; '
                    + (f'start-info="{base}"; ' if optimized else '') + f'boundary="{boundary}"' + (f'; action={action[1]}' if action else ''))
    return b''.join(chunks), content_type


def outbound(cfg, envelope, render_xml):
    """Build the HTTP request of a SOAP call; returns (request settings, contract or None, operation or None)."""
    from .http_messages import soap_request_headers, soap_version
    from .http_security import add_ws_security
    from .http_transport import HTTPFault, boolean
    try:
        validate = boolean(cfg.get('validateSoap'))
        needed = validate or cfg.get('wsdlContent') or not (cfg.get('url') or cfg.get('baseUrl') or cfg.get('resourceId'))
        try:
            service = contract(cfg)
        except ContractError:
            if needed:
                raise
            service = None  # the address and message are complete without the WSDL
        ready = isinstance(envelope, (str, bytes)) and is_envelope(envelope)
        version = str(cfg.get('soapVersion') or '') or (soap_version(envelope) if ready else None)
        if version not in (None, '1.1', '1.2'):
            raise ValueError('The SOAP version must be 1.1 or 1.2')
        try:
            entry = service.select(service=cfg.get('serviceName') or None, operation=cfg.get('operationName') or None, version=version) if service else None
        except ContractError:
            if needed:
                raise
            entry = None
        target = entry['input'] if entry else None
        if not isinstance(envelope, (str, bytes)):
            root = cfg.get('rootElement')
            if not root and target and target['element']:
                root = target['element']
                if isinstance(envelope, dict) and list(envelope) == [root]:
                    envelope = envelope[root]
            elif not root and isinstance(envelope, dict) and len(envelope) == 1 and isinstance(next(iter(envelope.values())), dict):
                root, envelope = next(iter(envelope.items()))
            envelope = render_xml(envelope, root or 'Request')
            ready = is_envelope(envelope)
        if not ready:
            try:
                envelope = wrap(envelope, version or (entry['soapVersion'] if entry else '1.1'), target,
                                service.qualified(target['namespace']) if entry and entry['style'] != 'rpc' else False)
            except ContractError:
                if validate:
                    raise ValueError('The SOAP message is not well-formed XML') from None
                # Text that is not XML is sent as it is; the service reports it.
        if validate:
            problems = service.errors(envelope, 'input', cfg.get('operationName') or None) if service else ['Select a WSDL to validate SOAP messages']
            if problems:
                raise HTTPFault('SOAP request validation failed: ' + '; '.join(problems[:5]), 'REST_VALIDATION' if service else 'HTTP_CONFIGURATION', 400)
        envelope = add_ws_security(cfg, envelope)
        action = cfg.get('soapAction')
        headers = soap_request_headers(envelope, cfg.get('headers'), cfg.get('contentType'), action if action not in (None, '') else entry['soapAction'] or None if entry else action)
        request = {**cfg, 'method': 'POST', 'body': envelope, 'bodyType': 'text', 'headers': headers}
        if cfg.get('attachments'):
            body, media = mtom_request(envelope, cfg['attachments'], headers)
            request.update(body=body, bodyType='bytes', contentType=None,
                           headers={**{key: value for key, value in headers.items() if key.lower() != 'content-type'}, 'Content-Type': media})
        if entry and entry['endpoint'] and not cfg.get('url') and not cfg.get('resourceId') and not cfg.get('baseUrl'):
            request['url'] = entry['endpoint']
    except HTTPFault:
        raise
    except ValueError as error:
        raise HTTPFault(str(error), 'HTTP_CONFIGURATION', 400) from None
    return request, service if validate else None, entry


# Inbound messages ------------------------------------------------------------

def inbound(cfg, envelope, headers):
    """Name the called operation and, when asked, check the message against the WSDL."""
    from .http_messages import soap_operation
    from .http_transport import HTTPFault, boolean
    validate = boolean(cfg.get('validateSoap'))
    operation = soap_operation(envelope, headers)
    try:
        service = contract(cfg)
    except ValueError as error:
        if not validate:
            return operation
        raise HTTPFault(str(error), 'HTTP_CONFIGURATION', 500) from None
    if service is None:
        if validate:
            raise HTTPFault('Select a WSDL to validate SOAP messages', 'HTTP_CONFIGURATION', 500)
        return operation
    if validate:
        try:
            problems = service.errors(envelope, 'input', cfg.get('operationName') or None)
        except ContractError as error:
            raise HTTPFault(str(error), 'HTTP_CONFIGURATION', 500) from None
        if problems:
            raise HTTPFault('The message does not conform to the WSDL: ' + '; '.join(problems[:5]), 'REST_VALIDATION', 400)
    from .http_messages import _soap_root
    root = _soap_root(envelope)
    body = root.find(root.tag.replace('}Envelope', '}Body')) if root is not None else None
    first = body[0].tag if body is not None and len(body) else ''
    space, _, local = first[1:].partition('}') if first.startswith('{') else ('', '', first)
    action = str(headers.get('soapaction') or '').strip().strip('"') or None
    entry = service.resolve(space, local, action or (operation if not first else None))
    return entry['name'] if entry else operation


def check_reply(cfg, envelope):
    """Problems of a SOAP Service reply; validation must be on."""
    service = contract(cfg)
    return service.errors(envelope, 'output', cfg.get('operationName') or None) if service else []
