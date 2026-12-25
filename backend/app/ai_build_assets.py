"""Resolve explicitly supplied design assets and compile reviewed mapping rules."""
from __future__ import annotations

import ast
import base64
from collections import OrderedDict
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path, PurePosixPath
import re
from threading import Lock
from xml.etree.ElementTree import ParseError as ElementTreeParseError
from zipfile import BadZipFile, ZipFile

from lxml import etree
from jsonschema.exceptions import SchemaError

from .ai_activity_catalog import SOURCE_OUTPUTS, publication_operation
from .ai_builder import QUEUE_RECEIVERS
from .ai_delivery import worksheet_plan
from .ai_publication_route import worksheet_destinations
from .ai_repeating_mappings import collection, compatible, compile_workbook_mappings, preserve_choice_order
from .ai_workbook_rules import (lookup_instruction, lookup_sheet_name, number_literal, pipeline_expression, read_lookup_sheet,
                                recalculate_expression, repeating_rule, transformation_pipeline, workbook_expression)
from .data_formats import DataFormats
from .faults import MinaFault
from .mapper import local_schema_target, rewrite_references, validate_mapping_rules
from .mapper_assistant import fields, plan
from .schema_import import XSD_TAG, import_schema_document
from .xsd_catalog import SELECTION, SchemaGraph, asset_path
from .xsd_openapi import XsdProjection
from .ai_rule_fields import MAX_FIELDS, RuleFieldError, choose, review, unique


MAX_ASSET = 2 * 1024 * 1024
MAPPING_TASK_ID = 'ai-contract-mapping'
EXTENSIONS = {'.xsd', '.xml', '.json', '.schema', '.xlsx'}
XML_ENCODING = re.compile(rb'''\s*<\?xml[^>]*?\bencoding\s*=\s*["']([^"']*)["']''')
INFORMAL_RULE_HEADERS = ('rule', 'rules', 'mappingrule', 'mappingrules', 'transformationrules', 'transformationlogic',
                         'transformrule', 'mappinglogic', 'logic', 'conversion', 'conversionrule')
# Mapping worksheets allow 5,000 rules. Formatted blank rows below them are
# skipped, up to this many physical rows per worksheet.
MAX_SHEET_ROWS = 100_000
REFERENCE = re.compile(r'''["'`]([^"'`\r\n]+?\.(?:xsd|xml|json|schema|xlsx))["'`]|(?<![\w./\\:-])([^\s"'`(),;]+?\.(?:xsd|xml|json|schema|xlsx))(?=$|[\s),;.])''', re.IGNORECASE)


def _key(path):
    return PurePosixPath(str(path).replace('\\', '/')).name.casefold()


def references(text):
    result = []
    for match in REFERENCE.finditer(text):
        name = match.group(1) or match.group(2)
        prefix = text[max(0, match.start()-45):match.start()]
        design_label = re.search(r'\b(?:schema|contract|sample|example|document)(?:\s+(?:file|path))?(?:\s+(?:is|at|from))?\s*[:=]?\s*$', prefix, re.I)
        if name.lower().endswith(('.json', '.xml')) and not name.lower().endswith('.schema.json') and not design_label:
            continue
        result.append((name, match.start()))
    return result


def _load_asset(name, project_root):
    relative = PurePosixPath(name.replace('\\', '/'))
    if not project_root or relative.is_absolute() or ':' in name or '..' in relative.parts:
        raise ValueError(f'Attach {relative.name} in AI Build or use a path relative to the saved MINA project.')
    root = Path(project_root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f'Could not find {relative.name} in the saved project. Attach it in AI Build.')
    with path.open('rb') as stream:
        content = stream.read(MAX_ASSET + 1)
    if len(content) > MAX_ASSET:
        raise ValueError(f'{relative.name} exceeds the 2 MiB design asset limit.')
    return content


def _schema_document(name, content):
    try:
        text = content.decode('utf-8-sig')
    except UnicodeError as exc:
        raise ValueError(f'{name} must be a UTF-8 schema document.') from exc
    identifier = 'ai-schema-' + sha256(name.encode() + b'\0' + content).hexdigest()[:20]
    return {'id': identifier, 'name': PurePosixPath(name.replace('\\', '/')).name,
            'source_path': name, 'package_path': 'AI-Build', 'content': text}


def _design_contract(name, content, *, sample=False):
    if name.lower().endswith('.xsd'):
        return _schema_document(name, content), False
    mode = 'sample' if sample or name.lower().endswith('.sample.json') else 'auto'
    try:
        inferred = import_schema_document(content, name, mode)
    except json.JSONDecodeError as error:
        raise ValueError(f'{name} is invalid JSON at line {error.lineno}, column {error.colno}.') from error
    except (ValueError, etree.Error, RecursionError, SchemaError) as error:
        raise ValueError(f'{name}: {getattr(error, "message", str(error))}') from error
    if inferred['name'].endswith('.avsc'):
        raise ValueError(f'{name}: choose a JSON or XML sample or schema for AI Build mapping.')
    document = inferred['content'].encode('utf-8')
    if name.lower().endswith('.xml'):
        path = name + '.xsd'
        is_sample = etree.fromstring(content, etree.XMLParser(resolve_entities=False, no_network=True)).tag != XSD_TAG + 'schema'
    else:
        is_sample = document != content.decode('utf-8-sig').encode('utf-8')
        path = name + '.schema.json' if is_sample else name
    return _schema_document(path, document), is_sample


def _uploaded_assets(uploads):
    files, paths = {}, {}
    for item in uploads:
        key = _key(item.name)
        if key in files or Path(key).suffix not in EXTENSIONS:
            raise ValueError('Attach distinct JSON, XML, XSD, JSON Schema or XLSX filenames.')
        content = base64.b64decode(item.content, validate=True)
        if len(content) > MAX_ASSET:
            raise ValueError(f'{key} exceeds the 2 MiB design asset limit.')
        files[key], paths[key] = content, item.name
    return files, paths


def _xsd_catalog(schemas, workspace_schemas):
    catalog = {}
    for item in schemas:
        if item['source_path'].lower().endswith('.xsd'):
            try:
                catalog[asset_path(item['source_path'])] = item
            except ValueError:
                # An upload named outside the project (../x.xsd) cannot be an
                # import target. Its own analysis reports the path error.
                continue
    for item in workspace_schemas:
        path = item.source_path or item.name
        if not path.lower().endswith('.xsd') or len(item.content.encode()) > MAX_ASSET:
            continue
        try:
            key = asset_path(path)
        except ValueError:
            continue
        if key not in catalog:
            catalog[key] = _schema_document(key, item.content.encode())
    return catalog


def _xsd_roots(asset, catalog):
    bundle = tuple((item['source_path'], item['content']) for item in catalog.values())
    try:
        graph = SchemaGraph(asset['content'], asset['source_path'], bundle, DataFormats.safe_xml)
        graph.compile()
        projection = XsdProjection(graph.root, graph, max_depth=64)
    except (MinaFault, etree.Error, ValueError) as exc:
        raise ValueError(f'{asset["name"]} is not a valid XSD or has unavailable imports: {exc}') from exc
    roots = {}
    for node in projection.roots:
        namespace = projection.scopes[node.getroottree().getroot()] or ''
        name = node.get('name')
        roots.setdefault(f'{{{namespace}}}{name}', (name, namespace, node))
    return graph, projection, roots


def _contract(asset, root_name, catalog):
    text, path = asset['content'], asset['source_path']
    if not path.lower().endswith('.xsd'):
        try:
            shape = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f'{asset["name"]} is invalid JSON at line {exc.lineno}, column {exc.colno}.') from exc
        if not isinstance(shape, dict):
            raise ValueError(f'{asset["name"]} must describe a JSON document with a declared structure.')
        pending = [shape]
        while pending:
            node = pending.pop()
            if isinstance(node, dict):
                if any(not isinstance(node[key], str) or not node[key].startswith('#')
                       for key in ('$ref', '$dynamicRef', '$recursiveRef') if key in node):
                    raise ValueError(f'{asset["name"]} must use local JSON Schema references.')
                pending.extend(node.values())
            elif isinstance(node, list):
                pending.extend(node)
        return shape, '', '', 'json', set()
    graph, projection, roots = _xsd_roots(asset, catalog)
    matches = [key for key, (name, _, _) in roots.items() if not root_name or root_name in (key, name)]
    if len(matches) != 1:
        if root_name and not matches:
            raise ValueError(f'{asset["name"]} has no global root named {root_name}.')
        raise ValueError(f'{asset["name"]} has multiple or no matching global roots. Select the root to use.')
    qualified = matches[0]
    name, namespace, node = roots[qualified]
    shape, _ = projection.element(node, global_element=True, example=False)
    if projection.expansion_limited:
        raise ValueError(f'{asset["name"]}: the selected XSD root exceeds the mapping analysis limit. Select a smaller root or split the contract.')
    pending = [shape]
    while pending:
        field = pending.pop()
        if 'x-mina-textSchema' in field:
            field['properties']['#text'] = field['x-mina-textSchema']
        pending.extend(field.get('properties', {}).values())
        if 'items' in field:
            pending.append(field['items'])
    document = etree.fromstring(DataFormats.safe_xml(text), etree.XMLParser(resolve_entities=False, no_network=True))
    document.set(SELECTION + 'structure', 'element|' + qualified)
    document.set(SELECTION + 'element', qualified)
    return ({'type': 'object', 'properties': {name: shape}, 'required': [name]},
            etree.tostring(document, encoding='unicode'), qualified if namespace else name, 'xml', set(graph.documents))


