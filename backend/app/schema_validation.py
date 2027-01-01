"""Bounded offline JSON Schema validation shared by activities and HTTP contracts."""
import json
import threading
import time
from contextvars import ContextVar
from functools import lru_cache

_VALIDATION_BUDGET=ContextVar('mina_schema_validation_budget',default=None)
_VALIDATOR_LOCK=threading.Lock()


class ValidationBudgetExceeded(ValueError):
    """The input exceeded a validation limit, independent of schema resolution."""


def _charge():
    budget = _VALIDATION_BUDGET.get()
    budget[1] += 1
    if budget[1] > budget[3] or time.monotonic() - budget[0] > budget[4]:
        raise ValidationBudgetExceeded('API schema validation budget exceeded. Use a smaller batch or simplify the schema.')
    return budget


@lru_cache(maxsize=8)
def _cached_validator_type(base):
    # Cache only the bounded type for each standard draft. Never cache a schema,
    # input value, validator instance, or a caller's execution budget.
    import jsonschema, regex
    def pattern(validator, expression, instance, definition):
        if isinstance(instance, str):
            try: valid = regex.search(expression, instance, timeout=.1) is not None
            except (TimeoutError, regex.error): valid = False
            if not valid: yield jsonschema.ValidationError('String does not match the bounded schema pattern')
    def pattern_properties(validator, expressions, instance, definition):
        if not isinstance(instance,dict):return
        for expression,subschema in expressions.items():
            for name,item in instance.items():
                try:matched=regex.search(expression,name,timeout=.1) is not None
                except (TimeoutError,regex.error):raise ValueError('Invalid or over-budget schema property pattern') from None
                if matched:yield from validator.descend(item,subschema,path=name,schema_path=expression)
    def additional_properties(validator, additional, instance, definition):
        if not isinstance(instance,dict):return
        for name,item in instance.items():
            if name in definition.get('properties',{}):continue
            try:matched=any(regex.search(expression,name,timeout=.1) is not None for expression in definition.get('patternProperties',{}))
            except (TimeoutError,regex.error):raise ValueError('Invalid or over-budget schema property pattern') from None
            if matched:continue
            if additional is False:yield jsonschema.ValidationError('Additional property is not permitted: '+name)
            elif isinstance(additional,dict):yield from validator.descend(item,additional,path=name)
    def items(validator, rule, instance, definition):
        # For homogeneous type-only arrays, avoid creating an entire validator
        # per valid item. Keep native draft behavior for tuple and compound rules.
        if (not isinstance(instance, list) or not isinstance(rule, dict) or
                set(rule) != {'type'} or 'prefixItems' in definition or
                rule['type'] not in ('object', 'array', 'string', 'boolean', 'integer', 'number', 'null')):
            yield from base.VALIDATORS['items'](validator, rule, instance, definition)
            return
        budget = _VALIDATION_BUDGET.get()
        budget[2] += len(instance)
        if budget[2] > 1000000:
            raise ValidationBudgetExceeded('Array validation exceeds one million items. Use a smaller batch.')
        expected = rule['type']
        for index, value in enumerate(instance):
            if index % 64 == 0:
                _charge()
            if not validator.is_type(value, expected):
                yield from validator.descend(value, rule, path=index)

    def bounded(function):
        def check(*args):
            _charge()
            yield from function(*args)
        return check
    def multiple_of(validator, divisor, instance, definition):
        # Exact decimals (JDBC NUMERIC, exact JSON parsing) cannot be divided by
        # a float divisor. Compare both as decimals instead of raising TypeError.
        from decimal import Decimal, InvalidOperation
        if (isinstance(instance, Decimal) or isinstance(divisor, Decimal)) and not isinstance(instance, bool) \
                and isinstance(instance, (int, float, Decimal)) and isinstance(divisor, (int, float, Decimal)):
            try:
                remainder = Decimal(str(instance)) % Decimal(str(divisor))
            except (InvalidOperation, ArithmeticError):
                remainder = None
            if remainder is None or remainder != 0:
                yield jsonschema.ValidationError(f'{instance} is not a multiple of {divisor}')
            return
        yield from base.VALIDATORS['multipleOf'](validator, divisor, instance, definition)
    checks={**base.VALIDATORS,'multipleOf':multiple_of,'items':items,'pattern':pattern,'patternProperties':pattern_properties,'additionalProperties':additional_properties}
    return jsonschema.validators.extend(base,{key:bounded(value) for key,value in checks.items()})


