"""Headless Engine Python export for CI/CD pipelines.

Studio's Package dialog and this module call the same function,
``app.main.build_deployment_archive``, with ``archive='python-engine'``. Nothing
here generates code: the module only

* reads a Git-tracked Studio project (JSON, ``.mpackage`` or project folder),
* creates or updates one property profile per pipeline environment
  (DEV, QA, PRE, PROD) from ``CICD/environments/<env>.yaml``,
* fails when a required property is empty or a required secret is missing,
* builds one reproducible ``.pympkg`` that carries every pipeline profile, so
  the same bytes are promoted from DEV to PROD,
* runs the archive's own preflight (``run.py --check``), and
* writes SHA-256 checksums plus small, secret-free hand-off files that the
  Linux, Kubernetes and Control Plane deploy scripts read.

Secret values never enter the archive or any file written by ``export``. They
are supplied at deployment time as a JSON object (GitHub Environment secret
``MINA_SECRETS_JSON``) and rendered per application by ``secrets``.

Usage (see ``CICD/README.md``)::

    python CICD/scripts/mina_export.py export --project integrations/orders.json \\
        --environments-dir CICD/environments --output-dir dist
    python CICD/scripts/mina_export.py verify --dist dist --python .venv/bin/python
    python CICD/scripts/mina_export.py secrets --dist dist --environment prod \\
        --secrets-env MINA_SECRETS_JSON --out-dir "$RUNNER_TEMP/secrets"
"""
from __future__ import annotations

import argparse
import copy
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PIPELINE_ENVIRONMENTS = ('dev', 'qa', 'pre', 'prod')
DEPLOY_TARGETS = ('linux', 'kubernetes', 'control-plane')
_ENV_NAME = re.compile(r'^[a-z][a-z0-9-]{0,31}\Z')
_PROFILE_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z')
_VERSION = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z')
_SHELL_KEY = re.compile(r'^[A-Z][A-Z0-9_]*\Z')
# Same heuristic Studio uses to treat a property as a secret (app.main.PACKAGE_SECRET_NAME).
_SECRET_NAME = re.compile(r'password|passwd|secret|token|private.?key|credential|service.?account|api.?key$|access.?key$', re.I)
# Deploy settings may mention secrets by mode/name (secret_mode) but never hold credentials.
_DEPLOY_SECRET = re.compile(r'password|passwd|token|private.?key|credential|api.?key|access.?key', re.I)
_CONFIG_KEYS = {'name', 'profile', 'base_profile', 'description', 'properties', 'required_properties',
                'fail_on_empty_properties', 'require_profile', 'apps', 'runtime', 'deploy'}
_APP_KEYS = {'properties', 'required_properties', 'runtime', 'health_url', 'replicas', 'enabled',
             'delivery_team', 'data_plane', 'namespace', 'verify_url', 'verify_seconds'}
_SPACE_KEYS = ('delivery_team', 'data_plane', 'namespace')  # where the Control Plane deploys an application
_SPACE_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}\Z')


class CicdError(Exception):
    """A pipeline problem with a message that is safe to print (no secret values)."""


# --------------------------------------------------------------------------- configuration

def _yaml():
    try:
        import yaml
    except ImportError as error:  # pragma: no cover - PyYAML is a backend requirement
        raise CicdError('PyYAML is required: python -m pip install PyYAML') from error
    return yaml


def _check_space(settings: dict, label: str) -> None:
    for key in _SPACE_KEYS:
        value = settings.get(key)
        if value not in (None, '') and not _SPACE_ID.match(str(value)):
            raise CicdError(f'{label}.{key} {value!r} is not a valid Control Plane ID')


def _check_replicas(settings: dict, label: str) -> None:
    value = settings.get('replicas')
    if value not in (None, '') and (isinstance(value, (bool, float)) or not re.fullmatch(r'[0-9]{1,3}', str(value))):
        raise CicdError(f'{label}.replicas {value!r} must be a whole number from 0 to 999')


def _check_verification(settings: dict, label: str) -> None:
    url, seconds = settings.get('verify_url'), settings.get('verify_seconds')
    if url not in (None, '') and not re.fullmatch(r'https?://[^\s@/]+(/\S*)?', str(url)):
        raise CicdError(f'{label}.verify_url must be an http:// or https:// address without a username or spaces')
    if seconds not in (None, '') and (isinstance(seconds, (bool, float)) or not re.fullmatch(r'[1-9][0-9]{0,3}', str(seconds))):
        raise CicdError(f'{label}.verify_seconds {seconds!r} must be a whole number of seconds from 1 to 9999')