RULE_SHEETS = {'filters': 'Filters', 'validations': 'Validations'}


def _closed_path_missing(schema, parts):
    if not parts or not isinstance(schema, dict) or any(key in schema for key in (
            '$ref', '$dynamicRef', '$recursiveRef', 'anyOf', 'oneOf', 'allOf', 'if')):
        return False
    if schema.get('type') == 'array':
        if parts[0].isdigit():
            parts = parts[1:]
        return _closed_path_missing(schema.get('items'), parts)
    properties = schema.get('properties') or {}
    if '.'.join(parts) in properties:
        return False
    if parts[0] in properties:
        return _closed_path_missing(properties[parts[0]], parts[1:])
    return schema.get('additionalProperties') is False and not schema.get('patternProperties')


_RULE_PATHS = OrderedDict()
_RULE_PATHS_LOCK = Lock()


def _rule_paths(source_shape, structures):
    """Field paths of a source schema, shared by every rule checked against it.

    Each inferred rule used to walk the whole schema again (250 rules on a
    4,000-field schema took about 11 s). The cache is keyed by the schema
    content, so a changed or different schema is never served stale paths.
    """
    try:
        key = (json.dumps(source_shape, sort_keys=True, default=str), structures)
    except (TypeError, ValueError, RecursionError):
        return {item['path'] for item in fields(source_shape, include_structures=structures)}
    with _RULE_PATHS_LOCK:
        paths = _RULE_PATHS.get(key)
        if paths is not None:
            _RULE_PATHS.move_to_end(key)
            return paths
    paths = frozenset(item['path'] for item in fields(source_shape, include_structures=structures))
    with _RULE_PATHS_LOCK:
        _RULE_PATHS[key] = paths
        while len(_RULE_PATHS) > 8:
            _RULE_PATHS.popitem(last=False)
    return paths


def rule_field_choices(source_shape):
    """The schema fields a rule can read, for the dialog's field picker."""
    return sorted(_rule_paths(source_shape, False))[:MAX_FIELDS]


