"""Compile recognized workbook rule text into the native mapping function catalog."""
import ast
from decimal import Decimal, InvalidOperation
import json
import math
import re


MAX_LOOKUP_SHEET_ROWS = 100_000


def number_literal(value, written=None):
    """Render a numeric expression literal without rounding the written digits.

    Python parses 1.123456789012345678901 as a float, whose repr drops digits.
    Keep the float spelling when it is exact (1.50 -> 1.5) so existing rules
    are unchanged, and the written decimal otherwise.
    """
    text = repr(value)
    if type(value) is float and written:
        try:
            exact = Decimal(written.replace('_', ''))
        except InvalidOperation:
            return text
        if exact.is_finite() and exact != Decimal(text):
            return str(exact)
    return text
FORMULA_FUNCTIONS = {
    'if': ('ifThenElse', 3, 3), 'concat': ('concat', 2, 32), 'coalesce': ('coalesce', 2, 16),
    'upper': ('upperCase', 1, 1), 'lower': ('lowerCase', 1, 1), 'trim': ('trim', 1, 1),
    'round': ('roundHalfToEven', 2, 2), 'abs': ('abs', 1, 1), 'normalize': ('normalizeSpace', 1, 1),
    'formatdate': ('formatDate', 2, 2),
}


def inline_lookups(text):
    """Remove local reference data before planning or calling a provider."""
    def pairs(rows):
        result = {}
        for key, value in rows:
            if not key.strip() or key in result:
                raise ValueError('Use unique nonblank keys.')
            result[key] = value
        return result

    tables, lines = {}, []
    for index, line in enumerate(text.splitlines(), 1):
        match = re.fullmatch(r'\s*lookup table\s+([A-Za-z_][A-Za-z0-9_.-]{0,119})'
                             r'(?:\s+for\s+([\w*-]+))?\s*:\s*(.*?)\s*', line, re.I)
        if not match:
            lines.append(line)
            continue
        name, profile, raw = match.groups()
        profile = (profile or '*').lower()
        profile = {'prod':'production', 'all':'*'}.get(profile, profile)
        try:
            if profile not in ('*','local','dev','qa','pre','production'):
                raise ValueError('Unknown lookup environment.')
            values = json.loads(raw, object_pairs_hook=pairs)
            if not isinstance(values, dict) or not 1 <= len(values) <= 5000:
                raise ValueError('Provide a JSON object with 1 to 5,000 entries.')
            layers, kind = tables.get(name, ({}, None))
            if profile in layers:
                raise ValueError('Duplicate table and environment.')
            for value in values.values():
                result = lookup_kind(value)
                if not result or (kind and result != kind):
                    raise ValueError('Use one consistent text, number or boolean value type.')
                kind = result
            layers[profile] = values
            tables[name] = (layers, kind)
        except (ValueError, RecursionError, OverflowError) as exc:
            raise ValueError(f'Requirement line {index}, lookup table {name}: {exc}') from exc
        lines.append('')
    for layers, _ in tables.values():
        layers.setdefault('*', {})
    return '\n'.join(lines), tables


def lookup_kind(value):
    if type(value) in (int, float):
        return 'number' if math.isfinite(value) and abs(value) <= 9007199254740991 else None
    return {str:'string', bool:'boolean'}.get(type(value))


def lookup_sheet_name(title):
    match = re.fullmatch(r'lookup[ -]+([a-z_][\w.-]*)', title.strip(), re.I)
    return match[1] if match else None


