"""Keep every generated subtask tied to the document structure it receives.

``link`` runs last in a staged build. It names the source or target schema on the
End of each subtask (Start already names it), and lists the fields that rules and
mappings read when the contract does not describe them: no schema is attached, or
the contract was inferred from a mapping workbook that does not mention the field.
"""
from __future__ import annotations

import json
import re

STAGES = ('Main', 'Filters', 'Validation', 'Enrichment', 'Transformation', 'Publication')
_REQUEST = re.compile(r'\$\{input\.request\.([A-Za-z_][\w-]*(?:\.[A-Za-z_][\w-]*)*)\}')


def _describe(schema, path):
    """Add a missing field to an open object schema. Return True when the schema changed."""
    node = schema
    parts = path.split('.')
    for index, part in enumerate(parts):
        if not isinstance(node, dict) or node.get('type', 'object') != 'object' or any(
                key in node for key in ('$ref', 'anyOf', 'oneOf', 'allOf')):
            return False
        properties = node.get('properties') or {}
        if part in properties:
            node = properties[part]
            continue
        if node.get('additionalProperties') is False:
            return False
        last = index == len(parts) - 1
        child = {} if last else {'type': 'object', 'properties': {}}
        node['type'] = 'object'
        node['properties'] = {**properties, part: child}
        if last:
            return True
        node = child
    return False


def link(project, assets, inferred_contracts=False):
    assets = assets or {}
    tasks = {task['name']: task for task in project['tasks'] if task['name'] in STAGES and task.get('kind') == 'subtask'}
    schemas = assets.get('contracts') or assets.get('filterSchemas') or []
    source_id = schemas[0]['id'] if schemas else None
    target_id = schemas[1]['id'] if assets.get('contracts') else None
    for name in ('Filters', 'Validation', 'Enrichment', 'Transformation'):
        end = next((a for a in reversed(tasks.get(name, {}).get('activities', []))
                    if a['type'] == 'end' and a['id'].endswith('-End')), None)
        schema_id = (target_id or source_id) if name == 'Transformation' else source_id
        if end and schema_id:
            end['config']['outputSchemaId'] = schema_id

    if assets.get('source') and not inferred_contracts:
        return
    used = sorted({path for task in tasks.values() for path in _REQUEST.findall(
        json.dumps([task.get('activities'), task.get('transitions')], default=str))})
    for name, task in tasks.items():
        described = [(task.get('input_schema') or {}).get('properties', {}).get('request')]
        if name != 'Publication':
            described.append(task['activities'][0]['config'].get('outputSchema'))
        if name in ('Filters', 'Validation', 'Enrichment'):
            described.append((task.get('output_schema') or {}).get('properties', {}).get('value'))
        for schema in described:
            if schema:
                for path in used:
                    _describe(schema, path)
    if inferred_contracts and source_id:
        for asset in project.get('schemas', []):
            if asset['id'] == source_id:
                document = json.loads(asset['content'])
                if any([_describe(document, path) for path in used]):
                    asset['content'] = json.dumps(document, ensure_ascii=False, indent=2)