def load_environment(path: Path) -> dict:
    """Read and validate one ``CICD/environments/<env>.yaml`` file."""
    path = Path(path)
    try:
        data = _yaml().safe_load(path.read_text(encoding='utf-8')) or {}
    except OSError as error:
        raise CicdError(f'Cannot read environment file {path}: {error.strerror or error}') from None
    except Exception as error:
        raise CicdError(f'Invalid YAML in {path}: {error}') from None
    if not isinstance(data, dict):
        raise CicdError(f'{path}: the environment file must be a mapping')
    unknown = set(data) - _CONFIG_KEYS
    if unknown:
        raise CicdError(f'{path}: unknown keys {", ".join(sorted(unknown))}')
    name = str(data.get('name') or path.stem)
    if not _ENV_NAME.match(name):
        raise CicdError(f'{path}: environment name {name!r} must be lower-case letters, digits or hyphens')
    profile = str(data.get('profile') or name)
    if not _PROFILE_NAME.match(profile):
        raise CicdError(f'{path}: profile {profile!r} is not a valid MINA profile name')
    for key in ('properties', 'apps', 'runtime', 'deploy'):
        if data.get(key) is not None and not isinstance(data[key], dict):
            raise CicdError(f'{path}: {key} must be a mapping')
    if data.get('required_properties') is not None and not isinstance(data['required_properties'], list):
        raise CicdError(f'{path}: required_properties must be a list')
    for app, settings in (data.get('apps') or {}).items():
        if not isinstance(settings, dict):
            raise CicdError(f'{path}: apps.{app} must be a mapping')
        extra = set(settings) - _APP_KEYS
        if extra:
            raise CicdError(f'{path}: apps.{app} has unknown keys {", ".join(sorted(extra))}')
        _check_space(settings, f'{path}: apps.{app}')
        _check_replicas(settings, f'{path}: apps.{app}')
        _check_verification(settings, f'{path}: apps.{app}')
    deploy = dict(data.get('deploy') or {})
    if isinstance(deploy.get('control_plane'), dict):
        _check_space(deploy['control_plane'], f'{path}: deploy.control_plane')
    if isinstance(deploy.get('kubernetes'), dict):
        _check_replicas(deploy['kubernetes'], f'{path}: deploy.kubernetes')
    target = str(deploy.get('target') or 'linux')
    if target not in DEPLOY_TARGETS:
        raise CicdError(f'{path}: deploy.target must be one of {", ".join(DEPLOY_TARGETS)}')
    runtime = data.get('runtime') or {}
    for key in runtime:
        if not _SHELL_KEY.match(str(key)):
            raise CicdError(f'{path}: runtime key {key!r} must be an upper-case environment variable name')
        if _SECRET_NAME.search(str(key)):
            raise CicdError(f'{path}: runtime.{key} looks like a secret; put secret values in MINA_SECRETS_JSON')
    deploy['target'] = target
    return {**data, 'name': name, 'profile': profile, 'deploy': deploy, 'path': str(path)}


def load_environments(directory: Path, names: list[str] | None = None) -> list[dict]:
    directory = Path(directory)
    if names:
        files = [directory / f'{name}.yaml' for name in names]
        missing = [str(item) for item in files if not item.is_file()]
        if missing:
            raise CicdError(f'Environment file not found: {", ".join(missing)}')
    else:
        files = [directory / f'{name}.yaml' for name in PIPELINE_ENVIRONMENTS if (directory / f'{name}.yaml').is_file()]
        files += sorted(path for path in directory.glob('*.yaml') if path.stem not in PIPELINE_ENVIRONMENTS)
    if not files:
        raise CicdError(f'No environment files in {directory}')
    configs = [load_environment(path) for path in files]
    seen: dict[str, str] = {}
    for config in configs:
        if config['profile'] in seen:
            raise CicdError(f'Environments {seen[config["profile"]]} and {config["name"]} use the same profile {config["profile"]!r}')
        seen[config['profile']] = config['name']
    return configs


# --------------------------------------------------------------------------- projects

def read_project_document(path: Path) -> dict:
    """Read a Studio project exactly as ``scripts/ci/build-ear.py`` does."""
    path = Path(path)
    if not path.is_dir() and path.suffix.lower() not in {'.json', '.mpackage'}:
        raise CicdError(f'{path}: choose a Studio project folder, project JSON or .mpackage')
    ci_dir = str(ROOT / 'scripts' / 'ci')
    if ci_dir not in sys.path:
        sys.path.insert(0, ci_dir)
    from project_source import read_project
    try:
        return read_project(path)
    except (OSError, ValueError) as error:
        raise CicdError(f'{path}: cannot read project: {error}') from None


def expand_projects(patterns: list[str]) -> list[Path]:
    found: list[Path] = []
    for pattern in patterns:
        matches = sorted(glob.glob(pattern, recursive=True)) if any(ch in pattern for ch in '*?[') else [pattern]
        for match in matches:
            path = Path(match)
            if path.is_dir() and not (path / 'project.json').is_file():
                continue
            if path.is_file() and path.suffix.lower() not in {'.json', '.mpackage'}:
                continue
            if path.name.endswith('.mina-tests.json'):
                continue  # MYPYUnit suites live beside projects
            if path.exists() and path not in found:
                found.append(path)
    return found


def _profile_rows(document: dict, profile: str) -> list[dict]:
    rows = (document.get('properties') or {}).get(profile)
    return rows if isinstance(rows, list) else []


def _is_secret(row: dict) -> bool:
    return str(row.get('data_type') or '').lower() == 'password' or bool(_SECRET_NAME.search(str(row.get('key') or '')))


def _file_name(value) -> str:
    """``value`` as the packager and the Control Plane write it in file names and IDs."""
    return re.sub(r'[^A-Za-z0-9_.-]+', '-', str(value)).strip('-')


def _app_ids(document: dict) -> list[str]:
    packaging = document.get('packaging') or {}
    name = str(packaging.get('artifact_name') or '')
    ids = [name, _file_name(name), str(document.get('id') or ''), str(document.get('name') or '')]
    return [item for item in ids if item]


def unasked_secrets(document: dict, profile: str) -> list[str]:
    """Password properties that the project uses but that are empty in ``profile``.

    Only a password with a value counts as a required secret, so without a word here the application would be
    deployed without it and fail at its first use.
    """
    used = json.dumps({key: value for key, value in document.items() if key not in ('properties', 'test_suites', 'files')}, ensure_ascii=False)
    return sorted(str(row['key']) for row in (document.get('properties') or {}).get(profile) or [] if isinstance(row, dict) and row.get('key')
                  and row.get('data_type') == 'password' and row.get('value') in (None, '')
                  and re.search(rf"(?<![\w.-])(?:properties\.)?{re.escape(str(row['key']))}(?![\w.-])", used))