def read_lookup_sheet(sheet, tables):
    name = lookup_sheet_name(sheet.title)
    if name in tables:
        raise ValueError(f'Duplicate lookup table {name}. Use distinct names across workbooks.')
    # Formatted blank rows below the table are skipped; only entries count.
    if (sheet.max_row or 0) > MAX_LOOKUP_SHEET_ROWS or (sheet.max_column or 0) > 3:
        raise ValueError(f'{sheet.title}: use Key, Value and optional Environment columns and up to 5,000 entries.')
    rows = sheet.iter_rows(max_row=MAX_LOOKUP_SHEET_ROWS + 1, max_col=3)
    headers = [str(c.value or '').strip().lower() for c in next(rows, ())]
    if headers not in (['key', 'value', ''], ['key', 'value', 'environment']):
        raise ValueError(f'{sheet.title} row 1 needs Key and Value headers and optionally Environment.')
    layers, kind = {'*': {}}, None
    entries = 0
    for index, (key, value, profile) in enumerate(rows, 2):
        if index > MAX_LOOKUP_SHEET_ROWS:
            raise ValueError(f'{sheet.title}: use Key, Value and optional Environment columns and up to 5,000 entries.')
        if key.value is None and value.value is None and profile.value is None:
            continue
        entries += 1
        label = f'{sheet.title} row {index}'
        if entries > 5000 or key.data_type in ('f', 'e') or value.data_type in ('f', 'e'):
            raise ValueError(f'{label}: use literal cells within 5,000 rows.')
        if not isinstance(key.value, str) or not key.value.strip():
            raise ValueError(f'{label}: format the key as text to preserve leading zeros.')
        environment = '*' if profile.value is None else str(profile.value).strip().lower()
        environment = {'prod':'production','all':'*','':'*'}.get(environment, environment)
        if (profile.value is not None and not headers[2]) or environment not in ('*','local','dev','qa','pre','production'):
            raise ValueError(f'{label}: use the Environment column with *, local, dev, qa, pre or production.')
        table = layers.setdefault(environment, {})
        if key.value in table:
            raise ValueError(f'{label}: duplicate key in {name}.')
        result = lookup_kind(value.value)
        if not result or (kind and kind != result):
            raise ValueError(f'{label}: use one consistent value type without blanks.')
        kind = result
        table[key.value] = value.value
    if kind is None:
        raise ValueError(f'{sheet.title}: add at least one lookup entry.')
    tables[name] = (layers, kind)


def lookup_instruction(rule, source):
    """Translate a field instruction into the same checked expression as a workbook formula."""
    match = re.fullmatch(
        r'(?:look\s*up(?:\s+(?:the\s+)?(?:value|code))?\s+(?:in|from)|(?:use\s+)?lookup\s+table)'
        r'\s+(?:the\s+)?(?:lookup\s+table\s+)?["\x60]?([A-Za-z_][A-Za-z0-9_.-]*?)["\x60]?'
        r'(?:\s*,?\s+(?:otherwise|or|if missing|if not found)\s+(?:(?:return|use|default to)\s+)?(.+?))?\.?',
        rule.strip(), re.I)
    if not match:
        return rule
    fallback = match[2]
    args = ['${' + source + '}', json.dumps(match[1])]
    if fallback and fallback.lower() not in ('fail', 'raise an error'):
        try:
            value = json.loads(fallback)
        except ValueError:
            value = fallback
        if type(value) not in (str, bool, float, int) or (type(value) is float and not math.isfinite(value)):
            raise ValueError('Use a text, boolean or numeric lookup fallback.')
        args.append(json.dumps(value, ensure_ascii=False))
    return 'LOOKUP(' + ', '.join(args) + ')'


