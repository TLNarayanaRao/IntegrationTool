"""Calculate one function for the live box in the Studio's function help. Nothing is saved or run."""
import json
import math
import re
from decimal import Decimal

from .json_exact import dumps_exact
from .mapper_xml import parse_xml, xpath_value

MAX_TRIAL_XML = 256 * 1024

# XPath error codes in plain words. The engine's own message follows them.
_ERRORS = {
    'XPST0003': 'The expression is not complete or has a typing mistake.',
    'XPST0008': 'A variable or name in the expression is not known here.',
    'XPST0017': 'There is no function with this name and number of arguments.',
    'XPST0081': 'A name prefix in the expression is not declared in the sample XML.',
    'XPTY0004': 'An argument has the wrong type, or has more than one value where one is expected.',
    'FORG0001': 'The value cannot be read as the requested type.',
    'FORG0003': 'The input has more than one item. This function accepts at most one.',
    'FORG0004': 'The input is empty. This function needs at least one item.',
    'FORG0005': 'The input must have exactly one item.',
    'FORG0006': 'The values have a type this function cannot work with, or their types do not match.',
    'FORG0008': 'The date and the time have different timezones.',
    'FORX0001': 'The flags are not valid. Use any of i, m, s and x.',
    'FORX0002': 'The pattern is not a valid regular expression.',
    'FORX0003': 'The pattern matches empty text, so it cannot split or replace.',
    'FORX0004': 'The replacement is not valid. Write $1 for a group and \\$ for a dollar sign.',
    'FOAR0001': 'The calculation divides by zero.',
    'FOCA0002': 'The value is not a valid name for the requested type.',
    'FOCA0003': 'The number is too large.',
    'FOCH0001': 'The number is not a valid character code.',
    'FOCH0002': 'This collation is not supported.',
    'FOCH0003': 'The normalization form is not supported. Use NFC, NFD, NFKC or NFKD.',
    'FODT0003': 'The timezone must be between -PT14H and PT14H, in whole minutes.',
    'FONS0004': 'The name has a prefix that is not declared here.',
    'FONS0005': 'No base URI is set. Use the form with two arguments.',
    'FORG0002': 'The base URI is not valid.',
}


def _kind(value):
    if isinstance(value, bool): return 'true or false'
    if isinstance(value, (int, float, Decimal)): return 'number'
    if isinstance(value, str): return 'text'
    if value is None: return 'null'
    return 'XML element' if isinstance(value, dict) else 'list'


def _plain(value):
    """Numbers JSON cannot hold, as the text a person reads."""
    if isinstance(value, float) and not math.isfinite(value):
        return 'NaN' if math.isnan(value) else 'INF' if value > 0 else '-INF'
    return value


def describe(value, indent=2):
    """How the help shows one XPath result: the value, its kind and what a mapping does with it."""
    if isinstance(value, list):
        if not value:
            return {'result': '(empty)', 'kind': 'empty', 'note': 'There is no value. In a mapping this gives an empty list.'}
        inside = {_kind(item) for item in value}
        label = 'list of ' + str(len(value)) + (' value' if len(value) == 1 else ' values')
        return {'result': dumps_exact([_plain(item) for item in value], ensure_ascii=False, indent=indent),
                'kind': label + (f' ({next(iter(inside))})' if len(inside) == 1 else ''), 'note': ''}
    if isinstance(value, float) and not math.isfinite(value):
        word = _plain(value)
        return {'result': word, 'kind': 'number', 'note': ('NaN means "not a number".' if word == 'NaN' else 'This is an endless number.')
                + ' A mapping that writes it to a field stops with an error.'}
    if value == '' and isinstance(value, str):
        return {'result': '""', 'kind': 'text', 'note': 'The result is empty text.'}
    return {'result': dumps_exact(value, ensure_ascii=False, indent=indent), 'kind': _kind(value), 'note': ''}


def explain(error):
    """An engine error in plain words, with the engine's own message where it adds something."""
    text = str(error)
    code = re.search(r'\[err:(\w+)\]\s*(.*)', text, re.S)
    if code:
        detail = code.group(2).strip()
        # These repeat the sentence before them in the engine's own terms.
        if detail.startswith('fn:') or 'unsupported operand' in detail: detail = ''
        return ' '.join(part for part in (_ERRORS.get(code.group(1)), detail) if part) + f' ({code.group(1)})'
    if text in ('XPath 1.0: Invalid expression', 'XPath 1.0: Undefined namespace prefix', 'XPath 1.0: Unregistered function',
                'XPath 1.0: Invalid number of arguments', 'XPath 1.0: Invalid type'):
        return text.removeprefix('XPath 1.0: ') + '. ' + {
            'Invalid expression': 'The expression is not complete, or uses something XPath 1.0 does not have.',
            'Undefined namespace prefix': _ERRORS['XPST0081'], 'Unregistered function': 'XPath 1.0 does not have this function.',
            'Invalid number of arguments': _ERRORS['XPST0017'], 'Invalid type': 'An argument has the wrong type.',
        }[text.removeprefix('XPath 1.0: ')]
    return text


def xpath_trial(version, expression, xml='', properties=None):
    """The result of an XPath expression typed in the function help."""
    if version not in ('1.0', '2.0'): raise ValueError('Choose XPath 1.0 or 2.0.')
    if not isinstance(expression, str) or not expression.strip(): raise ValueError('Enter an expression.')
    if xml is not None and not isinstance(xml, str): raise ValueError('The sample XML must be text.')
    if xml and len(xml.encode('utf-8', 'replace')) > MAX_TRIAL_XML: raise ValueError('The sample XML can have at most 256 KB.')
    if properties is not None and not isinstance(properties, dict): raise ValueError('The sample properties must be an object.')
    try: root = parse_xml(xml if xml and xml.strip() else '<input/>')
    except Exception as error: raise ValueError(f'The sample XML is not valid: {error}') from error
    try: return describe(xpath_value(root, expression, version, {}, properties=properties or {}))
    except json.JSONDecodeError as error: raise ValueError('The result cannot be shown.') from error
    except RecursionError as error: raise ValueError('The expression is nested too deeply.') from error
    except ValueError as error: raise ValueError(explain(error)) from error
    except (TypeError, OverflowError, ArithmeticError) as error:
        raise ValueError(f'The function cannot work with these values: {error}') from error
