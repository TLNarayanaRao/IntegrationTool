"""Versioned MINA Integration Libraries. Releases are data, never extracted or executed."""
from __future__ import annotations

import base64
from copy import deepcopy
import binascii
import hashlib
import io
import json
import logging
import os
import posixpath
import re
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

from pydantic import BaseModel, Field, ValidationInfo, model_validator

from .models import LookupResources, validate_lookup_resources, CustomFunction, EnvironmentProperty, LibraryPin, Project, SchemaAsset, SharedResource, TaskDefinition, find_subtask, map_mcp_tools, mcp_tool_tasks, ProjectFile
from .project_files import PREFIX as PROJECT_FILE, check_files, files_named_in

FORMAT = 'mina-integration-library'
PREFIX = 'mina-library-'
MAX_LIBRARY_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_BYTES = MAX_LIBRARY_BYTES + 64 * 1024
ARCHIVE_KEY_ENV = 'MINA_LIBRARY_ARCHIVE_KEY'
IDENTITY = r'^[a-z][a-z0-9-]{0,47}$'
VERSION = r'^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$'
PROPERTY = re.compile(r'\$\{properties\.([^}]+)\}')
# The name in getMinaProperty('name'), also when the quotes are escaped.
PROPERTY_CALL = re.compile(r'''(getMinaProperty\s*\(\s*\\*(?:"|'|&quot;|&apos;))([A-Za-z0-9_.-]+)''')
REFERENCE = re.compile(r'\$\{([^}]+)\}')
SECRET = re.compile(r'(?i)(password|passwd|secret|token|privatekey|credentials?|authorization|api[-_]?key|access[-_]?key|oauthcodeverifier|oauthauthorizationcode)$')
CUSTOM_CALL = re.compile(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|(?<![\w:-])custom:([\w:-]+)(?=\s*\()''')
CUSTOM_NAME = re.compile(r'custom:([\w:-]+)')
ASSETS = ('tasks', 'resources', 'schemas')


class LibrarySetting(EnvironmentProperty):
    value: None = Field(default=None, exclude=True)
    required: bool = True


class LibraryRelease(BaseModel):
    id: str = Field(pattern=IDENTITY)
    name: str = Field(min_length=1, max_length=120)
    version: str = Field(pattern=VERSION, max_length=32)
    description: str = Field(default='', max_length=2000)
    tasks: list[TaskDefinition] = Field(default_factory=list, max_length=500)
    resources: list[SharedResource] = Field(default_factory=list, max_length=500)
    schemas: list[SchemaAsset] = Field(default_factory=list, max_length=500)
    exports: dict[str, list[str]] = Field(default_factory=dict)
    # Empty for old releases so their pinned checksums remain unchanged.
    properties: dict[str, dict[str, Any]] = Field(default_factory=dict, exclude_if=lambda value: not value)
    settings: list[LibrarySetting] = Field(default_factory=list, max_length=500)
    dependencies: list[dict[str, str]] = Field(default_factory=list)
    custom_functions: list[CustomFunction] = Field(default_factory=list, max_length=500, exclude_if=lambda value: not value)
    # Files of the project that the tasks and connections name (project:/...).
    files: list[ProjectFile] = Field(default_factory=list, exclude_if=lambda value: not value)

    @model_validator(mode='before')
    @classmethod
    def reject_embedded_tables(cls, raw, info: ValidationInfo):
        if isinstance(raw, dict) and raw.get('lookup_tables') and not (info.context or {}).get('saved_pin'):
            raise ValueError('Lookup tables belong to projects. Republish without embedded tables.')
        return raw

    @model_validator(mode='after')
    def validate_release(self, info: ValidationInfo):
        saved = (info.context or {}).get('saved_pin')
        if not saved:
            require_project_tables(self)
        legacy = getattr(self, 'lookup_tables', {})
        if saved:
            validate_lookup_resources(legacy)
            if set(self.exports.get('lookup_tables', [])) != set(legacy):
                raise ValueError('Invalid legacy library table selection.')
        if not legacy and not any(self.exports.get(category) for category in ASSETS):
            raise ValueError('Select at least one public task, connection, or schema.')
        if self.exports.keys() - set(ASSETS) - {'lookup_tables'}:
            raise ValueError('Invalid library export category.')
        for category in ASSETS:
            assets = getattr(self, category)
            ids = {asset.id for asset in assets}
            if len(ids) != len(assets) or len({item.casefold() for item in ids}) != len(assets):
                raise ValueError(f'Library {category} contain duplicate identifiers.')
            for asset in assets:
                if not re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,159}', asset.id):
                    raise ValueError(f'Invalid library asset identifier {asset.id!r}.')
                if asset.package_path.count('/') >= 14 or len(asset.package_path) > 960:
                    raise ValueError('A library asset package path is too deeply nested or too long.')
            if set(self.exports.get(category, [])) - ids:
                raise ValueError(f'Library exports contain an unknown {category} identifier.')
        check_files(self.files, [], library=True)
        schema_paths = set()
        for schema in self.schemas:
            source = relative_schema_path(schema.source_path or schema.name).casefold()
            relative_schema_path(schema.name)
            if source in schema_paths:
                raise ValueError('Library schemas must have unique source paths.')
            schema_paths.add(source)
        if any(task.kind != 'subtask' for task in self.tasks):
            raise ValueError('Libraries can contain callable Sub Tasks. Starter Tasks belong in consuming projects.')
        task_ids = {task.id for task in self.tasks}
        resource_ids = {resource.id for resource in self.resources}
        for task in self.tasks:
            for activity in task.activities:
                # A dangling ID would otherwise bind to an unrelated connection
                # of the same name in the consuming project. Preserve saved pins
                # and runtime-selected connections for existing deployments.
                resource = activity.config.get('resourceId')
                if (not saved and isinstance(resource, str) and resource.strip()
                        and '${' not in resource and resource not in resource_ids):
                    raise ValueError(f'{task.name} / {activity.name} references a missing library connection: {resource}.')
                if any(target not in task_ids for target in mcp_tool_tasks(activity)):
                    raise ValueError(f'{task.name} / {activity.name} needs every MCP tool Sub Task included in this library.')
                if activity.type != 'call_task':
                    continue
                targets = [str(activity.config[key]) for key in ('taskId', 'dynamicTaskId') if activity.config.get(key)]
                if not targets or any(target not in task_ids for target in targets):
                    raise ValueError(f'{task.name} / {activity.name} needs a fixed Sub Task included in this library.')
        keys = [setting.key for setting in self.settings]
        if len(keys) != len(set(keys)) or any(not re.fullmatch(r'[A-Za-z0-9_.-]{1,180}', key) for key in keys):
            raise ValueError('Library settings must have unique property keys.')
        functions = [function.name for function in self.custom_functions]
        if len(set(functions)) != len(functions) or any(not CUSTOM_NAME.fullmatch('custom:' + name) for name in functions):
            raise ValueError('Library custom functions must have unique valid names.')
        documents = [document for schema in self.schemas if (document := data_format_document(schema))]
        documents.extend(function.expression for function in self.custom_functions)
        sensitive = set()
        for config in [*configs(self.tasks, self.resources), *documents]:
            sensitive.update(validate_credentials(config))
        if self.properties.keys() - {'local'}:
            raise ValueError('A library can only publish local properties.')
        defaults = self.properties.get('local', {})
        if defaults.keys() - set(keys):
            raise ValueError('Undeclared library property default.')
        for setting in self.settings:
            if setting.key in defaults:
                value = defaults[setting.key]
                if setting.data_type == 'password' or setting.key in sensitive or not safe_default(setting.key, value):
                    raise ValueError('Credentials cannot be published as library defaults.')
                EnvironmentProperty(key=setting.key, value=value, data_type=setting.data_type)
        if property_keys(self.tasks, self.resources, documents, keys) - set(keys):
            raise ValueError('Library references undeclared properties.')
        return self


class _SavedRelease(LibraryRelease):
    # Existing pins need the original bytes to verify their checksum.
    lookup_tables: LookupResources = Field(default_factory=dict, exclude_if=lambda value: not value)


def require_project_tables(release):
    if getattr(release, 'lookup_tables', None) or release.exports.get('lookup_tables') or any(
        activity.config.get('lookupTables') for task in release.tasks for activity in task.activities
    ):
        raise ValueError('Lookup tables belong to projects. Republish this library without embedded tables.')


def saved_release(pin):
    release = _SavedRelease.model_validate(pin.library, context={'saved_pin': True})
    if digest(release) != pin.sha256:
        raise ValueError(f'Library {pin.alias!r} does not match its pinned checksum.')
    return release


LOOKUP_OPERATIONS = {'lookuptable', 'requirelookup', 'lookupif', 'reverselookup'}


def migrate_lookup_expression(config, replacements):
    parts = []
    offset = 0
    # Scan once. Ignore quoted text and commas inside nested function calls.
    stack = []
    previous = ''
    for token in re.finditer(r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|[\w:-]+|\S""", config):
        value = token[0]
        if value in ('(', '[', '{'):
            stack.append([previous.lower() if value == '(' else '', 0])
        elif value in (')', ']', '}'):
            if stack:
                stack.pop()
        elif stack and value == ',':
            stack[-1][1] += 1
        elif stack and stack[-1][0] in LOOKUP_OPERATIONS and stack[-1][1] == 1 and value[0] in ("'", '"'):
            key = replacements.get(value[1:-1])
            if key is not None:
                parts.extend((config[offset:token.start()], value[0] + key + value[0]))
                offset = token.end()
        previous = value
    return ''.join(parts) + config[offset:]


def migrate_saved_tables(data):
    """Convert the previous derived table snapshot into editable project data."""
    current = data.get('lookup_tables', {})
    legacy = data['library_lookup_tables']
    if not isinstance(current, dict) or not isinstance(legacy, dict):
        raise ValueError('Invalid saved lookup table snapshot.')
    tables = dict(current)
    if any(not isinstance(key, str) for key in legacy):
        raise ValueError('Invalid saved lookup table snapshot.')
    replacements = {}
    for qualified, layers in legacy.items():
        alias, separator, name = qualified.partition(':')
        if not separator or not alias or not name:
            raise ValueError('Invalid saved lookup table name.')
        # An existing project definition wins. Keep differing old values
        # available for explicit qualified references under a distinct key.
        key = name
        # Python considers False == 0 and True == 1. JSON values must keep
        # their original types when otherwise identical tables collide.
        incoming = canonical(layers)
        if key in tables and canonical(tables[key]) != incoming:
            key = f'{alias}.{name}'[:120]
            index = 2
            while key in tables and canonical(tables[key]) != incoming:
                suffix = f'.{index}'
                key = f'{alias}.{name}'[:120-len(suffix)] + suffix
                index += 1
        tables.setdefault(key, layers)
        replacements[qualified] = key

    def convert(value):
        if isinstance(value, list):
            return [convert(item) for item in value]
        if isinstance(value, dict):
            obj = {k: convert(v) for k, v in value.items()}
            if str(obj.get('name', '')).lower() in LOOKUP_OPERATIONS:
                args = obj.get('args')
                if isinstance(args, list) and args and isinstance(args[0], str):
                    args[0] = replacements.get(args[0], args[0])
            return obj
        if isinstance(value, str) and 'lookup' in value.lower():
            return migrate_lookup_expression(value, replacements)
        return value

    result = {**data, 'lookup_tables': tables}
    result.pop('library_lookup_tables')
    for field in ('tasks', 'process', 'custom_functions', 'resources'):
        if field in data:
            result[field] = convert(data[field])
    return result


def relative_schema_path(value: str) -> str:
    path = PurePosixPath(value.replace('\\', '/'))
    if path.is_absolute() or ':' in value or '..' in path.parts or str(path) == '.':
        raise ValueError('Library schemas must use relative paths.')
    return path.as_posix()


def configs(tasks, resources, *, selectors=False):
    for task in tasks:
        yield task.input_schema
        yield task.output_schema
        yield from ({'schemaId': variable.schema_id} for variable in task.task_variables if variable.schema_id)
        for activity in task.activities:
            # Preserve the activity kind when walking selectors. Start and End
            # map entire documents, including top-level business identifiers.
            if selectors and activity.type in ('start', 'end'):
                yield {activity.type: activity.config}
            else:
                yield activity.config
        yield from (group.config for group in task.groups)
        yield from (edge.condition for edge in task.transitions)
    yield from (resource.config for resource in resources)


def reference_field(parent, key):
    # Payload fields such as payload.taskId are business data, even when
    # their values happen to match an installed asset. Expressions within
    # mappings still need property, activity and function substitutions.
    if parent is None or parent in ('payload', 'mappings', 'properties', 'lookupTables', 'testCases'):
        return None
    if parent in ('start', 'end') and key == 'inputMappings':
        return None
    if parent == 'inputMappings' and ('.' in key or asset_category(key) is None):
        return None
    return key


def strings(value, key='', *, selectors=False):
    if isinstance(value, str):
        yield key, value
    elif isinstance(value, list):
        for child in value:
            yield from strings(child, key, selectors=selectors)
    elif isinstance(value, dict):
        for field, child in value.items():
            yield from strings(child, reference_field(key, field) if selectors else field, selectors=selectors)


def custom_function_dependencies(configs, functions):
    """Follow only referenced project functions, including calls inside definitions."""
    available = {item.name: item for item in functions}
    selected = {}
    pending = list(configs)
    while pending:
        for _, value in strings(pending.pop()):
            names = [match[1] for match in CUSTOM_CALL.finditer(value) if match[1]]
            if match := CUSTOM_NAME.fullmatch(value):
                names.append(match[1])
            for name in names:
                if name in available and name not in selected:
                    selected[name] = available[name]
                    pending.append(available[name].expression)
    return [selected[name] for name in sorted(selected)]


def data_format_document(schema: SchemaAsset) -> dict | None:
    if not schema.content.lstrip().startswith('{'):
        return None
    try:
        content = json.loads(schema.content)
    except ValueError:
        return None
    return content if isinstance(content, dict) and isinstance(content.get('dataFormat'), dict) else None


def schema_references(text: str):
    if 'schemaLocation' in text and text.lstrip().startswith('<'):
        try:
            root = ElementTree.fromstring(text)
        except ElementTree.ParseError:
            return
        namespace = '{http://www.w3.org/2001/XMLSchema}'
        tags = {namespace + kind for kind in ('include', 'import', 'redefine', 'override')}
        yield from (element.get('schemaLocation', '') for element in root.iter() if element.tag in tags)
    elif '$ref' in text and text.lstrip().startswith('{'):
        try:
            document = json.loads(text)
        except ValueError:
            return
        yield from (reference for field, reference in strings(document) if field == '$ref')


def resolved_schema_reference(reference: str, source: str, paths: dict, names: dict):
    path = unquote(reference.split('#', 1)[0]).replace('\\', '/')
    if not path or path.startswith('/') or ':' in path:
        return None
    relative = posixpath.normpath(posixpath.join(posixpath.dirname(source), path))
    return paths.get(relative) or names.get(path)


def asset_category(field: str | None) -> str | None:
    if not field:
        return None
    field = field.rsplit('.', 1)[-1].lower()
    if field in ('taskid', 'dynamictaskid'):
        return 'tasks'
    if field.endswith(('resourceid', 'connectionid', 'managerid')):
        return 'resources'
    if field.endswith(('schemaid', 'formatassetid', 'dataformatid')):
        return 'schemas'
    return None


def property_keys(tasks, resources, documents=(), declared=()):
    """The properties these assets use, in every form the runtime accepts:
    ``${properties.key}``, a path inside a declared JSON property,
    ``${connections.key}`` and ``getMinaProperty('key')``."""
    from itertools import chain
    from .raw_python import property_keys as known, property_names
    declared, found = set(declared), set()
    for config in chain(configs(tasks, resources), documents):
        for _, text in strings(config):
            if '${' not in text and 'getMinaProperty' not in text:
                continue
            expressions, named = property_names(text)
            found |= named | known(expressions, (), declared)
            found |= {key for expression in expressions if expression.startswith('properties.')
                      and not known((expression,), (), declared) and (key := expression.removeprefix('properties.'))}
    return found


def validate_credentials(config):
    sensitive_keys = set()

    def require_setting(value, message):
        if value in (None, ''):
            return
        match = PROPERTY.fullmatch(value) if isinstance(value, str) else None
        if not match:
            raise ValueError(message)
        sensitive_keys.add(match[1])

    def check(value, field=''):
        if isinstance(value, str):
            if SECRET.search(field):
                require_setting(value, f'Configure {field} through a project property before publishing.')
            if '://' in value and not value.startswith('${'):
                try:
                    has_userinfo = urlsplit(value).username is not None
                except ValueError:
                    return
                if has_userinfo:
                    raise ValueError('Replace credentials embedded in a URL with a library setting before publishing.')
        elif isinstance(value, list):
            for item in value:
                check(item, field)
        elif isinstance(value, dict):
            check_fields(value)

    def check_fields(config):
        lower = {key.lower(): value for key, value in config.items()}
        for key in ('serviceaccountjson', 'serviceaccount', 'oauthclientsecret', 'privatekeypem'):
            value = lower.get(key)
            if value != {}:
                require_setting(value, f'Configure {key} through a project property before publishing.')
        key_secrets = lower.get('openapiapikeysecrets')
        if key_secrets:
            message = 'Configure OpenAPI API key values through project properties before publishing.'
            if not isinstance(key_secrets, dict):
                raise ValueError(message)
            for value in key_secrets.values():
                require_setting(value, message)
        header = lower.get('headername', lower.get('name'))
        if isinstance(header, str) and SECRET.search(header.strip()):
            value = lower.get('headervalue', lower.get('value'))
            require_setting(value, 'Configure authentication headers through project properties before publishing.')
        for key, item in config.items():
            check(item, key)
    check(config)
    return sensitive_keys


def safe_default(key, value):
    if SECRET.search(key) or re.search(r'(?i)serviceaccount(json)?$|privatekeypem$', key):
        return False
    if isinstance(value, dict) and any(not safe_default(str(k), v) for k, v in value.items()):
        return False
    if isinstance(value, list) and any(not safe_default('', child) for child in value):
        return False
    if isinstance(value, str) and re.search(
        r'(?i)mina-password:|-----BEGIN [^\n]*PRIVATE KEY|(?:^|[?&;])(?:password|pwd|token|api[_-]?key|access_token|secret)=', value
    ):
        return False
    try:
        return not validate_credentials({'default': value})
    except ValueError:
        return False


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')


def digest(release: LibraryRelease) -> str:
    return hashlib.sha256(canonical(release.model_dump(mode='json'))).hexdigest()


def summary(release: LibraryRelease) -> dict:
    return {
        'id': release.id, 'name': release.name, 'version': release.version, 'description': release.description,
        'sha256': digest(release), 'dependencies': release.dependencies,
        'settings': [{**item.model_dump(), 'hasDefault': item.key in release.properties.get('local', {})}
                     for item in release.settings],
        'exports': {category: [{'id': asset.id, 'name': asset.name} for asset in getattr(release, category)
                               if asset.id in release.exports.get(category, [])] for category in ASSETS},
        # Built-in samples have no catalog file and cannot be deleted.
        'removable': (catalog_location() / release.id / f'{release.version}.json').is_file(),
    }


def archive_key() -> bytes | None:
    value = os.getenv(ARCHIVE_KEY_ENV, '').strip()
    if not value:
        return None
    try:
        key = base64.b64decode(value, altchars=b'-_', validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError(f'{ARCHIVE_KEY_ENV} must encode a 32-byte key in Base64.') from error
    if len(key) != 32:
        raise ValueError(f'{ARCHIVE_KEY_ENV} must encode a 32-byte key in Base64.')
    return key


def archive_bytes(release: LibraryRelease) -> bytes:
    require_project_tables(release)
    payload = canonical(release.model_dump(mode='json'))
    if len(payload) > MAX_LIBRARY_BYTES:
        raise ValueError('Integration Library exceeds the maximum size.')
    manifest = {'format': FORMAT, 'formatVersion': 1, 'sha256': hashlib.sha256(payload).hexdigest()}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        if key := archive_key():
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            manifest.update(formatVersion=2, id=release.id, name=release.name, version=release.version)
            nonce = os.urandom(12)
            encrypted = nonce + AESGCM(key).encrypt(nonce, zlib.compress(payload), canonical(manifest))
            manifest['ciphertextSha256'] = hashlib.sha256(encrypted).hexdigest()
            archive.writestr('library.aes', encrypted, compress_type=zipfile.ZIP_STORED)
        else:
            archive.writestr('library.json', payload)
        archive.writestr('manifest.json', canonical(manifest))
    return buffer.getvalue()


def read_archive(raw: bytes) -> LibraryRelease:
    if len(raw) > MAX_ARCHIVE_BYTES:
        raise ValueError('Integration Library exceeds the maximum size.')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members = archive.infolist()
        names = sorted(member.filename for member in members)
        if names not in (['library.json', 'manifest.json'], ['library.aes', 'manifest.json']):
            raise ValueError('Invalid Integration Library archive contents.')
        sizes = {member.filename: member.file_size for member in members}
        if sizes.get('library.json', 0) > MAX_LIBRARY_BYTES or sizes.get('library.aes', 0) > MAX_ARCHIVE_BYTES or sizes['manifest.json'] > 4096:
            raise ValueError('Integration Library exceeds the maximum uncompressed size.')
        manifest = json.loads(archive.read('manifest.json'))
        version = 2 if 'library.aes' in sizes else 1
        if not isinstance(manifest, dict) or manifest.get('format') != FORMAT or type(manifest.get('formatVersion')) is not int or manifest['formatVersion'] != version:
            raise ValueError('Unsupported Integration Library format.')
        if version == 1:
            payload = archive.read('library.json')
        else:
            from cryptography.exceptions import InvalidTag
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            key = archive_key()
            if key is None:
                raise ValueError(f'This protected Integration Library requires {ARCHIVE_KEY_ENV} on the Studio backend.')
            encrypted = archive.read('library.aes')
            if len(encrypted) < 28 or manifest.pop('ciphertextSha256', None) != hashlib.sha256(encrypted).hexdigest():
                raise ValueError('Integration Library ciphertext checksum did not match.')
            try:
                compressed = AESGCM(key).decrypt(encrypted[:12], encrypted[12:], canonical(manifest))
                unzip = zlib.decompressobj()
                payload = unzip.decompress(compressed, MAX_LIBRARY_BYTES + 1)
                if len(payload) > MAX_LIBRARY_BYTES or not unzip.eof or unzip.unused_data:
                    raise ValueError('Invalid or oversized Integration Library payload.')
            except (InvalidTag, zlib.error) as error:
                raise ValueError('Unable to authenticate the protected Integration Library. Check the configured key.') from error
    if manifest.get('sha256') != hashlib.sha256(payload).hexdigest():
        raise ValueError('Integration Library checksum did not match.')
    release = LibraryRelease.model_validate_json(payload)
    if canonical(release.model_dump(mode='json')) != payload:
        raise ValueError('Integration Library descriptor differs from the published format.')
    if version == 2 and (manifest.get('id'), manifest.get('version'), manifest.get('name')) != (release.id, release.version, release.name):
        raise ValueError('Integration Library manifest does not match the release.')
    return release


def portable_shared_variable(activity, declarations):
    """Shared Variable resources stay in the authoring project, so their IDs mean
    nothing to a consumer. Publish the name, scope and initial value instead; the
    runtime keeps a library's shared values separate for each alias."""
    config = activity.config
    identity = config.get('sharedVariableId')
    if activity.type != 'basic' or config.get('operation') not in ('get_shared_variable', 'set_shared_variable') or not identity:
        return
    declaration = next((item for item in declarations if item.id == identity), None)
    if declaration is None:
        raise ValueError(f'{activity.name} uses a Shared Variable that is no longer in the project.')
    config = {key: value for key, value in config.items() if key != 'sharedVariableId'}
    activity.config = {**config, 'name': declaration.name, 'scope': declaration.scope, 'default': deepcopy(declaration.value)}


def publish(project: Project, identity: str, name: str, version: str, description: str, exports: dict, *, extra_settings=()) -> LibraryRelease:
    if exports.get('lookup_tables'):
        raise ValueError('Lookup tables belong to projects. Publish only subtasks, connections and schemas.')
    if exports.keys() - set(ASSETS) - {'lookup_tables'}:
        raise ValueError('Invalid library export category.')
    selected = {category: set(exports.get(category, [])) for category in ASSETS}
    by_id = {category: {asset.id: asset for asset in getattr(project, category)} for category in ASSETS}
    for category, index in by_id.items():
        if len({key.casefold() for key in index}) != len(getattr(project, category)):
            raise ValueError(f'Duplicate identifiers in {category}. Resolve conflicts before publishing.')
    # Preserve package-local references when projects have the same schema
    # filename in several packages. Keep explicit source paths authoritative.
    names = {}
    for schema in project.schemas:
        names.setdefault(schema.name.casefold(), []).append(schema)
    scoped = {item.package_path for group in names.values() if len(group) > 1
              for item in group if not item.source_path}
    for schema in project.schemas:
        if schema.package_path in scoped and not schema.source_path:
            by_id['schemas'][schema.id] = schema.model_copy(update={
                'source_path': f'{schema.package_path}/{relative_schema_path(schema.name)}'})

    def named_schema(value):
        matches = [item for item in names.get(value.casefold(), ()) if item.name == value]
        if len(matches) > 1:
            raise ValueError(f'Ambiguous schema name {value!r}. Select a schema by ID before publishing.')
        return matches[0].id if matches else None

    public = {category: sorted(selected[category]) for category in ASSETS}
    for category in ASSETS:
        if selected[category] - by_id[category].keys():
            raise ValueError(f'The selected {category} no longer exist in the project.')
        if any(by_id[category][key].library_origin for key in selected[category]):
            raise ValueError('Publish project-owned assets. Referenced library assets are included as private dependencies.')
    pending = list(selected['tasks'])
    # Resolve calls once on private copies. Never resolve an absent dynamic
    # target by scanning all tasks for a matching display name.
    published = {}
    while pending:
        task = by_id['tasks'][pending.pop()].model_copy(deep=True)
        published[task.id] = task
        if task.kind != 'subtask':
            raise ValueError(f'{task.name} is a Starter Task. Publish a Sub Task instead.')
        for activity in task.activities:
            portable_shared_variable(activity, project.shared_variables)
            if mcp_tool_tasks(activity):
                def included(reference):
                    target = find_subtask(project.tasks, reference, caller_id=task.id, by_id=by_id['tasks'])
                    if not target:
                        raise ValueError(f'{activity.name} references an unknown Sub Task.')
                    if target.id not in selected['tasks']:
                        selected['tasks'].add(target.id)
                        pending.append(target.id)
                    return target.id
                activity.config['mcpTools'] = map_mcp_tools(activity.config['mcpTools'], included)
            if activity.type != 'call_task':
                continue
            for field in ('taskId', 'dynamicTaskId'):
                value = str(activity.config.get(field) or '')
                if not value:
                    continue
                if '${' in value:
                    raise ValueError(f'{activity.name} needs a fixed library task target before publishing.')
                target = find_subtask(project.tasks, value, caller_id=task.id, by_id=by_id['tasks'])
                if not target:
                    raise ValueError(f'{activity.name} references an unknown Sub Task.')
                activity.config[field] = target.id
                if target.id not in selected['tasks']:
                    selected['tasks'].add(target.id)
                    pending.append(target.id)
    tasks = [published[key] for key in sorted(published)]
    pending_configs = list(configs(tasks, [], selectors=True))
    pending_configs.extend(by_id['resources'][key].config for key in selected['resources'])
    while pending_configs:
        for field, value in strings(pending_configs.pop(), selectors=True):
            category = asset_category(field)
            if category == 'resources' and value in by_id['resources']:
                if value not in selected['resources']:
                    selected['resources'].add(value)
                    pending_configs.append(by_id['resources'][value].config)
            elif category == 'schemas':
                if value in by_id['schemas']:
                    selected['schemas'].add(value)
                else:
                    schema_id = named_schema(value)
                    if schema_id:
                        selected['schemas'].add(schema_id)
    # Only include the schemas reached by exports or local include/import paths.
    schema_paths = {}
    for item in by_id['schemas'].values():
        try:
            path = relative_schema_path(item.source_path or item.name)
        except ValueError:
            if item.id in selected['schemas']:
                raise
            continue
        schema_paths[path] = item.id if path not in schema_paths else None
    pending_schemas = list(selected['schemas'])

    def include_schema(identity):
        if identity and identity not in selected['schemas']:
            selected['schemas'].add(identity)
            pending_schemas.append(identity)

    def include_reference(reference: str, source: str):
        path = unquote(reference.split('#', 1)[0]).replace('\\', '/')
        if not path or path.startswith('/') or ':' in path:
            return
        location = posixpath.normpath(posixpath.join(posixpath.dirname(source), path))
        if location in schema_paths and schema_paths[location] is None:
            raise ValueError(f'Ambiguous library schema path {location!r}. Use distinct source paths.')
        include_schema(schema_paths.get(location) or named_schema(path))

    def include_schema_references(text: str, source: str = ''):
        for reference in schema_references(text):
            include_reference(reference, source)

    for config in configs(tasks, []):
        for field, reference in strings(config):
            if field == '$ref':
                include_reference(reference, '')
        for _, text in strings(config):
            include_schema_references(text)
    while pending_schemas:
        item = by_id['schemas'][pending_schemas.pop()]
        include_schema_references(item.content, relative_schema_path(item.source_path or item.name))
        if document := data_format_document(item):
            for field, reference in strings(document):
                if asset_category(field) == 'schemas':
                    include_schema(reference if reference in by_id['schemas'] else named_schema(reference))
    resources = [by_id['resources'][key] for key in sorted(selected['resources'])]
    schemas = [by_id['schemas'][key] for key in sorted(selected['schemas'])]
    functions = custom_function_dependencies(configs(tasks, resources), project.custom_functions)
    for task in tasks:
        for activity in task.activities:
            if activity.config.get('lookupTables'):
                raise ValueError(f'Move the activity tables in {task.name} / {activity.name} to project resources before publishing.')
    profile = {value.key: value for value in project.properties.get('local', [])}
    defaults = {}
    settings = []
    documents = [document for schema in schemas if (document := data_format_document(schema))]
    documents.extend(function.expression for function in functions)
    sensitive = set().union(*(validate_credentials(config) for config in [*configs(tasks, resources), *documents]))
    if set(extra_settings) - profile.keys():
        raise ValueError('Choose additional library settings from local properties.')
    referenced = property_keys(tasks, resources, documents, profile)
    for key in sorted(referenced | set(extra_settings)):
        prop = profile.get(key)
        kind = prop.data_type if prop else 'string'
        if key in sensitive or kind == 'password' or not safe_default(key, prop.value if prop else ''):
            kind = 'password'
        elif prop:
            defaults[key] = deepcopy(prop.value)
        settings.append({'key': key, 'data_type': kind, 'required': key in referenced})
    texts = [text for item in (*tasks, *resources) for _, text in strings(item.model_dump())]
    texts.extend(function.expression for function in functions)
    texts.extend(text for _, text in strings(defaults))
    dependencies = [pin_info(pin) for pin in project.libraries if any(
        asset.library_origin and asset.library_origin['alias'] == pin.alias for asset in [*tasks, *resources, *schemas]
    )]
    return LibraryRelease(id=identity, name=name, version=version, description=description, exports=public,
                          tasks=[task.model_copy(update={'library_origin': None}) for task in tasks],
                          resources=[item.model_copy(update={'library_origin': None}) for item in resources],
                          schemas=[item.model_copy(update={'library_origin': None}) for item in schemas],
                          settings=settings, properties={'local': defaults}, dependencies=dependencies,
                          custom_functions=[function.model_copy(update={'library_origin': None}) for function in functions],
                          files=[item.model_copy(update={'library_origin': None}) for item in files_named_in(project.files, texts)])


def pin_info(pin: LibraryPin) -> dict[str, str]:
    return {'alias': pin.alias, 'id': pin.library['id'], 'version': pin.library['version'], 'sha256': pin.sha256}


def pin_reference(pin: LibraryPin) -> dict:
    return {'alias': pin.alias, 'sha256': pin.sha256, 'library': {
        key: pin.library[key] for key in ('id', 'name', 'version', 'description') if key in pin.library
    }}


def task_interface(task, activity_type, direction, schema_lookup, schema_documents):
    activity = next((node for node in task.activities if node.type == activity_type), None)
    config = activity.config if activity else {}
    selected = schema_lookup.get(str(config.get('interfaceSchemaId') or ''))
    schema = config.get('interfaceSchemaText') or getattr(task, f'{direction}_schema')
    from lxml.etree import XMLSyntaxError
    from .faults import MinaFault
    from .xsd_catalog import inherit_schema_selection, schema_selection
    try:
        if selected:
            schema = inherit_schema_selection(selected.content, schema)
        if isinstance(schema, str) and schema.lstrip().startswith('<') and any(schema_references(schema)):
            from .data_formats import xsd_shape
            base = selected.source_path or selected.name if selected else f"Libraries/{task.library_origin['alias']}/interface.xsd"
            shape = xsd_shape(schema, schema_selection(schema)[1], (base, schema_documents))
            if root := shape.get('xml', {}).get('name'):
                return {'type': 'object', 'properties': {root: shape}, 'required': [root]}
        return schema
    except (ValueError, XMLSyntaxError, MinaFault):
        # A stale interface selection should not prevent the workspace opening.
        return getattr(task, f'{direction}_schema')


def library_path(value, alias: str, files) -> Any:
    """A library names its own files; in the project that uses it they are in Libraries/<alias>/."""
    if files and isinstance(value, str) and PROJECT_FILE in value:
        return value.replace(PROJECT_FILE, f'{PROJECT_FILE}Libraries/{alias}/')
    return value


def library_files(alias: str, release: LibraryRelease) -> list[ProjectFile]:
    return [item.model_copy(update={'folder': f'Libraries/{alias}/{item.folder}', 'library_origin': alias}) for item in release.files]


def _browser_numbers(items):
    """Send whole numbers a browser would round, such as 9007199254740993, as text. Saving the project
    converts a property back by its type (models.EnvironmentProperty), so every digit survives."""
    def unsafe(value):
        if isinstance(value, dict): return any(map(unsafe, value.values()))
        if isinstance(value, list): return any(map(unsafe, value))
        return type(value) is int and abs(value) >= 2 ** 53
    for item in items:
        if item.get('data_type') in ('integer', 'long', 'json') and unsafe(item.get('value')):
            item['value'] = json.dumps(item['value'], ensure_ascii=False)


def studio_project(project: Project, *, workspace=False) -> dict:
    """Expose the consuming application's assets and the library interface only."""
    view = _studio_project(project, workspace)
    if workspace: return view  # a project file keeps its numbers
    for items in view['properties'].values(): _browser_numbers(items)
    for pin in view.get('libraries') or (): _browser_numbers(pin.get('profile_defaults') or ())
    return view


def _studio_project(project: Project, workspace) -> dict:
    if not project.libraries and not any(asset.library_origin for asset in (*project.tasks, *project.resources, *project.schemas)):
        return project.model_dump()
    view = project.model_dump(exclude={'process', 'tasks', 'resources', 'schemas', 'libraries', 'files'})
    if files := [item.model_dump() for item in project.files if not item.library_origin]:
        view['files'] = files
    view['custom_functions'] = [function.model_dump() for function in project.custom_functions if not function.library_origin]
    view['libraries'] = [pin_reference(pin) for pin in project.libraries]
    if not workspace:
        # New profiles in the designer must use release defaults, never the
        # consumer's current environment or its bound secrets.
        for ref, pin in zip(view['libraries'], project.libraries):
            if pin.library.get('lookup_tables') or any(
                step.get('config', {}).get('lookupTables')
                for task in pin.library.get('tasks', []) for step in task.get('activities', [])
            ):
                ref['requires_republish'] = True
            defaults = pin.library.get('properties', {}).get('local', {})
            ref['profile_defaults'] = [
                {'key': setting_key(pin.alias, item['key']), 'data_type': item.get('data_type', 'string'),
                 'required': item.get('required', True), 'value': library_path(deepcopy(defaults.get(item['key'], '')), pin.alias, pin.library.get('files'))}
                for item in pin.library.get('settings', [])
            ]
    view['tasks'] = [task.model_dump() for task in project.tasks if not task.library_origin]
    view['resources'] = [asset.model_dump() for asset in project.resources if not asset.library_origin or (
        not workspace and asset.library_origin['public'])]
    view['schemas'] = [asset.model_dump() for asset in project.schemas if not asset.library_origin or (
        not workspace and asset.library_origin['public'])]
    if view['active_task_id'] not in {task['id'] for task in view['tasks']}:
        view['active_task_id'] = view['tasks'][0]['id'] if view['tasks'] else ''
    if not workspace:
        schema_lookup = {asset.id: asset for asset in project.schemas}
        for asset in project.schemas:
            schema_lookup.setdefault(asset.name, asset)
        schema_documents = tuple((asset.source_path or asset.name, asset.content) for asset in project.schemas
                                 if (asset.source_path or asset.name).lower().endswith('.xsd'))
        for task in project.tasks:
            if not task.library_origin or not task.library_origin['public']:
                continue
            contract = {
                direction: task_interface(task, activity_type, direction, schema_lookup, schema_documents)
                for activity_type, direction in (('start', 'input'), ('end', 'output'))
            }
            view['tasks'].append({
                'id': task.id, 'name': task.name, 'kind': task.kind, 'package_path': task.package_path,
                'library_origin': task.library_origin, 'library_contract': contract,
                'activities': [], 'transitions': [], 'groups': [],
            })
    return view


def resolve_pin(raw: dict, project_id: str = '') -> LibraryPin:
    pin = LibraryPin.model_validate(raw)
    if any(field in pin.library for field in ASSETS):
        return pin  # Legacy source-bearing workspace; Project validation checks its checksum.
    identity, version = pin.library.get('id'), pin.library.get('version')
    if not isinstance(identity, str) or not isinstance(version, str):
        raise ValueError('Integration Library reference is missing an ID or version.')
    release = catalog_release(identity, version, saved_pin=True)
    if release is not None and digest(release) == pin.sha256:
        return pin.model_copy(update={'library': release.model_dump(mode='json')})
    if isinstance(project_id, str) and project_id:
        from .store import project_dir
        descriptor = project_dir(project_id) / 'project.json'
        if descriptor.is_file():
            for previous in json.loads(descriptor.read_bytes()).get('libraries', []):
                library = previous.get('library', {})
                if (library.get('id'), library.get('version'), previous.get('sha256')) == (identity, version, pin.sha256):
                    return pin.model_copy(update={'library': library})
    raise ValueError(f'Install Integration Library {identity} {version} with the pinned checksum before opening this project.')


def studio_project_input(payload: dict) -> Project:
    pins = payload.get('libraries', [])
    if not isinstance(pins, list) or len(pins) > 32:
        raise ValueError('A project can contain up to 32 Integration Library pins.')
    if not pins:
        return Project.model_validate(payload)
    return Project.model_validate({**payload, 'libraries': [
        resolve_pin(pin, payload.get('id', '')).model_dump() for pin in pins
    ]})


def asset_id(alias: str, identity: str) -> str:
    return f'{PREFIX}{alias}--{identity}'


def setting_key(alias: str, key: str) -> str:
    return f'library.{alias}.{key}'


def _library_task_resolver(project: Project):
    # Keep both indices local to this project snapshot. Repeated calls must
    # never reuse a previous project's targets after a library upgrade.
    by_id = {task.id: task for task in project.tasks}
    resolved = {}

    def resolve(reference):
        if not reference or '${' in reference:
            return None
        if reference not in resolved:
            resolved[reference] = find_subtask(project.tasks, reference, caller_id='', by_id=by_id)
        return resolved[reference]

    return resolve


def normalize_project_references(project: Project) -> None:
    """Store stable identifiers for references to installed public assets."""
    resolve = _library_task_resolver(project)
    schema_ids = {asset.id for asset in project.schemas}
    schema_names = {}
    seen = set()
    ambiguous = set()
    for asset in project.schemas:
        if asset.name in schema_ids:
            continue
        if asset.name in seen:
            ambiguous.add(asset.name)
        seen.add(asset.name)
        if asset.library_origin:
            schema_names[asset.name] = asset.id

    def normalize(value, field=''):
        if isinstance(value, dict):
            for key, child in value.items():
                value[key] = normalize(child, reference_field(field, key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                value[index] = normalize(child, field)
        elif isinstance(value, str):
            category = asset_category(field)
            if category == 'tasks':
                target = resolve(value.strip())
                if target and target.library_origin:
                    return target.id
            elif category == 'schemas':
                if value in schema_names and value in ambiguous:
                    raise ValueError(f'Ambiguous library schema name {value!r}. Select a schema by ID.')
                return schema_names.get(value) or value
        return value

    for config in configs([task for task in project.tasks if not task.library_origin],
                          [resource for resource in project.resources if not resource.library_origin], selectors=True):
        normalize(config)


def pinned_project(project: Project, pins: list[LibraryPin]) -> Project:
    project = project.model_copy(deep=True)
    normalize_project_references(project)
    payload = project.model_dump()
    # No materialization runs after the last pin is removed.
    payload['custom_functions'] = [fn for fn in payload['custom_functions'] if not fn.get('library_origin')]
    payload['files'] = [item for item in payload.get('files', []) if not item.get('library_origin')]
    payload['libraries'] = [pin.model_dump() for pin in pins]
    for category in ASSETS:
        payload[category] = [asset for asset in payload[category] if not asset.get('library_origin')]
    payload['process'] = None
    return Project.model_validate(payload)


def materialize(project: Project) -> None:
    for category in ASSETS:
        setattr(project, category, [asset for asset in getattr(project, category) if not asset.library_origin])
    project.custom_functions = [function for function in project.custom_functions if not function.library_origin]
    project.files = [item for item in project.files if not item.library_origin]
    # Index once per project. Imported identifiers must not shadow local
    # objects or assets already allocated to another pin.
    occupied = {category: {item.id.casefold() for item in getattr(project, category)} for category in ASSETS}
    function_keys = {key.casefold() for fn in project.custom_functions for key in (fn.id, fn.name)}
    used_aliases = set()
    for pin in project.libraries:
        if pin.alias in used_aliases:
            raise ValueError(f'Library {pin.alias!r} is already in use.')
        used_aliases.add(pin.alias)
        release = saved_release(pin)
        details = pin_info(pin)
        ids = {category: {asset.id: asset_id(pin.alias, asset.id) for asset in getattr(release, category)}
               for category in ASSETS}
        schema_names = {schema.name: ids['schemas'][schema.id] for schema in release.schemas}
        scope = f'Libraries/{pin.alias}'
        setting_names = {setting.key for setting in release.settings}
        function_names = {function.name: 'mina-lib-' + hashlib.sha256(
            f'{pin.alias}/{function.name}'.encode()).hexdigest()[:32] for function in release.custom_functions}
        if function_keys.intersection(function_names.values()):
            raise ValueError(f'Library {pin.alias!r} conflicts with an existing function identifier.')
        function_keys.update(function_names.values())
        task_activities = {
            task.id: {activity.id: 'lib-' + hashlib.sha256(
                f'{ids["tasks"][task.id]}/{activity.id}'.encode()).hexdigest()[:20]
                for activity in task.activities}
            for task in release.tasks
        }

        def rewrite(value: Any, active: dict[str, str], field: str = '') -> Any:
            if isinstance(value, dict):
                return {key: rewrite(child, active, reference_field(field, key)) for key, child in value.items()}
            if isinstance(value, list):
                return [rewrite(child, active, field) for child in value]
            if not isinstance(value, str):
                return value
            value = library_path(value, pin.alias, release.files)
            category = asset_category(field)
            if category == 'tasks':
                value = ids['tasks'].get(value, value)
            elif category == 'resources':
                value = ids['resources'].get(value, value)
            elif category == 'schemas':
                value = ids['schemas'].get(value, schema_names.get(value, value))
            elif field == 'mcpTools':
                value = map_mcp_tools(value, lambda task_id: ids['tasks'].get(task_id, task_id))
            def reference(match):
                parts = match[1].split('.')
                if match[1] in setting_names and parts[0] == 'connections':
                    return '${properties.' + setting_key(pin.alias, match[1]) + '}'
                if parts[0] == 'properties':
                    return '${properties.' + setting_key(pin.alias, '.'.join(parts[1:])) + '}'
                if parts[0] == 'tasks' and len(parts) >= 2:
                    if len(parts) >= 4 and parts[2] == 'activities':
                        parts[3] = task_activities.get(parts[1], {}).get(parts[3], parts[3])
                    parts[1] = ids['tasks'].get(parts[1], parts[1])
                elif parts[0] == 'activities' and len(parts) >= 2:
                    parts[1] = active.get(parts[1], parts[1])
                elif parts[0] not in ('last', 'input', 'vars', 'context', 'attributes'):
                    parts[0] = active.get(parts[0], parts[0])
                return '${' + '.'.join(parts) + '}'
            value = REFERENCE.sub(reference, value)
            if 'getMinaProperty' in value:
                value = PROPERTY_CALL.sub(lambda match: match[1] + setting_key(pin.alias, match[2]) if match[2] in setting_names else match[0], value)
            if function_names:
                def function_reference(match):
                    if not match[1]:
                        return match[0]
                    return 'custom:' + function_names.get(match[1], match[1])
                if match := CUSTOM_NAME.fullmatch(value):
                    return function_reference(match)
                value = CUSTOM_CALL.sub(function_reference, value)
            return value

        project.files.extend(library_files(pin.alias, release))
        for function in release.custom_functions:
            identity = function_names[function.name]
            project.custom_functions.append(function.model_copy(update={
                'id': identity, 'name': identity, 'expression': rewrite(function.expression, {}), 'library_origin': pin.alias,
            }))

        for category in ASSETS:
            collection = getattr(project, category)
            existing = occupied[category]
            for original in getattr(release, category):
                identity = ids[category][original.id]
                if identity.casefold() in existing:
                    raise ValueError(f'Library {pin.alias!r} conflicts with an existing asset identifier.')
                existing.add(identity.casefold())
                asset = original.model_copy(deep=True)
                asset.id = identity
                asset.package_path = f'{scope}/{asset.package_path}'
                asset.library_origin = {**details, 'public': original.id in release.exports.get(category, [])}
                if category == 'tasks':
                    activity_ids = task_activities[original.id]
                    aliases = {**{activity.name: activity_ids[activity.id] for activity in asset.activities}, **activity_ids}
                    for activity in asset.activities:
                        activity.id = activity_ids[activity.id]
                        activity.config.pop('lookupTables', None)
                        activity.config = rewrite(activity.config, aliases, activity.type)
                    for group in asset.groups:
                        group.config = rewrite(group.config, aliases)
                        group.member_activity_ids = [activity_ids[key] for key in group.member_activity_ids]
                    for edge in asset.transitions:
                        edge.condition = rewrite(edge.condition, aliases)
                        edge.source, edge.target = activity_ids[edge.source], activity_ids[edge.target]
                        if edge.bw_xpath and 'variables' in edge.bw_xpath:
                            edge.bw_xpath['variables'] = {
                                key: aliases.get(value, value) if isinstance(value, str) else value
                                for key, value in edge.bw_xpath['variables'].items()
                            }
                    asset.input_schema = rewrite(asset.input_schema, aliases)
                    asset.output_schema = rewrite(asset.output_schema, aliases)
                    for variable in asset.task_variables:
                        if variable.schema_id:
                            variable.schema_id = rewrite(variable.schema_id, aliases, 'schemaId')
                elif category == 'resources':
                    asset.config = rewrite(asset.config, {})
                else:
                    asset.source_path = f'{scope}/{relative_schema_path(asset.source_path or asset.name)}'
                    asset.name = f'{scope}/{relative_schema_path(asset.name)}'
                    if document := data_format_document(asset):
                        asset.content = canonical(rewrite(document, {})).decode('utf-8')
                collection.append(asset)
        for profile in project.properties.values():
            existing = {item.key: index for index, item in enumerate(profile)}
            for setting in release.settings:
                key = setting_key(pin.alias, setting.key)
                if key not in existing:
                    default = library_path(release.properties.get('local', {}).get(setting.key, ''), pin.alias, release.files)
                    profile.append(EnvironmentProperty(key=key, value=deepcopy(default), data_type=setting.data_type))
                else:
                    index = existing[key]
                    if profile[index].data_type != setting.data_type:
                        # A changed binding must never turn an existing credential into plaintext.
                        if profile[index].data_type == 'password' and profile[index].value not in (None, ''):
                            raise ValueError(f'Clear the password binding {key} before changing its type.')
                        profile[index] = EnvironmentProperty(key=key, value=profile[index].value, data_type=setting.data_type)


def reachable_tasks(project: Project, environment: str, task_id: str | None):
    """Follow profile-selected calls for Studio's transport and library checks."""
    if task_id is None:
        return project.tasks
    values = {value.key: value.value for value in project.properties.get(environment, [])}
    tasks = {task.id: task for task in project.tasks}
    selected = {task_id} if task_id in tasks else set()
    pending = list(selected)
    while pending:
        caller = tasks[pending.pop()]
        for activity in caller.activities:
            for reference in mcp_tool_tasks(activity):
                target = find_subtask(project.tasks, reference, caller_id=caller.id, by_id=tasks)
                if target and target.id not in selected:
                    selected.add(target.id)
                    pending.append(target.id)
            if activity.type != 'call_task':
                continue
            # A nonempty profile-selected target replaces the fixed fallback
            # at runtime. Do not require credentials for the inactive route.
            reference = str(activity.config.get('dynamicTaskId') or '')
            if match := PROPERTY.fullmatch(reference):
                reference = str(values.get(match[1]) or '')
            if not reference or '${' in reference:
                reference = str(activity.config.get('taskId') or '')
                if match := PROPERTY.fullmatch(reference):
                    reference = str(values.get(match[1]) or '')
            target = find_subtask(project.tasks, reference.strip(), caller_id=caller.id, by_id=tasks)
            if target and target.id not in selected:
                selected.add(target.id)
                pending.append(target.id)
    return [task for task in project.tasks if task.id in selected]


def unbound_settings(project: Project, environment: str, task_id: str | None = None) -> list[str]:
    selected_tasks = reachable_tasks(project, environment, task_id)
    values = {value.key: value.value for value in project.properties.get(environment, [])}
    available = {'resources': {resource.id: resource for resource in project.resources},
                 'schemas': {schema.name: schema for schema in project.schemas}}
    available['schemas'].update({schema.id: schema for schema in project.schemas})
    used = {'resources': {}, 'schemas': {}}
    documents = []
    pending_configs = list(configs(selected_tasks, [], selectors=True))
    while pending_configs:
        for key, value in strings(pending_configs.pop(), selectors=True):
            category = asset_category(key)
            if category not in available:
                continue
            if match := PROPERTY.fullmatch(value):
                value = str(values.get(match[1]) or '')
            asset = available[category].get(value)
            if not asset or asset.id in used[category]:
                continue
            used[category][asset.id] = asset
            if category == 'resources':
                pending_configs.append(asset.config)
            elif document := data_format_document(asset):
                documents.append(document)
                pending_configs.append(document)
    functions = custom_function_dependencies(configs(selected_tasks, used['resources'].values()), project.custom_functions)
    documents.extend(function.expression for function in functions)
    declared = {setting_key(pin.alias, item['key']) for pin in project.libraries for item in pin.library.get('settings', [])}
    refs = property_keys(selected_tasks, used['resources'].values(), documents, declared)
    return [key for pin in project.libraries for item in pin.library.get('settings', [])
            if item.get('required', True) and (key := setting_key(pin.alias, item['key'])) in refs
            and values.get(key) in (None, '')]


def broken_exports(previous: LibraryRelease, current: LibraryRelease) -> list[str]:
    changes = []
    def contracts(release):
        assets = {item.id: item for item in release.schemas}
        paths = {relative_schema_path(item.source_path or item.name): item.id for item in release.schemas}
        names = {item.name: item.id for item in release.schemas}

        def closure(roots):
            pending = list(roots)
            bodies = {}
            while pending:
                identity = pending.pop()
                if identity not in assets or identity in bodies:
                    continue
                asset = assets[identity]
                source = relative_schema_path(asset.source_path or asset.name)
                bodies[identity] = (source, asset.content)
                pending.extend(resolved_schema_reference(ref, source, paths, names) for ref in schema_references(asset.content))
                if document := data_format_document(asset):
                    selector = document['dataFormat'].get('schemaId')
                    if isinstance(selector, str):
                        pending.append(selector if selector in assets else names.get(selector))
            return bodies

        def task_contract(task):
            boundary = sorted(
                (activity.type, str(activity.config.get('interfaceSchemaId') or ''), str(activity.config.get('interfaceSchemaText') or ''))
                for activity in task.activities if activity.type in ('start', 'end')
            )
            schema_ids = []
            for _, selector, text in boundary:
                if selector in assets or selector in names:
                    schema_ids.append(selector if selector in assets else names[selector])
                else:
                    schema_ids.extend(resolved_schema_reference(ref, '', paths, names) for ref in schema_references(text))
            return task.input_schema, task.output_schema, boundary, closure(schema_ids)

        def resource_contract(item):
            controls = ('brokerType', 'amqpVersion', 'sslEnabled', 'tlsEnabled', 'scheme', 'connectorMode',
                        'securityProtocol', 'authenticationType', 'authentication', 'sslMode', 'encrypt',
                        'driver', 'connectionMode', 'verifyTls', 'trustServerCertificate')
            return item.type, tuple((key, item.config.get(key)) for key in controls)

        return {'tasks': task_contract, 'resources': resource_contract, 'schemas': lambda item: closure([item.id])}

    old_contracts, new_contracts = contracts(previous), contracts(current)
    for category in ASSETS:
        incoming = {item.id: item for item in getattr(current, category) if item.id in current.exports.get(category, [])}
        for old in getattr(previous, category):
            if old.id not in previous.exports.get(category, []):
                continue
            item = incoming.get(old.id)
            if not item:
                changes.append(f'{old.name} was removed from {category}.')
            elif old_contracts[category](old) != new_contracts[category](item):
                changes.append(f'{old.name} has a changed {category} contract.')
    old_settings = {item.key: (item.data_type, item.required) for item in previous.settings}
    for key in sorted(old_settings.keys() - {item.key for item in current.settings}):
        changes.append(f'{key} is no longer declared. Existing project values will be retained.')
    for item in current.settings:
        if old_settings.get(item.key) != (item.data_type, item.required) and (item.required or item.key in old_settings):
            changes.append(f'{item.key} has a new or changed binding.')
    return changes


def remove_bindings(project, pin):
    keys = {setting_key(pin.alias, setting['key']) for setting in pin.library.get('settings', [])}
    documents = [fn.expression for fn in project.custom_functions]
    documents.extend(asset.content for asset in project.schemas)
    used = keys.intersection(property_keys(project.tasks, project.resources, documents))
    if used:
        raise ValueError('Keep properties still in use: ' + ', '.join(sorted(used)))
    for rows in project.properties.values():
        rows[:] = [row for row in rows if row.key not in keys]


def validate_project_references(project: Project, previous: Project | None = None) -> None:
    normalize_project_references(project)
    resolve = _library_task_resolver(previous or project)
    current_target = _library_task_resolver(project) if previous else resolve
    available = {category: {asset.id: asset for asset in getattr(project, category)} for category in ASSETS}
    values: dict[str, set[str]] = {}
    for profile in project.properties.values():
        for item in profile:
            if isinstance(item.value, str) and item.value:
                values.setdefault(item.key, set()).add(item.value)
    tasks = [task for task in project.tasks if not task.library_origin]
    resources = [resource for resource in project.resources if not resource.library_origin]
    references = list(configs(tasks, resources, selectors=True))
    references.extend({'schemaId': item.schema_id} for item in project.shared_variables if item.schema_id)
    references.extend(item.expression for item in project.custom_functions if not item.library_origin)
    references.extend(document for asset in project.schemas if not asset.library_origin
                      and (document := data_format_document(asset)))
    for config in references:
        for field, value in strings(config, selectors=True):
            category = asset_category(field)
            if not category:
                continue
            selectors = values.get(match[1], ()) if (match := PROPERTY.fullmatch(value)) else (value,)
            for reference in selectors:
                reference = reference.strip()
                if category == 'tasks':
                    target = resolve(reference)
                    if target and target.library_origin:
                        if reference != target.id and previous and match:
                            current = current_target(reference)
                            if not current or current.id != target.id:
                                raise ValueError(f'Update the library task name used by {match[1]} to the stable task ID {target.id}.')
                        reference = target.id
                if not reference.startswith(PREFIX):
                    continue
                asset = available[category].get(reference)
                if not asset or (asset.library_origin and not asset.library_origin['public']):
                    raise ValueError(f'Project references an unavailable library asset: {reference}.')


def catalog_location():
    from .store import DATA_DIR
    return DATA_DIR / 'libraries'


def catalog() -> list[LibraryRelease]:
    releases = sample_libraries()
    for path in sorted(catalog_location().glob('*/*.json')):
        release = _read_catalog_file(path)
        if release is not None:
            releases.append(release)
    return releases


def _read_catalog_file(path, *, saved_pin=False):
    try:
        release = (_SavedRelease if saved_pin else LibraryRelease).model_validate_json(
            path.read_bytes(), context={'saved_pin': saved_pin})
        if (release.id, release.version) != (path.parent.name, path.stem):
            raise ValueError('Catalog identity mismatch')
        return release
    except (ValueError, OSError, RecursionError):
        logging.getLogger(__name__).warning('Skipping unreadable library release %s', path)
        return None


def catalog_release(identity: str, version: str, *, saved_pin=False) -> LibraryRelease | None:
    if not re.fullmatch(IDENTITY, identity) or not re.fullmatch(VERSION, version):
        return None
    for release in sample_libraries():
        if (release.id, release.version) == (identity, version):
            return release
    path = catalog_location() / identity / f'{version}.json'
    return _read_catalog_file(path, saved_pin=saved_pin) if path.is_file() else None


def save_release(release: LibraryRelease) -> LibraryRelease:
    require_project_tables(release)
    from .store import STORE_LOCK
    payload = canonical(release.model_dump(mode='json'))
    if len(payload) > MAX_LIBRARY_BYTES:
        raise ValueError('Integration Library exceeds the maximum size.')
    with STORE_LOCK:
        previous = catalog_release(release.id, release.version)
        if previous is None:
            path = catalog_location() / release.id / f'{release.version}.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            # STORE_LOCK protects threads only. Publish the complete file
            # without replacing a version committed by another process.
            temporary = NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False)
            try:
                with temporary:
                    temporary.write(payload)
                try:
                    if os.name == 'nt':
                        os.rename(temporary.name, path)
                    else:
                        os.link(temporary.name, path)
                    return release
                except FileExistsError:
                    previous = _read_catalog_file(path)
                    if previous is None:
                        raise ValueError('This catalog entry is unreadable. Restore it before publishing this version.') from None
            finally:
                Path(temporary.name).unlink(missing_ok=True)
        if digest(previous) != hashlib.sha256(payload).hexdigest():
            raise ValueError('This library version already exists with different content. Publish a new version.')
        return previous


def delete_release(identity: str, version: str) -> bool:
    """Delete one catalog release. Installed copies are pinned inside their projects."""
    if not re.fullmatch(IDENTITY, identity) or not re.fullmatch(VERSION, version):
        return False
    from .store import STORE_LOCK
    with STORE_LOCK:
        path = catalog_location() / identity / f'{version}.json'
        if not path.is_file():
            if any((item.id, item.version) == (identity, version) for item in sample_libraries()):
                raise ValueError('Libraries supplied with Studio cannot be deleted.')
            return False
        path.unlink()
        try: path.parent.rmdir()
        except OSError: pass  # Other versions remain.
    return True


def sample_libraries() -> list[LibraryRelease]:
    def task(identity, name, activities, fields):
        return {
            'id': identity, 'name': name, 'kind': 'subtask',
            'input_schema': {'type': 'object', 'properties': {field: {'type': 'string'} for field in fields}},
            'output_schema': {'type': 'object', 'properties': {field: {'type': 'string'} for field in fields}},
            'activities': activities,
            'transitions': [{'id': f'edge-{index}', 'source': left['id'], 'target': right['id']}
                            for index, (left, right) in enumerate(zip(activities, activities[1:]))],
        }

    def node(identity, name, kind, x, config=None):
        return {'id': identity, 'name': name, 'type': kind, 'position': {'x': x, 'y': 120}, 'config': config or {}}

    log_fields = ('message', 'correlationId')
    fault_fields = ('code', 'message', 'correlationId')
    logging = task('write-log', 'WriteLog', [
        node('Ops-Log-Start', 'Ops-Log-Start', 'start', 70),
        node('Ops-Log-Write', 'Ops-Log-Write', 'log', 300, {
            'operation': 'write', 'level': 'INFO', 'includePayload': False,
            'inputMappings': {'message': '${input.message}'},
        }),
        node('Ops-Log-End', 'Ops-Log-End', 'end', 530),
    ], log_fields)
    fault = task('handle-exception', 'HandleException', [
        node('Ops-Fault-Start', 'Ops-Fault-Start', 'start', 70),
        node('Ops-Fault-Log', 'Ops-Fault-Log', 'log', 300, {
            'operation': 'write', 'level': 'ERROR', 'includePayload': False,
            'inputMappings': {'message': '${input.message}'},
        }),
        node('Ops-Fault-End', 'Ops-Fault-End', 'end', 530, {
            'inputMappings': {f'result.{field}': '${input.' + field + '}' for field in fault_fields},
        }),
    ], fault_fields)
    return [
        LibraryRelease(id='operations', name='Operations', version='1.0.0',
                       description='Structured logging and a callable exception handler.',
                       tasks=[logging, fault], exports={'tasks': ['write-log', 'handle-exception'], 'schemas': ['fault-contract']},
                       schemas=[{'id': 'fault-contract', 'name': 'Fault.xsd', 'content':
                           '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
                           '<xs:element name="Fault"><xs:complexType><xs:sequence>'
                           '<xs:element name="code" type="xs:string"/><xs:element name="message" type="xs:string"/>'
                           '<xs:element name="correlationId" type="xs:string"/></xs:sequence></xs:complexType></xs:element>'
                           '</xs:schema>'}]),
        LibraryRelease(id='enterprise-connections', name='Enterprise Connections', version='1.0.0',
                       description='Reusable database and messaging connection definitions for local qualification.',
                       resources=[
                           {'id': 'database', 'type': 'jdbc', 'name': 'Database', 'config': {
                               'driver': 'sqlite', 'url': '${properties.database-path}'}},
                           {'id': 'ems-memory', 'type': 'ems', 'name': 'Local-EMS', 'config': {'mode': 'memory'}},
                       ], exports={'resources': ['database', 'ems-memory']},
                       settings=[{'key': 'database-path', 'data_type': 'string', 'required': True}]),
    ]
