"""Resolve explicitly supplied design assets and compile reviewed mapping rules."""
from __future__ import annotations

import ast
import base64
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path, PurePosixPath
import re
from zipfile import BadZipFile, ZipFile

from lxml import etree

from .ai_activity_catalog import SOURCE_OUTPUTS
from .ai_builder import QUEUE_RECEIVERS
from .data_formats import DataFormats
from .faults import MinaFault
from .mapper import rewrite_references, validate_mapping_rules
from .mapper_assistant import fields, plan
from .xsd_catalog import SELECTION, SchemaGraph, asset_path
from .xsd_openapi import XsdProjection


MAX_ASSET = 2 * 1024 * 1024
MAPPING_TASK_ID = 'ai-contract-mapping'
EXTENSIONS = {'.xsd', '.json', '.schema', '.xlsx'}
REFERENCE = re.compile(r'''["'`]([^"'`\r\n]+?\.(?:xsd|json|schema|xlsx))["'`]|(?<![\w./\\:-])([^\s"'`(),;]+?\.(?:xsd|json|schema|xlsx))(?=$|[\s),;.])''', re.IGNORECASE)


def _key(path):
    return PurePosixPath(str(path).replace('\\', '/')).name.casefold()


def references(text):
    result = []
    for match in REFERENCE.finditer(text):
        name = match.group(1) or match.group(2)
        prefix = text[max(0, match.start()-45):match.start()]
        schema_label = re.search(r'\b(?:schema|contract)(?:\s+(?:file|path))?(?:\s+(?:is|at|from))?\s*[:=]?\s*$', prefix, re.I)
        if name.lower().endswith('.json') and not name.lower().endswith('.schema.json') and not schema_label:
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

def _uploaded_assets(uploads):
    files, paths = {}, {}
    for item in uploads:
        key = _key(item.name)
        if key in files or Path(key).suffix not in EXTENSIONS:
            raise ValueError('Attach distinct XSD, JSON Schema or XLSX filenames.')
        content = base64.b64decode(item.content, validate=True)
        if len(content) > MAX_ASSET:
            raise ValueError(f'{key} exceeds the 2 MiB design asset limit.')
        files[key], paths[key] = content, item.name
    return files, paths


def _xsd_catalog(schemas, workspace_schemas):
    catalog = {asset_path(item['source_path']): item for item in schemas if item['source_path'].lower().endswith('.xsd')}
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
        projection = XsdProjection(graph.root, graph)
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
        if not isinstance(shape, dict) or not ('properties' in shape or '$ref' in shape):
            raise ValueError(f'{asset["name"]} must be a JSON Schema with an object root.')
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


def _check_rule_fields(condition, source_shape, location):
    def check_request(reference):
        prefix = '${input.request.'
        if reference.startswith(prefix):
            path = reference[len(prefix):-1]
            if _closed_path_missing(source_shape, path.split('.')):
                raise ValueError(f'{location}: request field {path} is not in the source schema.')
        return reference

    if source_shape:
        rewrite_references(condition, check_request)


def _read_rule_sheet(sheet, source_shape):
    if (sheet.max_row or 0) > 251 or (sheet.max_column or 0) > 64:
        raise ValueError(f'{sheet.title} supports up to 250 rules and 64 columns.')
    rows = sheet.iter_rows(max_col=64)
    titles = [str(cell.value or '').strip().casefold() for cell in next(rows, ())]
    condition_names = ('condition', 'reject when', 'filter when', 'fail when')
    conditions = [index for index, title in enumerate(titles) if title in condition_names]
    messages = [index for index, title in enumerate(titles) if title in ('message', 'reason')]
    if len(conditions) != 1 or len(messages) > 1:
        raise ValueError(f'{sheet.title} needs one Condition column and may include one Message column.')
    for index, row in enumerate(rows, 2):
        condition, message = row[conditions[0]], row[messages[0]] if messages else None
        if condition.value in (None, '') and (message is None or message.value in (None, '')):
            continue
        if index > 251:
            raise ValueError(f'{sheet.title} supports up to 250 rules.')
        if any(cell.data_type == 'f' or cell.value is not None and not isinstance(cell.value, str)
               for cell in (condition, message) if cell is not None) or not str(condition.value or '').strip():
            raise ValueError(f'{sheet.title} row {index} needs a literal Condition and optional Message.')
        from .ai_build_stages import compile_condition
        location = f'{sheet.title} row {index}'
        compiled = compile_condition(condition.value.strip(), location)

        _check_rule_fields(compiled, source_shape, location)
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
                    if b'\0' in xml or re.search(rb'<!\s*(DOCTYPE|ENTITY)\b', xml, re.I):
                        raise ValueError('The workbook contains unsupported XML declarations or encoding.')
        return load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
    except (BadZipFile, InvalidFileException, OSError, KeyError, etree.Error) as exc:
        raise ValueError('Select a readable .xlsx mapping workbook.') from exc


