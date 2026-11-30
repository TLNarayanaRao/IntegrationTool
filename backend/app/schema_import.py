"""Turn standalone schema and sample files into reusable project contracts."""

from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import PurePosixPath
import re

from lxml import etree


XSD = 'http://www.w3.org/2001/XMLSchema'
XSD_TAG = f'{{{XSD}}}'
MAX_SAMPLE_BYTES = 8 * 1024 * 1024


def _json_shape(values):
    kinds = defaultdict(list)
    for value in values:
        kind = ('null' if value is None else 'boolean' if isinstance(value, bool) else
                'object' if isinstance(value, dict) else 'array' if isinstance(value, list) else
                'integer' if isinstance(value, int) else 'number' if isinstance(value, float) else 'string')
        kinds[kind].append(value)
    if 'number' in kinds and 'integer' in kinds:
        kinds['number'].extend(kinds.pop('integer'))
    variants = []
    for kind, items in kinds.items():
        shape = {'type': kind}
        if kind == 'object':
            fields = defaultdict(list)
            for item in items:
                for name, value in item.items():
                    fields[name].append(value)
            shape['properties'] = {name: _json_shape(samples) for name, samples in fields.items()}
            required = [name for name, samples in fields.items() if len(samples) == len(items)]
            if required:
                shape['required'] = required
        elif kind == 'array':
            shape['items'] = _json_shape([value for item in items for value in item])
        variants.append(shape)
    return variants[0] if len(variants) == 1 else {'anyOf': variants} if variants else {}


def _xml_example_schema(root):
    namespace = etree.QName(root).namespace
    for node in root.iter(etree.Element):
        if etree.QName(node).namespace not in (None, namespace) or any(etree.QName(name).namespace for name in node.attrib):
            raise ValueError('This XML sample uses multiple namespaces or qualified attributes. Import its XSD documents to preserve those declarations.')

    doc = etree.Element(XSD_TAG + 'schema', nsmap={'xs': XSD})
    if namespace:
        doc.set('targetNamespace', namespace)

    def add(parent, kind, **attrs):
        return etree.SubElement(parent, XSD_TAG + kind, **attrs)

    def element(parent, nodes, counts=None, choice=False):
        name = etree.QName(nodes[0])
        attrs = {'name': name.localname}
        if counts is not None:
            if name.namespace:
                attrs['form'] = 'qualified'
            if not choice:
                if min(counts) == 0:
                    attrs['minOccurs'] = '0'
                if max(counts) > 1:
                    attrs['maxOccurs'] = 'unbounded'
        declaration = add(parent, 'element', **attrs)
        child_lists = [[child for child in node if isinstance(child.tag, str)] for node in nodes]
        children = defaultdict(list)
        for group in child_lists:
            for child in group:
                children[child.tag].append(child)
        attributes = Counter(key for node in nodes for key in node.attrib)
        if not children and not attributes:
            declaration.set('type', 'xs:string')
            return
        mixed = bool(children) and any((node.text or '').strip() or any((child.tail or '').strip() for child in node) for node in nodes)
        complex_type = add(declaration, 'complexType', **({'mixed': 'true'} if mixed else {}))
        if children:
            order = {key: index for index, key in enumerate(children)}
            orders = [[order[child.tag] for child in group] for group in child_lists]
            unordered = any(path != sorted(path) for path in orders)
            names = [etree.QName(key).localname for key in children]
            if len(names) != len(set(names)):
                raise ValueError('Import an XSD for XML with same-named siblings in different namespaces.')
            group = add(complex_type, 'choice', minOccurs='0', maxOccurs='unbounded') if unordered else add(complex_type, 'sequence')
            totals = [Counter(child.tag for child in row) for row in child_lists]
            for key, subset in children.items():
                element(group, subset, [counts_by_tag[key] for counts_by_tag in totals], unordered)
        else:
            complex_type = add(add(complex_type, 'simpleContent'), 'extension', base='xs:string')
        for key, count in attributes.items():
            add(complex_type, 'attribute', name=key, type='xs:string', use='required' if count == len(nodes) else 'optional')

    element(doc, [root])
    etree.XMLSchema(doc)
    return etree.tostring(doc, encoding='UTF-8', xml_declaration=True, pretty_print=True).decode()


