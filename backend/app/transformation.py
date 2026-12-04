"""Portable transformation assets, regression tests and bounded batch execution."""
import copy
import hashlib
import json
import time
from itertools import islice
from .mapper import execute, flatten_schema, validate_output


def _sample_document(config, value, sample_format=None):
    source = config.get('sampleSource') or {}
    source_schema = config.get('sourceSchemaText') or config.get('sourceSchema')
    xsd = isinstance(source_schema, str) and source_schema.lstrip().startswith('<')
    input_value = value
    if source.get('stageInput') and isinstance(value, dict) and {'request', 'value', 'original', 'transactionId'} <= value.keys():
        value = value['request']
    else:
        generated_xml = xsd and source.get('format') == 'xml'
        parsed_xml = isinstance(value, dict) and {'xmlString', 'root', 'value'} <= value.keys()
        xml_text = sample_format != 'json' and isinstance(value, str) and value.lstrip('\ufeff \r\n\t').startswith('<')
        if not parsed_xml and not xml_text and (source.get('xsdJson') or generated_xml):
            from .data_formats import DataFormats
            from .faults import MinaFault
            from .xsd_catalog import schema_selection

            formats = DataFormats()
            parser = {
                'jsonString': value, 'schemaText': source_schema, 'schemaType': 'XSD',
                'rootElement': (source.get('rootElement') or schema_selection(source_schema)[1]).removeprefix('{}'),
                'jsonStyle': source.get('jsonStyle') or 'None',
                'xsdTreeOutput': generated_xml or source.get('xsdTreeOutput', False),
                'includeStructuredDocument': source.get('includeStructuredDocument', False),
                'validateOutput': True, 'unwrapDocumentEnvelope': False,
                '_formatSchemaPath': config.get('xmlSourceSchemaPath', ''),
                '_formatSchemaAssets': (config.get('xmlSchemaDocuments') or {}).items(),
            }
            try:
                value = formats.json_activity(parser, {'last': value})
            except (ValueError, TypeError, MinaFault) as error:
                bundle = formats.schema_bundle(parser, {}, source_schema)
                root = parser['rootElement'] or formats.schema_root_name(source_schema, bundle)
                if not generated_xml or not isinstance(value, dict) or set(value) != {root.rsplit('}', 1)[-1]}:
                    raise ValueError(f'Test input does not match the source XSD: {error}') from error
                try:
                    value = formats.json_activity({**parser, 'jsonStyle': 'With root'}, {'last': value})
                except (ValueError, TypeError, MinaFault) as wrapped_error:
                    raise ValueError(f'Test input does not match the source XSD: {wrapped_error}') from wrapped_error
            if generated_xml and not source.get('includeStructuredDocument'):
                value = formats.parse_xml(value['xmlString'], schema=source_schema, nil_as_null=True,
                                          bundle=formats.schema_bundle(parser, {}, source_schema))
        elif (xml_text and
                (source.get('format') == 'xml' or source.get('stageInput') or config.get('sourceSchema') or config.get('sourceSchemaText')) and
                not (config.get('xmlStylesheet') or config.get('generatedXmlBinding') or config.get('sourceCoercions'))):
            from .data_formats import DataFormats

            formats = DataFormats()
            if xsd:
                value = formats.parse_xml_activity({
                    'xmlString': value, 'schemaText': source_schema, 'validateOutput': True, 'nilAsNull': True,
                    'includeStructuredDocument': source.get('includeStructuredDocument', False),
                    '_formatSchemaPath': config.get('xmlSourceSchemaPath', ''),
                    '_formatSchemaAssets': (config.get('xmlSchemaDocuments') or {}).items(),
                }, {'last': value})
            else:
                from .mapper_xml import parse_xml

                root = parse_xml(value)
                name = root.tag.rsplit('}', 1)[-1]
                shape = (source_schema.get('properties') or {}).get(name) if isinstance(source_schema, dict) else None
                parsed = formats.xml_element_value(root, local_names=True, shape=shape, nil_as_null=True)
                value = {name: parsed, 'value': parsed, 'xmlString': value, 'root': root.tag}
        if source.get('includeStructuredDocument') and isinstance(value, dict) and {'root', 'xmlString'} <= value.keys():
            value = value.get('structuredDocument', value)
        input_value = {'request': value, 'value': value, 'original': input_value} if source.get('stageInput') else value
    shape = config.get('sourceSchema')
    properties = shape.get('properties') if isinstance(shape, dict) else None
    array_field = properties.get('value') if isinstance(properties, dict) else None
    array_view = isinstance(array_field, dict) and array_field.get('type') == 'array'
    wrap = source.get('rootDocument') or isinstance(value, list) and (source.get('rootArray') or array_view)
    working = {'value': value} if wrap else value
    if source.get('format') == 'json' and not xsd and shape:
        from .schema_validation import schema_errors

        if errors := schema_errors(working, shape):
            raise ValueError('Test input does not match the source JSON Schema: ' + '; '.join(errors))
    document = {**(working if isinstance(working, dict) else {}), 'input': input_value, 'last': working}
    if working is not value:
        document['vars'] = {'sourceRecords': value}
    return document


