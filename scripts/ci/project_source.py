"""Read the same Git-tracked Studio project in packaging and MYPYUnit."""
import base64
import json
from pathlib import PurePosixPath

from app.project_import import MAX_IMPORT_BYTES, MAX_IMPORT_FILES, project_payload


def read_project(path):
    if path.is_dir():
        path = path / 'project.json'
    with path.open('rb') as stream:
        raw = stream.read(MAX_IMPORT_BYTES + 1)
    definition = json.loads(project_payload(raw, path.name))
    if not isinstance(definition, dict):
        raise ValueError('Project definition must be an object')
    layout = definition.get('layout')
    if layout is None:
        return definition
    if not isinstance(layout, dict) or layout.get('version') != 1:
        raise ValueError('Unsupported Studio project folder layout')
    root = path.parent.resolve()
    remaining = MAX_IMPORT_BYTES - len(raw)
    files = 0

    def resolve(relative):
        if not isinstance(relative, str) or not relative or '\\' in relative or ':' in relative:
            raise ValueError('Invalid path in project folder layout')
        reference = PurePosixPath(relative)
        if reference.is_absolute() or '..' in reference.parts:
            raise ValueError('A file in the project folder layout is outside the project')
        target = (root / reference).resolve()
        if target == root or not target.is_relative_to(root):
            raise ValueError('A file in the project folder layout is outside the project')
        return target

    def read_bytes(relative):
        nonlocal remaining, files
        files += 1
        if files > MAX_IMPORT_FILES:
            raise ValueError('Project folder contains too many files')
        with resolve(relative).open('rb') as stream:
            value = stream.read(remaining + 1)
        remaining -= len(value)
        if remaining < 0:
            raise ValueError('Project folder exceeds the configured size limit')
        return value

    def read(relative):
        return read_bytes(relative).decode('utf-8-sig')

    def entries(group):
        paths = layout.get(group, [])
        if not isinstance(paths, list):
            raise ValueError(f'Invalid {group} in project folder layout')
        return paths

    def object_file(relative):
        item = json.loads(read(relative))
        if not isinstance(item, dict):
            raise ValueError('A project folder JSON file must be an object')
        return item

    schemas = []
    for relative in entries('schemas'):
        content = read(relative)
        metadata_path = relative + '.meta.json'
        metadata = object_file(metadata_path) if resolve(metadata_path).is_file() else {}
        name = PurePosixPath(relative).name
        schemas.append({'id': name, 'name': name, **metadata, 'content': content})
    tasks = [object_file(relative) for relative in entries('tasks')]
    for task in tasks:
        activities = task.get('activities', [])
        if not isinstance(activities, list) or any(not isinstance(activity, dict) for activity in activities):
            raise ValueError('A project task needs an array of activity objects')
        for activity in activities:
            config = activity.get('config')
            if isinstance(config, dict) and config.get('projectArtifact'):
                config['artifactPath'] = str(resolve(config['projectArtifact']))
    properties = {}
    for relative in entries('properties'):
        profile = object_file(relative)
        properties[profile['environment']] = profile['values']
    # Older Studios kept the suites in project.json; since the Tests folder each suite has its own file.
    tests = [object_file(relative) for relative in entries('tests')]
    if tests:
        definition['test_suites'] = {str(item['name']): item['suite'] for item in tests if item.get('name') and isinstance(item.get('suite'), dict)}
    if 'files' in layout:
        # Files of any type under resources/, for example resources/Files/Templates/invoice.xsl.
        definition['files'] = [{'folder': '/'.join(PurePosixPath(relative).parts[1:-1]), 'name': PurePosixPath(relative).name,
                                'content': base64.b64encode(read_bytes(relative)).decode('ascii')} for relative in entries('files')]
    return {**definition, 'tasks': tasks, 'resources': [object_file(relative) for relative in entries('resources')],
            'schemas': schemas, 'properties': properties, 'packaging': object_file(layout['packaging'])}
