"""Validate a batch without modifying or retaining the input records."""
from decimal import Decimal, localcontext
import re

from .faults import MinaFault


def number(value, label):
    raw = str(value).strip() if type(value) in (str, int, float, Decimal) else ''
    if len(raw) > 96 or not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]{1,3})?', raw):
        raise ValueError(f'{label} must be a decimal number')
    amount = Decimal(raw)
    if len(amount.as_tuple().digits) > 38 or amount.as_tuple().exponent < -18 or amount.adjusted() > 37:
        raise ValueError(f'{label} exceeds 38 digits or 18 fractional places')
    return amount


def execute(cfg):
    rows = cfg.get('records')
    errors = []
    result = {'actualCount': len(rows) if isinstance(rows, list) else None,
              'actualTotal': None, 'difference': None, 'errors': errors}
    # Include missing mapped fields in the checks. An absent declaration must
    # never silently disable validation of a batch.
    mapped = cfg.get('inputMappings') or {}
    count = 'expectedCount' in mapped or cfg.get('expectedCount') not in (None, '')
    field = str(cfg.get('amountPath') or '').strip()
    total = bool(field) or 'expectedTotal' in mapped or cfg.get('expectedTotal') not in (None, '')
    if not isinstance(rows, list):
        errors.append('Records must be an array')
    elif not (count or total):
        errors.append('Map an expected count or total')
    else:
        if count:
            try:
                expected = number(cfg.get('expectedCount'), 'Expected count')
                if expected < 0 or expected != expected.to_integral_value():
                    raise ValueError('Expected count must be a nonnegative integer')
                if len(rows) != expected:
                    errors.append('Record count mismatch')
            except ValueError as exc:
                errors.append(str(exc))
        if total:
            try:
                expected = number(cfg.get('expectedTotal'), 'Expected total')
                tolerance = number(0 if cfg.get('tolerance') in (None, '') else cfg['tolerance'], 'Tolerance')
                if tolerance < 0:
                    raise ValueError('Tolerance must be nonnegative')
                keys = field.split('.') if field else []
                if len(keys) > 64 or not all(keys):
                    raise ValueError('Invalid amount field path')
                with localcontext() as context:
                    context.prec = 80
                    actual = Decimal(0)
                    for index, row in enumerate(rows, 1):
                        for key in keys:
                            row = row.get(key) if isinstance(row, dict) else None
                        actual += number(row, f'Record {index} {field or "value"}')
                    difference = actual - expected
                    result.update(actualTotal=format(actual, 'f'), difference=format(difference, 'f'))
                    if abs(difference) > tolerance:
                        errors.append('Control total mismatch')
            except ValueError as exc:
                errors.append(str(exc))
    result.update(valid=not errors, reason=' / '.join(errors))
    if errors and cfg.get('onMismatch') != 'Report':
        raise MinaFault(result['reason'], fault_type='ControlTotalError')
    return result