def test_mapping(config, value, *, executor=execute, collect_rule_errors=False, sample_format=None):
    # Tests emulate the selected upstream output, without invoking connectors.
    document = _sample_document(config, value, sample_format)
    xml_binding = bool(config.get('xmlStylesheet') or config.get('generatedXmlBinding') or
                       config.get('nativeOnly') and config.get('nativeXmlOutput'))
    diagnostics = {}
    options = {**config, '_mapperSample': True, '_mappingDiagnostics': diagnostics if collect_rule_errors else None}
    if not xml_binding: options['validateOutput'] = False
    result = executor(document, config.get('mappings', []), options)
    schema = config.get('targetSchema') or config.get('targetSchemaText')
    errors = validate_output(result, schema, xsd_options=config) if not xml_binding and config.get('validateOutput', True) else []
    return {'output': result, 'valid': not errors, 'validationErrors': errors, **diagnostics}


def case_json(case, field):
    if field + 'Json' not in case:
        return case[field]
    text = case[field + 'Json']
    if not isinstance(text, str) or len(text) > 64 * 1024:
        raise ValueError(f'{field.capitalize()} JSON must be text of at most 65,536 characters')
    return json.loads(text)


def differences(expected, actual, path='$', limit=100):
    """JSON-pointer-like field differences; absent is distinct from null."""
    result = []
    def add(kind, current, wanted=None, received=None):
        if len(result) < limit: result.append({'path': current, 'kind': kind, 'expected': wanted, 'actual': received})
    def walk(wanted, received, current):
        if len(result) >= limit: return
        if isinstance(wanted, dict) and isinstance(received, dict):
            for key in sorted(wanted.keys() | received.keys()):
                child = current + '/' + str(key).replace('~', '~0').replace('/', '~1')
                if key not in received: add('missing', child, wanted[key])
                elif key not in wanted: add('unexpected', child, received=received[key])
                else: walk(wanted[key], received[key], child)
        elif isinstance(wanted, list) and isinstance(received, list):
            for index in range(max(len(wanted), len(received))):
                child = f'{current}/{index}'
                if index >= len(received): add('missing', child, wanted[index])
                elif index >= len(wanted): add('unexpected', child, received=received[index])
                else: walk(wanted[index], received[index], child)
        elif type(wanted) is not type(received) and not (type(wanted) in (int, float) and type(received) in (int, float)) or wanted != received:
            add('changed', current, wanted, received)
    walk(expected, actual, path)
    return result


def run_cases(config, cases=None):
    cases = config.get('testCases', []) if cases is None else cases
    if not isinstance(cases, list) or len(cases) > 200: raise ValueError('A suite supports up to 200 test cases')
    results = []
    deadline = time.monotonic() + min(300, max(1, float(config.get('maxSuiteMs') or 30000) / 1000))
    for index, case in enumerate(cases):
        if time.monotonic() >= deadline: raise ValueError('Transformation suite deadline exceeded')
        if not isinstance(case, dict): raise ValueError('Each test case must be an object')
        name = case.get('name') or f'Case {index + 1}'
        expected_error = case.get('expectedError')
        if 'expectedError' in case:
            if not isinstance(expected_error, str) or not expected_error.strip() or len(expected_error) > 512:
                raise ValueError(f'{name}: enter an expected error of at most 512 characters')
            if 'expected' in case or 'expectedJson' in case:
                raise ValueError(f'{name}: choose either expected output or an expected error')
        elif 'expected' not in case and 'expectedJson' not in case:
            raise ValueError(f'{name}: expected output is required')
        try:
            sample = case_json(case, 'input') if 'inputJson' in case else case.get('input')
            expected = case_json(case, 'expected') if not expected_error else None
        except Exception as error:
            results.append({'name': name, 'passed': False, 'differences': [], 'error': str(error)})
            continue
        try:
            mapped = test_mapping(config, sample)
        except Exception as error:
            passed = isinstance(error, ValueError) and bool(expected_error and expected_error.casefold() in str(error).casefold())
            results.append({'name': name, 'passed': passed, 'differences': [], 'error': str(error)})
            continue
        changes = [] if expected_error else differences(expected, mapped['output'])
        passed = (any(expected_error.casefold() in error.casefold() for error in mapped['validationErrors'])
                  if expected_error else mapped['valid'] and not changes)
        result = {'name': name, **mapped, 'differences': changes, 'passed': passed}
        if expected_error and not passed:
            result['error'] = f'Expected a mapping or validation error containing: {expected_error}'
        results.append(result)
    return {'passed': all(result['passed'] for result in results), 'count': len(results), 'results': results}


