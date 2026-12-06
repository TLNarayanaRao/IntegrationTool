"""Compile recognized workbook rule text into the native mapping function catalog."""
import json
import re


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