def _is_json_schema(value, filename):
    if filename.lower().endswith(('.schema.json', '.schema')):
        return True
    if not isinstance(value, dict):
        return False
    if value.keys() & {'$schema', '$ref', '$defs', 'anyOf', 'oneOf', 'allOf', 'patternProperties', 'prefixItems'}:
        return True
    properties = value.get('properties')
    if isinstance(properties, dict) and all(isinstance(child, (dict, bool)) for child in properties.values()):
        return True
    if isinstance(value.get('items'), (dict, bool)) and value.get('type') == 'array':
        return True
    types = value.get('type')
    if not isinstance(types, list):
        types = [types]
    primitives = ('object', 'array', 'string', 'integer', 'number', 'boolean', 'null')
    return bool(types) and all(kind in primitives for kind in types) and value.keys() <= {
        'type', 'title', 'description', '$id', 'default', 'enum', 'const', 'required',
    }


def import_schema_document(data, filename, mode='auto', *, retain_document=False):
    if len(data) > MAX_SAMPLE_BYTES:
        raise ValueError('Schema and sample files are limited to 8 MiB')
    filename = PurePosixPath(filename.replace('\\', '/')).name
    path = PurePosixPath(filename)
    stem = re.sub(r'\s+', '-', path.stem.strip()) or 'schema'
    suffix = path.suffix.lower()
    if mode not in ('auto', 'sample', 'schema'):
        raise ValueError('Unknown schema import mode')
    source_path = None
    retained_sample = False

    if suffix == '.xml':
        if re.search(br'<!\s*(DOCTYPE|ENTITY)\b', data.replace(b'\0', b''), re.I):
            raise ValueError('XML DTDs and entity declarations are disabled')
        root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True))
        if root.getroottree().docinfo.doctype:
            raise ValueError('XML DTDs and entity declarations are disabled')
        if mode == 'schema' and root.tag != XSD_TAG + 'schema':
            raise ValueError('An XML schema must have an xs:schema root element')
        name = f'{stem}.xsd'
        if retain_document and mode == 'auto' and root.tag != XSD_TAG + 'schema':
            name, content = f'{stem}.xml', etree.tostring(root, encoding='unicode')
            retained_sample = True
        else:
            content = (etree.tostring(root, encoding='unicode') if root.tag == XSD_TAG + 'schema' and mode != 'sample'
                       else _xml_example_schema(root))
    else:
        content = data.decode('utf-8-sig')
        def unique_keys(items):
            result = {}
            for key, item in items:
                if key in result:
                    raise ValueError(f'Duplicate JSON key: {key}')
                result[key] = item
            return result

        def invalid_constant(value):
            raise ValueError(f'Invalid JSON numeric constant: {value}')

        value = json.loads(content, object_pairs_hook=unique_keys, parse_constant=invalid_constant)
        recognized_avro = isinstance(value, dict) and value.get('type') in ('record', 'error') and isinstance(value.get('fields'), list)
        if suffix == '.avsc' or mode == 'auto' and recognized_avro:
            from fastavro import parse_schema
            if not isinstance(value, (dict, list, str)):
                raise ValueError('An Avro schema must be an object, union array, or primitive name')
            parse_schema(value)
            name = f'{stem}.avsc'
        else:
            json_schema = mode == 'schema' or mode == 'auto' and _is_json_schema(value, filename)
            if json_schema:
                from jsonschema.validators import validator_for
                validator_for(value).check_schema(value)
                name = f'{stem}{suffix}'
                source_path = filename
            elif retain_document and mode == 'auto':
                name, source_path = f'{stem}{suffix}', filename
                retained_sample = True
            else:
                value = {'$schema': 'https://json-schema.org/draft/2020-12/schema', **_json_shape([value])}
                name = f'{stem}.schema.json'
                content = json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)
    digest = sha256(filename.encode() + b'\0' + content.encode()).hexdigest()[:24]
    asset = {'id': f'schema-{digest}', 'name': name, 'source_path': source_path or name, 'content': content}
    if retained_sample:
        asset['sample'] = True
    return asset


