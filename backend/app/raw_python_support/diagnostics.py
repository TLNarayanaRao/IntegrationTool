"""Deployment preflight for a generated Python application."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shlex
import shutil
import sys
from importlib import metadata
from pathlib import Path
from typing import Any

from .command_line import build_parser
from .deployment_values import deployment_overrides, environment_overrides, typed_override
from . import requirements
from .requirements import CHECKS, EXTERNAL_FILES, PATH_PROPERTIES, PATH_PROPERTY_KEYS, TYPED_OVERRIDES
try:
    from .requirements import REQUIRED_SECRETS
except ImportError:  # compiled without a deployment manifest
    REQUIRED_SECRETS: dict[str, list[str]] = {}

PATH_REFERENCE = re.compile(r'\$\{([^}]+)\}')


def _environment_lookup(env: dict[str, Any], key: str) -> Any:
    """The value of ``key``, or None. Windows upper-cases environment variable
    names, so they are matched there as the engine does, case-insensitively."""
    if key in env or os.name != 'nt':
        return env.get(key)
    folded = key.casefold()
    return next((value for name, value in env.items() if name.casefold() == folded), None)


def missing_secrets(environment: str, overrides: dict[str, Any] | None = None) -> list[str]:
    """Names of the secrets removed from the archive that this deployment has
    not supplied through MINA_SECRET_VALUES, MINA_SECRET_FILE or MINA_PROP_<key>.
    Values are never returned."""
    required = REQUIRED_SECRETS.get(environment) or []
    if not required:
        return []
    if overrides is None:
        overrides = deployment_overrides(os.environ.get('MINA_SECRET_FILE'), os.environ.get('MINA_SECRET_VALUES'))
    env = environment_overrides()

    def supplied(key: str) -> bool:
        if key in overrides:
            return overrides[key] not in (None, '')
        return _environment_lookup(env, key) not in (None, '')
    return [key for key in required if not supplied(key)]


def _module_available(name: str) -> bool:
    try: return importlib.util.find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError): return False


MINIMUM_PYTHON = (3, 11)
_SPECIFIER = re.compile(r'^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?((?:[<>=!~]=?[^,;]+,?)+)$')


def _release(version: str) -> tuple[int, ...] | None:
    match = re.match(r'\s*v?(\d+(?:\.\d+)*)', version)
    if not match:
        return None
    numbers = [int(part) for part in match[1].split('.')]
    while len(numbers) > 1 and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers)


def _outside(installed: str, specifier: str) -> str:
    """'' when the version is in range, 'old' below the minimum, 'other' for any other mismatch."""
    found = _release(installed)
    for part in specifier.split(','):
        match = re.match(r'\s*(>=|<=|==|!=|~=|<|>)\s*(.+)', part)
        wanted = _release(match[2]) if match else None
        if found is None or wanted is None or match[2].strip().endswith('*'):
            continue
        operator = match[1]
        if operator in ('>=', '~=') and found < wanted or operator == '>' and found <= wanted:
            return 'old'
        if operator == '<' and found >= wanted or operator == '<=' and found > wanted \
                or operator == '==' and found != wanted or operator == '!=' and found == wanted:
            return 'other'
    return ''


def _version_checks() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Installed packages against the versions this application needs.

    A version below the minimum fails the check. Any other difference is only
    a warning: a newer release usually works, and the target may need it.
    """
    failed, warnings, seen = [], [], set()
    if sys.version_info < MINIMUM_PYTHON:
        failed.append({'name': 'Python', 'kind': 'python-version', 'ok': False,
                       'required': ['>=' + '.'.join(map(str, MINIMUM_PYTHON))], 'found': '.'.join(map(str, sys.version_info[:3])),
                       'install': 'Use Python 3.11 or later.'})
    for item in CHECKS:
        install = str(item.get('install') or '')
        if item.get('any') or ' pip install ' not in install:
            continue
        for word in shlex.split(install.split(' pip install ', 1)[1]):
            match = _SPECIFIER.match(word)
            if not match or word in seen:
                continue
            seen.add(word)
            try:
                installed = metadata.version(match[1])
            except (metadata.PackageNotFoundError, ValueError):
                continue  # a missing package is reported by the import check
            problem = _outside(installed or '', match[2])
            if problem:
                (failed if problem == 'old' else warnings).append(
                    {'name': match[1], 'kind': 'python-version', 'ok': problem != 'old', 'required': [match[2]],
                     'found': installed, 'install': f'python -m pip install "{word}"'})
    return failed, warnings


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


