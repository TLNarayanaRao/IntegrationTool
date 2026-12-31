"""Shared deployment value handling for MINA workers and Engine Python."""
import json
import math
import re
from pathlib import Path
from typing import Any


def deployment_overrides(file: str, inline: str) -> dict[str, Any]:
    """Apply file first and inline last. Keep secret values out of diagnostics."""
    overrides = {}
    for name, source in (('MINA_SECRET_FILE', file), ('MINA_SECRET_VALUES', inline)):
        if not source:
            continue
        try:
            supplied = json.loads(Path(source).expanduser().read_text(encoding='utf-8-sig') if name.endswith('_FILE') else source)
            if not isinstance(supplied, dict):
                raise ValueError(f'{name} must provide a readable JSON object, not a JSON {"list" if isinstance(supplied, list) else "value"}')
        except OSError as error:  # the reason is safe to show; the content never is
            raise ValueError(f'{name} must provide a readable JSON object: {error.strerror or type(error).__name__}') from None
        except json.JSONDecodeError as error:  # its position is safe to show, its text is not
            raise ValueError(f'{name} must provide a readable JSON object: not valid JSON at line {error.lineno}, column {error.colno}') from None
        except (ValueError, RuntimeError) as error:  # RuntimeError: nested too deeply, or ~ without a home folder
            if str(error).startswith(name):
                raise
            raise ValueError(f'{name} must provide a readable JSON object') from None
        overrides.update(supplied)
    return overrides


PROPERTY_ENV_PREFIX = 'MINA_PROP_'
LEGACY_ENV_OVERRIDES = 'MINA_ENV_PROPERTY_OVERRIDES'

# Variables the operating system, shell, Python or Kubernetes set on their own.
# A same-named project property must not be replaced by them by accident; use
# MINA_PROP_<name> to override such a property deliberately.
RESERVED_ENV_NAMES = frozenset(name.casefold() for name in (
    'PATH', 'PATHEXT', 'HOME', 'HOMEDRIVE', 'HOMEPATH', 'USER', 'USERNAME', 'USERPROFILE', 'USERDOMAIN',
    'LOGNAME', 'HOSTNAME', 'COMPUTERNAME', 'SHELL', 'PWD', 'OLDPWD', 'TERM', 'LANG', 'LANGUAGE', 'TZ',
    'TMP', 'TEMP', 'TMPDIR', 'OS', 'PROCESSOR_ARCHITECTURE', 'PROCESSOR_IDENTIFIER', 'NUMBER_OF_PROCESSORS',
    'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'COMSPEC', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA',
    'PROGRAMFILES', 'PUBLIC', 'SHLVL', 'MAIL', 'VIRTUAL_ENV', 'LD_LIBRARY_PATH', 'DISPLAY', 'SESSIONNAME'))
RESERVED_ENV_PREFIXES = ('lc_', 'python', 'kubernetes_', 'mina_', 'fabric_', 'xdg_')
_KUBERNETES_SERVICE_LINK = re.compile(r'^[A-Z0-9_]+_(SERVICE_HOST|SERVICE_PORT(_[A-Z0-9_]+)?|PORT_\d+_(TCP|UDP|SCTP)(_[A-Z]+)?)$')


def _reserved_env_name(name: str) -> bool:
    folded = name.casefold()
    return (folded in RESERVED_ENV_NAMES or folded.startswith(RESERVED_ENV_PREFIXES)
            or bool(_KUBERNETES_SERVICE_LINK.match(name)))


def environment_overrides(environ=None) -> dict[str, Any]:
    """Property overrides supplied as process environment variables.

    ``MINA_PROP_<property key or config path>`` always overrides and wins over an
    unprefixed name. Unprefixed names that match a property still override it
    (documented behaviour of deployed workers and exported archives), except
    reserved operating-system, Python and Kubernetes variables such as PATH,
    HOME, USERNAME or HOSTNAME. Set ``MINA_ENV_PROPERTY_OVERRIDES=1`` to also
    honour reserved names (legacy), or ``0`` to honour only prefixed and
    dotted names.
    """
    import os
    environ = os.environ if environ is None else environ
    mode = str(environ.get(LEGACY_ENV_OVERRIDES, '')).strip().lower()
    legacy, strict = mode in ('1', 'true', 'yes', 'on'), mode in ('0', 'false', 'no', 'off')
    values = {}
    for name, value in environ.items():
        if name.startswith(PROPERTY_ENV_PREFIX):
            continue
        dotted = '.' in name or '[' in name
        if dotted or legacy or (not strict and not _reserved_env_name(name)):
            values[name] = value
    values.update({name[len(PROPERTY_ENV_PREFIX):]: value for name, value in environ.items()
                   if name.startswith(PROPERTY_ENV_PREFIX) and len(name) > len(PROPERTY_ENV_PREFIX)})
    return values


def property_text(value: Any) -> str:
    """A property value as a deployment descriptor writes it; ``typed_override`` reads it back."""
    if value is None:
        return ''
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def typed_override(kind: str, value: Any) -> Any:
    """Validate explicit profile overrides without loading optional engine dependencies."""
    if kind in ('integer', 'long'):
        if type(value) is int:
            return value
        if isinstance(value, str):
            return int(value)
        raise ValueError('Expected an integer')
    if kind == 'number':
        if type(value) is int:
            return value
        if isinstance(value, str):
            value = float(value)
        if type(value) is float and math.isfinite(value):
            return value
        raise ValueError('Expected a finite number')
    if kind == 'boolean':
        if isinstance(value, bool):
            return value
        if type(value) is int and value in (0, 1):
            return bool(value)
        if isinstance(value, str):
            token = value.strip().lower()
            if token in ('true', 'yes', 'on', '1'):
                return True
            if token in ('false', 'no', 'off', '0'):
                return False
        raise ValueError('Expected a Boolean')
    if kind == 'json':
        value = json.loads(value) if isinstance(value, str) else value
        # Reject non-finite floats, including nested values and overflowed exponents.
        json.dumps(value, allow_nan=False)
        return value
    # A text or password value written without quotes, such as {"db.password": 98765432}, is
    # still text: a number would not be hidden in the logs.
    return property_text(value) if isinstance(value, (bool, int, float)) else value