def workbook_expression(text, resolve, primary, target_type, *, tables=None, used_tables=None):
    """Translate a bounded expression tree into editable DataCompose expressions."""
    if len(text) > 1024:
        raise ValueError('Expression exceeds 1,024 characters.')
    refs = {}
    token = re.compile(r"""(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|\$\{([^{}]+)\}|\b(?:and|or|not)(?=\s*\()|\b(?:if|true|false|null)\b|<>|(?<![=<>!])=(?!=)""", re.I)

    def replace(match):
        if match[1]:
            name = f'_ref{len(refs)}'
            refs[name] = resolve(match[1])
            return name
        return {'if': 'choose', 'true': 'True', 'false': 'False', 'null': 'None', '=': '==',
                '<>': '!=', 'and': 'all_of', 'or': 'any_of', 'not': 'negate'}.get(match[0].lower(), match[0])

    if re.search(r'\b_ref\d+\b', text) or '#' in token.sub('', text):
        raise ValueError('Use field references in braces.')
    source = None
    try:
        source = token.sub(replace, text)
        tree = ast.parse(source, mode='eval')
    except (SyntaxError, RecursionError):
        raise ValueError('Invalid expression syntax. Check field references, quotes and parentheses.') from None
    if len(list(ast.walk(tree))) > 180:
        raise ValueError('Expression is too complex.')
    operators = {ast.Add: 'add', ast.Sub: 'subtract', ast.Mult: 'multiply', ast.Div: 'divide',
                 ast.Eq: 'equal', ast.NotEq: 'notEqual', ast.Gt: 'greaterThan', ast.Lt: 'lessThan',
                 ast.GtE: 'greaterOrEqual', ast.LtE: 'lessOrEqual'}
    used = set()

    def compile_node(node, depth=0):
        if depth > 16:
            raise ValueError('Expression nesting exceeds 16 levels.')
        if isinstance(node, ast.Name) and node.id in refs:
            field = refs[node.id]
            used.add(field['path'])
            return '${last.' + field['path'] + '}', field['type']
        if isinstance(node, ast.Constant):
            value = node.value
            if (type(value) is int and value.bit_length() <= 128) or (type(value) is float and math.isfinite(value)):
                return number_literal(value, ast.get_source_segment(source, node)), 'number'
            if value is None or isinstance(value, (bool, str)):
                return json.dumps(value, ensure_ascii=False), 'null' if value is None else 'boolean' if isinstance(value, bool) else 'string'
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            node = ast.BinOp(ast.Constant(0), ast.Sub() if isinstance(node.op, ast.USub) else ast.Add(), node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in operators:
            name, args = operators[type(node.op)], [node.left, node.right]
        elif isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in operators:
            name, args = operators[type(node.ops[0])], [node.left, node.comparators[0]]
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            key = node.func.id.lower()
            if key in ('ifs', 'switch'):
                args = node.args
                if not 4 <= len(args) <= 18 or len(args) % 2:
                    raise ValueError(f'{key.upper()} needs pairs of tests and results with a final fallback.')
                if key == 'switch':
                    if not isinstance(args[0], ast.Name) or args[0].id not in refs:
                        raise ValueError('SWITCH requires a source field as its first argument.')
                    pairs = [(ast.Compare(args[0], [ast.Eq()], [case]), result)
                             for case, result in zip(args[1:-1:2], args[2:-1:2])]
                else:
                    if not isinstance(args[-2], ast.Constant) or args[-2].value is not True:
                        raise ValueError('End IFS with TRUE and a fallback value.')
                    pairs = list(zip(args[:-2:2], args[1:-2:2]))
                # Reuse IF type checks and lazy evaluation. Never evaluate Excel code.
                branch = args[-1]
                for condition, result in reversed(pairs):
                    branch = ast.Call(ast.Name('choose', ast.Load()), [condition, result, branch], [])
                return compile_node(branch, depth)
            if key in ('lookup', 'lookuptable', 'requirelookup'):
                args = node.args
                if len(args) not in (2, 3) or (key == 'requirelookup' and len(args) != 2) or not isinstance(args[1], ast.Constant) or not isinstance(args[1].value, str):
                    raise ValueError('Use LOOKUP(field, "table", optionalFallback) or REQUIRELOOKUP(field, "table").')
                table_name = args[1].value
                if table_name not in (tables or {}):
                    raise ValueError(f'Missing lookup worksheet "Lookup {table_name}". Table names are case-sensitive.')
                table, result = tables[table_name]
                field, field_type = compile_node(args[0], depth + 1)
                if field_type != 'string':
                    raise ValueError('Lookup keys must be text.')
                if used_tables is not None:
                    used_tables[table_name] = table
                values = [field, json.dumps(table_name, ensure_ascii=False)]
                if len(args) == 3:
                    fallback, fallback_type = compile_node(args[2], depth + 1)
                    if fallback_type == 'integer':
                        fallback_type = 'number'
                    if fallback_type not in (result, 'null'):
                        raise ValueError(f'Fallback for {table_name} must be {result}.')
                    values.append(fallback)
                operator = 'requireLookup' if key != 'lookuptable' and len(args) == 2 else 'lookupTable'
                return f'{operator}({", ".join(values)})', result
            if key in ('all_of', 'any_of', 'negate'):
                if not (len(node.args) == 1 if key == 'negate' else 2 <= len(node.args) <= 8):
                    raise ValueError('NOT needs one condition. AND and OR need two to eight conditions.')
                parts = [compile_node(arg, depth + 1) for arg in node.args]
                if any(kind != 'boolean' for _, kind in parts):
                    raise ValueError('AND, OR and NOT require boolean conditions.')
                expr = parts[-1][0]
                if key == 'negate':
                    return f'not({expr})', 'boolean'
                for condition, _ in reversed(parts[:-1]):
                    expr = (f'ifThenElse({condition}, {expr}, false)' if key == 'all_of'
                            else f'ifThenElse({condition}, true, {expr})')
                return expr, 'boolean'
            spec = FORMULA_FUNCTIONS.get('if' if key == 'choose' else key)
            if not spec or not spec[1] <= len(node.args) <= spec[2]:
                raise ValueError(f'Unsupported function or argument count for {node.func.id}.')
            name, args = spec[0], node.args
        else:
            raise ValueError('Unsupported expression. Use named functions, comparisons and arithmetic.')
        compiled = [compile_node(arg, depth + 1) for arg in args]
        types = ['number' if kind == 'integer' else kind for _, kind in compiled]
        if name in ('add', 'subtract', 'multiply', 'divide', 'abs', 'roundHalfToEven'):
            if set(types) != {'number'}:
                raise ValueError(f'{name} requires numeric operands.')
            if name == 'roundHalfToEven' and not (isinstance(args[1], ast.Constant) and type(args[1].value) is int and 0 <= args[1].value <= 12):
                raise ValueError('ROUND precision must be an integer from 0 to 12.')
            result = 'number'
        elif name in ('ifThenElse', 'coalesce'):
            if name == 'ifThenElse' and types[0] != 'boolean':
                raise ValueError('IF needs a boolean condition.')
            branches = set(types[1:] if name == 'ifThenElse' else types) - {'null'}
            if len(branches) > 1:
                raise ValueError(f'{name} needs compatible result types.')
            result = next(iter(branches), 'null')
        elif name in operators.values():
            if len(set(types) - {'null'}) > 1:
                raise ValueError(f'{name} needs compatible operands.')
            result = 'boolean'
        else:
            result = 'string'
        return f'{name}({", ".join(value for value, _ in compiled)})', result

    expression, result = compile_node(tree.body)
    if primary not in used:
        raise ValueError(f'Include the Source field {primary} in the expression.')
    numeric = {'integer', 'number'}
    if target_type in numeric | {'boolean', 'string'} and result not in (target_type, 'null') and not {result, target_type} <= numeric:
        raise ValueError(f'Expression returns {result} for a {target_type} target.')
    return expression


def repeating_rule(rule):
    """Recognize collection instructions without conscripting scalar Copy rules."""
    label, separator, suffix = rule.strip().rstrip('.').partition(';')
    label = ' '.join(label.casefold().split())
    key = re.sub(r'[\s_-]+', '', label)
    if key in ('copyof', 'mapcopy', 'copycollection', 'copyentirecollection') or re.fullmatch(
            r'(?:copy (?:the )?(?:whole|entire) (?:collection|array|list)(?: as is| unchanged)?|'
            r'(?:make a copy of|copy) each (?:item|record|element|entry|row)(?: as is| unchanged)?)', label):
        if separator and suffix.strip():
            raise ValueError('Copy-Of copies the whole collection. Use For Each for per-item transformations.')
        return 'copy-of', {'functions': []}
    if key in ('foreach', 'mapeach', 'iterate', 'iterateovercollection') or re.fullmatch(
            r'(?:for (?:each|every)|map each|iterate over)(?: the)? (?:source )?(?:item|record|element|entry|row|collection|array)(?: in (?:the )?(?:source|collection|array|list))?', label):
        options = transformation_pipeline(suffix) if separator else {'functions': []}
        if options is None:
            raise ValueError('Use a supported transformation after For Each, such as For Each; Trim.')
        return 'for-each', options
    return None


def _literal_value(text):
    """Read a mapping constant: integers and decimals stay numeric, everything else is text."""
    text = text.strip()
    if re.fullmatch(r'-?\d{1,15}', text):
        return int(text)
    if re.fullmatch(r'-?\d{1,15}\.\d{1,9}', text):
        return float(text)
    if text.lower() in ('true', 'false'):
        return text.lower() == 'true'
    return text


def transformation_pipeline(rule):
    """Return mapping options for a recognized single-field rule."""
    text = ' '.join(rule.strip().rstrip('.').split())
    lower = text.casefold()
    simple = {'': [], 'copy': [], 'direct': [], 'asis': [], 'trim': ['trim'],
              'uppercase': ['upperCase'], 'lowercase': ['lowerCase']}
    key = re.sub(r'[\s_-]+', '', lower)
    if key in simple:
        return {'functions': simple[key]}
    if re.fullmatch(r'copy (?:the )?[\w -]+ without changes', lower):
        return {'functions': []}
    if match := re.fullmatch(
            r'trim(?:, uppercase, then| and) map (?:known statuses: )?(.+?)(; lowercase before matching)?', text, re.I):
        normalize = 'lowerCase' if match[2] else 'upperCase'
        table = {}
        for pair in match[1].split(';'):
            values = re.fullmatch(r'\s*([\w.-]+)\s*(?:→|->)\s*([\w.-]+)\s*', pair)
            if not values:
                return None
            key = values[1].lower() if normalize == 'lowerCase' else values[1].upper()
            if key in table:
                raise ValueError(f'Duplicate code in Transformation Rule lookup: {key}.')
            table[key] = values[2]
        return {'functions': ['trim', normalize, {'name': 'requireLookup', 'args': [table]}]}
    if re.fullmatch(r'trim (?:and )?uppercase(?: the [\w -]+)?', lower):
        return {'functions': ['trim', 'upperCase']}
    if lower in ('trim whitespace and convert to lowercase', 'trim and lowercase'):
        return {'functions': ['trim', 'lowerCase']}
    if lower == 'trim and collapse repeated internal spaces':
        return {'functions': ['normalizeSpace']}
    if re.fullmatch(r'(?:trim whitespace; return null when blank(?: or null)?|copy the key; return null for blank or null source values)', lower):
        return {'functions': ['trim', 'coalesce'], 'nullPolicy': 'preserve'}
    if lower in ('trim leading and trailing whitespace', 'trim whitespace; preserve punctuation and capitalization',
                 'trim whitespace and preserve display casing', 'trim and preserve as text so leading zeros are retained',
                 'trim whitespace and preserve the processor reference exactly'):
        return {'functions': ['trim']}
    # Plain-English mapping phrases produced by AI Build's language understanding.
    if match := re.fullmatch(r'(?:format(?:ted)?(?: the)?(?: dates?)? (?:as|to|using|with)|date(?: format)?:?)\s+["\']?([yMdHhmsSaEZXT:./ \'-]+?)["\']?', text, re.I):
        if re.search(r'[yMd]', match[1]):
            return {'functions': [{'name': 'formatDate', 'args': [match[1].strip()]}]}
    if match := re.fullmatch(r'default(?: value)?(?: to| of|:)?\s+["\']?(.+?)["\']?', text, re.I):
        value = _literal_value(match[1])
        return {'functions': [{'name': 'default', 'args': [value]}], 'nullPolicy': 'default', 'defaultValue': value}
    if match := re.fullmatch(r'(?:the )?(?:constant|fixed value|literal)(?: value)?:?\s+["\']?(.+?)["\']?', text, re.I):
        value = _literal_value(match[1])
        return {'functions': [{'name': 'ifThenElse', 'args': [value, value]}], 'nullPolicy': 'default', 'defaultValue': value}
    if lower == 'parse the iso 8601 timestamp and convert its offset to utc':
        return {'functions': ['toUtc']}
    if lower == 'parse the iso date and emit yyyy-mm-dd':
        return {'functions': [{'name': 'formatDate', 'args': ['yyyy-MM-dd']}]}
    if lower == 'keep digits; if 10 digits, add +1; otherwise retain a leading + when present':
        return {'functions': [{'name': 'normalizePhone', 'args': ['+1']}]}
    if lower == 'trim and normalize to bcp 47 casing (language lowercase, region uppercase)':
        return {'functions': ['normalizeLanguageTag']}
    if lower == 'convert to a nonnegative whole number':
        return {'functions': ['nonnegativeInteger']}
    if lower == 'convert supported true/false values to a boolean':
        return {'functions': ['strictBoolean']}
    if match := re.fullmatch(r'convert to decimal,? (?:and )?round to (two|\d{1,2}) (?:currency decimals|places)(, and store as a positive reduction amount)?', lower):
        places = 2 if match[1] == 'two' else int(match[1])
        return {'functions': [{'name': 'roundHalfToEven', 'args': [places]}, *(['abs'] if match[2] else [])]}
    return None


def pipeline_expression(source, pipeline):
    """Inline a numeric output into another workbook expression."""
    for function in pipeline.get('functions', []):
        name, args = (function, []) if isinstance(function, str) else (function['name'], function['args'])
        source = f'{name}({", ".join([source, *(json.dumps(arg) for arg in args)])})'
    return source


def recalculate_expression(rule, mapped_value):
    expression = re.sub(r'^recalculate as\s+', '', rule.strip(), flags=re.I).rstrip('.').replace('−', '-')
    field = r'[A-Za-z_][\w.]*'
    if not re.fullmatch(rf'{field}(?:\s*[+-]\s*{field})+', expression):
        raise ValueError('Recalculate as requires mapped numeric target fields separated by + or -.')
    first, *terms = re.split(r'\s*([+-])\s*', expression)
    result = mapped_value(first)
    for operator, term in zip(terms[::2], terms[1::2]):
        function = 'decimalAdd' if operator == '+' else 'decimalSubtract'
        result = f'{function}({result}, {mapped_value(term)})'
        if len(result) > 4096:
            raise ValueError('The recalculation exceeds the maximum expression length.')
    return result