def normalize_names(document: dict, version: str | None, label: str) -> tuple[str | None, list[str]]:
    """Give the project the artifact name and version that end up in file names, service names and IDs.

    A name such as ``Orders 😀 API`` is written ``Orders-API`` in the archive name; without this the manifest
    kept the original, so later steps looked for an application or version that does not exist. A name with
    nothing usable in it (only symbols, ``..``) is refused: it would be the output folder itself, or its parent.
    """
    notes: list[str] = []
    packaging = document.get('packaging') or {}  # a project without it stays without: the archive holds the project
    if not isinstance(packaging, dict):
        raise CicdError(f'{label}: packaging must be an object')
    wanted = str(packaging.get('artifact_name') or document.get('id') or '')
    name = _file_name(wanted)
    if not re.search(r'[A-Za-z0-9]', name) or name.startswith('.') or len(name) > 160:
        raise CicdError(f'{label}: the Packaging artifact name {wanted!r} cannot be used as a file and service name. Use at most 160 '
                        "letters, digits, dots, dashes and underscores, for example 'orders-api'; the application name can keep its symbols")
    if name != wanted:
        document['packaging'] = {**packaging, 'artifact_name': name}
        notes.append(f'artifact name {wanted!r} is written {name!r}')
    if version is None:
        wanted = str(packaging.get('version') or '1.0.0')
        cleaned = _file_name(wanted)
        if not _VERSION.match(cleaned):
            raise CicdError(f'{label}: the Packaging version {wanted!r} cannot be used. Use at most 64 letters, digits, dots, dashes and '
                            'underscores, starting with a letter or digit, for example 1.4.0')
        if cleaned != wanted:
            version = cleaned
            notes.append(f'version {wanted!r} is written {cleaned!r}')
    return version, notes


def _app_settings(config: dict, document: dict) -> dict:
    apps = config.get('apps') or {}
    for identifier in _app_ids(document):
        if identifier in apps:
            return apps[identifier]
    return {}


def apply_environment(document: dict, config: dict, original_profiles: list[str] | None = None) -> list[str]:
    """Create/update the pipeline profile in ``document`` (in place).

    Returns human-readable notes. Raises ``CicdError`` for a secret override,
    an override of an unknown per-app key, or an empty required property.
    """
    notes: list[str] = []
    profile = config['profile']
    properties = document.setdefault('properties', {})
    if not isinstance(properties, dict):
        raise CicdError('Project properties must be an object of environment profiles')
    label = _app_ids(document)[0] if _app_ids(document) else 'project'
    if profile not in properties and config.get('require_profile'):
        raise CicdError(f'{label}: the project has no {profile!r} profile and {config["path"]} sets require_profile; '
                        'add the profile in Studio (Environments)')
    if profile not in properties:
        # Only the project's own profiles are bases, never one created for another pipeline environment.
        original = list(properties) if original_profiles is None else list(original_profiles)
        base = config.get('base_profile')
        if base and base not in original:
            raise CicdError(f'{label}: base_profile {base!r} for environment {config["name"]} is not in the project')
        if not base:
            active = document.get('active_environment')
            base = active if active in original else next(iter(original), None)
        properties[profile] = copy.deepcopy(properties.get(base) or []) if base else []
        notes.append(f'profile {profile!r} created from {base!r}' if base else f'profile {profile!r} created empty')
    rows = properties[profile]
    by_key = {str(row.get('key')): row for row in rows if isinstance(row, dict)}
    settings = _app_settings(config, document)

    def assign(key: str, value, scope: str, must_exist: bool) -> None:
        row = by_key.get(key)
        if row is None:
            if must_exist:
                raise CicdError(f'{label}: {scope} property {key!r} is not defined in the project; '
                                'add it in Studio (Environments) first')
            return
        if _is_secret(row):
            raise CicdError(f'{label}: {key!r} is a secret property. Remove it from {config["path"]} '
                            f'and supply it in the {config["name"]} MINA_SECRETS_JSON secret')
        row['value'] = '' if value is None else (json.dumps(value) if isinstance(value, (dict, list)) else str(value).lower()
                                                 if isinstance(value, bool) else str(value))

    def blank(row) -> bool:
        # 0 and false are values; only nothing and blank text are empty.
        value = row.get('value')
        return value is None or str(value).strip() == ''

    for key, value in (config.get('properties') or {}).items():
        assign(str(key), value, 'environment', False)
    for key, value in (settings.get('properties') or {}).items():
        assign(str(key), value, 'app', True)
    required = list(config.get('required_properties') or []) + list(settings.get('required_properties') or [])
    empty = []
    for key in required:
        row = by_key.get(str(key))
        if row is None:
            if str(key) in (settings.get('required_properties') or []):
                empty.append(f'{key} (not defined)')
            continue
        if not _is_secret(row) and blank(row):
            empty.append(str(key))
    if config.get('fail_on_empty_properties'):
        empty += [str(row.get('key')) for row in rows if isinstance(row, dict) and not _is_secret(row)
                  and blank(row) and str(row.get('key')) not in (*empty, 'runtime.logDirectory')]  # Blank means the default log folder.
    if empty:
        raise CicdError(f'{label}: required properties are empty for environment {config["name"]} '
                        f'(profile {profile}): {", ".join(sorted(set(empty)))}. Set them in {config["path"]}')
    return notes


# --------------------------------------------------------------------------- export