def _mapping_sheets(book):
    return [sheet.title for sheet in book.worksheets if sheet.title.strip().casefold() not in RULE_SHEETS]


def inspect_assets(uploads, workspace_schemas=()):
    files, paths = _uploaded_assets(uploads)
    schemas = {}
    result = {}
    for key, path in paths.items():
        if key.endswith('.xsd'):
            try:
                schemas[key] = _schema_document(path, files[key])
            except ValueError as exc:
                result[path] = {'error': str(exc)}
    catalog = _xsd_catalog(schemas.values(), workspace_schemas)
    for key, path in paths.items():
        try:
            if key in schemas:
                _, _, roots = _xsd_roots(schemas[key], catalog)
                result[path] = {'roots': [{'id': ident, 'label': f'{name} ({namespace})' if namespace else name}
                                          for ident, (name, namespace, _) in roots.items()]}
            elif key.endswith('.xlsx'):
                with closing(_open_workbook(files[key])) as book:
                    result[path] = {'worksheets': _mapping_sheets(book)}
        except (ValueError, etree.Error) as exc:
            result[path] = {'error': str(exc)}
    return result


def _workbook(content, sheet_name, stage_rules, source_shape=None, *, selected_sheet=False):
    with closing(_open_workbook(content)) as book:
        mapping_sheets = _mapping_sheets(book)
        if sheet_name and (mapping_sheets or selected_sheet) and sheet_name not in mapping_sheets:
            raise ValueError(f'Mapping worksheet {sheet_name} was not found.')
        for sheet in book.worksheets:
            if key := RULE_SHEETS.get(sheet.title.strip().casefold()):
                stage_rules[key].extend(_read_rule_sheet(sheet, source_shape))
                if len(stage_rules[key]) > 250:
                    raise ValueError(f'Use at most 250 {key} rules across the attached workbooks.')
        if not mapping_sheets:
            return
        sheet = book[sheet_name or mapping_sheets[0]]
        if sheet.max_row and sheet.max_row > 5001 or sheet.max_column and sheet.max_column > 64:
            raise ValueError('A mapping worksheet supports up to 5,000 rows and 64 columns.')
        rows = sheet.iter_rows(max_col=64)
        normals = [re.sub(r'[^a-z]', '', str(cell.value or '').lower()) for cell in next(rows, ())]
        columns = []
        for role in ('source', 'target'):
            matches = [idx for idx, label in enumerate(normals) if label in (role, role+'field', role+'path', role+'element', role+'xpath')]
            if len(matches) != 1:
                raise ValueError('Use one Source Field and one Target Field column in the mapping worksheet.')
            columns.append(matches[0])
        transforms = [idx for idx, label in enumerate(normals) if label in ('transformation', 'transform', 'function')]
        if len(transforms) > 1:
            raise ValueError('Use at most one Transformation column in the mapping worksheet.')
        for index, row in enumerate(rows, 2):
            if index > 5001:
                raise ValueError('A mapping worksheet supports up to 5,000 rows.')
            cells = [row[column] for column in columns]
            if all(cell.value in (None, '') for cell in cells):
                continue
            if any(not isinstance(cell.value, str) or cell.data_type == 'f' or not cell.value.strip() for cell in cells):
                raise ValueError(f'Workbook row {index} needs literal source and target field paths.')
            transform = row[transforms[0]] if transforms else None
            if transform and (transform.data_type == 'f' or transform.value is not None and not isinstance(transform.value, str)):
                raise ValueError(f'Workbook row {index} needs a literal transformation name.')
            names = {'trim': 'trim', 'uppercase': 'upperCase', 'lowercase': 'lowerCase'}
            operation = str(transform.value or '').strip() if transform else ''
            normalized = re.sub(r'[\s_-]', '', operation.lower())
            yield index, *(cell.value.strip() for cell in cells), names.get(normalized, operation)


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
        tree = ast.parse(re.sub(r'\$\{([^{}]+)\}', bind, text), mode='eval')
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
            return repr(node.value)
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
    matches = [name for name in known if name.endswith('.'+path)]
    if len(matches) == 1:
        return matches[0]
    raise ValueError(f'Workbook row {row} has an unknown or ambiguous {role} field: {path}.')


