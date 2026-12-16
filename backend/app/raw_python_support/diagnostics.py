"""Deployment preflight for a generated Python application."""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import re
import shutil
from pathlib import Path
from typing import Any

from .requirements import CHECKS, EXTERNAL_FILES, PATH_PROPERTIES, PATH_PROPERTY_KEYS, TYPED_OVERRIDES

PATH_REFERENCE = re.compile(r'\$\{([^}]+)\}')


def _module_available(name: str) -> bool:
    try: return importlib.util.find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError): return False


def _bridge_java() -> str | None:
    """Use the bridge's runtime selection without importing optional adapters."""
    override = os.environ.get('MINA_JAVA') or os.environ.get('FABRIC_JAVA')
    if override:
        return shutil.which(override)
    home = os.environ.get('MINA_JAVA_BRIDGE_HOME') or os.environ.get('FABRIC_JAVA_BRIDGE_HOME')
    if home:
        bundled = Path(home).expanduser().resolve() / 'runtime' / 'bin' / ('java.exe' if os.name == 'nt' else 'java')
        if bundled.exists():
            return shutil.which(str(bundled))
    return shutil.which('java')


def deployment_overrides(file: str, inline: str) -> dict[str, Any]:
    """Apply file first and inline last. Keep secret values out of diagnostics."""
    overrides = {}
    for name, source in (('MINA_SECRET_FILE', file), ('MINA_SECRET_VALUES', inline)):
        if not source:
            continue
        try:
            supplied = json.loads(Path(source).read_text(encoding='utf-8-sig') if name.endswith('_FILE') else source)
            if not isinstance(supplied, dict):
                raise ValueError()
        except (OSError, ValueError):
            raise ValueError(f'{name} must provide a readable JSON object') from None
        overrides.update(supplied)
    return overrides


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


def _path_values(environment: str, overrides: dict[str, Any]) -> dict[str, Any]:
    values = {**PATH_PROPERTIES[environment]}
    for key in PATH_PROPERTY_KEYS[environment]:
        if key in overrides or key in os.environ:
            values[key] = overrides.get(key, os.environ.get(key))
    return values


def check_runtime(environment: str | None = None) -> dict[str, Any]:
    if environment is None:
        environment = os.environ.get('MINA_ENVIRONMENT', next(iter(PATH_PROPERTIES), 'local'))
    checks: list[dict[str, Any]] = []
    if environment not in PATH_PROPERTIES:
        issue = {'name': environment, 'kind': 'environment', 'ok': False,
                 'required': list(PATH_PROPERTIES), 'found': None, 'install': 'Select a packaged environment.'}
        return {'ready': False, 'checks': [issue], 'failures': [issue]}
    for item in CHECKS:
        modules = item.get('modules') or []
        executables = item.get('executables') or []
        if modules or not (executables or item.get('java')):
            available = [name for name in modules if _module_available(name)]
            ok = bool(available) if item.get('any') else len(available) == len(modules)
            checks.append({'name': item['name'], 'kind': 'python-package', 'ok': ok,
                           'required': modules, 'found': available, 'install': item.get('install', '')})
        if executables:
            available = [name for name in executables if shutil.which(name)]
            checks.append({'name': item['name'], 'kind': 'executable', 'ok': len(available) == len(executables),
                           'required': executables, 'found': available, 'install': item.get('install', '')})
    if any(item.get('java') for item in CHECKS):
        java = _bridge_java()
        checks.append({'name': 'Java runtime', 'kind': 'executable', 'ok': bool(java), 'found': java,
                       'required': ['java'], 'install': 'Set MINA_JAVA to a Java executable or provision Java on PATH.'})
    declared_keys = {key for keys in PATH_PROPERTY_KEYS.values() for key in keys}
    try:
        overrides = deployment_overrides(os.environ.get('MINA_SECRET_FILE'), os.environ.get('MINA_SECRET_VALUES'))
        values = _path_values(environment, overrides)
        # Preflight runs without importing the engine or optional packages.
        for key, kind in TYPED_OVERRIDES[environment].items():
            if key not in overrides and key not in os.environ:
                continue
            try:
                typed_override(kind, overrides.get(key, os.environ.get(key)))
            except (TypeError, ValueError, RecursionError):
                checks.append({'name': key, 'kind': 'environment', 'ok': False,
                               'required': [kind], 'found': None,
                               'install': f'Supply a valid {kind} override for property {key!r}.'})
    except ValueError as error:
        checks.append({'name': 'Deployment overrides', 'kind': 'environment', 'ok': False,
                       'required': [], 'found': None, 'install': str(error)})
        values = {}

    def substitute(match: re.Match) -> str:
        name = match[1]
        key = name if name in values else name.removeprefix('properties.')
        if name == key and key not in declared_keys:
            return match[0]
        if not isinstance(values.get(key), str) or not values[key].strip():
            raise ValueError(f'Set property {key!r} in environment {environment!r}.')
        return values[key]

    for value in EXTERNAL_FILES:
        install = 'Provision this project artifact on the target runtime.'
        try:
            resolved = PATH_REFERENCE.sub(substitute, value)
        except ValueError as error:
            found = False
            install = str(error)
        else:
            try:
                expanded = os.path.expandvars(os.path.expanduser(resolved))
                found = Path(expanded).exists()
            except (OSError, ValueError):
                found = False
        # An injected value can be secret. For bindings report the expression.
        visible = value if found else None
        checks.append({'name': value, 'kind': 'external-file', 'ok': found, 'found': visible,
                       'required': [value], 'install': install})
    failures = [item for item in checks if not item['ok']]
    return {'ready': not failures, 'checks': checks, 'failures': failures}


def main() -> int:
    parser = argparse.ArgumentParser(description='Check exported Python runtime requirements')
    parser.add_argument('--check', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--environment', help='Check dependencies for a packaged environment')
    report = check_runtime(parser.parse_args().environment)
    print(json.dumps(report, indent=2))
    return 0 if report['ready'] else 2


if __name__ == '__main__':
    raise SystemExit(main())