def _kubernetes_name(value: str) -> str:
    name = re.sub(r'[^a-z0-9-]+', '-', value.lower()).strip('-')
    if name[:1].isdigit():
        name = f'app-{name}'  # a Kubernetes Service name starts with a letter
    return name[:40].strip('-') or 'mina-app'


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def build_archive(document: dict, profiles: list[str], starters: list[str] | None = None,
                  version: str | None = None) -> tuple[bytes, str, dict]:
    """Build the Studio Engine Python archive for an (already profiled) project document."""
    from fastapi import HTTPException
    from .integration_libraries import studio_project_input, validate_project_references
    from .main import build_deployment_archive, packaging_task_closure, protected_library_deployment
    from .raw_python import validate_export_mappings
    try:
        project = studio_project_input(document)
        if protected_library_deployment(project):
            raise CicdError('Protected Integration Libraries require the managed Studio deployment path')
        validate_project_references(project)
        if version:
            if not _VERSION.match(version):
                raise CicdError('Version can contain letters, numbers, dots, underscores and hyphens')
            project.packaging['version'] = version
        selected, _, _ = packaging_task_closure(project, starters, profiles)
        validate_export_mappings(selected.model_dump())
        data, filename, _, manifest = build_deployment_archive(project, 'on-prem', profiles, starters, 'python-engine', None)
    except HTTPException as error:
        raise CicdError(f'Export failed: {error.detail}') from None
    except (ValueError, KeyError, TypeError) as error:
        message = error.errors(include_input=False, include_context=False) if hasattr(error, 'errors') else str(error)
        raise CicdError(f'Export failed: {message}') from None
    return data, filename, manifest


def required_secrets(manifest: dict, profile: str) -> list[str]:
    by_environment = manifest.get('secretKeysByEnvironment')
    if isinstance(by_environment, dict):
        return sorted(by_environment.get(profile) or [])
    return sorted(manifest.get('secretKeys') or [])


def _shell_line(key: str, value) -> str:
    text = '' if value is None else str(value).lower() if isinstance(value, bool) else str(value)
    return f'{key}={shlex.quote(text)}\n'


def _write(path: Path, text: str, mode: int = 0o644) -> None:
    path.write_bytes(text.encode('utf-8'))
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def runtime_env(config: dict, settings: dict) -> str:
    values = {'MINA_ENVIRONMENT': config['profile'], 'MINA_LOG_FORMAT': 'json'}
    values.update({str(key): value for key, value in (config.get('runtime') or {}).items()})
    for key, value in (settings.get('runtime') or {}).items():
        if not _SHELL_KEY.match(str(key)) or _SECRET_NAME.search(str(key)):
            raise CicdError(f'apps runtime key {key!r} must be a non-secret upper-case variable name')
        values[str(key)] = value
    if settings.get('health_url'):
        values['MINA_CICD_HEALTH_URL'] = settings['health_url']
    lines = ['# Non-secret runtime settings generated by CICD/scripts/mina_export.py. Secrets are never written here.\n']
    for key in sorted(values):
        value = values[key]
        text = '' if value is None else (str(value).lower() if isinstance(value, bool) else str(value))
        if '\n' in text:
            raise CicdError(f'runtime.{key} must be a single line')
        lines.append(f'{key}={text}\n')
    return ''.join(lines)


def deploy_env(config: dict, settings: dict, release: dict) -> str:
    deploy = config.get('deploy') or {}
    values = {'MINA_PIPELINE_ENVIRONMENT': config['name'], 'MINA_PROFILE': config['profile'],
              'MINA_DEPLOY_TARGET': deploy['target'], 'MINA_APP': release['app'], 'MINA_APP_NAME': release['k8sName'],
              'MINA_VERSION': release['version'], 'MINA_ARCHIVE': release['archive'], 'MINA_ARCHIVE_SHA256': release['sha256']}
    for section in ('linux', 'kubernetes', 'control_plane'):
        for key, value in (deploy.get(section) or {}).items():
            name = f'MINA_{section.upper()}_{str(key).upper()}'
            if not _SHELL_KEY.match(name):
                raise CicdError(f'deploy.{section}.{key} is not a valid setting name')
            if _DEPLOY_SECRET.search(str(key)):
                raise CicdError(f'deploy.{section}.{key} looks like a secret; use a GitHub Environment secret')
            values[name] = ' '.join(map(str, value)) if isinstance(value, list) else value
    if settings.get('replicas') not in (None, ''):
        values['MINA_KUBERNETES_REPLICAS'] = int(settings['replicas'])
    if settings.get('health_url'):
        values['MINA_HEALTH_URL'] = settings['health_url']
    if settings.get('verify_url'):
        values['MINA_VERIFY_URL'] = settings['verify_url']
        values['MINA_VERIFY_SECONDS'] = settings.get('verify_seconds') or 60
    for key in _SPACE_KEYS:
        if settings.get(key):
            values[f'MINA_APP_{key.upper()}'] = settings[key]
    values['MINA_APP_ENABLED'] = 'false' if settings.get('enabled') is False else 'true'
    return '# Deployment settings (no secrets) for CICD deploy scripts.\n' + ''.join(
        _shell_line(key, values[key]) for key in sorted(values))


def suffixed_version(document: dict, version: str | None, suffix: str | None) -> str | None:
    """The given or the project's own version with a build suffix, e.g. ``1.4.0`` + ``build.57``.

    The Control Plane keeps every version immutable, so two different builds of one
    version cannot both be stored; the suffix gives each build its own version."""
    if not suffix:
        return version
    packaging = document.get('packaging') if isinstance(document.get('packaging'), dict) else {}
    base = version or str(packaging.get('version') or '1.0.0')
    return f'{base}-{suffix}'


