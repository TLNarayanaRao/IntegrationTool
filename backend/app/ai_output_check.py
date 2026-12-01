"""Compare local AI Build sample output without invoking connectors or a model."""
from decimal import Decimal
import json
import re

from .mapper_xml import parse_xml


def _json_document(text):
    def members(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f'Duplicate JSON key {key!r}.')
            result[key] = value
        return result

    def invalid(value):
        raise ValueError(f'{value} is not a JSON number.')

    return json.loads(text.lstrip('\ufeff'), parse_int=Decimal, parse_float=Decimal,
                      parse_constant=invalid, object_pairs_hook=members)


def _json_difference(expected, actual, path=''):
    location = path or 'document root'
    if type(expected) is not type(actual):
        return f'Value type differs at {location}.'
    if isinstance(expected, dict):
        for key in sorted(expected.keys() | actual.keys()):
            child = path + '/' + key.replace('~', '~0').replace('/', '~1')
            if key not in actual:
                return f'Missing field at {child}.'
            if key not in expected:
                return f'Unexpected field at {child}.'
            if difference := _json_difference(expected[key], actual[key], child):
                return difference
    elif isinstance(expected, list):
        if len(expected) != len(actual):
            return f'Array length differs at {location}. Expected {len(expected)}, got {len(actual)}.'
        for index, (left, right) in enumerate(zip(expected, actual)):
            if difference := _json_difference(left, right, f'{path}/{index}'):
                return difference
    elif expected != actual:
        return f'Value differs at {location}.'
    return None


def _leaf_value(text, shape):
    kind = shape.get('type')
    value = text.strip()
    number = r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)'
    if (kind == 'integer' and re.fullmatch(r'[+-]?[0-9]+', value)
            or kind == 'number' and re.fullmatch(number, value)):
        return Decimal(value)
    if kind == 'boolean' and value in ('true', 'false', '1', '0'):
        return value in ('true', '1')
    return text


def _xml_difference(expected, actual, shape, path='', preserve=False):
    local = expected.tag.rsplit('}', 1)[-1]
    path = path or '/' + local
    if expected.tag != actual.tag:
        return f'Element name or namespace differs at {path}.'
    for key in sorted(set(expected.attrib) | set(actual.attrib)):
        if expected.get(key) != actual.get(key):
            return f'Attribute differs at {path}/@{key}.'
    if len(expected) != len(actual):
        return f'Child element count differs at {path}. Expected {len(expected)}, got {len(actual)}.'
    space = expected.get('{http://www.w3.org/XML/1998/namespace}space')
    preserve = preserve if space is None else space == 'preserve'
    expected_text = [expected.text or '', *(child.tail or '' for child in expected)]
    actual_text = [actual.text or '', *(child.tail or '' for child in actual)]
    if not len(expected) and not preserve:
        expected_text[0] = _leaf_value(expected_text[0], shape)
        actual_text[0] = _leaf_value(actual_text[0], shape)
    mixed = preserve or any(text.strip() for text in (*expected_text, *actual_text) if isinstance(text, str))
    if (not len(expected) or mixed) and expected_text != actual_text:
        return f'Text differs at {path}.'
    counts = {}
    for left, right in zip(expected, actual):
        name = left.tag.rsplit('}', 1)[-1]
        child_shape = shape.get('properties', {}).get(name, {})
        if child_shape.get('type') == 'array':
            child_shape = child_shape.get('items', {})
        namespace = left.tag[1:].partition('}')[0] if left.tag.startswith('{') else ''
        if (child_shape.get('xml', {}).get('namespace') or '') != namespace:
            child_shape = {}
        counts[name] = counts.get(name, 0) + 1
        if difference := _xml_difference(left, right, child_shape, f'{path}/{name}[{counts[name]}]', preserve):
            return difference
    return None


def first_output_difference(expected, actual, format_name, shape):
    if format_name == 'json':
        return _json_difference(_json_document(expected), _json_document(actual))
    return _xml_difference(parse_xml(expected.lstrip('\ufeff')), parse_xml(actual), shape)
