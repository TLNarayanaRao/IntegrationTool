"""Check a schema in the Schema Studio, and a document against it. Works offline, with project files only."""
import json
import posixpath
import re

from lxml import etree

LIMIT = 8 * 1024 ** 2
SHOWN = 100
_LINKS = re.compile(r'<(?:[\w.-]+:)?(?:import|include|redefine|override)\b')


def _readable(message):
    message = re.sub(r'\{http://www\.w3\.org/2001/XMLSchema\}', 'xs:', message)
    message = re.sub(r"^Element 'xs:\w+'(?:, attribute '\w+')?: ", '', message)
    return re.sub(r"\{([^}']*)\}", '', message).strip()


def _problem(message, line=None):
    return {'message': message, **({'line': line} if line else {})}


def _log(error):
    found = [_problem(_readable(entry.message), entry.line) for entry in (getattr(error, 'error_log', None) or [])]
    # libxml2 closes with a summary that repeats the first entry without its reason.
    unique = [item for index, item in enumerate(found) if item not in found[:index]]
    return unique[:SHOWN] or [_problem(_readable(str(error)))]


def _parser():
    return etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True, huge_tree=False)


def _compile_xsd(content, path, documents):
    from .data_formats import DataFormats
    from .xsd_catalog import SELECTION, XS, SchemaGraph
    root = etree.fromstring(DataFormats.safe_xml(content), _parser())
    if root.tag != XS + 'schema':
        raise ValueError('The document must start with xs:schema in the XML Schema namespace')
    if not _LINKS.search(content):
        return etree.XMLSchema(root)
    graph = SchemaGraph(content, path or '__inline__.xsd', [item for item in documents if item[0].lower().endswith('.xsd')], DataFormats.safe_xml)
    # Check every declaration here, not only the default structure.
    graph.root.attrib.pop(SELECTION + 'element', None)
    return graph.compile()


def _check_xsd(content, path, documents, instance):
    from .data_formats import DataFormats
    try:
        schema = _compile_xsd(content, path, documents)
    except (etree.XMLSyntaxError, etree.XMLSchemaParseError) as error:
        return _log(error), None
    except (ValueError, etree.Error) as error:
        return [_problem(str(error))], None
    if instance is None:
        return [], None
    try:
        document = etree.fromstring(DataFormats.safe_xml(instance), _parser())
    except etree.XMLSyntaxError as error:
        return [], _log(error)
    except ValueError as error:
        return [], [_problem(str(error))]
    if schema.validate(document):
        return [], []
    return [], [_problem(re.sub(r"\{([^}']*)\}", '', entry.message), entry.line) for entry in list(schema.error_log)[:SHOWN]]


def _load_json(text):
    try:
        return json.loads(text.removeprefix('\ufeff')), []
    except json.JSONDecodeError as error:
        return None, [_problem(f'{error.msg} (column {error.colno})', error.lineno)]


def _pointer(path):
    return '/'.join(str(item) for item in path) or 'the document'


def _check_json(content, path, documents, instance):
    from jsonschema.exceptions import SchemaError
    from jsonschema.validators import validator_for
    from .schema_validation import project_json_schema_catalog, schema_errors
    schema, problems = _load_json(content)
    if problems:
        return problems, None
    if not isinstance(schema, (dict, bool)):
        return [_problem('A JSON Schema must be an object')], None
    kind = validator_for(schema)
    found = sorted(kind(kind.META_SCHEMA).iter_errors(schema), key=lambda error: [str(item) for item in error.absolute_path])
    if found:
        return [_problem(f'{_pointer(error.absolute_path)}: {error.message}') for error in found[:SHOWN]], None
    if instance is None:
        return [], None
    value, problems = _load_json(instance)
    if problems:
        return [], problems
    try:
        schema, registry = project_json_schema_catalog(schema, path, [item for item in documents if item[0].lower().endswith(('.json', '.schema'))])
        return [], [_problem(message) for message in schema_errors(value, schema, registry)]
    except (ValueError, SchemaError) as error:
        return [], [_problem(f'{error}. Check the references in this schema.')]


def check_schema(content, name='', documents=(), instance=None):
    """Return the problems of a schema, and of a document when one is given."""
    if len(content.encode()) + sum(len(text.encode()) for _, text in documents) > 4 * LIMIT or len(content.encode()) > LIMIT:
        raise ValueError('Schemas are limited to 8 MiB, and 32 MiB with the files they use')
    path = posixpath.normpath(name.replace('\\', '/').lstrip('/')) if name else ''
    check = _check_xsd if content.lstrip('\ufeff \t\r\n').startswith('<') else _check_json
    problems, document = check(content, path, [(str(key).replace('\\', '/').lstrip('/'), text) for key, text in documents], instance)
    return {'valid': not problems, 'problems': problems, 'documentValid': None if document is None else not document, 'documentProblems': document or []}