def prepare_assets(requirement, uploads=(), workspace_schemas=(), project_root=None, *, declared_rules=(), file_roles=None):
    stage_rules = {name: [] for name in RULE_SHEETS.values()}
    for stage, condition, reason, location in declared_rules:
        stage_rules[stage].append((condition, reason))
        if len(stage_rules[stage]) > 250:
            raise ValueError(f'{location}: use at most 250 rules per stage.')
    mentioned = references(requirement)
    if not uploads and not mentioned and not file_roles:
        return {'stageRules': stage_rules} if declared_rules else None
    workspace_files = {}
    workspace_names = {}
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
            expected = 'XLSX workbook' if workbook else 'XSD or JSON Schema'
            raise ValueError(f'Select an uploaded {expected} for {role}.')
        return key

    roles = {}
    chosen_books = None
    chosen_sheets = {}
    if file_roles:
        if file_roles.source_schema or file_roles.target_schema:
            if not file_roles.source_schema or not file_roles.target_schema:
                raise ValueError('Select both the source schema and target schema in Design file roles.')
            roles = {'source': uploaded_role(file_roles.source_schema, 'Source schema'),
                     'target': uploaded_role(file_roles.target_schema, 'Target schema')}
        if file_roles.mapping_workbooks is not None:
            chosen_books = list(dict.fromkeys(uploaded_role(name, 'Mapping workbooks', workbook=True)
                                              for name in file_roles.mapping_workbooks))
        for name, worksheet in file_roles.mapping_worksheets.items():
            key = uploaded_role(name, 'Mapping worksheet', workbook=True)
            if key in chosen_sheets or chosen_books is not None and key not in chosen_books:
                raise ValueError(f'Select one worksheet for the included workbook {name}.')
            chosen_sheets[key] = worksheet
        for role in ('source', 'target'):
            if getattr(file_roles, f'{role}_root') and (role not in roles or not roles[role].endswith('.xsd')):
                raise ValueError(f'Select an uploaded XSD as the {role} schema before choosing a root.')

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
    books = chosen_books if chosen_books is not None else [
        name for name in dict.fromkeys([*names, *selected]) if suffix(name) == '.xlsx']
    sheet = re.search(r'(?:\bmapping\s+sheet|^\s*sheet)\s*[:=]\s*["`\']([^"`\']+)["`\']', requirement, re.I | re.M)
    for name, position in resolved:
        prefix = requirement[max(0, position-65):position]
        role = re.search(r'\b(source|target)(?:\s+(?:xsd|schema|contract)(?:\s+(?:file|path))?)?(?:\s+(?:is|at|from))?\s*[:=]?\s*$', prefix, re.I)
        if role and name in schema_names:
            key = role[1].lower()
            if key in roles and roles[key] != name:
                raise ValueError(f'Identify exactly one {key} schema per mapping stage.')
            roles[key] = name
    if not books and not schema_names:
        return {'stageRules': stage_rules} if declared_rules else None
    if books and not schema_names:
        if chosen_sheets:
            raise ValueError('Attach source and target schemas to use the selected mapping worksheets.')
        if sheet:
            raise ValueError(f'Attach source and target schemas to use mapping worksheet {sheet[1]}.')
        for book in books:
            try:
                if list(_workbook(load(book), '', stage_rules)):
                    raise ValueError('Attach the source and target schemas when the workbook contains field mappings.')
            except ValueError as exc:
                raise ValueError(f'{schema_paths[book]}: {exc}') from exc
        if not any(stage_rules.values()):
            raise ValueError('The attached workbook has no filter or validation rules.')
        return {'stageRules': stage_rules}
    if len(roles) == 2:
        primary = [roles['source'], roles['target']]
    elif len(schema_names) == 2:
        primary = list(schema_names)
        if roles.get('source') == primary[1] or roles.get('target') == primary[0]:
            primary.reverse()
    else:
        raise ValueError('Identify one source schema and one target schema in the requirement.')
    named_schemas = {name: _schema_document(schema_paths[name], load(name))
                     for name in dict.fromkeys([*primary, *(key for key in [*schema_names, *selected] if suffix(key) == '.xsd')])}
    schemas = list(named_schemas.values())
    catalog = _xsd_catalog(schemas, workspace_schemas)
    def selected_root(role):
        value = getattr(file_roles, f'{role}_root', None)
        if value:
            return value
        match = re.search(r'\b'+role+r'\s+root\s*[:=]?\s*["`\']?([\w.-]+)', requirement, re.I)
        return match[1] if match else ''

    contracts = [named_schemas[name] for name in primary]
    source, target = [_contract(asset, selected_root(role), catalog) for asset, role in zip(contracts, ('source', 'target'))]
    for _, condition, _, location in declared_rules:
        _check_rule_fields(condition, source[0], location)
    existing_ids = {item['id'] for item in schemas}
    schemas.extend(catalog[key] for key in sorted(source[-1] | target[-1]) if catalog[key]['id'] not in existing_ids)
    choices, transforms, calculations, origins = {}, {}, {}, {}
    if books:
        known_source, known_target = ({item['path']: item for item in fields(contract[0])} for contract in (source, target))
        for book in books:
            try:
                worksheet = chosen_sheets.get(book, sheet[1] if sheet else '')
                for row, raw_source, raw_target, transform in _workbook(
                        load(book), worksheet, stage_rules, source[0], selected_sheet=book in chosen_sheets):
                    src, dst = _field(raw_source, known_source, row, 'source'), _field(raw_target, known_target, row, 'target')
                    if dst in origins:
                        raise ValueError(f'Workbook row {row} maps target {dst} more than once. First mapped in {origins[dst]}.')
                    origins[dst] = f'{schema_paths[book]}, row {row}'
                    if len(origins) > 5000:
                        raise ValueError('Use at most 5,000 target mappings across the attached workbooks.')
                    if transform and transform not in ('trim', 'upperCase', 'lowerCase'):
                        calculations[dst] = {'target': dst, 'targetType': known_target[dst]['type'], 'enabled': True,
                                             'source': _calculation(transform, known_source, known_target[dst], row, src)}
                    else:
                        choices[dst] = src
                        if transform:
                            transforms[dst] = transform
            except ValueError as exc:
                raise ValueError(f'{schema_paths[book]}: {exc}') from exc
        if not choices and not calculations and not any(stage_rules.values()):
            raise ValueError('The mapping workbook has no field mappings.')
    if sheet and not origins:
        raise ValueError(f'Mapping worksheet {sheet[1]} was not found or has no field mappings.')
    explicit = bool(choices or calculations)
    reviewed = choices.keys() | calculations.keys()
    result = plan(source[0], target[0], list(calculations.values()), choices=choices,
                  threshold=100 if explicit else 85, exact_names=not explicit)
    rules = result['rules']
    if explicit:
        rules = [rule for rule in rules if rule['target'] in reviewed or
                 rule.get('operator') == 'for-each' and any(path.startswith(rule['target']+'.') for path in choices)]
        for rule in rules:
            if rule['target'] in transforms:
                if rule.get('targetType') != 'string':
                    raise ValueError(f'{origins[rule["target"]]}: Transformation for {rule["target"]} requires a scalar string field.')
                rule['functions'] = [transforms[rule['target']]]
    if not rules:
        raise ValueError('No unambiguous field mappings were found. Supply a mapping workbook with explicit paths.')
    errors = validate_mapping_rules(rules, target[0])
    if errors:
        raise ValueError('Generated mapping is invalid: ' + errors[0])
    findings = [f"Review target field {item['target']} ({item['status']})." for item in result['recommendations']
                if item['required'] and (item['status'] in ('ambiguous', 'unmatched') or explicit and item['target'] not in reviewed)]
    decisions = [f'Use {contracts[0]["source_path"]} as the source contract and {contracts[1]["source_path"]} as the target contract.']
    decisions.extend(f'Use worksheet {worksheet} from {schema_paths[book]}.' for book, worksheet in chosen_sheets.items())
    if explicit:
        decisions.append(f'Compile {len(reviewed)} target mappings from {", ".join(schema_paths[book] for book in books)}.')
    linked = sorted(source[-1] | target[-1])
    if linked:
        decisions.append(f'Include the XSD dependencies required by the selected roots ({len(linked)}).')
    return {'schemas': schemas, 'contracts': contracts, 'source': source, 'target': target, 'rules': rules, 'decisions': decisions,
            'workbookRows': len(reviewed), 'findings': findings, 'stageRules': stage_rules}