def _field_words(value):
    return re.findall(r'[a-z]+|\d+', re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', value).casefold())


def _qualified_matches(path, paths):
    """Match "status" to order_status or orderStatus, preferring the name qualified by its parent record."""
    wanted = _field_words(path)
    if not wanted:
        return []
    matches, qualified = [], []
    for key in paths:
        *parents, leaf = key.split('.')
        words = _field_words(leaf)
        if len(words) > len(wanted) and words[-len(wanted):] == wanted:
            matches.append(key)
            if parents and words[:-len(wanted)] == _field_words(parents[-1]):
                qualified.append(key)
    return sorted(qualified or matches)


def _check_rule_fields(condition, source_shape, location, *, infer=False, structures=False):
    paths = None


    def check_request(reference):
        nonlocal paths
        prefix = '${input.request.'
        if reference.startswith(prefix):
            path = reference[len(prefix):-1]
            if infer and path not in (source_shape.get('properties') or {}) and not any(part.isdigit() for part in path.split('.')):
                if paths is None:
                    paths = _rule_paths(source_shape, structures)
                if path in paths:
                    return reference
                matches = sorted(key for key in paths if key.endswith('.' + path))
                if not matches:
                    # Match natural field labels to camelCase, snake_case and hyphenated names.
                    def normalized(value):
                        return re.sub(r'[_-]', '', value.casefold())
                    suffix = normalized(path)
                    matches = sorted(key for key in paths if normalized(key) == suffix or normalized(key).endswith('.' + suffix))
                if not matches:
                    matches = _qualified_matches(path, paths)
                if len(matches) > 1:
                    raise RuleFieldError(f'{location}: ambiguous field {path}. Use a full path such as {matches[0]} or {matches[1]}.',
                                         path, matches, _rule_paths(source_shape, False))
                if matches:
                    return prefix + matches[0] + '}'
            if _closed_path_missing(source_shape, path.split('.')):
                raise RuleFieldError(f'{location}: request field {path} is not in the source schema.', path, (), _rule_paths(source_shape, False))
        return reference

    if source_shape:
        return rewrite_references(condition, check_request)
    return condition


def _read_rule_sheet(sheet, source_shape):
    if (sheet.max_row or 0) > MAX_SHEET_ROWS or (sheet.max_column or 0) > 64:
        raise ValueError(f'{sheet.title} supports up to 250 rules and 64 columns.')
    rows = sheet.iter_rows(max_row=MAX_SHEET_ROWS + 1, max_col=64)
    count = 0
    titles = [str(cell.value or '').strip().casefold() for cell in next(rows, ())]
    condition_names = ('condition', 'reject when', 'filter when', 'fail when')
    conditions = [index for index, title in enumerate(titles) if title in condition_names]
    messages = [index for index, title in enumerate(titles) if title in ('message', 'reason')]
    if len(conditions) != 1 or len(messages) > 1:
        raise ValueError(f'{sheet.title} needs one Condition column and may include one Message column.')
    for index, row in enumerate(rows, 2):
        condition, message = row[conditions[0]], row[messages[0]] if messages else None
        if index > MAX_SHEET_ROWS:
            raise ValueError(f'{sheet.title} supports up to 250 rules.')
        if condition.value in (None, '') and (message is None or message.value in (None, '')):
            continue
        count += 1
        if count > 250:
            raise ValueError(f'{sheet.title} supports up to 250 rules.')
        if any(cell.data_type == 'f' or cell.value is not None and not isinstance(cell.value, str)
               for cell in (condition, message) if cell is not None) or not str(condition.value or '').strip():
            raise ValueError(f'{sheet.title} row {index} needs a literal Condition and optional Message.')
        from .ai_build_stages import compile_condition
        location = f'{sheet.title} row {index}'
        expression = condition.value.strip()
        if sheet.title.strip().casefold() == 'filters' and '${' not in expression:
            from .ai_rule_inference import infer_rule
            try:
                text = expression.removesuffix('.').strip()
                inferred = infer_rule(text) or infer_rule('Skip when ' + text)
                if not inferred or inferred[0] != 'Filters':
                    raise ValueError('Use a skip condition in Filters.')
                expression = inferred[1]
            except (ValueError, SyntaxError) as error:
                raise ValueError(f'{location}: {error}') from error
        compiled = compile_condition(expression, location)

        compiled = _check_rule_fields(compiled, source_shape, location, infer='${' not in condition.value)
        yield (compiled,
               str(message.value or '').strip()[:240] if message is not None else '')


def _open_workbook(content):
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    try:
        with ZipFile(BytesIO(content)) as archive:
            members = archive.infolist()
            if len(members) > 128 or sum(info.file_size for info in members) > 12 * 1024 * 1024:
                raise ValueError('The mapping workbook expands beyond the design limit.')
            for info in members:
                if info.filename.endswith(('.xml', '.rels')):
                    xml = archive.read(info)
                    # Spreadsheet parts are UTF-8. Other encodings (UTF-7, EBCDIC,
                    # UTF-16/32) can hide a DTD from the byte-level check below.
                    declared = XML_ENCODING.match(xml)
                    if declared and declared[1].lower().replace(b'_', b'-') not in (b'utf-8', b'utf8'):
                        raise ValueError('The workbook contains unsupported XML declarations or encoding.')
                    try:
                        xml.decode('utf-8')
                    except UnicodeDecodeError:
                        raise ValueError('The workbook contains unsupported XML declarations or encoding.') from None
                    if b'\0' in xml or re.search(rb'<!\s*(DOCTYPE|ENTITY)\b', xml, re.I):
                        raise ValueError('The workbook contains unsupported XML declarations or encoding.')
        return load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
    except (BadZipFile, InvalidFileException, OSError, KeyError, etree.Error, ElementTreeParseError) as exc:
        raise ValueError('Select a readable .xlsx mapping workbook.') from exc


def _mapping_sheets(book):
    # Offer visible worksheets first so a hidden helper sheet never becomes
    # the default mapping sheet. Hidden sheets stay selectable by name.
    sheets = [sheet for sheet in book.worksheets
              if sheet.title.strip().casefold() not in (*RULE_SHEETS, 'delivery plan', 'destinations') and not lookup_sheet_name(sheet.title)]
    return [sheet.title for sheet in sorted(sheets, key=lambda sheet: getattr(sheet, 'sheet_state', 'visible') != 'visible')]


def inspect_assets(uploads, workspace_schemas=()):
    files, paths = _uploaded_assets(uploads)
    schemas = {}
    result = {}
    for key, path in paths.items():
        if key.endswith(('.xsd', '.xml', '.json', '.schema')):
            try:
                document, sample = _design_contract(path, files[key])
                schemas[key] = document
                result[path] = {'format': ('xml' if document['source_path'].lower().endswith('.xsd') else 'json'),
                                'sample': sample}
            except ValueError as exc:
                result[path] = {'error': str(exc)}
    catalog = _xsd_catalog(schemas.values(), workspace_schemas)
    for key, path in paths.items():
        try:
            if key in schemas and schemas[key]['source_path'].lower().endswith('.xsd'):
                _, _, roots = _xsd_roots(schemas[key], catalog)
                result[path]['roots'] = [{'id': ident, 'label': f'{name} ({namespace})' if namespace else name}
                                         for ident, (name, namespace, _) in roots.items()]
            elif key.endswith('.xlsx'):
                with closing(_open_workbook(files[key])) as book:
                    result[path] = {'worksheets': _mapping_sheets(book)}
                    rules = [s.title for s in book.worksheets
                             if s.title.strip().casefold() in (*RULE_SHEETS, 'delivery plan', 'destinations')]
                    if rules:
                        result[path]['ruleSheets'] = rules
        except (ValueError, etree.Error) as exc:
            result[path] = {'error': str(exc)}
    return result


def _workbook(*args, **kwargs):
    # openpyxl parses worksheet XML lazily while rows are read. Report a
    # malformed part like any other unreadable workbook instead of a 500.
    try:
        yield from _workbook_rows(*args, **kwargs)
    except (etree.Error, ElementTreeParseError, BadZipFile) as exc:
        raise ValueError('Select a readable .xlsx mapping workbook.') from exc


def _workbook_rows(content, sheet_name, stage_rules, source_shape=None, *, selected_sheet=False, delivery=None, destinations=None, tables=None, infer=None):
    with closing(_open_workbook(content)) as book:
        mapping_sheets = _mapping_sheets(book)
        if sheet_name and (mapping_sheets or selected_sheet) and sheet_name not in mapping_sheets:
            raise ValueError(f'Mapping worksheet {sheet_name} was not found.')
        for sheet in book.worksheets:
            if sheet.title.strip().casefold() == 'destinations' and destinations is not None:
                if destinations:
                    raise ValueError('Use only one Destinations sheet across the selected workbooks.')
                destinations.extend(worksheet_destinations(sheet))
            if lookup_sheet_name(sheet.title):
                if tables is None:
                    raise ValueError('Attach source and target schemas to use lookup tables.')
                read_lookup_sheet(sheet, tables)
            if sheet.title.strip().casefold() == 'delivery plan' and delivery is not None:
                if delivery:
                    raise ValueError('Use only one Delivery Plan across workbooks.')
                delivery.append(worksheet_plan(sheet))
            if key := RULE_SHEETS.get(sheet.title.strip().casefold()):
                stage_rules[key].extend(_read_rule_sheet(sheet, source_shape))
                if len(stage_rules[key]) > 250:
                    raise ValueError(f'Use at most 250 {key} rules across the attached workbooks.')
        if not mapping_sheets:
            return
        sheet = book[sheet_name or mapping_sheets[0]]
        if sheet.max_row and sheet.max_row > MAX_SHEET_ROWS or sheet.max_column and sheet.max_column > 64:
            raise ValueError('A mapping worksheet supports up to 5,000 rows and 64 columns.')
        rows = sheet.iter_rows(max_row=MAX_SHEET_ROWS + 1, max_col=64)
        for header_row in range(1, 33):
            normals = [re.sub(r'[^a-z]', '', str(cell.value or '').lower()) for cell in next(rows, ())]
            columns = [[index for index, label in enumerate(normals) if label in (
                role, role+'field', role+'path', role+'element', role+'xpath', role+'xsdelement')]
                for role in ('source', 'target')]
            if all(columns):
                break
        else:
            raise ValueError('Use one Source and one Target column in the mapping worksheet.')
        if any(len(matches) != 1 for matches in columns):
            raise ValueError(f'Workbook row {header_row}: use one Source and one Target column.')
        source_column, target_column = (matches[0] for matches in columns)
        transforms = [idx for idx, label in enumerate(normals) if label in ('transformationrule', 'transformation', 'transform', 'function')]
        # Other common titles count only when no standard rule column exists.
        informal = not transforms
        if informal:
            transforms = [idx for idx, label in enumerate(normals) if label in INFORMAL_RULE_HEADERS]
        if len(transforms) > 1:
            raise ValueError(f'Workbook row {header_row}: use one Transformation Rule column.')
        legacy = (normals[source_column], normals[target_column]) == ('sourcefield', 'targetfield') and 'transformationrule' not in normals
        if not transforms and not legacy:
            raise ValueError(f'Workbook row {header_row} needs a Transformation Rule column.')
        mapped = 0
        for index, row in enumerate(rows, header_row + 1):
            if index > MAX_SHEET_ROWS:
                raise ValueError('A mapping worksheet supports up to 5,000 rows.')
            cells = [row[source_column], row[target_column]]
            transform = row[transforms[0]] if transforms else None
            if all(cell.value in (None, '') for cell in cells) and (transform is None or transform.value in (None, '')):
                continue
            mapped += 1
            if mapped > 5000:
                raise ValueError('A mapping worksheet supports up to 5,000 rows.')
            if any(not isinstance(cell.value, str) or cell.data_type == 'f' or not cell.value.strip() for cell in cells):
                raise ValueError(f'Workbook row {index} needs literal source and target field paths.')
            if informal and transform and isinstance(transform.value, (int, float)):
                transform = None  # a rule number, not a rule
            if transform and (transform.data_type == 'f' or transform.value is not None and not isinstance(transform.value, str)):
                raise ValueError(f'Workbook row {index} needs a literal transformation rule.')
            operation = str(transform.value or '').strip() if transform else ''
            if not operation and not legacy:
                raise ValueError(f'Workbook row {index} needs a Transformation Rule. Use Copy for a direct mapping.')
            if infer is not None:
                infer.add(sheet.title, index, normals, row, cells[0].value.strip(), cells[1].value.strip(), operation)
            yield index, *(cell.value.strip() for cell in cells), operation


def _calculation(text, known_source, target, row, primary):
    numeric = ('integer', 'number')
    if target['type'] not in numeric or target['repeats']:
        raise ValueError(f'Workbook row {row} calculations require a non-repeating numeric target.')
    if len(text) > 512:
        raise ValueError(f'Workbook row {row} calculation exceeds 512 characters.')
    references = {}

    def bind(match):
        path = _field(match[1], known_source, row, 'source')
        field = known_source[path]
        if field['type'] not in numeric or field['repeats']:
            raise ValueError(f'Workbook row {row} calculation input {path} must be a non-repeating numeric field.')
        identifier = f'_field{len(references)}'
        references[identifier] = path
        return identifier

    invalid = (f'Workbook row {row} uses an unsupported transformation. Use Trim, Uppercase, Lowercase '
               'or arithmetic with ${sourceField}, numeric literals, +, -, *, / and parentheses.')
    # Validate all characters before replacing references so bare identifiers
    # cannot masquerade as the temporary names used in the parsed tree.
    if re.search(r'[^0-9.()+*/\s-]', re.sub(r'\$\{[^{}]+\}', '', text)):
        raise ValueError(invalid)
    try:
        source = re.sub(r'\$\{([^{}]+)\}', bind, text)
        tree = ast.parse(source, mode='eval')
    except SyntaxError:
        raise ValueError(invalid) from None
    if primary not in references.values():
        raise ValueError(f'Workbook row {row} must reference its Source Field {primary} in the calculation.')
    operators = {ast.Add: 'add', ast.Sub: 'subtract', ast.Mult: 'multiply', ast.Div: 'divide'}

    def compile_node(node, depth=0):
        if depth > 16:
            raise ValueError(f'Workbook row {row} calculation is nested too deeply.')
        if isinstance(node, ast.Name) and node.id in references:
            return '${last.' + references[node.id] + '}'
        if isinstance(node, ast.Constant) and (type(node.value) is int and node.value.bit_length() <= 128 or
                                              type(node.value) is float and math.isfinite(node.value)):
            return number_literal(node.value, ast.get_source_segment(source, node))
        if isinstance(node, ast.BinOp) and type(node.op) in operators:
            return f'{operators[type(node.op)]}({compile_node(node.left, depth + 1)}, {compile_node(node.right, depth + 1)})'
        if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.UAdd, ast.USub):
            operand = compile_node(node.operand, depth + 1)
            return f'subtract(0, {operand})' if isinstance(node.op, ast.USub) else operand
        raise ValueError(invalid)

    return compile_node(tree.body)


def _field(path, known, row, role):
    path = path.removeprefix('$.').strip('/').replace('/', '.').replace('[*]', '').replace('[]', '')
    if path in known:
        return path
    path = re.sub(r'(^|\.)[\w-]+:', r'\1', path) if ':' in path else path
    if path in known:
        return path
    matches = _suffix_matches(known, path)
    if len(matches) == 1:
        return matches[0]
    raise ValueError(f'Workbook row {row} has an unknown or ambiguous {role} field: {path}.')