def schema_impact(previous, current, mappings=None):
    old, new = ({field['path']: field for field in flatten_schema(schema)} for schema in (previous, current))
    removed = sorted(old.keys() - new.keys())
    changed = [{'path': path, 'before': old[path], 'after': new[path]} for path in sorted(old.keys() & new.keys())
               if any(old[path].get(key) != new[path].get(key) for key in ('type', 'required', 'repeating'))]
    changed_paths = set(removed) | {field['path'] for field in changed}
    affected = [rule['target'] for rule in mappings or [] if rule.get('target') in changed_paths]
    def contract(value):
        if isinstance(value, str):
            try: return json.loads(value)
            except ValueError: return value
        return value
    contract_changes = differences(contract(previous), contract(current), path='schema', limit=100)
    return {'added': sorted(new.keys() - old.keys()), 'removed': removed, 'changed': changed,
            'affectedTargets': sorted(set(affected)), 'contractChanges': contract_changes}


ASSET_KEYS = ('mappings', 'targetSchema', 'targetSchemaText', 'sourceSchema', 'sourceSchemaText', 'lookupTables', 'testCases', 'maxIterations', 'maxExecutionMs', 'maxOutputSizeKb', 'nullPolicy', 'typeCoercion', 'customFunctions', 'copyNil', 'removeEmptyStructures', 'trimStrings', 'defaultValue', 'onMappingError', 'validateOutput', 'maxSuiteMs', 'maxBatchSizeKb', 'xmlSource', 'xmlStylesheet', 'xmlNamespaces', 'xmlVariables', 'sourceTypeOverrides', 'xpathVersion', 'nativeXmlOutput')
ASSET_KEYS += ('generatedXmlBinding', 'xmlBindingPreferences', 'xmlTargetSchemaPath', 'xmlSchemaDocuments', 'sourceCoercions')


def template(config, name, version):
    if not isinstance(name, str) or not isinstance(version, str) or not name.strip() or not version.strip(): raise ValueError('Template name and version are required')
    content = {key: copy.deepcopy(config[key]) for key in ASSET_KEYS if key in config}
    encoded = json.dumps(content, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    if len(encoded) > 2 * 1024 * 1024: raise ValueError('Transformation template exceeds 2 MB')
    return {'format': 'mina-transformation-template', 'formatVersion': 1, 'name': name, 'version': version,
            'sha256': hashlib.sha256(encoded).hexdigest(), 'config': content}


def read_template(asset):
    if not isinstance(asset, dict): raise ValueError('Template must be an object')
    if asset.get('format') != 'mina-transformation-template' or asset.get('formatVersion') != 1: raise ValueError('Unsupported transformation template')
    config = asset.get('config')
    if not isinstance(config, dict) or set(config) - set(ASSET_KEYS): raise ValueError('Invalid template configuration')
    expected = template(config, asset.get('name'), asset.get('version'))
    if asset.get('sha256') != expected['sha256']: raise ValueError('Transformation template checksum does not match')
    return copy.deepcopy(config)


def execute_batches(records, config, batch_size=100):
    """Consume an iterator lazily, retaining at most one batch of mapped records."""
    if not 1 <= batch_size <= 10000: raise ValueError('Batch size must be between 1 and 10000')
    iterator = iter(records)
    maximum_bytes = int(config.get('maxBatchSizeKb') or 16384) * 1024
    if maximum_bytes < 1024: raise ValueError('Batch memory limit must be at least 1 KB')
    config = {**config, 'maxOutputSizeKb': config.get('maxOutputSizeKb') or 1024}
    while True:
        batch = []; consumed = 0
        for value in islice(iterator, batch_size):
            consumed += len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode())
            if consumed > maximum_bytes: raise ValueError('Batch input exceeds memory limit; reduce batch size')
            batch.append(value)
        if not batch: return
        result = []
        for value in batch:
            mapped = test_mapping(config, value)
            consumed += len(json.dumps(mapped, ensure_ascii=False, allow_nan=False).encode())
            if consumed > maximum_bytes: raise ValueError('Batch input/output exceeds memory limit; reduce batch size')
            result.append(mapped)
        yield result