def _path_values(environment: str, overrides: dict[str, Any]) -> dict[str, Any]:
    values = {**PATH_PROPERTIES[environment]}
    env = environment_overrides()
    for key in PATH_PROPERTY_KEYS[environment]:
        supplied = overrides[key] if key in overrides else _environment_lookup(env, key)
        if key in overrides or supplied is not None:
            values[key] = supplied
    return values


def check_runtime(environment: str | None = None, settings: dict[str, str] | None = None) -> dict[str, Any]:
    """``settings``: the values of --set, which win over every other override."""
    if environment is None:
        environment = os.environ.get('MINA_ENVIRONMENT') or next(iter(PATH_PROPERTIES), 'local')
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
    outdated, warnings = _version_checks()
    checks.extend(outdated)
    if any(item.get('java') for item in CHECKS):
        java = _bridge_java()
        checks.append({'name': 'Java runtime', 'kind': 'executable', 'ok': bool(java), 'found': java,
                       'required': ['java'], 'install': 'Set MINA_JAVA to a Java executable or provision Java on PATH.'})
    if any(item.get('name') == 'Java vendor bridge' for item in CHECKS):
        # EMS/JMS/SAP/JDBC-over-Java start MinaJavaBridge from <bridge home>/classes
        # (engine/java_bridge.py); the archive carries Python only.
        home = os.environ.get('MINA_JAVA_BRIDGE_HOME') or os.environ.get('FABRIC_JAVA_BRIDGE_HOME')
        bridge = (Path(home).expanduser() if home else Path(__file__).resolve().parents[1] / 'java-bridge' / 'build') / 'classes'
        found = (bridge / 'com' / 'mina' / 'bridge' / 'MinaJavaBridge.class').is_file()
        checks.append({'name': 'MINA Java bridge classes', 'kind': 'external-file', 'ok': found,
                       'found': str(bridge) if found else None, 'required': ['com/mina/bridge/MinaJavaBridge.class'],
                       'install': 'Copy java-bridge/build/classes from the MINA Studio installation (or build it with '
                                  'scripts/build-java-bridge.ps1) and set MINA_JAVA_BRIDGE_HOME to the folder that contains classes.'})
    declared_keys = {key for keys in PATH_PROPERTY_KEYS.values() for key in keys}
    try:
        overrides = {**deployment_overrides(os.environ.get('MINA_SECRET_FILE'), os.environ.get('MINA_SECRET_VALUES')), **(settings or {})}
        for key in missing_secrets(environment, overrides):
            checks.append({'name': key, 'kind': 'secret', 'ok': False, 'required': [key], 'found': None,
                           'install': f'Supply {key!r} in MINA_SECRET_VALUES or MINA_SECRET_FILE, or set MINA_PROP_{key}.'})
        known = getattr(requirements, 'SETTING_NAMES', {}).get(environment)
        for key in sorted(set(settings or {}) - set(known)) if known is not None else ():
            checks.append({'name': key, 'kind': 'environment', 'ok': False, 'required': [], 'found': None,
                           'install': f'--set names the unknown property {key!r} of environment {environment!r}. --show-config lists them.'})
        values = _path_values(environment, overrides)
        # Preflight runs without importing the engine or optional packages.
        env = environment_overrides()
        for key, kind in TYPED_OVERRIDES[environment].items():
            supplied = overrides[key] if key in overrides else _environment_lookup(env, key)
            if key not in overrides and supplied is None:
                continue
            try:
                typed_override(kind, supplied)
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
    return {'ready': not failures, 'checks': checks, 'failures': failures, 'warnings': warnings}


def main() -> int:
    # `run.py --check` may repeat the options of the run it prepares. They have no
    # effect here, but a misspelled one must not check another environment.
    parser = build_parser(PATH_PROPERTIES, os.environ.get('MINA_ENVIRONMENT') or next(iter(PATH_PROPERTIES), 'local'), preflight=True)
    args = parser.parse_args()
    report = check_runtime(args.environment, dict(args.settings))
    print(json.dumps(report, indent=2))
    return 0 if report['ready'] else 2


if __name__ == '__main__':
    raise SystemExit(main())