def export_projects(projects: list[Path], configs: list[dict], output_dir: Path, version: str | None = None,
                    starters: list[str] | None = None, source_commit: str | None = None,
                    version_suffix: str | None = None) -> list[dict]:
    """Export every project; returns one release record per application."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        earlier = {str(release['app']) for release in read_releases(output_dir)}
    except (CicdError, KeyError, TypeError):
        earlier = set()
    earlier = {app for app in earlier if _file_name(app) == app and re.match(r'[A-Za-z0-9_]', app)}
    profiles = [config['profile'] for config in configs]
    releases: list[dict] = []
    seen: set[str] = set()
    cluster_names: dict[str, str] = {}
    for project_path in projects:
        document = read_project_document(project_path)
        notes: list[str] = []
        original = list((document.get('properties') or {}) if isinstance(document.get('properties'), dict) else [])
        for config in configs:
            notes += [f'{config["name"]}: {note}' for note in apply_environment(document, config, original)]
        for config in configs:
            names = unasked_secrets(document, config['profile'])
            if names:
                notes.append(f'{config["name"]}: the password properties {", ".join(names)} are used but empty, so the pipeline does not ask for '
                             'them. Give them any value in Studio (it never enters the archive) and the real one in MINA_SECRETS_JSON')
        settings_by_name = {config['name']: _app_settings(config, document) for config in configs}  # by the original names
        own_version, changes = normalize_names(document, version, str(project_path))
        notes += changes
        data, filename, manifest = build_archive(document, profiles, starters, suffixed_version(document, own_version, version_suffix))
        artifact = _file_name(manifest.get('artifact') or Path(filename).stem)
        if artifact in seen:
            raise CicdError(f'Two projects produce the same artifact name {artifact!r}; set a unique Packaging artifact name')
        seen.add(artifact)
        cluster_name = _kubernetes_name(artifact)
        if cluster_name in cluster_names:
            raise CicdError(f'Projects {cluster_names[cluster_name]!r} and {artifact!r} both become {cluster_name!r} in Kubernetes, so one '
                            'would replace the other; make the first 40 characters of their Packaging artifact names different')
        cluster_names[cluster_name] = artifact
        app_dir = output_dir / artifact
        if app_dir.exists():
            shutil.rmtree(app_dir)
        app_dir.mkdir(parents=True)
        archive = app_dir / filename
        archive.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        _write(app_dir / f'{filename}.sha256', f'{digest}  {filename}\n')
        release = {'app': artifact, 'applicationName': manifest.get('applicationName') or artifact,
                   'k8sName': cluster_name, 'version': str(manifest.get('version') or version or '1.0.0'),
                   'archive': filename, 'sha256': digest, 'project': Path(project_path).as_posix(),
                   'sourceCommit': source_commit or os.environ.get('GITHUB_SHA', ''),
                   'profiles': {config['name']: config['profile'] for config in configs},
                   'starterTaskIds': manifest.get('starterTaskIds') or [],
                   'requiredSecrets': {config['name']: required_secrets(manifest, config['profile']) for config in configs},
                   'notes': notes}
        for config in configs:
            settings = settings_by_name[config['name']]
            _write(app_dir / f'runtime-{config["name"]}.env', runtime_env(config, settings))
            _write(app_dir / f'deploy-{config["name"]}.env', deploy_env(config, settings, release))
        _write(app_dir / 'release.json', json.dumps(release, indent=2) + '\n')
        releases.append(release)
    sums = []
    for release in releases:
        sums.append(f'{release["sha256"]}  {release["app"]}/{release["archive"]}\n')
    # The deploy scripts take every application folder they find. One left by an earlier export into the same
    # folder would still be deployed after its project was removed or renamed.
    for app in earlier - seen:
        if (output_dir / app / 'release.json').is_file():
            shutil.rmtree(output_dir / app)
    _write(output_dir / 'SHA256SUMS', ''.join(sums))
    _write(output_dir / 'releases.json', json.dumps({'releases': releases}, indent=2) + '\n')
    return releases


# --------------------------------------------------------------------------- dist helpers

def read_releases(dist: Path) -> list[dict]:
    dist = Path(dist)
    index = dist / 'releases.json'
    if not index.is_file():
        raise CicdError(f'{index} not found; run the export first')
    try:
        releases = json.loads(index.read_text(encoding='utf-8')).get('releases') or []
    except (ValueError, AttributeError) as error:
        raise CicdError(f'{index} is damaged; run the export again') from error
    if not releases:
        raise CicdError(f'{index} lists no applications')
    return releases


def select_releases(releases: list[dict], apps: str | None) -> list[dict]:
    """The named applications (separated by spaces or commas); every application when none is named."""
    names = [name for name in re.split(r'[\s,]+', apps or '') if name]
    known = {release['app'] for release in releases}
    unknown = sorted(set(names) - known)
    if unknown:
        raise CicdError(f'Not in this build: {", ".join(unknown)}. It has: {", ".join(sorted(known))}')
    return [release for release in releases if not names or release['app'] in names]


def verify_checksums(dist: Path, apps: str | None = None) -> list[dict]:
    dist = Path(dist)
    releases = select_releases(read_releases(dist), apps)
    for release in releases:
        archive = dist / release['app'] / release['archive']
        if not archive.is_file():
            raise CicdError(f'Archive missing: {archive}')
        actual = sha256_file(archive)
        if actual != release['sha256']:
            raise CicdError(f'Checksum mismatch for {archive.name}: expected {release["sha256"]}, got {actual}')
        sidecar = dist / release['app'] / f'{release["archive"]}.sha256'
        if not sidecar.is_file():
            raise CicdError(f'Checksum file missing: {sidecar}')
        recorded = (sidecar.read_text(encoding='utf-8', errors='replace').split() or [''])[0]
        if recorded != actual:
            raise CicdError(f'{release["archive"]}.sha256 does not match the archive')
    return releases


def load_secret_source(raw: str | None) -> dict:
    """Parse MINA_SECRETS_JSON. Flat ``{"name": "value"}`` applies to every app;
    ``{"common": {...}, "apps": {"<artifact>": {...}}}`` scopes values per app."""
    if raw is None or not raw.strip():
        return {}
    try:
        value = json.loads(raw.lstrip('\ufeff'))  # files written by Windows tools can start with this mark
    except json.JSONDecodeError as error:
        raise CicdError(f'MINA_SECRETS_JSON is not valid JSON (line {error.lineno}, column {error.colno})') from None
    if not isinstance(value, dict):
        raise CicdError('MINA_SECRETS_JSON must be a JSON object')
    return value


def secrets_for_app(source: dict, app: str) -> dict:
    if 'apps' in source or 'common' in source:
        common = source.get('common') or {}
        scoped = (source.get('apps') or {}).get(app) or {}
        if not isinstance(common, dict) or not isinstance(scoped, dict):
            raise CicdError('MINA_SECRETS_JSON common/apps entries must be objects')
        return {**common, **scoped}
    return dict(source)


def missing_secrets(required: list[str], values: dict) -> list[str]:
    return [name for name in required if not isinstance(values.get(name), str) or values.get(name) == '']


def render_secrets(dist: Path, environment: str, raw: str | None, out_dir: Path | None,
                   allow_missing: bool = False, apps: str | None = None) -> dict[str, list[str]]:
    """Validate (and optionally write) per-app secret files. Never prints values."""
    releases = select_releases(read_releases(dist), apps)
    source = load_secret_source(raw)
    problems: dict[str, list[str]] = {}
    if out_dir is not None:
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(out_dir, 0o700)
        except OSError:
            pass
    for release in releases:
        if environment not in (release.get('requiredSecrets') or {}):
            raise CicdError(f'{release["app"]} was not exported for environment {environment!r}')
        required = release['requiredSecrets'][environment]
        values = secrets_for_app(source, release['app'])
        missing = missing_secrets(required, values)
        if missing:
            problems[release['app']] = missing
        if out_dir is not None:
            target = Path(out_dir) / f'{release["app"]}.json'
            selected = {name: values[name] for name in required if name in values}
            descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                json.dump(selected, stream)
    if problems and not allow_missing:
        lines = [f'  {app}: {", ".join(names)}' for app, names in sorted(problems.items())]
        wrong = sorted({name for app, names in problems.items() for name in names if secrets_for_app(source, app).get(name) not in (None, '')})
        if wrong:
            lines.append(f'  not text: {", ".join(wrong)} (write numbers and other values in quotes)')
        raise CicdError(f'Missing required secrets for environment {environment!r}:\n' + '\n'.join(lines) +
                        f'\nAdd them to the MINA_SECRETS_JSON secret of the GitHub Environment for {environment}.')
    return problems


def _run(command: list[str], what: str, timeout: int, **options) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout, **options)
    except subprocess.TimeoutExpired:
        raise CicdError(f'{what} did not end within {timeout} seconds') from None
    except OSError as error:
        raise CicdError(f'{what}: cannot start {command[0]}: {error.strerror or error}') from None


def preflight(archive: Path, profile: str, python: str, secrets_file: Path | None = None,
              timeout: int = 300) -> dict:
    """Run the archive's own ``run.py --check`` in a clean extraction."""
    with tempfile.TemporaryDirectory(prefix='mina-preflight-') as folder:
        with zipfile.ZipFile(archive) as bundle:
            for name in bundle.namelist():
                parts = name.split('/')
                if name.startswith('/') or '\\' in name or '..' in parts or ':' in name:
                    raise CicdError(f'{archive.name}: unsafe member {name!r}')
            bundle.extractall(folder)
        env = {key: value for key, value in os.environ.items() if not key.startswith('MINA_')}
        env['MINA_DATA_DIR'] = str(Path(folder) / '.state')
        if secrets_file is not None:
            env['MINA_SECRET_FILE'] = str(secrets_file)
        result = _run([python, '-I', str(Path(folder) / 'run.py'), '--check', '--environment', profile],
                      f'{archive.name}: preflight', timeout, cwd=folder, env=env)
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError:
        tail = (result.stderr or result.stdout).strip().splitlines()[-5:]
        raise CicdError(f'{archive.name}: preflight did not return JSON (exit {result.returncode}): ' + ' | '.join(tail)) from None
    report['exitCode'] = result.returncode
    return report