DOCUMENT_CONTRACT_ATTRIBUTE = '{urn:mina:schema-selection}document-contract'


def activity_schema_document(content, filename, output, *, sample=False):
    """Compile a document selection into a contract without replacing the asset."""
    if content.removeprefix('\ufeff').lstrip().startswith('<'):
        from .data_formats import DataFormats

        contract = import_schema_document(DataFormats.safe_xml(content), 'document.xml', 'sample' if sample else 'auto')['content']
        root = etree.fromstring(contract.encode())
    else:
        from jsonschema.validators import validator_for
        asset = import_schema_document(content.encode(), filename, 'sample' if sample else 'auto')
        if asset['name'].endswith('.avsc'):
            raise ValueError('Select this Avro schema in an Avro activity')
        schema = json.loads(asset['content'])
        if output == 'native':
            if asset['content'] == content:
                return content
            return json.dumps({**schema, 'x-mina-document-contract': True}, ensure_ascii=False)
        validator_for(schema).check_schema(schema)
        root = _json_contract_xsd(schema)
    root.set(DOCUMENT_CONTRACT_ATTRIBUTE, 'true')
    return etree.tostring(root, encoding='unicode')


def _json_contract_xsd(schema):
    doc = etree.Element(XSD_TAG + 'schema', nsmap={'xs': XSD})
    primitives = {'string': 'string', 'integer': 'integer', 'number': 'double', 'boolean': 'boolean', 'null': 'string'}

    def element(parent, name, shape, optional=False, active=()):
        if not isinstance(shape, dict):
            raise ValueError('Use an XSD for unrestricted or prohibited JSON Schema values')
        ref = shape.get('$ref')
        if ref:
            if not ref.startswith('#/') or ref in active:
                raise ValueError('Use an XSD for recursive or external JSON Schema references')
            target = schema
            for key in ref[2:].split('/'):
                target = target[key.replace('~1', '/').replace('~0', '~')]
            return element(parent, name, target, optional, (*active, ref))
        if any(key in shape for key in ('oneOf', 'allOf', 'not', 'if', 'prefixItems', 'patternProperties')):
            raise ValueError('Use an XSD for conditional, tuple, or pattern-based JSON Schema structures')
        kind = shape.get('type', 'object' if 'properties' in shape else None)
        nullable = kind == 'null'
        if 'anyOf' in shape:
            choices = [choice for choice in shape['anyOf'] if choice != {'type': 'null'}]
            if len(choices) != 1 or not isinstance(choices[0], dict) or len(choices) == len(shape['anyOf']):
                raise ValueError('Use an XSD for JSON Schema unions with multiple concrete types')
            shape, nullable = choices[0], True
            kind = shape.get('type')
        if isinstance(kind, list):
            nullable = 'null' in kind
            choices = [choice for choice in kind if choice != 'null']
            if len(choices) != 1:
                raise ValueError('Use an XSD for JSON Schema unions with multiple concrete types')
            kind = choices[0]
        attrs = {'name': name}
        if nullable:
            attrs['nillable'] = 'true'
        if optional:
            attrs['minOccurs'] = '0'
        if kind in primitives:
            etree.SubElement(parent, XSD_TAG + 'element', type='xs:' + primitives[kind], **attrs)
            return
        if kind not in ('object', 'array', None):
            raise ValueError(f'Unsupported JSON Schema type: {kind}')
        node = etree.SubElement(parent, XSD_TAG + 'element', **attrs)
        if kind is None:
            return
        sequence = etree.SubElement(etree.SubElement(node, XSD_TAG + 'complexType'), XSD_TAG + 'sequence')
        if kind == 'array':
            element(sequence, 'item', shape.get('items', {}), active=active)
            sequence[-1].set('minOccurs', str(shape.get('minItems', 0)))
            sequence[-1].set('maxOccurs', str(shape.get('maxItems', 'unbounded')))
        else:
            for key, child in shape.get('properties', {}).items():
                element(sequence, key, child, key not in shape.get('required', ()), active)

    element(doc, 'root', schema)
    etree.XMLSchema(doc)
    return doc