class _KnownFields(dict):
    """Field table with a lazy dotted-suffix index for workbook path resolution."""
    suffixes = None


def _suffix_matches(known, path):
    """Return known names ending in '.' + path, in table order."""
    if not isinstance(known, _KnownFields):
        return [name for name in known if name.endswith('.' + path)]
    if known.suffixes is None:
        index = {}
        for name in known:
            dot = name.find('.')
            while dot != -1:
                index.setdefault(name[dot + 1:], []).append(name)
                dot = name.find('.', dot + 1)
        known.suffixes = index
    return known.suffixes.get(path, [])


def _json_root_kinds(shape):
    def kinds(node, active=()):
        if not isinstance(node, dict):
            return set()
        if len(active) >= 64:
            raise ValueError('JSON Schema root reference chain exceeds 64 levels.')
        ref = node.get('$ref')
        if isinstance(ref, str) and ref not in active:
            try:
                return kinds(local_schema_target(shape, ref), (*active, ref))
            except (KeyError, IndexError, TypeError, ValueError):
                raise ValueError(f'Unresolved JSON Schema root reference {ref}.') from None
        declared = node.get('type')
        if declared:
            return set(declared if isinstance(declared, list) else [declared])
        if 'properties' in node:
            return {'object'}
        if 'items' in node or 'prefixItems' in node:
            return {'array'}
        return set().union(*(kinds(branch, active) for key in ('allOf', 'anyOf', 'oneOf') for branch in node.get(key, [])))

    return kinds(shape)


def task_object_contract(properties):
    """Embed standalone contracts while keeping their local JSON pointers valid."""
    def embed(node, location, scope):
        if not isinstance(node, dict):
            return node
        local = location if '$id' in node else scope
        result = {key: value for key, value in node.items() if key != '$id'}
        for key in ('$ref', '$dynamicRef', '$recursiveRef'):
            ref = result.get(key)
            if isinstance(ref, str) and (ref == '#' or ref.startswith('#/')):
                result[key] = '#' + local + ref[1:]
        for key in ('properties', 'patternProperties', '$defs', 'definitions', 'dependentSchemas', 'dependencies'):
            if isinstance(node.get(key), dict):
                result[key] = {name: embed(child, f'{location}/{key}/{escape(name)}', local)
                               for name, child in node[key].items()}
        for key in ('allOf', 'oneOf', 'anyOf', 'prefixItems', 'items'):
            if isinstance(node.get(key), list):
                result[key] = [embed(child, f'{location}/{key}/{index}', local) for index, child in enumerate(node[key])]
        for key in ('items', 'additionalItems', 'additionalProperties', 'unevaluatedProperties', 'unevaluatedItems',
                    'contains', 'propertyNames', 'not', 'if', 'then', 'else'):
            if isinstance(node.get(key), dict):
                result[key] = embed(node[key], f'{location}/{key}', local)
        return result

    def escape(name):
        return name.replace('~', '~0').replace('/', '~1')

    return {'type': 'object', 'properties': {
        name: embed(schema, location := '/properties/' + escape(name), location) for name, schema in properties.items()
    }}


def _mapping_shape(shape):
    kinds = _json_root_kinds(shape)
    if not kinds:
        raise ValueError('Declare the JSON document root type or a resolvable root reference.')
    if 'object' in kinds:
        if kinds - {'object', 'null'}:
            raise ValueError('A root that mixes objects and other JSON values needs a separate mapping for each shape.')
        return shape
    return {**({'$schema': shape['$schema']} if '$schema' in shape else {}),
            **task_object_contract({'value': shape}), 'required': ['value']}


def inline_field_mappings(requirement):
    """Extract explicit field instructions without handing compiled rules to the model."""
    prompt, rows = [], []
    path = r'[\w@#][\w.\[\]/@#:-]*'
    prefix = r'\s*(?:(?:[-*]|\d+[.)])\s+)?map\s+field\s+'
    pattern = re.compile(rf'{prefix}[`"]?({path})[`"]?\s+to\s+[`"]?({path})[`"]?(?:\s+using\s+(.+?))?\s*', re.I)
    for index, line in enumerate(requirement.splitlines(), 1):
        if not re.match(prefix, line, re.I):
            prompt.append(line)
            continue
        if not (match := pattern.fullmatch(line.rstrip().rstrip('.'))):
            raise ValueError(f'Requirement line {index}: write Map field SOURCE to TARGET, optionally followed by using a transformation.')
        rows.append((index, match[1], match[2], match[3] or 'as is'))
        prompt.append('')
    return '\n'.join(prompt), rows