def _offline_schema(uri):
    from referencing.exceptions import NoSuchResource
    raise NoSuchResource(ref=uri)


def project_json_schema_catalog(schema, source_path, documents):
    """Resolve JSON Schema references from project documents without retrieval."""
    from posixpath import normpath
    from urllib.parse import quote
    from referencing import Registry, Resource
    from referencing.jsonschema import DRAFT202012

    def uri(path):
        relative = normpath(str(path).replace('\\', '/').lstrip('/'))
        return 'https://mina.invalid/transform-schema/' + quote(relative, safe='/')

    resources = {}
    ambiguous = set()
    for path, content in documents:
        try:
            definition = json.loads(content)
            if not isinstance(definition, (dict, bool)):
                continue
            resource = Resource.from_contents(definition, default_specification=DRAFT202012)
        except (ValueError, TypeError):
            continue
        for key in dict.fromkeys((uri(path), resource.id())):
            if not key:
                continue
            if key in resources:
                ambiguous.add(key)
            resources[key] = resource
    registry = Registry(retrieve=_offline_schema).with_resources(
        (key, resource) for key, resource in resources.items() if key not in ambiguous)
    if isinstance(schema, dict) and '$id' not in schema and source_path:
        schema = {**schema, '$id': uri(source_path)}
    return schema, registry


_ALTERNATIVES = frozenset(('anyOf', 'oneOf', 'not', 'if', 'contains', 'enum', 'const', 'uniqueItems'))


def _closest(error):
    """The errors of the alternative that fits best: "not valid under any of the given schemas" does not say what to correct."""
    branches = {}
    for item in error.context or ():
        branches.setdefault(item.schema_path[0] if item.schema_path else 0, []).append(item)
    if error.validator not in ('anyOf', 'oneOf') or not branches:
        return [error], ''
    def distance(items):  # a wrong type of the whole value fits less than a wrong field in it
        return any(item.validator == 'type' and item.absolute_path == error.absolute_path for item in items), len(items)
    return min(branches.values(), key=distance), f' (closest of {len(branches)} allowed forms)' if len(branches) > 1 else ''


def schema_errors(value, schema, registry=None, *, batch=False, limit=20, unknown=()):
    """Never retrieve schema URLs during validation; API refs are bundled first.

    An HTTP request has a small budget, so that a caller cannot occupy the
    server. ``batch`` is for an activity that checks a whole file of records.
    A ``limit`` above 20 asks for the complete report: alternatives are explained.
    ``unknown`` has the paths of values that could not be read; they are not judged."""
    if isinstance(schema, str):
        try: schema = json.loads(schema)
        except ValueError:
            from .data_formats import DataFormats
            if not isinstance(value,(str,bytes,bytearray)):return ['XSD validation requires XML text or bytes']
            try:DataFormats.validate_xml_document(value,schema)
            except Exception as error:return [str(error)]
            return []
    if schema is None or schema == '': return []
    if isinstance(value,(bytes,bytearray)) and isinstance(schema,dict) and schema.get('type')=='string' and schema.get('format') in ('binary','byte'):
        import base64
        value=bytes(value).decode('latin1') if schema.get('format')=='binary' else base64.b64encode(value).decode()
    import jsonschema
    from referencing import Registry
    from .json_exact import jsonable
    value=jsonable(value)  # a database date is checked as the text it is sent as
    with _VALIDATOR_LOCK:
        validator_type=_cached_validator_type(jsonschema.validators.validator_for(schema))
    token=_VALIDATION_BUDGET.set([time.monotonic(),0,0,*((10_000_000,60) if batch else (100_000,5))])
    try:
        validator = validator_type(schema, registry=registry if registry is not None else Registry(retrieve=_offline_schema),format_checker=jsonschema.FormatChecker())
        errors=[]
        for error in validator.iter_errors(value):
            if unknown:
                path = tuple(error.absolute_path)
                if path in unknown or error.validator in _ALTERNATIVES and any(item[:len(path)] == path for item in unknown): continue
            details, suffix = _closest(error) if limit > 20 else ((error,), '')
            errors.extend(f"{'.'.join(map(str,item.absolute_path)) or '$'}: {item.message}{suffix}" for item in details)
            if len(errors) >= limit: break
        return errors
    except ValidationBudgetExceeded:
        raise
    except Exception as error:
        raise ValueError('Invalid or unresolved API schema') from error

    finally:
        _VALIDATION_BUDGET.reset(token)