def prepare_venv(dist: Path, venv: Path, timeout: int = 1800, apps: str | None = None) -> str:
    """Create ``venv`` (if needed) and install every archive's own requirements.txt into it.

    The versions are those of the archive's constraints.txt, as on the servers. Archives of older MINA
    versions have no such file."""
    venv = Path(venv)
    python = venv / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not python.is_file():
        created = _run([sys.executable, '-m', 'venv', str(venv)], f'creating {venv}', timeout)
        if created.returncode:
            raise CicdError(f'creating {venv} failed: ' + ' | '.join((created.stderr or created.stdout).strip().splitlines()[-5:]))
    installed: set[bytes] = set()
    for release in verify_checksums(dist, apps):
        with zipfile.ZipFile(Path(dist) / release['app'] / release['archive']) as bundle:
            requirements = bundle.read('requirements.txt')
            constraints = bundle.read('constraints.txt') if 'constraints.txt' in bundle.namelist() else b''
        # Applications often need the same packages; comments name the application, so they do not count.
        needed = b'\n'.join(line for line in (requirements + b'\n--\n' + constraints).splitlines()
                            if line.strip() and not line.lstrip().startswith(b'#'))
        if needed in installed:
            continue
        installed.add(needed)
        with tempfile.TemporaryDirectory(prefix='mina-packages-') as folder:
            names = {'-r': ('requirements.txt', requirements), **({'-c': ('constraints.txt', constraints)} if constraints else {})}
            files = []
            for option, (name, content) in names.items():
                (Path(folder) / name).write_bytes(content)
                files += [option, str(Path(folder) / name)]
            result = _run([str(python), '-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--quiet', *files],
                          f'{release["app"]}: pip install', timeout)
        if result.returncode:
            tail = ' | '.join((result.stderr or result.stdout).strip().splitlines()[-5:])
            raise CicdError(f'{release["app"]}: pip install -r requirements.txt failed: {tail}')
    return str(python)