def prepare_assets(requirement, uploads=(), workspace_schemas=(), project_root=None, *, declared_rules=(), file_roles=None,
                   inline_mappings=(), inline_tables=None, rule_fields=None):
    stage_rules = {name: [] for name in RULE_SHEETS.values()}
    delivery = []
    destinations = []
    for stage, condition, reason, location in declared_rules:
        stage_rules[stage].append((condition, reason))
        if len(stage_rules[stage]) > 250:
            raise ValueError(f'{location}: use at most 250 rules per stage.')
    def bind_rules(shape):
        rule_review.clear()
        for stage in stage_rules:
            stage_rules[stage].clear()
        for stage, condition, reason, location in declared_rules:
            written = condition
            if location.endswith('(inferred rule)'):
                condition = choose(condition, rule_fields)
            bound = _check_rule_fields(condition, shape, location, infer=location.endswith('(inferred rule)'))
            stage_rules[stage].append((bound, reason))
            if shape and location.endswith('(inferred rule)'):
                known = _rule_paths(shape, True)
                rule_review.extend(review(written, bound, known, reason))
                unknown_rule_fields.extend(path for path in re.findall(r'\$\{input\.request\.([\w.-]+)\}', bound)
                                           if path not in known and path not in unknown_rule_fields)

    unknown_rule_fields, rule_review = [], []
    mentioned = references(requirement)
    if not uploads and not mentioned and not file_roles and not inline_mappings:
        return {'stageRules': stage_rules} if declared_rules else None
    workspace_files = {}
    workspace_names = {}
    saved_samples = set()
    files, schema_paths = _uploaded_assets(uploads)
    for item in workspace_schemas:
        path = item.source_path or item.name
        key = PurePosixPath(path.replace('\\', '/')).as_posix().casefold()
        workspace_files.setdefault(key, []).append(item)
        workspace_names.setdefault(_key(path), set()).add(key)
    selected = list(files)

    def uploaded_role(name, role, *, workbook=False):
        key = _key(name)
        if key not in selected or (Path(key).suffix == '.xlsx') != workbook:
            expected = 'XLSX workbook' if workbook else 'JSON, XML, or schema file'
            raise ValueError(f'Select an uploaded {expected} for {role}.')
        return key

    roles = {}
    chosen_books = None
    chosen_sheets = {}
    if file_roles:
        if file_roles.source_schema or file_roles.target_schema:
            if not file_roles.source_schema:
                raise ValueError('Select both the source schema and target schema in Design file roles.')
            roles = {'source': uploaded_role(file_roles.source_schema, 'Source schema')}
            if file_roles.target_schema:
                roles['target'] = uploaded_role(file_roles.target_schema, 'Target schema')
        if file_roles.mapping_workbooks is not None:
            chosen_books = list(dict.fromkeys(uploaded_role(name, 'Mapping workbooks', workbook=True)
                                              for name in file_roles.mapping_workbooks))
        for name, worksheet in file_roles.mapping_worksheets.items():
            key = uploaded_role(name, 'Mapping worksheet', workbook=True)
            if key in chosen_sheets or chosen_books is not None and key not in chosen_books:
                raise ValueError(f'Select one worksheet for the included workbook {name}.')
            chosen_sheets[key] = worksheet
        for role in ('source', 'target'):
            if getattr(file_roles, f'{role}_root') and (role not in roles or not roles[role].endswith(('.xsd', '.xml'))):
                raise ValueError(f'Select an uploaded XML or XSD file as the {role} before choosing a root.')

    def resolve(name):
        path = PurePosixPath(name.replace('\\', '/')).as_posix().casefold()
        filename = _key(path)
        if path == filename and filename in selected:
            return filename
        matches = [path] if path in workspace_files else workspace_names.get(filename, ()) if path == filename else ()
        candidates = [item for match in matches for item in workspace_files[match]]
        if len(candidates) > 1:
            raise ValueError(f'{name} matches more than one workspace schema. Use its relative path or attach the intended file.')
        if candidates:
            item = candidates[0]
            source_path = item.source_path or item.name
            key = 'workspace:' + item.id
            files[key] = item.content.encode()
            schema_paths[key] = source_path.replace('\\', '/')
            if item.sample:
                saved_samples.add(key)
            return key
        if filename in selected:
            return filename
        schema_paths[path] = PurePosixPath(name.replace('\\', '/')).as_posix()
        return path

    resolved = [(resolve(name), position) for name, position in mentioned
                if (chosen_books is None if Path(name).suffix.casefold() == '.xlsx' else not roles)]
    names = list(dict.fromkeys(name for name, _ in resolved)) or selected

    def load(name):
        path = schema_paths[name]
        data = files[name] if name in files else _load_asset(path, project_root)
        if len(data) > MAX_ASSET:
            raise ValueError(f'{path} exceeds the 2 MiB design asset limit.')
        return data

    def suffix(name):
        return PurePosixPath(schema_paths[name]).suffix.casefold()

    schema_names = [name for name in names if suffix(name) != '.xlsx']
    if len(schema_names) < 2:
        schema_names = list(dict.fromkeys([*schema_names, *(name for name in selected if not name.endswith('.xlsx'))]))
    if file_roles and file_roles.source_schema and not file_roles.target_schema and len(schema_names) > 1:
        raise ValueError('Select both the source and target schema when multiple contracts are attached.')
    books = chosen_books if chosen_books is not None else [
        name for name in dict.fromkeys([*names, *selected]) if suffix(name) == '.xlsx']
    sheet = re.search(r'(?:\bmapping\s+sheet|^\s*sheet)\s*[:=]\s*["`\']([^"`\']+)["`\']', requirement, re.I | re.M)
    inferred = None
    if file_roles and file_roles.infer_workbook_contracts:
        from .ai_workbook_contracts import WorkbookContracts
        if schema_names or not books:
            raise ValueError('Build from workbook requires an included mapping workbook and no separate schemas.')
        inferred = WorkbookContracts()
        for book in books:
            try:
                for _ in _workbook(load(book), chosen_sheets.get(book, sheet[1] if sheet else ''), {key: [] for key in stage_rules},
                                   selected_sheet=book in chosen_sheets, tables={}, infer=inferred):
                    pass
            except ValueError as exc:
                raise ValueError(f'{schema_paths[book]}: {exc}') from exc
        for role, payload in inferred.documents():
            filename = f'{role}.schema.json'
            files[filename] = payload
            schema_paths[filename] = filename
            schema_names.append(filename)
            roles[role] = filename
    for name, position in resolved:
        prefix = requirement[max(0, position-65):position]
        role = re.search(r'\b(source|target)(?:\s+(?:xsd|schema|contract|sample|example|document)(?:\s+(?:file|path))?)?(?:\s+(?:is|at|from))?\s*[:=]?\s*$', prefix, re.I)
        if role and name in schema_names:
            key = role[1].lower()
            if key in roles and roles[key] != name:
                raise ValueError(f'Identify exactly one {key} schema per mapping stage.')
            roles[key] = name
    if not books and not schema_names:
        if inline_mappings:
            raise ValueError('Attach source and target contracts to compile the field mapping instructions.')
        return {'stageRules': stage_rules} if declared_rules else None
    if books and not schema_names:
        if inline_mappings:
            raise ValueError('Attach source and target contracts to compile the field mapping instructions.')
        if chosen_sheets:
            raise ValueError('Attach source and target schemas to use the selected mapping worksheets.')
        if sheet:
            raise ValueError(f'Attach source and target schemas to use mapping worksheet {sheet[1]}.')
        for book in books:
            try:
                if list(_workbook(load(book), '', stage_rules, delivery=delivery, destinations=destinations)):
                    raise ValueError('Attach the source and target schemas when the workbook contains field mappings.')
            except ValueError as exc:
                raise ValueError(f'{schema_paths[book]}: {exc}') from exc
        if not any(stage_rules.values()) and not delivery and not destinations:
            raise ValueError('The attached workbook has no filter or validation rules.')
        return {'stageRules': stage_rules, 'delivery': next(iter(delivery), None), 'destinations': destinations}
    if not roles:
        # Treat unmistakable filenames as role hints when the requirement
        # and UI left both roles open. Preserve attachment order otherwise.
        candidates = {'source': [], 'target': []}
        for schema_name in schema_names:
            stem = PurePosixPath(schema_paths[schema_name]).stem.casefold()
            words = set(re.findall(r'[a-z]+', stem))
            source_hint = bool(words & {'source', 'input', 'incoming', 'request'})
            target_hint = bool(words & {'target', 'output', 'outgoing', 'response'})
            if source_hint != target_hint:
                candidates['source' if source_hint else 'target'].append(schema_name)
        if all(len(matches) == 1 for matches in candidates.values()):
            roles = {role: matches[0] for role, matches in candidates.items()}
    if len(schema_names) == 1 and 'target' not in roles and not inline_mappings:
        name = schema_names[0]
        document, _ = _design_contract(schema_paths[name], load(name), sample=name in saved_samples)
        catalog = _xsd_catalog([document], workspace_schemas)
        root = getattr(file_roles, 'source_root', None)
        if not root and (match := re.search(r'\bsource root\s*[:=]?\s*["`\']?([\w.-]+)', requirement, re.I)):
            root = match[1]
        source = _contract(document, root, catalog)
        bind_rules(source[0])
        for book in books:
            try:
                if list(_workbook(load(book), '', stage_rules, source[0], delivery=delivery, destinations=destinations)):
                    raise ValueError('Attach a target schema to use field mappings.')
            except ValueError as exc:
                raise ValueError(f'{schema_paths[book]}: {exc}') from exc
        if books and not any(stage_rules.values()) and not destinations and not delivery:
            raise ValueError('Attach a target schema or provide a filter or validation rule.')
        schemas = [document] + [catalog[k] for k in sorted(source[-1]) if catalog[k]['id'] != document['id']]
        return {'stageRules': stage_rules, 'source': source, 'filterSchemas': schemas, 'ruleFields': unique(rule_review),
                'delivery': next(iter(delivery), None), 'destinations': destinations}
    if len(roles) == 2:
        primary = [roles['source'], roles['target']]
    elif len(schema_names) == 2:
        primary = list(schema_names)
        if roles.get('source') == primary[1] or roles.get('target') == primary[0]:
            primary.reverse()
    else:
        raise ValueError('Identify one source schema and one target schema in the requirement.')
    named_schemas = {name: _design_contract(schema_paths[name], load(name), sample=name in saved_samples)
                     for name in dict.fromkeys([*primary, *(key for key in [*schema_names, *selected] if suffix(key) == '.xsd')])}
    schemas = [document for document, _ in named_schemas.values()]
    catalog = _xsd_catalog(schemas, workspace_schemas)
    def selected_root(role):
        value = getattr(file_roles, f'{role}_root', None)
        if value:
            return value
        match = re.search(r'\b'+role+r'\s+root\s*[:=]?\s*["`\']?([\w.-]+)', requirement, re.I)
        return match[1] if match else ''

    contracts = [named_schemas[name][0] for name in primary]
    source, target = [_contract(asset, selected_root(role), catalog) for asset, role in zip(contracts, ('source', 'target'))]
    for contract, name in zip((source, target), primary):
        if named_schemas[name][1] and contract[0].get('type') == 'array' and not contract[0].get('items'):
            raise ValueError(f'{schema_paths[name]}: use a JSON array sample with at least one representative item.')
    source_mapping, target_mapping = (_mapping_shape(contract[0]) for contract in (source, target))
    bind_rules(source[0])
    existing_ids = {item['id'] for item in schemas}
    schemas.extend(catalog[key] for key in sorted(source[-1] | target[-1]) if catalog[key]['id'] not in existing_ids)
    choices, transforms, calculations, origins, recalculations, collections = {}, {}, {}, {}, {}, {}
    workbook_rows = 0
    mapping_review = []
    tables, used_tables = dict(inline_tables or {}), {}
    known_source, known_target = (_KnownFields((item['path'], item) for item in fields(shape, include_structures=True))
                                   for shape in (source_mapping, target_mapping))
    if books or inline_mappings:
        def compile_rows(rows, label, position):
            try:
                for row, raw_source, raw_target, transform in rows:
                    src, dst = _field(raw_source, known_source, row, 'source'), _field(raw_target, known_target, row, 'target')
                    if dst in origins:
                        raise ValueError(f'{position} {row} maps target {dst} more than once. First mapped in {origins[dst]}.')
                    origins[dst] = f'{label}, {position.split()[-1].lower()} {row}'
                    mapping_review.append({'origin': origins[dst], 'source': src, 'target': dst, 'rule': transform or 'Copy'})
                    if len(origins) > 5000:
                        raise ValueError('Use at most 5,000 target mappings across instructions and workbooks.')
                    origin, destination = known_source[src], known_target[dst]
                    structural = 'object' in (origin['type'], destination['type'])
                    try:
                        transform = lookup_instruction(transform, src)
                        repeat = repeating_rule(transform)
                    except ValueError as exc:
                        raise ValueError(f'{position} {row}: {exc}') from exc
                    if repeat:
                        collections[dst] = (src, *repeat)
                    elif structural:
                        pipeline = transformation_pipeline(transform)
                        if not collection(origin) or not collection(destination) or pipeline is None or pipeline['functions']:
                            raise ValueError(f'{position} {row}: use For Each or Copy-Of on repeating records, or map individual child fields.')
                        collections[dst] = (src, 'auto', pipeline)
                    elif transform.lower().startswith('recalculate as '):
                        recalculations[dst] = (transform, row)
                    elif (pipeline := transformation_pipeline(transform)) is None:
                        if re.match(r'[A-Za-z]+\s*\(', transform) or origin['repeats'] and '${' in transform:
                            def resolve(path):
                                field = known_source[_field(path, known_source, row, 'source')]
                                levels = field['repeats']
                                if field['type'] == 'object' or collection(field) or levels != origin['repeats'][:len(levels)]:
                                    raise ValueError(f'{path} is outside the current record or is a collection.')
                                return field
                            try:
                                if len(origin['repeats']) != len(destination['repeats']) or collection(destination):
                                    raise ValueError('Use matching record depths for the source and target.')
                                expression = workbook_expression(transform, resolve, src, destination['type'],
                                                                 tables=tables, used_tables=used_tables)
                            except ValueError as exc:
                                raise ValueError(f'{position} {row} ({dst}): {exc}') from exc
                            calculations[dst] = {'target': dst, 'targetType': destination['type'], 'enabled': True,
                                                 'source': expression, 'workbookSource': src}
                            continue
                        calculations[dst] = {'target': dst, 'targetType': destination['type'], 'enabled': True,
                                             'source': _calculation(transform, known_source, destination, row, src)}
                    elif not compatible(origin, destination) and pipeline['functions'] and not (origin['repeats'] or destination['repeats']):
                        calculations[dst] = {'target': dst, 'targetType': destination['type'], 'enabled': True,
                                             'source': '${last.' + src + '}', **pipeline}
                    else:
                        choices[dst] = src
                        transforms[dst] = pipeline
            except ValueError as exc:
                raise ValueError(f'{label}: {exc}') from exc

        # Collect all worksheets first so references can cross workbook boundaries.
        batches = []
        total = 0
        for book in books:
            worksheet = chosen_sheets.get(book, sheet[1] if sheet else '')
            try:
                rows = list(_workbook(load(book), worksheet, stage_rules, source[0], selected_sheet=book in chosen_sheets,
                                      delivery=delivery, destinations=destinations, tables=tables))
            except ValueError as exc:
                raise ValueError(f'{schema_paths[book]}: {exc}') from exc
            total += len(rows)
            if total > 5000:
                raise ValueError('Use at most 5,000 target mappings across instructions and workbooks.')
            batches.append((rows, schema_paths[book]))
        for rows, filename in batches:
            compile_rows(rows, filename, 'Workbook row')
        workbook_rows = len(origins)
        compile_rows(inline_mappings, 'Requirements', 'Line')

        def numeric_target(path, row, active=()):
            field = _field(path, known_target, row, 'target')
            target_field = known_target[field]
            if field in active or len(active) >= 16:
                raise ValueError(f'Cyclic or deeply nested target calculation at {field}.')
            if field not in origins or target_field['type'] not in ('integer', 'number') or target_field['repeats']:
                raise ValueError(f'Recalculation needs a mapped, non-repeating numeric target: {field}.')
            if field in recalculations and field not in calculations:
                expression, row = recalculations[field]
                calculations[field] = {'target': field, 'targetType': target_field['type'], 'enabled': True,
                                       'source': recalculate_expression(expression, lambda path: numeric_target(path, row, (*active, field)))}
            if field in calculations:
                rule = calculations[field]
                return pipeline_expression(rule['source'], rule)
            return pipeline_expression('${last.' + choices[field] + '}', transforms[field])

        for field, (_, row) in recalculations.items():
            try:
                numeric_target(field, row)
            except ValueError as exc:
                raise ValueError(f'{origins[field]}: {exc}') from exc
        if not choices and not calculations and not collections and not any(stage_rules.values()):
            raise ValueError('The mapping workbook has no field mappings.')
    if sheet and not origins:
        raise ValueError(f'Mapping worksheet {sheet[1]} was not found or has no field mappings.')
    explicit = bool(choices or calculations or collections)
    reviewed = choices.keys() | calculations.keys() | collections.keys()
    repeating = bool(collections) or any(known_target[path]['repeats'] for path in calculations) or any(known_target[dst]['repeats'] or known_source[src]['repeats']
                                         for dst, src in choices.items())
    if repeating:
        rules = compile_workbook_mappings(known_source, known_target, choices, transforms, collections, calculations, origins)
        paths = {rule['target'] for rule in rules}
        copied = [rule['target'] + '.' for rule in rules if rule.get('operator') == 'copy-of']
        findings = [f'Review target field {path} (unmapped).' for path, field in known_target.items()
                    if field['type'] != 'object' and field['required'] and path not in paths
                    and not any(path.startswith(prefix) for prefix in copied)]
    else:
        result = plan(source_mapping, target_mapping, list(calculations.values()), choices=choices,
                      threshold=100 if explicit else 85, exact_names=not explicit)
        rules = result['rules']
        if explicit:
            rules = [rule for rule in rules if rule['target'] in reviewed]
            for rule in rules:
                if rule['target'] in transforms:
                    transform = transforms[rule['target']]
                    if transform['functions'] and all(function in ('trim', 'upperCase', 'lowerCase') for function in transform['functions']) and rule.get('targetType') != 'string':
                        raise ValueError(f'{origins[rule["target"]]}: Transformation for {rule["target"]} requires a scalar string field.')
                    rule.update(transform)
        else:
            for rule in rules:
                field = known_target.get(rule['target'])
                if field and field['repeats']:
                    rule.setdefault('omitMissing', True)
        findings = [f"Review target field {item['target']} ({item['status']})." for item in result['recommendations']
                    if item['required'] and (item['status'] in ('ambiguous', 'unmatched') or explicit and item['target'] not in reviewed)]
    for rule in rules:
        rule.pop('workbookSource', None)
    rules = preserve_choice_order(rules, known_source, known_target)
    findings.extend(f'The rule field {path} is not in the source schema, so the rule cannot match. Correct the field name.'
                    for path in unknown_rule_fields)
    if len(rules) > 5000:
        raise ValueError('The generated mapping exceeds 5,000 rules. Narrow the selected schema or collection.')
    for rule in rules:
        field = known_target.get(rule['target'])
        if field and field.get('nullable') and (field['required'] or collection(field)) and field['type'] != 'object':
            rule.setdefault('nullPolicy', 'preserve')
    if not rules:
        unused = [schema_paths[name] for name in selected if suffix(name) == '.xlsx' and name not in books]
        if unused:
            raise ValueError(f'{unused[0]} is attached but not included. Check it under Design file roles to use its field mappings.')
        raise ValueError('No unambiguous field mappings were found. Supply a mapping workbook with explicit paths.')
    errors = validate_mapping_rules(rules, target_mapping)
    if errors:
        raise ValueError('Generated mapping is invalid: ' + errors[0])
    decisions = [f'Use {schema_paths[primary[0]]} as the source and {schema_paths[primary[1]]} as the target.']
    if len(json.dumps(used_tables, ensure_ascii=False).encode()) > 1024 * 1024:
        raise ValueError('Referenced lookup tables exceed 1 MiB. Reduce the table size.')
    for name, table in used_tables.items():
        decisions.append(f'Create reusable lookup table {name} with {sum(map(len, table.values()))} entries under Resources.')
    for name in sorted(tables.keys() - used_tables.keys()):
        findings.append(f'Lookup table {name} is unused and was excluded.')
    decisions.extend(f'Infer the {role} contract from {schema_paths[name]}. Review fields, optionality, and repeats against representative data.'
                     for role, name in zip(('source', 'target'), primary) if named_schemas[name][1])
    if source_mapping is not source[0] or target_mapping is not target[0]:
        decisions.append('Display root arrays and primitive values under value in the mapping editor and preserve their original document shape at the boundaries.')
    decisions.extend(f'Use worksheet {worksheet} from {schema_paths[book]}.' for book, worksheet in chosen_sheets.items())
    if explicit:
        origins_list = [schema_paths[book] for book in books] + (['field instructions'] if inline_mappings else [])
        decisions.append(f'Compile {len(reviewed)} target mappings from {", ".join(origins_list)}.')
    linked = sorted(source[-1] | target[-1])
    if linked:
        decisions.append(f'Include the XSD dependencies required by the selected roots ({len(linked)}).')
    repeat_count = sum(rule.get('operator') == 'for-each' for rule in rules)
    copy_count = sum(rule.get('operator') == 'copy-of' for rule in rules)
    if repeat_count or copy_count:
        decisions.append(f'Use {repeat_count} For Each and {copy_count} Copy-Of collection bindings.')
    if any(rule.get('xmlOrderAliases') for rule in rules):
        decisions.append('Preserve the original order of repeating XML choice elements through the generated mappings.')
    source_sample = None
    if named_schemas[primary[0]][1]:
        content = load(primary[0])
        if len(content) <= 262144:
            try:
                source_sample = {'name': schema_paths[primary[0]][-512:], 'content': content.decode('utf-8-sig')}
            except UnicodeDecodeError:
                decisions.append('Upload the source example as UTF-8 to run it as a local mapping test.')
        else:
            decisions.append('The source example exceeds the 256 KiB test limit. Upload a smaller representative sample to test the mapping.')
    if inferred:
        source_sample = inferred.example()
        decisions.extend(inferred.notes)
    return {'schemas': schemas, 'contracts': contracts, 'source': source, 'target': target,
            'sourceMapping': source_mapping, 'targetMapping': target_mapping, 'rules': rules, 'decisions': decisions,
            'mappingRows': len(reviewed), 'workbookRows': workbook_rows, 'findings': findings, 'mappingReview': mapping_review,
            'stageRules': stage_rules, 'ruleFields': unique(rule_review), 'sourceSample': source_sample, 'delivery': next(iter(delivery), None),
            'destinations': destinations,
            'lookupTables': used_tables}