def _step(identifier, kind, config, position):
    return {'id': identifier, 'name': identifier, 'type': kind, 'config': config,
            'position': {'x': 80 + 200 * position, 'y': 120}}


SOURCES = dict(SOURCE_OUTPUTS)
DESTINATIONS = {('file', 'write'), ('ftp', 'put'), ('sftp', 'put'), ('rest', 'invoke'), ('http', 'request'),
                ('kafka', 'publish'), ('pubsub', 'publish'), ('ems', 'queue_sender'), ('jms', 'send_message'),
                ('sap', 'post_idoc'), ('http_response', 'response'), ('kafka', 'send'), ('ems', 'send'),
                ('ems', 'publish'), ('amqp', 'send'), ('basic', 'sqs_send'), ('basic', 's3_put'), ('basic', 'as2_send')}


def _wire_document(activity, expression, media):
    kind, config = activity['type'], activity['config']
    if kind in ('http_response', 'http', 'rest'):
        field = 'body'
        config['contentType'] = media
    else:
        field = {'file': 'textContent', 'ftp': 'content', 'sftp': 'content', 'sap': 'payload',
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


def attach_mapping(proposal, assets):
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
        target_node = next((node for node in activities if (operation(node) in DESTINATIONS and not is_enrichment(node))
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
    collapsed = _collapse_schema_parser(main, marker, source_kind)
    if collapsed:
        decisions.append(f'Combine {collapsed[0]} with schema validation in the mapping task so the input is parsed once.')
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
        parse_config.update(schemaText=source_xsd, rootElement=source_root)
    map_config = {'mappings': assets['rules'], 'sourceSchema': source_shape, 'validateOutput': True}
    if target_xsd:
        map_config.update(targetSchemaId=target_schema['id'], targetSchemaText=target_xsd, nativeXmlOutput=True)
    else:
        map_config.update(targetSchemaId=target_schema['id'], targetSchema=target_shape)
    finish = {'inputMappings': {'document': '${last.xmlString}' if target_xsd else '${last}'}}
    child = [_step('Start', 'start', {}, 0), _step('Parse-Source', source_kind, parse_config, 1),
             _step('Map-Fields', 'native_map', map_config, 2), _step('End', 'end', finish, 3)]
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
    proposal['summary'] += f' Added one schema mapping subtask using {assets["workbookRows"]} workbook rows.' if assets['workbookRows'] else ' Added one schema mapping subtask using high-confidence field matches.'
    proposal['assetFindings'] = assets['findings']
    proposal['planningDecisions'] = decisions
    return proposal


async def test_mapping_samples(proposal, samples, target_shape):
    from .ai_output_check import first_output_difference
    from .models import Project
    from .runtime import WorkflowRuntime

    data = proposal['project']
    task = next(item for item in data['tasks'] if item['id'] == MAPPING_TASK_ID)
    preview = Project(id='ai-mapping-preview', name='AI Mapping Preview', tasks=[task], schemas=data['schemas'])
    xml = task['activities'][2]['config'].get('nativeXmlOutput')
    if xml:
        # AI Build mapping paths wrap the selected XSD element in an object.
        # The XML comparator starts at the element itself.
        target_shape = next(iter(target_shape['properties'].values()))
    results = []
    for sample in samples:
        result = await WorkflowRuntime().run(preview.tasks[0], sample.content, project=preview)
        if result.status != 'completed':
            message = result.logs[-1]['message'] if result.logs else 'The sample did not pass the generated mapping.'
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