def smoke_task(archive: Path, profile: str, python: str, task: str, payload: str, secrets_file: Path | None = None,
               timeout: int = 300) -> tuple[int, str]:
    """Run one task of the archive (``run.py --task``) and return (exit code, output tail)."""
    with tempfile.TemporaryDirectory(prefix='mina-smoke-') as folder:
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(folder)
        env = {key: value for key, value in os.environ.items() if not key.startswith('MINA_')}
        env['MINA_DATA_DIR'] = str(Path(folder) / '.state')
        if secrets_file is not None:
            env['MINA_SECRET_FILE'] = str(secrets_file)
        result = _run([python, '-I', str(Path(folder) / 'run.py'), '--environment', profile, '--task', task, '--input', payload],
                      f'{archive.name}: task {task}', timeout, cwd=folder, env=env, stdin=subprocess.DEVNULL)
    return result.returncode, (result.stdout + result.stderr)[-4000:]


def verify_dist(dist: Path, python: str, environments: list[str] | None, secrets_dir: Path | None,
                require_secrets: bool, allow_missing_packages: bool, apps: str | None = None) -> list[str]:
    dist = Path(dist)
    releases = verify_checksums(dist, apps)
    lines: list[str] = []
    failed = False
    for environment in environments or []:
        for release in releases:
            if environment not in release['profiles']:  # used to check nothing and end green
                raise CicdError(f'{release["app"]} was not exported for environment {environment!r}; it has: {", ".join(release["profiles"])}')

    def check(release: dict, profile: str) -> dict:
        secrets_file = Path(secrets_dir) / f'{release["app"]}.json' if secrets_dir is not None else None
        return preflight(dist / release['app'] / release['archive'], profile, python,
                         secrets_file if secrets_file is not None and secrets_file.is_file() else None)

    # Each check is a process of its own that mostly waits for imports, so a few run at the same time.
    with ThreadPoolExecutor(max_workers=max(1, min(4, os.cpu_count() or 1))) as pool:
        checks = [[(environment, profile, pool.submit(check, release, profile)) for environment, profile in release['profiles'].items()
                   if not environments or environment in environments] for release in releases]
    for release, results in zip(releases, checks):
        for environment, profile, result in results:
            report = result.result()
            failures = report.get('failures') or []
            secret_names = [item.get('name') for item in failures if item.get('kind') == 'secret']
            other = [item for item in failures if item.get('kind') != 'secret']
            status = 'ready' if report.get('ready') else 'not ready'
            lines.append(f'{release["app"]} [{environment}/{profile}]: {status}')
            if secret_names:
                lines.append(f'    secrets not supplied: {", ".join(secret_names)}')
                failed = failed or require_secrets
            for item in other:
                # pip packages come from the archive's requirements.txt, so a gap is a build problem.
                # Java runtimes, vendor drivers and files are provisioned on the target and are
                # checked again there (mina-app-install preflight / Kubernetes init container).
                where = '' if item.get('kind') == 'python-package' else ' (provision on the target)'
                lines.append(f'    {item.get("kind")}: {item.get("name")} -> {item.get("install")}{where}')
                if item.get('kind') == 'python-package' and not allow_missing_packages:
                    failed = True
            if report.get('exitCode') not in (0, 2):
                lines.append(f'    preflight exited with {report.get("exitCode")}')
                failed = True
    if failed:
        raise CicdError('Preflight failed:\n' + '\n'.join(lines))
    return lines


# --------------------------------------------------------------------------- CLI

