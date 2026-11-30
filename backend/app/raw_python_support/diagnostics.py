"""Deployment preflight for a generated Python application."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

from .requirements import CHECKS, EXTERNAL_FILES, PATH_PROPERTIES, PATH_PROPERTY_KEYS

PATH_REFERENCE = re.compile(r'\$\{([^}]+)\}')


def _module_available(name: str) -> bool:
    try: return importlib.util.find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError): return False


def _path_values(environment: str) -> dict[str, Any]:
    values = {**PATH_PROPERTIES[environment]}
    overrides = {}
    for name in ('MINA_SECRET_FILE', 'MINA_SECRET_VALUES'):
        source = os.environ.get(name)
        if not source:
            continue
        try:
            supplied = json.loads(Path(source).read_text(encoding='utf-8') if name.endswith('_FILE') else source)
            if not isinstance(supplied, dict):
                raise ValueError()
        except (OSError, ValueError):
            raise ValueError(f'{name} must provide a readable JSON object') from None
        overrides.update(supplied)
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
        if modules or not executables:
            available = [name for name in modules if _module_available(name)]
            ok = bool(available) if item.get('any') else len(available) == len(modules)
            checks.append({'name': item['name'], 'kind': 'python-package', 'ok': ok,
                           'required': modules, 'found': available, 'install': item.get('install', '')})
        if executables:
            available = [name for name in executables if shutil.which(name)]
            checks.append({'name': item['name'], 'kind': 'executable', 'ok': len(available) == len(executables),
                           'required': executables, 'found': available, 'install': item.get('install', '')})
    if any(item.get('java') for item in CHECKS):
        java = shutil.which('java')
        checks.append({'name': 'Java runtime', 'kind': 'executable', 'ok': bool(java), 'found': java,
                       'required': ['java'], 'install': 'Install or provision a Java runtime and put java on PATH.'})
    declared_keys = {key for keys in PATH_PROPERTY_KEYS.values() for key in keys}
    paths_use_properties = any(
        match.startswith('properties.') or match in declared_keys
        for path in EXTERNAL_FILES for match in PATH_REFERENCE.findall(path))
    try:
        values = _path_values(environment) if paths_use_properties else {}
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
        visible = expanded if found and resolved == value else value if found else None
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

