"""Offline validation of task variables against workspace schema assets."""
from functools import lru_cache
import json
from lxml import etree

from .data_formats import DataFormats
from .schema_import import activity_schema_document
from .schema_validation import project_json_schema_catalog, schema_errors


@lru_cache(maxsize=32)
def _contract(content, filename, sample):
    if filename.lower().endswith('.xsd'):
        return content
    return activity_schema_document(content, filename, 'native', sample=sample)


@lru_cache(maxsize=16)
def _json_catalog(contract, filename, documents):
    return project_json_schema_catalog(json.loads(contract), filename, documents)


def validate_task_variable_schema(name, value, schema_id, root, assets, *, kind='Task'):
    asset = assets.get(schema_id)
    if asset is None:
        raise ValueError(f'{kind} variable "{name}" references missing schema "{schema_id}"')
    filename = asset.source_path or asset.name
    try:
        contract = _contract(asset.content, filename, getattr(asset, 'sample', False))
        if contract.lstrip().startswith('<'):
            if not isinstance(value, str):
                raise ValueError('Expected XML text')
            documents = tuple((item.source_path or item.name, item.content) for item in assets.values()
                              if (item.source_path or item.name).lower().endswith('.xsd'))
            if not root:
                document = etree.fromstring(DataFormats.safe_xml(contract))
                local = DataFormats.schema_root_name(contract)
                namespace = document.get('targetNamespace')
                root = f'{{{namespace}}}{local}' if namespace and local else local
            DataFormats.validate_xml_document(value, contract, (filename, documents), expected_root=root)
        else:
            registry = None
            if '"$ref"' in contract or '"$dynamicRef"' in contract or '"$recursiveRef"' in contract:
                documents = tuple((item.source_path or item.name, item.content) for item in assets.values()
                                  if (item.source_path or item.name).lower().endswith(('.json', '.schema'))
                                  and not getattr(item, 'sample', False))
                contract, registry = _json_catalog(contract, filename, documents)
            if errors := schema_errors(value, contract, registry=registry):
                raise ValueError('; '.join(errors))
    except Exception as error:
        raise ValueError(f'{kind} variable "{name}" failed schema "{asset.name}": {error}') from error