def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='mina_export', description='Headless MINA Engine Python export for CI/CD.')
    sub = parser.add_subparsers(dest='command', required=True)
    export = sub.add_parser('export', help='Build .pympkg archives with the pipeline profiles')
    export.add_argument('--project', action='append', default=[], help='Project JSON/.mpackage/folder or glob. Repeatable.')
    export.add_argument('--environments-dir', type=Path, default=ROOT / 'CICD' / 'environments')
    export.add_argument('--environment', action='append', help='Pipeline environment (default: every file in the directory)')
    export.add_argument('--output-dir', type=Path, default=Path('dist'))
    export.add_argument('--version', help='Override packaging version, e.g. 1.4.0 or 1.4.0-rc.2')
    export.add_argument('--version-suffix', help='Added to every version, e.g. build.57 gives 1.4.0-build.57')
    export.add_argument('--starter', action='append', help='Starter Task ID (single-project exports only)')
    export.add_argument('--allow-empty', action='store_true', help='Exit 0 when no project matches')
    export.add_argument('--self-check', action='store_true', help='Run run.py --check for every profile after export')
    export.add_argument('--python', default=sys.executable, help='Interpreter for --self-check (a venv with requirements.txt)')
    export.add_argument('--allow-missing-packages', action='store_true')

    verify = sub.add_parser('verify', help='Verify checksums and run the archive preflight')
    verify.add_argument('--dist', type=Path, default=Path('dist'))
    verify.add_argument('--environment', action='append')
    verify.add_argument('--apps', help='Only these applications, separated by spaces or commas (default: all)')
    verify.add_argument('--python', default=sys.executable)
    verify.add_argument('--secrets-dir', type=Path, help='Directory written by the secrets command')
    verify.add_argument('--require-secrets', action='store_true')
    verify.add_argument('--allow-missing-packages', action='store_true')
    verify.add_argument('--install-requirements', type=Path, metavar='VENV',
                        help='Create VENV and install each archive requirements.txt into it, then check with it')
    verify.add_argument('--smoke-task', metavar='APP:TASK', action='append', default=[],
                        help='Also run one task offline, e.g. orders:health-check (repeatable)')
    verify.add_argument('--smoke-input', default='{}', help='JSON input for --smoke-task')

    secrets = sub.add_parser('secrets', help='Check/render per-app secret files from MINA_SECRETS_JSON')
    secrets.add_argument('--dist', type=Path, default=Path('dist'))
    secrets.add_argument('--environment', required=True)
    secrets.add_argument('--apps', help='Only these applications, separated by spaces or commas (default: all)')
    secrets.add_argument('--secrets-env', default='MINA_SECRETS_JSON', help='Environment variable holding the JSON')
    secrets.add_argument('--secrets-file', type=Path, help='Read the JSON from a file instead')
    secrets.add_argument('--out-dir', type=Path, help='Write <app>.json files (mode 0600) here')
    secrets.add_argument('--allow-missing', action='store_true')

    checksum = sub.add_parser('checksum', help='Verify SHA256SUMS and release.json for a dist directory')
    checksum.add_argument('--dist', type=Path, default=Path('dist'))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='backslashreplace')  # a Windows console cannot show every symbol of a name
    try:
        if args.command == 'export':
            projects = expand_projects(args.project)
            if not projects:
                if args.allow_empty:
                    print('No MINA projects matched; nothing to export.')
                    return 0
                raise CicdError('No MINA projects matched ' + ', '.join(args.project or ['(none given)']))
            if args.starter and len(projects) > 1:
                raise CicdError('--starter can be used only with a single project')
            configs = load_environments(args.environments_dir, args.environment)
            releases = export_projects(projects, configs, args.output_dir, args.version, args.starter,
                                       version_suffix=args.version_suffix)
            for release in releases:
                print(f'{release["app"]} {release["version"]}: {release["archive"]} sha256={release["sha256"]}')
                for note in release['notes']:
                    print(f'  note: {note}')
                for environment, names in release['requiredSecrets'].items():
                    if names:
                        print(f'  {environment} needs secrets: {", ".join(names)}')
            if args.self_check:
                for line in verify_dist(args.output_dir, args.python, None, None, False, args.allow_missing_packages):
                    print(line)
        elif args.command == 'verify':
            python = prepare_venv(args.dist, args.install_requirements, apps=args.apps) if args.install_requirements else args.python
            for line in verify_dist(args.dist, python, args.environment, args.secrets_dir,
                                    args.require_secrets, args.allow_missing_packages, args.apps):
                print(line)
            releases = {release['app']: release for release in read_releases(args.dist)}
            for item in args.smoke_task:
                app, _, task = item.partition(':')
                if app not in releases or not task:
                    raise CicdError(f'--smoke-task {item!r}: use APP:TASK with an exported app')
                release = releases[app]
                selected = [env for env in release['profiles'] if not args.environment or env in args.environment]
                for environment in selected:
                    secrets_file = (Path(args.secrets_dir) / f'{app}.json') if args.secrets_dir else None
                    if secrets_file is not None and not secrets_file.is_file():
                        secrets_file = None
                    code, output = smoke_task(args.dist / app / release['archive'], release['profiles'][environment],
                                              python, task, args.smoke_input, secrets_file)
                    print(f'smoke {app}:{task} [{environment}]: exit {code}')
                    if code:
                        raise CicdError(f'smoke task {app}:{task} failed in {environment}:\n{output}')
        elif args.command == 'secrets':
            try:
                raw = args.secrets_file.read_text(encoding='utf-8-sig') if args.secrets_file else os.environ.get(args.secrets_env)
            except OSError as error:
                raise CicdError(f'Cannot read --secrets-file {args.secrets_file}: {error.strerror or error}') from None
            except UnicodeDecodeError:
                raise CicdError(f'--secrets-file {args.secrets_file} is not UTF-8 text') from None
            problems = render_secrets(args.dist, args.environment, raw, args.out_dir, args.allow_missing, args.apps)
            for app, names in problems.items():
                print(f'warning: {app} is missing secrets: {", ".join(names)}')
            print(f'Secrets checked for environment {args.environment}' + (f'; files in {args.out_dir}' if args.out_dir else ''))
        elif args.command == 'checksum':
            for release in verify_checksums(args.dist):
                print(f'OK {release["app"]}/{release["archive"]} {release["sha256"]}')
    except (CicdError, OSError, zipfile.BadZipFile) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':  # pragma: no cover
    raise SystemExit(main())