def _step(identifier, kind, config, position):
    return {'id': identifier, 'name': identifier, 'type': kind, 'config': config,
            'position': {'x': 80 + 200 * position, 'y': 120}}


SOURCES = dict(SOURCE_OUTPUTS)
DESTINATIONS = {('file', 'write'), ('ftp', 'put'), ('sftp', 'put'), ('rest', 'invoke'), ('http', 'request'),
                ('soap', 'request_reply'), ('http', 'websocket_exchange'), ('sap', 'invoke_rfc_bapi'),
                ('kafka', 'publish'), ('pubsub', 'publish'), ('ems', 'queue_sender'), ('jms', 'send_message'),
                ('sap', 'post_idoc'), ('http_response', 'response'), ('kafka', 'send'), ('ems', 'send'),
                ('ems', 'publish'), ('amqp', 'send'), ('basic', 'sqs_send'), ('basic', 's3_put'), ('basic', 'as2_send')}


def _wire_document(activity, expression, media=None):
    kind, config = activity['type'], activity['config']
    if kind in ('http_response', 'http', 'rest'):
        field = 'body'
        if media:
            config['contentType'] = media
    else:
        field = {'file': 'textContent', 'ftp': 'content', 'sftp': 'content', 'sap': 'payload', 'soap': 'envelope',
                 'kafka': 'message', 'pubsub': 'data', 'ems': 'message', 'jms': 'message',
                 'amqp': 'body', 'basic': 'payload'}[kind]
    config['inputMappings'] = {**config.get('inputMappings', {}), field: expression}


def _collapse_schema_parser(task, marker, source_kind):
    """Move an unconfigured, single-use parser into the schema mapping task."""
    edges, nodes = task['transitions'], task['activities']
    entrance = [edge for edge in edges if edge['target'] == marker['id']]
    if len(entrance) != 1 or task.get('groups'):
        return None
    tail = entrance[0]
    parser = next(node for node in nodes if node['id'] == tail['source'])
    config = parser['config']
    if parser['type'] != source_kind or config.get('operation') != 'parse' or config.keys() - {'operation', 'inputMappings'}:
        return None
    before = [edge for edge in edges if edge['target'] == parser['id']]
    if len(before) != 1 or sum(edge['source'] == parser['id'] for edge in edges) != 1:
        return None
    head = before[0]
    if any(edge.get('type', 'success') != 'success' or edge.get('label', '').casefold() not in ('', 'success')
           or edge.get('condition') or edge.get('bw_xpath') or edge.get('color') for edge in (head, tail)):
        return None
    bindings = config.get('inputMappings') or {}
    field_name = 'xmlString' if source_kind == 'xml' else 'jsonString'
    if not isinstance(bindings, dict) or bindings.keys() - {field_name}:
        return None
    binding = bindings.get(field_name)
    if binding is not None and (not isinstance(binding, str) or not re.fullmatch(r'\$\{[^{}]+\}', binding)):
        return None
    # Preserve any parsing result used outside the generated mapper, including
    # references in conditions and metadata from an imported expression.
    references = json.dumps([
        [node['config'] for node in nodes if node is not parser],
        [edge for edge in edges if edge is not head and edge is not tail],
    ])
    names = {parser['id'], parser['name']}
    if any(re.search(r'(?<![\w-])' + re.escape(name) + r'(?![\w-])', references) for name in names if name):
        return None
    head['target'] = marker['id']
    edges.remove(tail)
    nodes.remove(parser)
    return parser['name'], binding


def _isolate_delivery(tasks, main, operation, first_ids, media):
    """Factor a linear multi-activity delivery stage, preserving its input/output."""
    if len(first_ids) != 1:
        return
    nodes, edges = main['activities'], main['transitions']
    by_id = {item['id']: item for item in nodes}
    chain, boundary, visited = [], [], set()
    current = next(iter(first_ids))
    while current not in visited and operation(by_id[current]) in DESTINATIONS - {('http_response', 'response')}:
        visited.add(current)
        incoming = [edge for edge in edges if edge['target'] == current]
        outgoing = [edge for edge in edges if edge['source'] == current]
        if len(incoming) != 1 or len(outgoing) != 1 or any(edge.get('type', 'success') != 'success' for edge in incoming + outgoing):
            return
        chain.append(by_id[current])
        boundary = outgoing
        current = outgoing[0]['target']
    if len(chain) < 2 or current in visited or any(task['id'] == 'ai-delivery' for task in tasks):
        return
    first = chain[0]['id']
    if any(item['id'] in ('Start', 'End') for item in chain):
        return
    for item in chain:
        _wire_document(item, '${input.document}', media)
    child_steps = [_step('Start', 'start', {}, 0), *chain, _step('End', 'end', {}, len(chain) + 1)]
    main['activities'] = [item if item['id'] != first else {
        **item, 'type': 'call_task', 'config': {'taskId': 'ai-delivery', 'inputMappings': {'payload': '${last}'}}
    } for item in nodes if item['id'] == first or item['id'] not in visited]
    main['transitions'] = [edge for edge in edges if edge['source'] not in visited]
    main['transitions'].append({**boundary[0], 'source': first})
    tasks.append({'id': 'ai-delivery', 'name': 'Deliver-Mapped-Document', 'kind': 'subtask', 'package_path': 'AI-Build',
                  'activities': child_steps,
                  'transitions': [{'id': f'deliver-{index}', 'source': a['id'], 'target': b['id'], 'type': 'success'}
                                  for index, (a, b) in enumerate(zip(child_steps, child_steps[1:]))]})
    return len(chain)


def attach_mapping(proposal, assets, requirement=''):
    from .ai_build_stages import is_enrichment

    project = proposal['project']
    tasks = project['tasks']
    matches = [(task, activity) for task in tasks for activity in task['activities']
               if activity['type'] in ('mapper', 'native_map', 'transform', 'ai_transform')]
    if len(matches) > 1:
        raise ValueError('This set of assets defines one mapping. Identify one transform stage, or generate independent mappings separately.')
    if matches:
        main, marker = matches[0]
    elif len(tasks) == 1:
        main, marker = tasks[0], None
    else:
        raise ValueError('Name the transform stage where the source and target schemas should be used.')

    def operation(node):
        return node['type'], node['config'].get('operation', '')

    activities, edges = main['activities'], main['transitions']
    source_shape, source_xsd, source_root, source_kind, _ = assets['source']
    target_shape, target_xsd, _, target_kind, _ = assets['target']
    decisions = [*assets['decisions']]
    child_id = MAPPING_TASK_ID
    if any(task['id'] == child_id for task in tasks):
        raise ValueError('The generated design uses a reserved mapping task identifier.')
    if marker is None:
        target_node = next((node for node in activities if ((operation(node) in DESTINATIONS or publication_operation(operation(node)))
                                                            and not is_enrichment(node))
                            or node['config'].get('aiTransportPlaceholder', {}).get('role') == 'target'
                            or node['type'] in ('end', 'http_response')), None)
        if target_node is None:
            raise ValueError('The mapping needs a success continuation.')
        marker = _step('Map-Source-to-Target', 'mapper', {}, len(activities))
        incoming = [edge for edge in edges if edge['target'] == target_node['id'] and edge.get('type', 'success') == 'success']
        if len(incoming) != 1:
            raise ValueError('The mapping needs a single source path. Name a transform at the intended point in the flow.')
        incoming[0]['target'] = marker['id']
        activities.insert(activities.index(target_node), marker)
        for index, node in enumerate(activities):
            if node['position']['y'] < 200:
                node['position']['x'] = 80 + 200 * index
        edges.append({'id': 'ai-mapping-output', 'source': marker['id'], 'target': target_node['id'], 'type': 'success'})
    nodes = {item['id']: item for item in activities}
    incoming = {}
    for edge in edges:
        if edge.get('type', 'success') == 'success':
            incoming.setdefault(edge['target'], []).append(edge['source'])
    cursor, visited, prior_parser = marker['id'], set(), None
    while cursor not in visited and len(incoming.get(cursor, ())) == 1:
        visited.add(cursor)
        cursor = incoming[cursor][0]
        step = nodes[cursor]
        if operation(step) in (('json', 'parse'), ('xml', 'parse')):
            prior_parser = step
            break
    json_on_xsd = source_kind == 'xml' and (
        prior_parser is not None and prior_parser['type'] == 'json'
        or re.search(r'(?im)^\s*source\s+(?:payload\s+)?format\s*[:=]\s*JSON\s*\.?\s*$', requirement)
        or prior_parser is None and re.search(
            r'\b(?:receive|consume|ingest|read|accept|listen for|subscribe to)\s+(?:(?:an?|the|incoming|inbound)\s+)*json\b', requirement, re.I))
    parser_kind = 'json' if json_on_xsd else source_kind
    collapsed = _collapse_schema_parser(main, marker, parser_kind)
    if collapsed:
        decisions.append(f'Combine {collapsed[0]} with the selected source schema.')
    predecessors = {edge['source'] for edge in edges if edge['target'] == marker['id']}
    if len(predecessors) != 1:
        raise ValueError('The mapping step needs one upstream document.')
    prior = next(node for node in activities if node['id'] in predecessors)
    if prior['type'] == 'log':
        roots = [node for node in activities if operation(node) in SOURCES and activities.index(node) < activities.index(marker)]
        prior = roots[-1] if roots else prior
    source_field = SOURCES.get(operation(prior))
    source_expression = '${last.' + source_field + '}' if source_field else '${last}'
    source_schema, target_schema = assets['contracts']
    if operation(prior) == ('xml', 'parse'):
        source_expression = '${last.xmlString}'
    if collapsed and collapsed[1]:
        source_expression = collapsed[1]
    marker.update(type='call_task', config={'taskId': child_id, 'inputMappings': {'payload': source_expression}})

    parse_config = {'operation': 'parse', 'schemaId': source_schema['id'], 'validateOutput': True}
    if source_xsd:
        parse_config.update(schemaText=source_xsd, rootElement=source_root, nilAsNull=True)
        if json_on_xsd:
            parse_config.update(schemaType='XSD', unwrapDocumentEnvelope=False, xsdTreeOutput=True)
            decisions.append('Parse the JSON source against the selected XSD and forward its structured output from Router.')
            if prior_parser and prior_parser['config'].get('jsonStyle'):
                parse_config['jsonStyle'] = prior_parser['config']['jsonStyle']
    else:
        parse_config['unwrapDocumentEnvelope'] = False
    map_config = {'mappings': assets['rules'], 'sourceSchema': assets['sourceMapping'], 'validateOutput': True,
                  'sampleSource': {'format': parser_kind, 'rootArray': source_shape.get('type') == 'array'}}
    if assets.get('lookupTables'):
        project['lookup_tables'] = assets['lookupTables']
    if source_kind == 'json' and assets['sourceMapping'] is not source_shape:
        map_config['sampleSource']['rootDocument'] = True
    if json_on_xsd:
        map_config['sampleSource'].update(xsdJson=True, xsdTreeOutput=True, rootElement=source_root,
                                          jsonStyle=parse_config.get('jsonStyle') or 'None')
    if source_xsd:
        map_config.update(sourceSchemaId=source_schema['id'], sourceSchemaText=source_xsd,
                          xmlSourceSchemaPath=source_schema.get('source_path') or source_schema['name'])
    child = [_step('Start', 'start', {}, 0), _step('Parse-Source', parser_kind, parse_config, 1)]
    if map_config['sampleSource'].get('rootDocument'):
        child.append(_step('Prepare-Source-Records' if 'array' in _json_root_kinds(source_shape) else 'Prepare-Source-Value', 'basic', {
            'operation': 'assign', 'variable': 'sourceRecords', 'inputMappings': {'value': '${last}'},
        }, len(child)))
    document = '${last}'
    if target_xsd:
        map_config.update(targetSchemaId=target_schema['id'], targetSchemaText=target_xsd, nativeXmlOutput=True)
        document = '${last.xmlString}'
    elif assets['targetMapping'] is not target_shape:
        map_config['targetSchema'] = assets['targetMapping']
        document = '${last.value}'
    else:
        map_config.update(targetSchemaId=target_schema['id'], targetSchema=target_shape)
    child.append(_step('Map-Fields', 'mapper', map_config, len(child)))
    child.append(_step('End', 'end', {'inputMappings': {'document': document}}, len(child)))
    tasks.append({'id': child_id, 'name': 'Map-Source-to-Target', 'kind': 'subtask', 'package_path': 'AI-Build',
                  'activities': child, 'transitions': [{'id': f'map-{index}', 'source': a['id'], 'target': b['id'], 'type': 'success'}
                                                       for index, (a, b) in enumerate(zip(child, child[1:]))]})
    successors = {edge['target'] for edge in edges if edge['source'] == marker['id'] and edge.get('type', 'success') == 'success'}
    passthrough = {node['id'] for node in activities if node['type'] == 'log'}
    while successors and successors <= passthrough:
        passthrough.difference_update(successors)
        successors = {edge['target'] for edge in edges if edge['source'] in successors and edge.get('type', 'success') == 'success'}
    media = 'application/xml' if target_kind == 'xml' else 'application/json'
    for item in activities:
        if item['id'] not in successors:
            continue
        if operation(item) in DESTINATIONS and not (item['type'] == 'http_response' and 'body' in item['config']):
            _wire_document(item, '${last.document}', media)
        elif item['type'] == 'end':
            item['config']['inputMappings'] = {'result': '${last.document}'}
    if proposal.get('deliveryChecks'):
        if not any(operation(item) in QUEUE_RECEIVERS for item in activities):
            raise ValueError('Place the schema transformation in the confirmed-delivery receiver task.')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', marker['id']):
        raise ValueError('Use a transformation identifier with letters, numbers, hyphens or underscores.')
    # Later destinations must still receive the document after a publisher
    # returns a delivery receipt, even when a log separates the publishers.
    document = '${activities.' + marker['id'] + '.output.document}'
    by_id = {item['id']: item for item in activities}
    outgoing = {}
    for edge in edges:
        if edge.get('type', 'success') == 'success':
            outgoing.setdefault(edge['source'], []).append(edge['target'])
    pending = list(successors)
    visited = set()
    while pending:
        identifier = pending.pop()
        if identifier in visited:
            continue
        visited.add(identifier)
        item = by_id[identifier]
        if operation(item) in DESTINATIONS:
            if identifier not in successors and not (item['type'] == 'http_response' and 'body' in item['config']):
                _wire_document(item, document, media)
        elif item['type'] not in ('log', 'confirm'):
            continue
        pending.extend(outgoing.get(identifier, ()))
    if proposal.get('provider') == 'local-blueprint':
        deliveries = _isolate_delivery(tasks, main, operation, successors, media)
        if deliveries:
            decisions.append(f'Group {deliveries} consecutive delivery steps so each receives the same mapped document.')
    project['schemas'] = [*project.get('schemas', []), *assets['schemas']]
    explicit_count, workbook_count = assets['mappingRows'], assets['workbookRows']
    evidence = []
    if workbook_count:
        evidence.append(f'{workbook_count} workbook rows')
    if explicit_count > workbook_count:
        evidence.append(f'{explicit_count - workbook_count} field instructions')
    proposal['summary'] += ' Added one schema mapping subtask using ' + (
        ' and '.join(evidence) if evidence else 'high-confidence field matches') + '.'
    proposal['assetFindings'] = assets['findings']
    proposal['planningDecisions'] = decisions
    return proposal


async def test_mapping_samples(proposal, samples, target_shape, *, environment='local'):
    from .ai_output_check import first_output_difference
    from .models import Project
    from .runtime import WorkflowRuntime

    data = proposal['project']
    task = next(item for item in data['tasks'] if item['id'] == MAPPING_TASK_ID)
    preview = Project(id='ai-mapping-preview', name='AI Mapping Preview', tasks=[task], schemas=data['schemas'],
                      lookup_tables=data.get('lookup_tables', {}), active_environment=environment)
    xml = next(activity['config'].get('nativeXmlOutput') for activity in task['activities'] if activity['type'] == 'mapper')
    if xml:
        # AI Build mapping paths wrap the selected XSD element in an object.
        # The XML comparator starts at the element itself.
        target_shape = next(iter(target_shape['properties'].values()))
    results = []
    for sample in samples:
        result = await WorkflowRuntime().run(preview.tasks[0], sample.content, project=preview)
        if result.status != 'completed':
            message = next((entry['message'] for entry in reversed(result.logs)
                            if entry.get('level') == 'ERROR' and entry.get('kind') != 'lifecycle'),
                           'The sample did not pass the generated mapping.')
            results.append({'name': sample.name, 'status': 'failed', 'message': str(message)[:1000]})
            continue
        document = result.output.get('document')
        body = document if xml else json.dumps(document, indent=2, ensure_ascii=False)
        format_name = 'xml' if xml else 'json'
        output = {'format': format_name.upper(), 'output': body[:65536], 'truncated': len(body) > 65536}
        if sample.expected:
            difference = 'Expected output format must match the generated output format.'
            if sample.expected.format == format_name:
                try:
                    difference = first_output_difference(sample.expected.content, body, format_name, target_shape)
                except (ValueError, etree.Error, RecursionError, ArithmeticError) as error:
                    difference = f'Invalid comparison document: {error}'
            if difference:
                results.append({'name': sample.name, 'status': 'failed', 'message': difference[:1000], 'actual': output})
                continue
            output['expectedMatched'] = True
        results.append({'name': sample.name, 'status': 'passed', **output})
    return results
