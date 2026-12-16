"""Export a deliberately independent, executable Python application.

This compiler does not serialize the Mina project model into Python.  Each
task becomes an async state machine and uses only the small generated Python
support library.  Unsupported activity semantics are rejected at build time.
"""
from __future__ import annotations

import ast
import json
import keyword
import posixpath
import re
from pathlib import Path
from pprint import pformat
from urllib.parse import unquote

if __package__:
    from .flow_graph import parallel_join
    from .flow_intake import graph_starters, starter_mode
    from .group_execution import scope_variables
else:
    from runpy import run_path
    _intake = run_path(str(Path(__file__).with_name('flow_intake.py')))
    graph_starters, starter_mode = _intake['graph_starters'], _intake['starter_mode']
    parallel_join = run_path(str(Path(__file__).with_name('flow_graph.py')))['parallel_join']
    scope_variables = run_path(str(Path(__file__).with_name('group_execution.py')))['scope_variables']


def _normalize_transform_project(project):
    if __package__:
        from .transform_compat import normalize_transform_project
    else:
        import importlib.util
        spec = importlib.util.spec_from_file_location('_mina_transform_compat', Path(__file__).with_name('transform_compat.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        normalize_transform_project = module.normalize_transform_project
    return normalize_transform_project(project)


def _runtime_activity_config(activity):
    return {key: value for key, value in (activity.get('config') or {}).items() if key != 'sampleInputText'}


def _archive_legal_files(files,project,kind,checks,external_files):
    # Preserve this compiler's supported standalone/importlib use.
    import importlib.util
    spec=importlib.util.spec_from_file_location('_mina_export_compliance',Path(__file__).with_name('distribution_compliance.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.archive_legal_files(files,project,kind,checks,external_files)


_PYTHON_LAUNCHER = b'''"""Run or check this exported Python application."""
import sys

if __name__ == '__main__':
    if '--check' in sys.argv[1:]:
        from application.diagnostics import main
    else:
        from application.main import main
    raise SystemExit(main())
'''


def _finish_python_archive(files, project, kind, checks, external_files):
    files.update({'run.py': _PYTHON_LAUNCHER, '__main__.py': _PYTHON_LAUNCHER})
    for name, body in files.items():
        if not name.endswith('.py'):
            raise ValueError(f'Python archive contains a non-Python application file: {name}')
        try:
            compile(body, name, 'exec')
        except SyntaxError as error:
            raise ValueError(f'Generated Python is invalid in {name}: {error}') from error
    files.update(_archive_legal_files(files, project, kind, checks, external_files))
    return files


SUPPORTED = {
    ('start', ''), ('end', ''), ('log', ''), ('mapper', ''), ('confirm', ''), ('confirm', 'acknowledge'),
    ('call_task', ''), ('catch', ''), ('throw', ''), ('rethrow', ''),
    ('basic', 'empty'), ('basic', 'assign'), ('basic', 'get_process_variable'), ('basic', 'sleep'), ('basic', 'checkpoint'),
    *((('basic', operation) for operation in ('deduplicate', 'message_receipt', 'replay_messages', 'aggregate_messages', 'split_records'))),
    *(('basic', operation) for operation in ('compress_payload', 'decompress_payload', 'transcode_payload_text',
                                             'pack_zip_payload', 'unpack_zip_payload')),
    ('basic', 'watermark_read'), ('basic', 'watermark_save'),
    *((('basic', operation) for operation in ('s3_list', 's3_get', 's3_put', 's3_event', 'sqs_send', 'sqs_receive', 'sqs_ack', 'cdc_receive', 'cdc_ack'))),
    *((('basic', operation) for operation in ('asyncapi_validate', 'cloudevent_encode', 'cloudevent_decode'))),
    *((('basic', operation) for operation in ('edi_parse', 'edi_render', 'edi_ack_create', 'edi_ack_read', 'as2_send', 'as2_receive', 'as2_receipt', 'as2_lookup', 'as2_mdn_receive', 'as2_mdn_deliver'))),
    ('basic', 'get_shared_variable'), ('basic', 'set_shared_variable'), ('basic', 'external_command'),
    *((('file', operation) for operation in ('read', 'write', 'list', 'delete', 'rename', 'copy', 'poll', 'checksum', 'mkdir', 'exists',
                                           'read_batch_delimited', 'read_batch_text', 'read_batch_xml', 'read_batch_json', 'path_parts', 'compare_content'))),
    *((('ftp', operation) for operation in ('get', 'put', 'delete', 'dir', 'change_dir'))),
    *((('sftp', operation) for operation in ('get', 'put', 'delete', 'dir', 'change_dir'))),
    ('http_listener', 'listen'), ('http', 'request'), ('rest', 'receiver'), ('rest', 'invoke'),
    ('http', 'sse_read'), ('http', 'websocket_exchange'), ('http', 'write_precondition'),
    ('soap', 'service'), ('soap', 'request_reply'), ('http_response', 'response'), ('http_response', ''),
    ('xml', 'parse'), ('xml', 'render'), ('json', 'parse'), ('json', 'render'),
    ('flat', 'parse'), ('flat', 'render'), ('avro', 'parse'), ('avro', 'render'), ('excel', 'read'), ('script_transform', 'transform'), ('script_transform', ''),
    ('python', 'invoke'), ('python', ''), ('java', 'invoke'), ('java', ''),
    *((('snowflake', operation) for operation in ('insert', 'query', 'update', 'delete', 'bulk_load'))),
    *((('amqp', operation) for operation in ('send', 'get', 'receive', 'dead_letter'))),
    ('kafka', 'publish'), ('kafka', 'send'), ('kafka', 'receive'), ('kafka', 'get'),
    ('pubsub', 'publish'), ('pubsub', 'pull'), ('pubsub', 'subscribe'),
    ('ems', 'send'), ('ems', 'queue_sender'), ('ems', 'publish'), ('ems', 'queue_receiver'), ('ems', 'topic_subscriber'), ('ems', 'request_reply'), ('ems', 'reply'),
    ('jms', 'send_message'), ('jms', 'receive_message'), ('jms', 'get_queue_message'), ('jms', 'request_reply'), ('jms', 'reply_message'), ('jms', 'wait_request'),
    ('sap', 'dynamic_connection'), ('sap', 'idoc_acknowledgment'), ('sap', 'idoc_confirmation'),
    ('sap', 'idoc_converter'), ('sap', 'idoc_parser'), ('sap', 'idoc_reader'),
    ('sap', 'post_idoc'), ('sap', 'idoc_renderer'), ('sap', 'invoke_rfc_bapi'),
    ('sap', 'read_table'),
    ('sap', 'idoc_listener'), ('sap', 'rfc_bapi_listener'), ('sap', 'reply_rfc_bapi'),
    ('timer', ''), ('timer', 'schedule'),
    *((('jdbc', operation) for operation in ('insert', 'update', 'query', 'truncate', 'delete', 'call', 'dynamic', 'metadata', 'health_check'))),
}
STRUCTURAL = {'start', 'end', 'log', 'mapper', 'call_task', 'catch', 'throw', 'rethrow'}
STRUCTURAL_ONLY = {'start', 'end', 'catch'}
SUPPORTED_GROUP_TYPES = {'if', 'for_each', 'iterate', 'while', 'repeat', 'repeat_on_error',
                         'critical_section', 'transaction_jdbc', 'scope', 'none'}
ACTIVITY_CAPABILITY_BY_KIND = {
    'timer': 'timer', 'confirm': 'confirm', 'throw': 'faults', 'rethrow': 'faults',
    'log': 'log', 'basic': 'basic', 'mapper': 'mapper', 'call_task': 'call_task',
    'file': 'file', 'excel': 'excel', 'ftp': 'transfer', 'sftp': 'transfer',
    'http_response': 'http_response', 'script_transform': 'script_transform', 'python': 'python',
    'java': 'java', 'kafka': 'kafka', 'pubsub': 'pubsub', 'sap': 'sap',
    'ems': 'jms', 'jms': 'jms', 'jdbc': 'jdbc', 'snowflake': 'snowflake', 'amqp': 'amqp',
}

def _activity_capabilities(kind: str, operation: str) -> set[str] | None:
    """Resolve one persisted activity model to linker capabilities.

    ``None`` deliberately means that the compiler registry has no linker rule;
    an empty set is a valid rule for structural nodes that need no optional
    implementation.  This distinction prevents newly added Studio activities
    from being silently omitted by the exporter.
    """
    if kind in STRUCTURAL_ONLY:
        return set()
    if kind in {'xml', 'json', 'flat'}:
        return {'data_formats'}
    if kind == 'avro':
        return {'data_formats', 'avro'}
    if kind == 'http_listener' or kind == 'rest' and operation == 'receiver' or kind == 'soap' and operation == 'service':
        return {'inbound_http'}
    if kind in {'http', 'rest', 'soap'}:
        return {'http_client'}
    capability = ACTIVITY_CAPABILITY_BY_KIND.get(kind)
    return {capability} if capability else None


def _validate_capability_registry() -> None:
    """Require linker metadata for every operation the exporter advertises."""
    missing = sorted(f'{kind}/{operation or "default"}' for kind, operation in SUPPORTED
                     if _activity_capabilities(kind, operation) is None)
    if missing:
        raise RuntimeError('Raw Python capability registry is incomplete: ' + ', '.join(missing))


def _edge_type(edge: dict) -> str:
    """Normalize transitions saved by older Studio builds.

    Older project files commonly persisted an ordinary transition as either a
    missing field, an empty string, or JSON null.  They all mean ``success``.
    """
    return str(edge.get('type') or 'success')


def _sap_messaging_sources(config: dict) -> set[str]:
    source = str(config.get('messagingSource') or '').strip().lower().replace(' ', '')
    if source in {'', 'nomessaging', 'direct', 'sapjcorfc/idoc_inbound_asynchronous'}:
        return set()
    supported = {'kafka', 'ems', 'jms'}
    return {source} if source in supported else supported


def _project_capabilities(project: dict) -> set[str]:
    """Compute the executable capability closure for the selected task graph."""
    capabilities = {'structural'}
    for task in project.get('tasks', []):
        for activity in task.get('activities', []):
            kind = str(activity.get('type') or '')
            operation = str(activity.get('config', {}).get('operation') or '')
            if kind not in {'start', 'end', 'catch'}:
                capabilities.add(f'activity:{kind}/{operation or "default"}')
            linked = _activity_capabilities(kind, operation)
            if linked is None:
                raise RuntimeError(f'Raw Python capability registry has no rule for {kind}/{operation or "default"}')
            capabilities.update(linked)
            if kind == 'sap' and operation == 'idoc_listener':
                sources = _sap_messaging_sources(activity.get('config') or {})
                if 'kafka' in sources: capabilities.add('kafka')
                if sources & {'ems', 'jms'}: capabilities.add('jms')
        for group in task.get('groups') or []:
            capabilities.add(f"group:{group.get('type') or 'unknown'}")
            if group.get('type') == 'transaction_jdbc': capabilities.add('jdbc')
    return capabilities


def _project_artifact_closure(project: dict) -> tuple[list[dict], list[dict]]:
    """Return the transitive resource and schema closure for selected tasks.

    A task can reference a connection which itself delegates to another shared
    resource, and an XSD/JSON schema can include another schema. Packaging only
    the first object found in the task would create a small, but broken,
    archive. Follow those references while excluding unrelated project assets.
    """
    resources = project.get('resources') or []
    resource_by_id = {str(item.get('id') or ''): item for item in resources}
    referenced_ids: set[str] = set()
    dynamic_resource_types: set[str] = set()
    expected_type = {'ems': 'ems', 'jms': 'jms', 'kafka': 'kafka', 'pubsub': 'pubsub', 'sap': 'sap',
                     'jdbc': 'jdbc', 'snowflake': 'snowflake', 'amqp': 'amqp', 'ftp': 'ftp', 'sftp': 'sftp',
                     'http': 'http', 'http_listener': 'http', 'rest': 'http', 'soap': 'http'}
    def collect(value, activity_type='', resource_types=None):
        resource_types = resource_types or {}
        if isinstance(value, dict):
            for key, child in value.items():
                if isinstance(child, str) and ('resourceid' in key.lower() or key.lower().endswith('connectionid')):
                    if child in resource_by_id: referenced_ids.add(child)
                    elif '${' in child:
                        types = resource_types.get(key.lower())
                        if types is not None: dynamic_resource_types.update(types)
                        elif activity_type in expected_type: dynamic_resource_types.add(expected_type[activity_type])
                collect(child, activity_type, resource_types)
        elif isinstance(value, list):
            for child in value: collect(child, activity_type, resource_types)
    for task in project.get('tasks', []):
        for activity in task.get('activities', []):
            config = activity.get('config') or {}
            kind = activity.get('type')
            operation = str(config.get('operation') or '')
            resource_types = {}
            if kind == 'sap' and operation == 'idoc_listener':
                resource_types['messagingresourceid'] = _sap_messaging_sources(config)
            if kind == 'basic' and operation.startswith('as2_'):
                resource_types['resourceid'] = {'trading_partner'}
            collect(config, kind, resource_types)
        for group in task.get('groups') or []: collect(group.get('config') or {}, 'jdbc' if group.get('type') == 'transaction_jdbc' else '')
    # Shared resources may be layered. Retain dependencies of selected
    # resources recursively instead of retaining every project connection.
    scanned_resources: set[str] = set()
    while True:
        for resource in resources:
            if str(resource.get('type') or '') in dynamic_resource_types:
                referenced_ids.add(str(resource.get('id') or ''))
        pending_resources = referenced_ids - scanned_resources
        if not pending_resources: break
        for resource_id in pending_resources:
            scanned_resources.add(resource_id)
            resource = resource_by_id.get(resource_id)
            if resource:
                collect(resource.get('config') or {}, str(resource.get('type') or ''))
    selected_resources = [resource for resource in resources if str(resource.get('id') or '') in referenced_ids]
    schema_references: set[str] = set()
    known_schemas = {str(schema.get('id') or ''): schema for schema in project.get('schemas') or []}
    known_schemas.update({str(schema.get('name') or ''): schema for schema in project.get('schemas') or []})
    dynamic_schema_reference = False
    def collect_schemas(value, key=''):
        nonlocal dynamic_schema_reference
        if isinstance(value, dict):
            for child_key, child in value.items(): collect_schemas(child, str(child_key))
        elif isinstance(value, list):
            for child in value: collect_schemas(child, key)
        elif isinstance(value, str) and 'schema' in key.lower():
            if value in known_schemas: schema_references.add(value)
            elif '${' in value: dynamic_schema_reference = True
    for task in project.get('tasks', []):
        collect_schemas(task)
        for activity in task.get('activities', []):
            if activity.get('type') not in ('xml', 'json', 'flat'): continue
            config = activity.get('config', {})
            layout = known_schemas.get(config.get('dataFormatId'))
            if layout:
                schema_references.add(config['dataFormatId'])
                try: collect_schemas(json.loads(layout['content']))
                except (ValueError, TypeError): pass
            # A format contract can reference a namespace rather than a file.
            # Ship the offline XSD catalog for activities that use schemas.
            if layout or config.get('schemaId') or config.get('schemaText'):
                schema_references.update(name for name, asset in known_schemas.items() if asset.get('name', '').lower().endswith('.xsd'))
    for resource in selected_resources: collect_schemas(resource)
    collect_schemas(project.get('shared_variables', []))
    if dynamic_schema_reference:
        schema_references.update(known_schemas)
    selected_schema_ids = {id(known_schemas[name]) for name in schema_references}
    # Follow XSD include/import schemaLocation and JSON Schema $ref values.
    schema_paths: dict[str, list[dict]] = {}
    schema_aliases: dict[str, dict] = {}
    json_schema_ids: dict[str, list[dict]] = {}
    xsd_catalog = []
    for schema in project.get('schemas') or []:
        source = str(schema.get('source_path') or schema.get('name') or '').replace('\\', '/')
        schema_paths.setdefault(posixpath.normpath(source), []).append(schema)
        if source.lower().endswith('.xsd'):
            xsd_catalog.append(schema)
        elif source.lower().endswith(('.json', '.schema')) and not schema.get('sample'):
            try: definition = json.loads(schema.get('content') or '')
            except (TypeError, ValueError): definition = None
            if isinstance(definition, dict) and isinstance(definition.get('$id'), str):
                json_schema_ids.setdefault(definition['$id'], []).append(schema)
        for alias in (str(schema.get('id') or ''), str(schema.get('name') or '')):
            if alias:
                schema_aliases[alias] = schema
                schema_aliases[alias.replace('\\', '/').rsplit('/', 1)[-1]] = schema
    pending_schemas = [schema for schema in project.get('schemas') or [] if id(schema) in selected_schema_ids]
    while pending_schemas:
        schema = pending_schemas.pop()
        content = str(schema.get('content') or '')
        source = str(schema.get('source_path') or schema.get('name') or '').replace('\\', '/')
        # The runtime resolves imports without a location by namespace and
        # rejects ambiguous matches. Preserve that offline catalog in the archive.
        if source.lower().endswith('.xsd') and any(
            'schemaLocation' not in tag for tag in re.findall(r'<(?:[\w.-]+:)?import\b[^>]*>', content)
        ):
            for dependency in xsd_catalog:
                if id(dependency) not in selected_schema_ids:
                    selected_schema_ids.add(id(dependency))
                    pending_schemas.append(dependency)
        references = re.findall(r'''schemaLocation\s*=\s*["']([^"']+)["']''', content)
        references.extend(re.findall(r'''["']\$(?:ref|dynamicRef|recursiveRef)["']\s*:\s*["']([^"']+)["']''', content))
        for reference in references:
            path = reference.split('#', 1)[0].replace('\\', '/')
            if not path: continue
            relative = posixpath.normpath(posixpath.join(posixpath.dirname(source), unquote(path)))
            exact = json_schema_ids.get(path) or schema_paths.get(relative) or schema_paths.get(path)
            fallback = schema_aliases.get(path) or schema_aliases.get(path.rsplit('/', 1)[-1])
            for dependency in exact or ([fallback] if fallback is not None else []):
                if id(dependency) not in selected_schema_ids:
                    selected_schema_ids.add(id(dependency))
                    pending_schemas.append(dependency)
    selected_schemas = [schema for schema in project.get('schemas') or [] if id(schema) in selected_schema_ids]
    return selected_resources, selected_schemas


def _profile_closure(project: dict, profiles: dict[str, list[dict]]) -> dict[str, list[dict]]:
    if __package__:
        from .retry_policy import outbound_activity
    else:
        from runpy import run_path
        outbound_activity = run_path(str(Path(__file__).with_name('retry_policy.py')))['outbound_activity']

    includes_outbound = any(outbound_activity(activity['type'], (activity.get('config') or {}).get('operation', ''))
                            for task in project.get('tasks') or [] for activity in task.get('activities') or [])
    referenced = {key: project.get(key) or [] for key in ('tasks', 'resources', 'schemas', 'custom_functions')}
    searchable = repr(referenced)
    expressions = set(re.findall(r'\$\{([^}]+)\}', searchable))
    explicit_properties = {value.removeprefix('properties.') for value in expressions if value.startswith('properties.')}
    # XPath and stylesheets can name a property without a template reference.
    # Inspect the original strings so quoting in repr does not change the key.
    if 'getModuleProperty' in searchable:
        property_call = re.compile(r""":getModuleProperty\s*\(\s*(['"])([^'"]+)\1\s*\)""")
        pending_values = [referenced]
        while pending_values:
            value = pending_values.pop()
            if isinstance(value, dict):
                pending_values.extend(value.values())
            elif isinstance(value, (list, tuple)):
                pending_values.extend(value)
            elif isinstance(value, str) and 'getModuleProperty' in value:
                from html import unescape
                text = unescape(value).replace(r'\"', '"').replace(r"\'", "'")
                explicit_properties.update(match[2] for match in property_call.finditer(text))
    result = {}
    for environment, values in profiles.items():
        by_key = {str(item.get('key') or ''): item for item in values}
        # Studio accepts both `${properties.connections.sap.host}` and the
        # concise `${connections.sap.host}` form.  Treat an expression as a
        # profile reference when it exactly matches a declared property key;
        # expressions such as `${input.id}` remain runtime expressions.
        required = set(explicit_properties)
        if 'advanced.logPayload' in by_key:
            required.add('advanced.logPayload')
        required.update(value for value in expressions if value in by_key)
        if includes_outbound:
            required.update(key for key in by_key if key.startswith('advanced.retry'))
        pending = list(required)
        while pending:
            item = by_key.get(pending.pop())
            if not item: continue
            aliases = set(re.findall(r'\$\{([^}]+)\}', str(item.get('value') or '')))
            for alias in {value.removeprefix('properties.') for value in aliases if value.startswith('properties.')} | (aliases & set(by_key)):
                if alias not in required: required.add(alias); pending.append(alias)
        result[environment] = [item for item in values if str(item.get('key') or '') in required]
    return result


def _filter_capability_blocks(source: str, capabilities: set[str]) -> str:
    """Remove marked implementation blocks that are unreachable in this project."""
    output, keep_stack = [], []
    marker = re.compile(r'^(\s*)# CAPABILITY ([A-Za-z0-9_:-]+) (START|END)\s*$')
    for line in source.splitlines():
        match = marker.match(line)
        if match:
            if match.group(3) == 'START': keep_stack.append(match.group(2) in capabilities)
            elif keep_stack: keep_stack.pop()
            continue
        if all(keep_stack) if keep_stack else True: output.append(line)
    return '\n'.join(output) + '\n'


def _prune_module(source: str, roots: set[str]) -> bytes:
    """Retain selected top-level functions and their transitive Python dependencies."""
    tree = ast.parse(source)
    definitions = {node.name: node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    assignments: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name): assignments[target.id] = node
    kept = set(roots)
    changed = True
    while changed:
        changed = False
        nodes = [definitions[name] for name in kept if name in definitions] + [assignments[name] for name in kept if name in assignments]
        referenced = {child.id for node in nodes for child in ast.walk(node) if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)}
        additions = referenced & (set(definitions) | set(assignments)) - kept
        if additions: kept.update(additions); changed = True
    kept_nodes = [definitions[name] for name in kept if name in definitions] + [assignments[name] for name in kept if name in assignments]
    used = {child.id for node in kept_nodes for child in ast.walk(node) if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)} | kept
    body = []
    for index, node in enumerate(tree.body):
        if index == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str): body.append(node); continue
        if isinstance(node, ast.ImportFrom) and node.module == '__future__': body.append(node); continue
        if isinstance(node, ast.Import):
            aliases = [alias for alias in node.names if (alias.asname or alias.name.split('.')[0]) in used]
            if aliases: node.names = aliases; body.append(node)
            continue
        if isinstance(node, ast.ImportFrom):
            aliases = [alias for alias in node.names if (alias.asname or alias.name) in used]
            if aliases: node.names = aliases; body.append(node)
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name in kept: body.append(node)
            continue
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(target, ast.Name) and target.id in kept for target in targets): body.append(node)
    tree.body = body
    ast.fix_missing_locations(tree)
    return (ast.unparse(tree) + '\n').encode('utf-8')


def _specialize_module(source: str, limits: dict[str, dict[str, set[str]]]) -> str:
    """Narrow operation/kind branches to the statically reachable variants."""
    class Specializer(ast.NodeTransformer):
        active: dict[str, set[str]] = {}
        def _function(self, node):
            previous, self.active = self.active, limits.get(node.name, {})
            node = self.generic_visit(node)
            self.active = previous
            return node
        visit_FunctionDef = _function
        visit_AsyncFunctionDef = _function
        def visit_Compare(self, node):
            node = self.generic_visit(node)
            if len(node.ops) != 1 or len(node.comparators) != 1 or not isinstance(node.left, ast.Name): return node
            allowed = self.active.get(node.left.id)
            if not allowed: return node
            comparator = node.comparators[0]
            if isinstance(node.ops[0], (ast.Eq, ast.NotEq)) and isinstance(comparator, ast.Constant) and isinstance(comparator.value, str):
                possible = comparator.value in allowed
                if isinstance(node.ops[0], ast.NotEq): possible = not possible
                if len(allowed) == 1 or not possible: return ast.copy_location(ast.Constant(possible), node)
            if isinstance(node.ops[0], (ast.In, ast.NotIn)) and isinstance(comparator, (ast.Set, ast.Tuple, ast.List)):
                values = {item.value for item in comparator.elts if isinstance(item, ast.Constant) and isinstance(item.value, str)}
                intersection = values & allowed
                result = bool(intersection)
                if isinstance(node.ops[0], ast.NotIn): result = bool(allowed - values)
                if not result or allowed <= values and isinstance(node.ops[0], ast.In) or allowed.isdisjoint(values) and isinstance(node.ops[0], ast.NotIn):
                    return ast.copy_location(ast.Constant(result), node)
                comparator.elts = [ast.Constant(value) for value in sorted(intersection if isinstance(node.ops[0], ast.In) else values & allowed)]
            return node
        def visit_If(self, node):
            node = self.generic_visit(node)
            if isinstance(node.test, ast.Constant) and isinstance(node.test.value, bool): return node.body if node.test.value else node.orelse
            return node
    tree = Specializer().visit(ast.parse(source))
    ast.fix_missing_locations(tree)
    return ast.unparse(tree) + '\n'


def _starter_event(task: dict) -> dict | None:
    if task.get('kind') != 'starter': return None
    activities = {item['id']: item for item in task['activities']}
    def mode(item):
        return starter_mode(item['type'], item.get('config', {}).get('operation') or '')
    entries = graph_starters(task['activities'], (edge['target'] for edge in task.get('transitions', [])),
                             lambda item: item['id'], lambda item: item['type'] == 'start', mode)
    if len(entries) != 1: return None
    candidate = entries[0]
    if candidate['type'] == 'start':
        # Keep the previously supported direct-export form of a Starter Task
        # with a Start wrapper for a single downstream event activity.
        successors = [edge['target'] for edge in task.get('transitions', [])
                      if edge['source'] == candidate['id'] and _edge_type(edge) == 'success']
        if len(successors) == 1: candidate = activities.get(successors[0], candidate)
    return candidate if mode(candidate) in ('http', 'listener', 'schedule') else None


def _identifier(value: str) -> str:
    result = re.sub(r'[^A-Za-z0-9_]', '_', value).strip('_') or 'task'
    return f'_{result}' if result[0].isdigit() else result


def _condition_source(value: str) -> str:
    return f'condition({str(value or "").strip()!r}, ctx)'


def _simple_group_plans(task: dict) -> list[dict]:
    """Accept only structured groups that compile to inline Python control flow."""
    groups = task.get('groups') or []
    if not groups: return []
    if len(groups) > 1:
        by_id = {group['id']: group for group in groups}
        if len(by_id) != len(groups): raise ValueError(f"{task['name']}: duplicate group identifiers")
        def ancestors(group: dict) -> list[str]:
            result, seen = [], set()
            current = group.get('parent_group_id')
            while current:
                if current not in by_id or current in seen:
                    raise ValueError(f"{task['name']}: invalid nested group hierarchy")
                result.append(current); seen.add(current)
                current = by_id[current].get('parent_group_id')
            return result
        lineage = {group['id']: ancestors(group) for group in groups}
        descendants = {}
        for group in groups:
            children = [child for child in groups if group['id'] in lineage[child['id']]]
            descendants[group['id']] = set(group.get('member_activity_ids') or []) - set(by_id)
            for child in children:
                descendants[group['id']].update(set(child.get('member_activity_ids') or []) - set(by_id))
        for left in groups:
            for right in groups:
                if left['id'] >= right['id']: continue
                if descendants[left['id']] & descendants[right['id']] and left['id'] not in lineage[right['id']] and right['id'] not in lineage[left['id']]:
                    raise ValueError(f"{task['name']}: overlapping sibling groups are ambiguous")
        plans = []
        for group in sorted(groups, key=lambda item: (len(lineage[item['id']]), item['id'])):
            flattened = {**group, 'parent_group_id': None, 'member_activity_ids': sorted(descendants[group['id']])}
            compiled = _simple_group_plans({**task, 'groups': [flattened]})
            for plan in compiled:
                plan['parent_group_id'] = group.get('parent_group_id')
                plan['depth'] = len(lineage[group['id']])
            plans.extend(compiled)
        transactions = {plan['id']: plan['config']['resourceId'] for plan in plans if plan['type'] == 'transaction_jdbc'}
        for group_id, resource in transactions.items():
            if any(transactions.get(parent) == resource for parent in lineage[group_id]):
                raise ValueError(f"{task['name']}: nested JDBC transactions cannot reuse the same connection {resource!r}")
        return plans
    if len(groups) != 1 or groups[0].get('type') not in SUPPORTED_GROUP_TYPES or groups[0].get('parent_group_id'):
        raise ValueError(f"{task['name']}: this group requires the engine-backed Python export")
    group = groups[0]
    cfg = group.get('config') or {}
    if cfg.get('faultHandlers'):
        raise ValueError(f"{task['name']}: scope fault handlers require the engine-backed Python export")
    locals_ = scope_variables(cfg) if group['type'] in {'scope', 'none', 'transaction_jdbc'} else []
    if group['type'] in {'scope', 'none'} and not locals_:
        return []
    members = set(group.get('member_activity_ids') or [])
    if not members: raise ValueError(f"{task['name']}: If group is empty")
    transitions = task.get('transitions') or []
    entries = {edge['target'] for edge in transitions if edge['source'] not in members and edge['target'] in members}
    exits = [edge for edge in transitions if edge['source'] in members and edge['target'] not in members]
    if len(entries) != 1 or len({edge['source'] for edge in exits}) != 1 or any(_edge_type(edge) != 'success' for edge in exits):
        raise ValueError(f"{task['name']}: direct group needs one external entry and unconditional transitions from one exit activity")
    internal = {}
    for edge in transitions:
        if edge['source'] in members and edge['target'] in members:
            internal.setdefault(edge['source'], []).append(_edge_type(edge))
    for source, kinds in internal.items():
        if 'error' in kinds:
            raise ValueError(f"{task['name']}: direct group cannot contain internal error transitions")
        if {'success_condition', 'success_no_match'}.intersection(kinds) and (
            source == exits[0]['source'] or sorted(kinds) != ['success_condition', 'success_no_match']
        ):
            raise ValueError(f"{task['name']}: a direct group condition needs one internal condition and one internal otherwise branch")
    if any('success_condition' in kinds for kinds in internal.values()):
        # A conditional path must reach the boundary so the loop advances and restores its variables.
        predecessors = {}
        for edge in transitions:
            if edge['source'] in members and edge['target'] in members:
                predecessors.setdefault(edge['target'], []).append(edge['source'])
        exit_members = set()
        pending = [exits[0]['source']]
        while pending:
            member = pending.pop()
            if member not in exit_members:
                exit_members.add(member)
                pending.extend(predecessors.get(member, []))
        if exit_members != members:
            raise ValueError(f"{task['name']}: all direct group branches must reach the group exit")
    activity_types = {activity['id']: activity['type'] for activity in task['activities']}
    if any(activity_types.get(member) in (None, 'end', 'http_response') for member in members):
        raise ValueError(f"{task['name']}: direct group has a missing or terminal member")
    reachable = set()
    pending = list(entries)
    while pending:
        member = pending.pop()
        if member in reachable: continue
        reachable.add(member)
        pending.extend(edge['target'] for edge in transitions if edge['source'] == member and edge['target'] in members)
    if reachable != members:
        raise ValueError(f"{task['name']}: direct group has disconnected members")
    expression = _condition_source(str(cfg.get('condition') or '')) if group['type'] in {'if', 'while'} or group['type'] == 'repeat' and cfg.get('condition') else ''
    if group['type'] == 'repeat' and not expression and cfg.get('count', cfg.get('iterations')) is None:
        raise ValueError(f"{task['name']}: Repeat group needs a condition or count")
    if group['type'] == 'repeat_on_error':
        expression = _condition_source(str(cfg.get('stopCondition') or ('false' if cfg.get('resetOnRetry') is True else '')))
    if group['type'] in {'for_each', 'iterate'}:
        if cfg.get('collection', cfg.get('source')) in (None, '') and not (group['type'] == 'for_each' and cfg.get('start') is not None and cfg.get('end') is not None):
            raise ValueError(f"{task['name']}: collection group needs a source or numeric range")
    if group['type'] == 'transaction_jdbc':
        jdbc_members = [activity for activity in task['activities'] if activity['id'] in members and activity['type'] == 'jdbc']
        if not jdbc_members:
            raise ValueError(f"{task['name']}: JDBC transaction group needs JDBC activities")
        configured = str(cfg.get('resourceId') or '')
        used = {str(item.get('config', {}).get('resourceId') or '') for item in jdbc_members}
        if not configured and len(used) == 1: configured = next(iter(used))
        if not configured or any(item not in ('', configured) for item in used):
            raise ValueError(f"{task['name']}: JDBC transaction group needs one static shared connection")
        cfg = {**cfg, 'resourceId': configured}
    exit_source = exits[0]['source']
    exit_targets = [edge['target'] for edge in exits]
    return [{'entry': next(iter(entries)), 'exit_source': exit_source,
             'exit_target': exit_targets[0] if len(exit_targets) == 1 else (exit_source,),
             'exit_targets': exit_targets, 'expression': expression,
             'type': group['type'], 'config': cfg, 'id': group['id'], 'members': members, 'locals': locals_,
             'parent_group_id': group.get('parent_group_id'), 'depth': 0}]


def _direct_scope_names(plan):
    cfg = plan['config']
    if plan['type'] in {'for_each', 'iterate', 'while', 'repeat', 'repeat_on_error'}:
        names = [str(cfg.get('indexVariable') or 'index'), 'currentIndex']
        if plan['type'] in {'for_each', 'iterate'}:
            names.extend((str(cfg.get('currentElementName') or cfg.get('itemVariable') or 'currentElement'), 'currentElement'))
            if plan.get('scopedAccumulator'):
                names.append(plan['scopedAccumulator'])
        return tuple(dict.fromkeys(names))
    return tuple(variable['name'] for variable in plan['locals'])


def _direct_restore_scope(plan):
    names = _direct_scope_names(plan)
    if not names:
        return []
    group_id = plan['id']
    return [f'ctx.iteration_focus.pop({group_id!r}, None)', f'if {group_id!r} in group_variables:',
            f'    for key in {names!r}: ctx.variables.pop(key, None)',
            f'    ctx.variables.update(group_variables.pop({group_id!r}))']


def _direct_group_exit_lines(plans, target):
    """Close completed inner boundaries before advancing an enclosing loop."""
    lines = []
    for plan in sorted(plans, key=lambda item: item['depth'], reverse=True):
        group_id, kind = plan['id'], plan['type']
        if kind in {'for_each', 'iterate', 'while', 'repeat'}:
            if kind in {'for_each', 'iterate'} and plan['config'].get('accumulateOutput'):
                accumulator = str(plan['config'].get('accumulatorVariable') or f'{group_id}Results')
                lines.extend([f'group_accumulators[{group_id!r}].append(ctx.last)',
                              f'ctx.variables[{accumulator!r}] = list(group_accumulators[{group_id!r}])'])
            return [*lines, f'next_group = {group_id!r}', f'current = {plan["entry"]!r}']
        if kind == 'transaction_jdbc':
            lines.extend([
                f'transaction_conn = transaction_connections.pop({group_id!r})',
                f'transaction_resource_id = transaction_resources.pop({group_id!r})',
                'try: await asyncio.to_thread(transaction_conn.commit)',
                'finally: await asyncio.to_thread(transaction_conn.close)',
                'ctx.transactions.pop(transaction_resource_id, None)',
            ])
        elif kind == 'critical_section':
            lines.append(f'critical_locks.pop({group_id!r}).release()')
        elif kind == 'repeat_on_error':
            lines.extend([
                f'retry_remaining.pop({group_id!r}, None)',
                f'retry_iterations.pop({group_id!r}, None)',
                f'retry_snapshots.pop({group_id!r}, None)',
            ])
        lines.extend(_direct_restore_scope(plan))
    return [*lines, f'current = {target!r}']


def _direct_literal(value, indent: int = 0) -> str:
    """Compile expressions into Python reference objects, never Mina syntax."""
    import json
    if isinstance(value, dict) and any(key in value for key in ('script', 'libraries', 'outputs', 'sourceSchema')):
        literal = {'script', 'libraries', 'outputs', 'sourceSchema'}
        return '{' + ', '.join(repr(key) + ': ' + (repr(item) if key in literal else _direct_literal(item, indent + 4)) for key, item in value.items()) + '}'
    if isinstance(value, str):
        if value.startswith('__mina_constant__:'): return repr(value)
        if value.strip()[:1] in ("'", '"') and value.strip()[-1:] == value.strip()[:1]: return repr(value)
        if value.strip().startswith(('{', '[')):
            try:
                json.loads(value)
                return repr(value)
            except (ValueError, TypeError): pass
        matches = list(re.finditer(r'\$\{([^}]+)\}', value))
        if len(matches) == 1 and matches[0].span() == (0, len(value)):
            return f'Reference({matches[0].group(1)!r})'
        if matches:
            parts = []
            cursor = 0
            for match in matches:
                if match.start() > cursor: parts.append(repr(value[cursor:match.start()]))
                parts.append(f'Reference({match.group(1)!r})')
                cursor = match.end()
            if cursor < len(value): parts.append(repr(value[cursor:]))
            return 'Template((' + ', '.join(parts) + (',' if len(parts) == 1 else '') + '))'
    if isinstance(value, dict):
        if not value: return 'dict()'
        if all(isinstance(key, str) and key.isidentifier() and not keyword.iskeyword(key) for key in value):
            pad = ' ' * indent
            fields = [f'{pad}    {key}={repr(item) if key in {"constant", "openApiDocument", "openApiReferenceDocuments", "customFunctions", "targetSchema", "targetSchemaText", "sourceSchemaText", "schemaText", "interfaceSchemaText", "lookupTables", "testCases", "templateHistory", "contractBaseline", "xmlSource", "xmlStylesheet", "xmlNamespaces", "xmlVariables", "sourceTypeOverrides", "sourceCoercions", "xmlSchemaDocuments"} else _direct_literal(item, indent + 4)},' for key, item in value.items()]
            return 'dict(\n' + '\n'.join(fields) + f'\n{pad})'
        return '{' + ', '.join(f'{key!r}: {repr(item) if key in {"constant", "openApiDocument", "openApiReferenceDocuments", "customFunctions", "targetSchema", "targetSchemaText", "sourceSchemaText", "schemaText", "interfaceSchemaText", "lookupTables", "testCases", "templateHistory", "contractBaseline", "xmlSource", "xmlStylesheet", "xmlNamespaces", "xmlVariables", "sourceTypeOverrides", "sourceCoercions", "xmlSchemaDocuments"} else _direct_literal(item, indent)}' for key, item in value.items()) + '}'
    if isinstance(value, list):
        return '[' + ', '.join(_direct_literal(item, indent) for item in value) + ']'
    return repr(value)


def validate_raw_python(project: dict) -> None:
    _validate_capability_registry()
    failures: list[str] = []
    task_ids = {task['id'] for task in project['tasks']}
    for task in project['tasks']:
        incoming_ids = {edge['target'] for edge in task.get('transitions', [])}
        entry_ids = {activity['id'] for activity in task['activities'] if activity['type'] == 'start'} or {
            activity['id'] for activity in task['activities'] if activity['id'] not in incoming_ids and activity['type'] != 'catch'
        }
        try: group_plans = _simple_group_plans(task)
        except ValueError as error:
            failures.append(str(error))
            group_plans = []
        starter_event = _starter_event(task)
        for activity in task.get('activities', []):
            kind = str(activity['type'])
            operation = str(activity.get('config', {}).get('operation') or ('empty' if kind == 'basic' else ''))
            if kind not in STRUCTURAL and (kind, operation) not in SUPPORTED:
                failures.append(f"{task['name']} / {activity['name']}: {kind}/{operation or 'default'}")
            if kind in {'ems', 'jms'} and operation in {'queue_receiver', 'topic_subscriber', 'receive_message', 'get_queue_message', 'wait_request'}:
                client_ack = str(activity.get('config', {}).get('acknowledgeMode') or 'Auto').strip().lower() not in {'auto', 'automatic'}
                if client_ack and not (starter_event and activity['id'] == starter_event['id']):
                    failures.append(f"{task['name']} / {activity['name']}: client acknowledgement requires a Starter Task receiver")
            if kind == 'call_task' and not activity.get('config', {}).get('dynamicTaskId') and str(activity.get('config', {}).get('taskId') or '') not in task_ids:
                failures.append(f"{task['name']} / {activity['name']}: Call Sub Task needs a static taskId")
        outbound: dict[str, list[str]] = {}
        for edge in task.get('transitions', []):
            if _edge_type(edge) in {'success', 'success_condition', 'success_no_match'}:
                outbound.setdefault(edge['source'], []).append(_edge_type(edge))
        outgoing = {}
        for source, kinds in outbound.items():
            success = kinds.count('success')
            conditional = kinds.count('success_condition')
            otherwise = kinds.count('success_no_match')
            outgoing[source] = success + max(conditional, otherwise) if conditional else success or otherwise

        grouped = set().union(*(plan['members'] for plan in group_plans))
        graph = [(edge['source'], edge['target'], _edge_type(edge)) for edge in task.get('transitions', [])]
        terminals = {node['id'] for node in task['activities'] if node['type'] in ('end', 'http_response')}
        global_catches = {node['id'] for node in task['activities'] if node['type'] == 'catch'} - {
            target for _, target, kind in graph if kind == 'error'
        }
        for source_id, count in outgoing.items():
            if count <= 1: continue
            targets = [target for source, target, kind in graph if source == source_id and kind != 'error']
            join = parallel_join(graph, targets, terminals, fork=source_id) if grouped else None
            pending = targets + (list(global_catches) if grouped else [])
            visited = set()
            if any(source_id in plan['members'] and any(target in plan['members'] for target in targets)
                   for plan in group_plans):
                failures.append(f"{task['name']}: parallel branches inside groups are not yet supported by direct code")
                continue
            while pending:
                candidate = pending.pop()
                if candidate == join or candidate in visited:
                    continue
                if candidate == source_id:
                    failures.append(f"{task['name']}: parallel branches cannot cycle back to their fork")
                    break
                if candidate in grouped:
                    failures.append(f"{task['name']}: parallel branches must join before entering a group in direct code")
                    break
                visited.add(candidate)
                if candidate not in terminals:
                    pending.extend(target for source, target, kind in graph if source == candidate and (grouped or kind != 'error'))
    if failures:
        raise ValueError('Raw Python export cannot preserve these behaviors yet: ' + '; '.join(failures))


def mapper_xml_dependencies(project: dict) -> list[str]:
    configs = [a.get('config') or {} for task in project.get('tasks', []) for a in task.get('activities', [])]
    if project.get('custom_functions'): configs.append({'customFunctions':project['custom_functions']})
    guards = [edge['bw_xpath'] for task in project.get('tasks', []) for edge in task.get('transitions', []) if edge.get('bw_xpath')]
    def xpath_call(config, version='[12]?'):
        return re.search(r'\bxpath' + version + r'\s*\(', repr(config))
    uses_xml = any(c.get('generatedXmlBinding') or c.get('xmlStylesheet') or c.get('nativeXmlOutput')
                   or c.get('sourceCoercions') or xpath_call(c) for c in configs)
    if not guards and not uses_xml and not _has_mapper_xsd_projection(project):
        return []
    requirements = ['lxml>=6,<7']
    if any(str(c.get('xpathVersion')) == '2.0' or xpath_call(c, '2') for c in configs):
        requirements.append('elementpath>=5.1.4,<6')
    if any(guard.get('version') == '2.0' for guard in guards) or any(c.get('generatedXmlBinding') or re.search(r'''\bversion\s*=\s*["'][23]\.0["']''', str(c.get('xmlStylesheet') or '')) for c in configs):
        requirements.append('saxonche>=13.1.1,<14')
    return requirements


def _has_variable_schemas(project):
    return (any(item.get('schema_id') for item in project.get('shared_variables', []))
            or any(item.get('schema_id') for task in project.get('tasks', []) for item in task.get('task_variables', [])))


def raw_python_requirements(project: dict, *, mode: str = 'direct') -> tuple[list[dict], list[str]]:
    """Return optional runtime requirements actually used by the task closure."""
    activity_pairs = {(str(activity.get('type') or ''), str(activity.get('config', {}).get('operation') or ''))
                      for task in project.get('tasks', []) for activity in task.get('activities', [])}
    resources: dict[str, list[dict]] = {}
    for item in project.get('resources', []): resources.setdefault(str(item.get('type') or ''), []).append(item.get('config') or {})
    def needs_external(kind: str) -> bool:
        configured = resources.get(kind) or []
        return not configured or any(str(item.get('mode') or '').lower() not in {'memory', 'mock'} for item in configured)
    checks: list[dict] = []
    def add(name: str, modules: list[str], install: str, *, any_module: bool = False, java: bool = False,
            executables: tuple[str, ...] = ()):
        if not any(item['name'] == name for item in checks):
            entry = {'name': name, 'modules': modules, 'install': install, 'any': any_module, 'java': java}
            if executables:
                entry['executables'] = list(executables)
            checks.append(entry)
    if mode == 'engine':
        add('Compatibility engine', ['pydantic', 'httpx', 'lxml.etree'],
            'python -m pip install "pydantic>=2.12,<3" "httpx==0.28.1" "lxml>=6,<7"')
    if _has_variable_schemas(project):
        add('Variable schemas', ['lxml.etree', 'jsonschema', 'regex'], 'python -m pip install lxml jsonschema regex')

    def add_kafka():
        if mode == 'engine':
            add('Kafka client', ['confluent_kafka'], 'python -m pip install "confluent-kafka>=2.6,<3"')
        else:
            add('Kafka client', ['aiokafka'], 'python -m pip install aiokafka')
    http_configs = [*(resources.get('http') or []), *(a.get('config') or {} for t in project.get('tasks',[]) for a in t.get('activities',[]) if a.get('type') in {'http','http_listener','rest','soap'})]
    def setting_values(value):
        binding = re.fullmatch(r'\$\{(?:properties\.)?([^}]+)\}', str(value))
        if not binding:
            return {str(value).lower()}
        return {str(prop.get('value')).lower() for profile in (project.get('properties') or {}).values()
                for prop in profile if prop.get('key') == binding.group(1)}
    if any(kind == 'basic' and operation.startswith(('s3_', 'sqs_')) for kind, operation in activity_pairs):
        add('AWS S3 and SQS', ['boto3'], 'python -m pip install "boto3>=1.36,<2"')
    if ('basic', 'asyncapi_validate') in activity_pairs:
        add('AsyncAPI event validation', ['yaml', 'jsonschema', 'regex'], 'python -m pip install PyYAML jsonschema regex')
    if any(kind == 'basic' and operation.startswith('as2_') and operation != 'as2_lookup' for kind, operation in activity_pairs):
        add('AS2 CMS and transport', ['cryptography', 'asn1crypto', 'httpx'], 'python -m pip install "cryptography>=50" "asn1crypto>=1.5,<2" httpx')
    if any('postgresql' in setting_values(config.get('reconciliationBackend')) for config in resources.get('trading_partner', [])):
        add('AS2 shared reconciliation', ['psycopg'], 'python -m pip install "psycopg[binary]>=3.2"')
    if any(kind == 'basic' and operation.startswith('cdc_') for kind, operation in activity_pairs) or any(
        'postgresql' in setting_values(activity.get('config', {}).get('stateBackend'))
        for task in project.get('tasks', []) for activity in task.get('activities', []) if activity.get('type') == 'basic'
    ):
        add('PostgreSQL state and change capture', ['psycopg'], 'python -m pip install "psycopg[binary]>=3.2"')
    if any(kind in {'xml','json'} for kind,_ in activity_pairs):add('Data schema validation',['jsonschema','regex'],'python -m pip install jsonschema regex')
    if any(kind=='xml' for kind,_ in activity_pairs):add('XML schema validation',['lxml.etree'],'python -m pip install lxml')
    if any(kind == 'avro' for kind, _ in activity_pairs):
        add('Apache Avro', ['fastavro'], 'python -m pip install "fastavro>=1.9,<2"')
    if any(kind=='script_transform' for kind,_ in activity_pairs) or any(a.get('config',{}).get('streamEnabled') for t in project.get('tasks',[]) for a in t.get('activities',[])):
        add('Transformation contracts',['lxml.etree','jsonschema','regex'],'python -m pip install lxml jsonschema regex')
    xml_dependencies = mapper_xml_dependencies(project)
    if xml_dependencies:
        add('DataCompose XML binding', ['lxml.etree'], 'python -m pip install lxml')
    if any(item.startswith('elementpath') for item in xml_dependencies):
        add('DataCompose XPath 2.0', ['elementpath'], 'python -m pip install "elementpath>=5.1.4,<6"')
    if any(item.startswith('saxonche') for item in xml_dependencies):
        add('DataCompose XSLT 2.0', ['saxonche'], 'python -m pip install "saxonche>=13.1.1,<14"')
    if any(kind in {'http','http_listener','rest','soap'} for kind,_ in activity_pairs):
        add('HTTP transport', ['httpx'], 'python -m pip install httpx')
        add('HTTP contracts', ['jsonschema','yaml','regex','lxml.etree'], 'python -m pip install jsonschema PyYAML regex lxml')
    if any(kind == 'http_listener' or kind == 'rest' and op == 'receiver' or kind == 'soap' and op == 'service' for kind,op in activity_pairs):
        add('HTTP server', ['uvicorn'], 'python -m pip install uvicorn')
    if any(str(c.get('authentication','')).lower()=='jwt' or c.get('oauthClientAuthentication') == 'private_key_jwt' for c in http_configs):add('JWT authentication',['jwt','cryptography'],'python -m pip install "PyJWT[crypto]>=2.15,<3" "cryptography>=50"')
    if any(str(c.get('authentication','')).lower()=='ldap' for c in http_configs):add('LDAP authentication',['ldap3'],'python -m pip install ldap3')
    if any(str(c.get('authentication','')).lower()=='ntlm' for c in http_configs):add('NTLM authentication',['httpx_ntlm'],'python -m pip install httpx-ntlm')
    http_versions = set().union(*(setting_values(config.get('httpVersion')) for config in http_configs))
    if '2' in http_versions:
        add('HTTP/2', ['h2'], 'python -m pip install h2')
        if any(kind == 'http_listener' or (kind, op) in {('rest', 'receiver'), ('soap', 'service')} for kind, op in activity_pairs):
            add('HTTP/2 server', ['hypercorn'], 'python -m pip install hypercorn')
    if '3' in http_versions:
        add('HTTP/3 transport',['hypercorn','aioquic'],'python -m pip install hypercorn aioquic')
    if ('http', 'websocket_exchange') in activity_pairs:
        add('WebSocket client',['websockets'],'python -m pip install "websockets>=15,<18"')
    if any(str(c.get('policyStore',''))=='redis' for c in http_configs):add('Distributed HTTP policies',['redis'],'python -m pip install redis')
    if any(str(c.get(key,'' )).upper()=='JKS' for c in http_configs for key in ('trustStoreType','identityStoreType')):add('JKS stores',[],'Provision Java keytool or convert JKS stores to PKCS12.',java=True)
    if any(str(c.get(key,'' )).upper() in {'PKCS12','P12','PFX'} for c in http_configs for key in ('trustStoreType','identityStoreType')):add('PKCS12 stores',['cryptography'],'python -m pip install cryptography')
    if any(token in repr(project.get('schemas', [])) + repr([a.get('config', {}) for t in project.get('tasks', []) for a in t.get('activities', [])]) for token in ('pattern', 'patternProperties')):
        add('Schema patterns', ['regex'], 'python -m pip install regex')
    if any(kind == 'kafka' for kind, _ in activity_pairs) and needs_external('kafka'): add_kafka()
    if any(kind == 'pubsub' for kind, _ in activity_pairs): add('Google Pub/Sub client', ['google.cloud.pubsub_v1', 'google.oauth2'], 'python -m pip install google-cloud-pubsub google-auth')
    if any(kind == 'sftp' for kind, _ in activity_pairs): add('SFTP client', ['paramiko'], 'python -m pip install "paramiko>=5.1,<6" "PyNaCl>=1.6.2,<2" "cryptography>=50"')
    excel_configs = [activity.get('config') or {} for task in project.get('tasks', [])
                     for activity in task.get('activities', []) if activity.get('type') == 'excel']
    if excel_configs:
        if any(str(config.get('filePath') or config.get('path') or '').lower().endswith('.xls') for config in excel_configs):
            add('Legacy Excel reader', ['xlrd'], 'python -m pip install xlrd')
        if any(not str(config.get('filePath') or config.get('path') or '').lower().endswith('.xls') for config in excel_configs):
            add('Excel reader', ['openpyxl'], 'python -m pip install openpyxl')
    if any(kind == 'snowflake' for kind, _ in activity_pairs): add('Snowflake client', ['snowflake.connector'], 'python -m pip install "snowflake-connector-python>=4.7.3,<5"')
    if any(kind == 'amqp' for kind, _ in activity_pairs):
        for config in resources.get('amqp') or [{}]:
            if config.get('mode') == 'memory':
                continue
            brokers = setting_values(config.get('brokerType') or 'Qpid-1-0')
            versions = setting_values(config.get('amqpVersion') or 'AMQP-0-9-1')
            if 'azuresb-1-0' in brokers:
                add('Azure Service Bus AMQP client', ['azure.servicebus', 'azure.identity'],
                    'python -m pip install azure-servicebus azure-identity')
            if 'rabbitmq' in brokers and 'amqp-0-9-1' in versions:
                add('RabbitMQ AMQP 0.9.1 client', ['pika'], 'python -m pip install pika')
            if brokers - {'rabbitmq', 'azuresb-1-0'} or ('rabbitmq' in brokers and versions - {'amqp-0-9-1'}):
                add('AMQP 1.0 client', ['proton'], 'python -m pip install python-qpid-proton')
    sap_sources = {value.strip().replace(' ', '') for task in project.get('tasks', []) for activity in task.get('activities', [])
                   if activity.get('type') == 'sap' and activity.get('config', {}).get('operation') == 'idoc_listener'
                   for value in setting_values(activity.get('config', {}).get('messagingSource'))}
    if 'kafka' in sap_sources and needs_external('kafka'): add_kafka()
    jdbc_configs = [*(resources.get('jdbc') or []), *(a.get('config') or {} for t in project.get('tasks',[]) for a in t.get('activities',[]) if a.get('type')=='jdbc')]
    uses_jdbc=any(kind=='jdbc' for kind,_ in activity_pairs) or any(group.get('type')=='transaction_jdbc' for task in project.get('tasks',[]) for group in task.get('groups') or [])
    native_drivers=set();java_jdbc=False
    java_modes={'jdbc','java','java bridge','jdbc (java bridge)'}
    jdbc_profiles=[{item.get('key'):item.get('value') for item in values} for values in (project.get('properties') or {}).values()] or [{}]
    def jdbc_setting(value,profile):
        binding=re.fullmatch(r'\$\{properties\.([^}]+)\}',str(value))
        resolved=profile.get(binding.group(1)) if binding else value
        return str(resolved).lower() if resolved is not None else None
    for config in jdbc_configs:
        for profile in jdbc_profiles:
            driver=jdbc_setting(config.get('driver') or 'sqlite',profile)
            if driver is None:continue
            if driver in {'oracle','sqlserver','mssql'}:
                mode=jdbc_setting(config.get('connectionMode') or 'jdbc',profile)
                java_jdbc=java_jdbc or mode in java_modes
                if mode is not None and mode not in java_modes:native_drivers.add(driver)
            else:native_drivers.add(driver)
    bridge_kinds = {kind for kind, _ in activity_pairs if kind in {'ems', 'jms', 'sap'} and needs_external(kind)}
    if uses_jdbc and java_jdbc:bridge_kinds.add('jdbc')
    if any(source in sap_sources and needs_external(source) for source in ('ems', 'jms')):
        bridge_kinds.add('sap-messaging-bridge')
    if bridge_kinds:
        add('Java vendor bridge', [], 'Provision Java plus the licensed vendor JARs in the configured driver directory.', java=True)
    external: list[str] = []
    if uses_jdbc:
        adapters=[({'postgres','postgresql'},'PostgreSQL JDBC activity','psycopg','"psycopg[binary]"'),
                  ({'mysql','mariadb'},'MySQL JDBC activity','pymysql','PyMySQL'),
                  ({'oracle'},'Oracle native JDBC activity','oracledb','oracledb'),
                  ({'sqlserver','mssql'},'SQL Server native JDBC activity','pyodbc','pyodbc'),
                  ({'db2'},'DB2 JDBC activity','ibm_db_dbi','ibm-db'),
                  ({'databricks'},'Databricks JDBC activity','databricks.sql','databricks-sql-connector'),
                  ({'snowflake'},'Snowflake client','snowflake.connector','snowflake-connector-python')]
        for drivers,name,module,package in adapters:
            if drivers & native_drivers:add(name,[module],'python -m pip install '+package)
    for task in project.get('tasks', []):
        for activity in task.get('activities', []):
            cfg = activity.get('config') or {}
            kind = activity.get('type')
            if kind == 'java' and cfg.get('command'):
                continue
            if kind == 'java':
                add('Java Invoke toolchain', [], 'Install a JDK and put java and javac on PATH.', executables=('java', 'javac'))
            if kind in {'java', 'python'} and cfg.get('artifactPath') and not cfg.get('sourceCode'):
                external.append(str(cfg['artifactPath']))
    certificate_keys = ('trustedCertificateFolder','trustStoreFile','certificateAuthorityFile','identityStoreFile','certificateFile','privateKeyFile','clientCertificateFile','clientKeyFile','crlFile','jwtPrivateKeyFile','jwtPublicKeyFile','ldapCaFile','oauthClientPrivateKeyFile','postgresSslRootCert',
                        'localCertificateFile','localPrivateKeyFile','partnerCertificateFile','tlsCaFile')
    configurations = [resource.get('config') or {} for resource in project.get('resources', [])]
    configurations += [activity.get('config') or {} for task in project.get('tasks', []) for activity in task.get('activities', [])]
    for cfg in configurations:
        external.extend(str(cfg[key]) for key in certificate_keys if cfg.get(key))
    sftp_configs = [*(resources.get('sftp') or []), *(activity.get('config') or {}
                    for task in project.get('tasks', []) for activity in task.get('activities', [])
                    if activity.get('type') == 'sftp')]
    for cfg in sftp_configs:
        if cfg.get('knownHostsFile'):
            external.append(str(cfg['knownHostsFile']))
        if not cfg.get('privateKeyFile') and cfg.get('privateKeyPath'):
            external.append(str(cfg['privateKeyPath']))
    return checks, sorted(set(external))


def python_archive_requirements(project: dict, mode: str) -> tuple[list[dict], list[str]]:
    project = _normalize_transform_project(project)
    resources, schemas = _project_artifact_closure(project)
    return raw_python_requirements({**project, 'resources': resources, 'schemas': schemas}, mode=mode)


def python_archive_resource_ids(project: dict) -> set[str]:
    resources, _ = _project_artifact_closure(_normalize_transform_project(project))
    return {resource['id'] for resource in resources}


def _requirements_module(checks, external_files, profiles):
    # Preflight must run before optional libraries are installed. Store only
    # the profile values needed to check paths, rather than importing the app.
    references = {name for path in external_files for name in re.findall(r'\$\{([^}]+)\}', path)}
    path_keys = references | {name.removeprefix('properties.') for name in references}
    path_properties = {
        name: {item['key']: item.get('value') for item in values
               if item.get('key') in path_keys and item.get('data_type') != 'password'}
        for name, values in profiles.items()
    }
    declared_keys = {name: tuple(sorted({item['key'] for item in values if item.get('key') in path_keys}))
                     for name, values in profiles.items()}
    return ('"""Generated deployment requirements for this application."""\n'
            f'CHECKS = {pformat(checks, width=100, sort_dicts=False)}\n'
            f'EXTERNAL_FILES = {pformat(external_files, width=100, sort_dicts=False)}\n'
            f'PATH_PROPERTIES = {pformat(path_properties, width=100, sort_dicts=False)}\n'
            f'PATH_PROPERTY_KEYS = {pformat(declared_keys, width=100, sort_dicts=False)}\n').encode('utf-8')


def validate_export_mappings(project: dict) -> None:
    """Apply the same literal/type rules to both Python archive builders."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('_export_mapper_validation', Path(__file__).with_name('mapper.py'))
    validator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validator)
    schemas = {}
    for schema in project.get('schemas', []):
        for reference in (schema.get('id'), schema.get('name')):
            if reference:
                schemas.setdefault(reference, schema.get('content'))
    failures = []
    for task in project.get('tasks', []):
        for activity in task.get('activities', []):
            config = activity.get('config') or {}
            if activity.get('type') in ('mapper', 'transform', 'ai_transform'):
                schema = _selected_asset_schema(schemas.get(config.get('targetSchemaId')),config.get('targetSchemaText')) if schemas.get(config.get('targetSchemaId')) else config.get('targetSchemaText') or config.get('targetSchema')
                errors = [] if config.get('xmlStylesheet') or config.get('generatedXmlBinding') else validator.validate_mapping_rules(config.get('mappings') or [], schema, custom_functions=[*config.get('customFunctions', []), *project.get('custom_functions', [])])
            else:
                schema = task.get('input_schema') if activity.get('type') == 'start' else task.get('output_schema') if activity.get('type') == 'end' else None
                schema = _selected_asset_schema(schemas.get(config.get('interfaceSchemaId')),config.get('interfaceSchemaText')) if schemas.get(config.get('interfaceSchemaId')) else config.get('interfaceSchemaText') or schema
                input_types = config.get('inputMappingTypes')
                if activity.get('type') == 'basic':
                    operation = config.get('operation')
                    if operation in ('assign', 'set_shared_variable'):
                        input_types = {**(input_types or {}), 'value': 'any'}
                    elif operation in ('get_process_variable', 'get_shared_variable'):
                        input_types = {**(input_types or {}), 'default': 'any'}
                errors = validator.validate_mapping_rules(config.get('inputMappings') or {}, schema, input_types, project.get('custom_functions'))
            failures.extend(f'{task.get("name", task.get("id"))} / {activity.get("name", activity.get("id"))}: {error}' for error in errors)
    if failures: raise ValueError('Invalid input mappings:\n' + '\n'.join(failures))


def raw_python_files(project: dict, profiles: dict[str, list[dict]]) -> dict[str, bytes]:
    project = _normalize_transform_project(project)
    validate_export_mappings(project)
    validate_raw_python(project)
    linked_resources, linked_schemas = _project_artifact_closure(project)
    linked_project = {**project, 'resources': linked_resources, 'schemas': linked_schemas}
    profiles = _profile_closure(linked_project, profiles)
    root = Path(__file__).with_name('raw_python_support')
    capabilities = _project_capabilities(project)
    operations_by_kind: dict[str, set[str]] = {}
    for task in project['tasks']:
        for activity in task['activities']:
            operations_by_kind.setdefault(str(activity.get('type') or ''), set()).add(str(activity.get('config', {}).get('operation') or ''))
    files = {f'application/{name}': (root / name).read_bytes()
             for name in ('__init__.py', 'diagnostics.py', 'qualification.py')}
    files['application/flow_graph.py'] = Path(__file__).with_name('flow_graph.py').read_bytes()
    files['application/flow_intake.py'] = Path(__file__).with_name('flow_intake.py').read_bytes()
    files['application/runtime_heartbeat.py'] = Path(__file__).with_name('runtime_heartbeat.py').read_bytes()
    if any(group['type'] in {'for_each', 'iterate'} for task in project['tasks'] for group in task.get('groups') or []):
        files['application/group_execution.py'] = Path(__file__).with_name('group_execution.py').read_bytes()
    core_source = _filter_capability_blocks((root / 'core.py').read_text(encoding='utf-8'), capabilities)
    core_source = core_source.replace('from .native.mapping_literals import mapped_boundary, parse_literal', Path(__file__).with_name('mapping_literals.py').read_text(encoding='utf-8'))
    retry_source = Path(__file__).with_name('retry_policy.py').read_text(encoding='utf-8')
    core_source, linked_retry_policy = re.subn(r'^from \.retry_policy import [^\n]+$', lambda _: retry_source, core_source, flags=re.MULTILINE)
    if linked_retry_policy != 1:
        raise ValueError('Direct Python export could not link the shared retry policy')
    core_roots = {'Context', 'Reference', 'Template', 'resolve', 'execute_with_policy',
                  'release_broker_deliveries', 'settle_background_calls'}
    if any(task.get('groups') or any(edge.get('type') == 'success_condition' for edge in task.get('transitions', [])) for task in project.get('tasks', [])):
        core_roots.add('condition')
    if 'group:critical_section' in capabilities:
        core_roots.add('group_lock')
    files['application/core.py'] = _prune_module(core_source, core_roots)
    activity_roots: set[str] = set()
    if 'file' in capabilities: activity_roots.add('file_activity')
    if 'data_formats' in capabilities: activity_roots.update({'data_activity','data_activity_async'})
    if 'excel' in capabilities: activity_roots.add('excel_read')
    if 'transfer' in capabilities: activity_roots.add('transfer')
    if 'http_client' in capabilities: activity_roots.add('http_request')
    if 'python' in capabilities: activity_roots.add('python_invoke')
    basic_operations = {str(activity.get('config', {}).get('operation') or '') for task in project['tasks'] for activity in task['activities'] if activity['type'] == 'basic'}
    if 'external_command' in basic_operations: activity_roots.add('external_command')
    if basic_operations & {'get_shared_variable', 'set_shared_variable'}: activity_roots.add('shared_variable')
    if activity_roots:
        activity_source = _specialize_module((root / 'activities.py').read_text(encoding='utf-8'), {
            'file_activity': {'operation': operations_by_kind.get('file', set())},
            'data_activity': {'operation': set().union(*(operations_by_kind.get(kind, set()) for kind in ('xml', 'json', 'flat', 'avro'))),
                              'kind': {kind for kind in ('xml', 'json', 'flat', 'avro') if kind in operations_by_kind}},
            'transfer': {'operation': set().union(*(operations_by_kind.get(kind, set()) for kind in ('ftp', 'sftp'))),
                         'kind': {kind for kind in ('ftp', 'sftp') if kind in operations_by_kind}},
        })
        files['application/activities.py'] = _prune_module(activity_source, activity_roots)
    connector_roots: set[str] = set()
    if 'jms' in capabilities: connector_roots.update({'jms', 'acknowledge_jms', 'close_jms'})
    if 'sap' in capabilities: connector_roots.update({'sap', 'settle_sap_delivery', 'close_sap'})
    for capability in ('jdbc', 'snowflake', 'amqp', 'kafka', 'pubsub'):
        if capability in capabilities: connector_roots.add(capability)
    if 'kafka' in capabilities: connector_roots.add('close_kafka')
    if 'pubsub' in capabilities: connector_roots.add('close_pubsub')
    if connector_roots:
        jms_operations = set().union(*(operations_by_kind.get(kind, set()) for kind in ('ems', 'jms')))
        # Match the canonical names used after each adapter normalizes aliases;
        # otherwise pruning removes the live receive/pull implementation.
        kafka_operations = {{'send': 'publish', 'get': 'receive'}.get(op, op)
            for op in operations_by_kind.get('kafka', set())}
        pubsub_operations = {{'subscribe': 'pull'}.get(op, op)
            for op in operations_by_kind.get('pubsub', set())}
        sap_sources: set[str] = set()
        for task in project['tasks']:
            for activity in task['activities']:
                if activity.get('type') != 'sap' or activity.get('config', {}).get('operation') != 'idoc_listener': continue
                sap_sources.update(_sap_messaging_sources(activity.get('config') or {}))
        if 'kafka' in sap_sources: kafka_operations.add('receive')
        if 'ems' in sap_sources: jms_operations.add('queue_receiver')
        if 'jms' in sap_sources: jms_operations.add('receive_message')
        jms_kinds = ({kind for kind in ('ems', 'jms') if kind in operations_by_kind} | (sap_sources & {'ems', 'jms'}))
        connector_source = (root / 'connectors.py').read_text(encoding='utf-8').replace(
            'from ..google_pubsub import', 'from .native.google_pubsub import').replace(
            'from ..kafka_payload import', 'from .kafka_payload import')
        connector_source = _specialize_module(connector_source, {
            'jms': {'operation': jms_operations, 'kind': jms_kinds or {'ems', 'jms'}},
            'sap': {'operation': operations_by_kind.get('sap', set())},
            'kafka': {'operation': kafka_operations},
            'pubsub': {'operation': pubsub_operations},
            'snowflake': {'operation': operations_by_kind.get('snowflake', set())},
            'amqp': {'operation': operations_by_kind.get('amqp', set())},
        })
        files['application/connectors.py'] = _prune_module(connector_source, connector_roots)
    files['application/capabilities.py'] = ('"""Capability closure linked into this generated application."""\n'
        f'CAPABILITIES = {tuple(sorted(capabilities))!r}\n').encode('utf-8')
    main_source = (root / 'main.py').read_text(encoding='utf-8')
    delivery_capabilities = capabilities & {'sap', 'jms'}
    connector_lifecycle_capabilities = capabilities & {'sap', 'jms', 'kafka', 'pubsub'}
    main_source = main_source.replace('# CONNECTOR_IMPORT', 'from . import connectors' if connector_lifecycle_capabilities else '')
    ack_start = main_source.index('    # ACKNOWLEDGEMENT_CAPABILITY_START')
    ack_end = main_source.index('    # ACKNOWLEDGEMENT_CAPABILITY_END', ack_start) + len('    # ACKNOWLEDGEMENT_CAPABILITY_END')
    acknowledgement = ''
    if delivery_capabilities:
        acknowledgement = '    async def acknowledge_delivery(technology: str, transport: dict, success: bool):\n'
        sap_ack = 'await connectors.settle_sap_delivery(transport, success)'
        jms_ack = "connectors.acknowledge_jms(transport['listenerKey'], transport['deliveryId'], success)"
        if delivery_capabilities == {'sap'}: acknowledgement += f'        {sap_ack}\n'
        elif delivery_capabilities == {'jms'}: acknowledgement += f'        {jms_ack}\n'
        else: acknowledgement += f"        if technology == 'sap': {sap_ack}\n        else: {jms_ack}\n"
    main_source = main_source[:ack_start] + acknowledgement + main_source[ack_end:]
    close_start = main_source.index('        # CONNECTOR_CLOSE_START')
    close_end = main_source.index('        # CONNECTOR_CLOSE_END', close_start) + len('        # CONNECTOR_CLOSE_END')
    close_source = ''.join(f'        connectors.close_{name}()\n' for name in ('sap', 'jms') if name in delivery_capabilities) or '        pass\n'
    main_source = main_source[:close_start] + close_source + main_source[close_end:]
    async_close_start = main_source.index('        # ASYNC_CONNECTOR_CLOSE_START')
    async_close_end = main_source.index('        # ASYNC_CONNECTOR_CLOSE_END', async_close_start) + len('        # ASYNC_CONNECTOR_CLOSE_END')
    async_close_source = ''.join(f'        await connectors.close_{name}()\n' for name in ('kafka', 'pubsub') if name in capabilities) or '        pass\n'
    main_source = main_source[:async_close_start] + async_close_source + main_source[async_close_end:]
    files['application/main.py'] = main_source.encode('utf-8')
    has_inbound_http = 'inbound_http' in capabilities
    if has_inbound_http:
        files['application/inbound_http.py'] = (root / 'inbound_http.py').read_bytes()
    else:
        main_source = files['application/main.py'].decode('utf-8')
        start = main_source.index('    # HTTP_CAPABILITY_START')
        end = main_source.index('    # HTTP_CAPABILITY_END', start) + len('    # HTTP_CAPABILITY_END')
        files['application/main.py'] = (main_source[:start]
            + "    jobs = [run_starter(task_id) for task_id in ids]\n"
            + main_source[end:]).encode('utf-8')
    native_modules = {'variable_state.py'} if basic_operations & {
        'assign', 'get_process_variable', 'get_shared_variable', 'set_shared_variable',
    } else set()
    if _has_variable_schemas(project):
        native_modules.update({'variable_state.py', 'task_variable_schema.py', 'schema_import.py',
                               'data_formats.py', 'faults.py', 'mapper.py', 'schema_validation.py',
                               'xsd_catalog.py', 'xsd_openapi.py'})
    if 'file' in capabilities: native_modules.add('file_operations.py')
    if 'excel' in capabilities: native_modules.add('excel_activity.py')
    if any(operation.startswith('read_batch_') for operation in operations_by_kind.get('file', ())):
        native_modules.add('file_batches.py')
    if 'transfer' in capabilities: native_modules.update({'transfer.py','sftp.py','file_operations.py'})
    if 'http_response' in capabilities:native_modules.add('http_messages.py')
    if capabilities & {'http_client','inbound_http'}: native_modules.update({'http_transport.py','http3_client.py','http_messages.py','rest_contract.py','mapper.py','http_contracts.py','schema_validation.py','data_formats.py','faults.py','http_policy.py','http_listener.py','openapi_xml.py','http_streams.py','xsd_catalog.py'})
    if 'inbound_http' in capabilities: native_modules.update({'http_server.py','http1_protocol.py','http2_server.py','mapper.py','api_docs.py','api_docs_ui.py','swagger_assets.py','xsd_openapi.py'})
    if 'faults' in capabilities: native_modules.add('faults.py')
    if 'data_formats' in capabilities:native_modules.update({'data_formats.py','faults.py','mapper.py','schema_validation.py','xsd_openapi.py','xsd_catalog.py'})
    if 'avro' in capabilities: native_modules.add('avro_activity.py')
    if any(activity.get('config', {}).get('operation') in {'deduplicate', 'message_receipt', 'replay_messages', 'aggregate_messages', 'split_records'} for task in project.get('tasks', []) for activity in task.get('activities', [])):
        native_modules.add('message_state.py')
    if any(operation.startswith(('s3_', 'sqs_', 'cdc_')) for operation in basic_operations):
        native_modules.add('platform_connectors.py')
    if basic_operations & {'asyncapi_validate', 'cloudevent_encode', 'cloudevent_decode'}:
        native_modules.update({'event_contracts.py', 'http_contracts.py', 'schema_validation.py'})
    if basic_operations & {'compress_payload', 'decompress_payload', 'transcode_payload_text', 'pack_zip_payload', 'unpack_zip_payload'}:
        native_modules.add('payload_codecs.py')
    if basic_operations & {'watermark_read', 'watermark_save'}:
        native_modules.add('watermark_state.py')
    if any(operation.startswith(('edi_', 'as2_')) for operation in basic_operations):
        native_modules.update({'trading_partner.py', 'edi.py', 'edi_ack.py', 'as2_ledger.py'})
    if any(activity.get('type') == 'sftp' for task in project.get('tasks', []) for activity in task.get('activities', [])):
        native_modules.add('sftp.py')
    if 'sap' in capabilities: native_modules.update({'sap.py', 'java_bridge.py'})
    if 'jms' in capabilities: native_modules.add('java_bridge.py')
    if 'pubsub' in capabilities: native_modules.add('google_pubsub.py')
    if 'kafka' in capabilities:
        # Kafka's wire codecs use only the standard library. Keep them beside
        # the generated connector for both literal and profile-selected modes.
        for module in ('kafka_payload.py', 'faults.py'):
            files[f'application/{module}'] = Path(__file__).with_name(module).read_bytes()
    if 'java' in capabilities: native_modules.add('java_activity.py')
    if 'jdbc' in capabilities: native_modules.update({'jdbc.py', 'java_bridge.py','snowflake.py'})
    if 'snowflake' in capabilities: native_modules.add('snowflake.py')
    if 'snowflake.py' in native_modules or 'jdbc.py' in native_modules: native_modules.add('sql_bindings.py')
    if 'amqp' in capabilities: native_modules.add('amqp.py')
    if 'script_transform' in capabilities or any(a.get('config',{}).get('streamEnabled') for t in project.get('tasks',[]) for a in t.get('activities',[])):
        native_modules.update({'script_transform.py','transform_libraries.py','transform_engine.py','transform_stream.py','mapper.py','schema_validation.py','data_formats.py','file_batches.py','faults.py','xsd_catalog.py','xsd_openapi.py','retry_policy.py'})
    if any(activity.get('type') == 'json' and any(activity.get('config', {}).get(flag) for flag in ('validateInput', 'validateOutput')) for task in project.get('tasks', []) for activity in task.get('activities', [])):
        native_modules.add('mapper.py')
    if 'mapper' in capabilities or any(task.get('groups') or any(edge.get('type') == 'success_condition' for edge in task.get('transitions', [])) for task in project.get('tasks', [])) or any(
            key == '$occurrences' or isinstance(value, dict) and '$rule' in value or isinstance(value, str) and re.match(r'[\w:-]+\(', value.strip())
            for task in project.get('tasks', []) for activity in task.get('activities', [])
            for key, value in (activity.get('config', {}).get('inputMappings') or {}).items()):
        native_modules.add('mapper.py')
    if 'mapper.py' in native_modules:
        native_modules.update({'mapper_xml.py', 'mapper_binding.py', 'mapper_document_xslt.py', 'mapper_coercions.py', 'mapping_documents.py'})
    if _has_mapper_binding(project) or _has_selected_source_schema(project) or _has_native_xml_output(project) or _has_mapper_xsd_projection(project):
        native_modules.update({'data_formats.py', 'faults.py', 'xsd_openapi.py', 'xsd_catalog.py', 'schema_validation.py'})
    if any(activity.get('type')=='flat' for task in project.get('tasks',[]) for activity in task.get('activities',[])):
        native_modules.update({'data_stream.py','data_groups.py'})
    if native_modules & {'sap.py', 'mapper_xml.py', 'data_formats.py'}:
        native_modules.add('xml_names.py')
    if native_modules:
        files['application/native/__init__.py'] = b'"""Capability-selected native adapters; vendor binaries remain external."""\n'
        for name in sorted(native_modules): files[f'application/native/{name}'] = Path(__file__).with_name(name).read_bytes()
    files['application/observability.py'] = Path(__file__).with_name('observability.py').read_bytes()
    if 'amqp.py' in native_modules:
        files['application/native/amqp.py'] = files['application/native/amqp.py'].replace(
            b'from .observability import inject_messaging', b'from ..observability import inject_messaging')
    files['application/tasks/__init__.py'] = b'"""Generated async tasks."""\n'
    checks, external_files = raw_python_requirements(linked_project)
    files['application/requirements.py'] = _requirements_module(checks, external_files, profiles)
    task_modules: dict[str, str] = {}
    for index, task in enumerate(project['tasks']):
        module = f'task_{index}_{_identifier(str(task["id"]))}'
        task_modules[task['id']] = module
    profile_source = ',\n    '.join(
        f'{name!r}: [{", ".join(_python_call("Property", item, ("key", "value", "data_type"), 8) for item in values)}]'
        for name, values in profiles.items())
    resource_source = ',\n    '.join(
        f'{resource["id"]!r}: Resource(id={resource["id"]!r}, type={resource["type"]!r}, name={resource["name"]!r}, config={_direct_literal(resource["config"], 8)})'
        for resource in linked_resources)
    schema_source = ',\n    '.join(
        f'{schema["id"]!r}: {_python_call("Schema", schema, ("name", "content", "source_path", "sample"), 4)}'
        for schema in linked_schemas)
    shared_variables = ',\n    '.join(
        'SimpleNamespace(**' + repr({'data_type': 'any', 'schema_id': '', 'schema_root': '',
                                     'scope': 'application', 'value': None, **variable,
                                     'id': variable.get('id') or f"{variable.get('scope', 'application')}:{variable['name']}"}) + ')'
        for variable in project.get('shared_variables', []))
    files['application/config.py'] = (
        '"""Typed, sanitized deployment configuration and deployment-time overrides."""\n'
        'from dataclasses import dataclass, field\nfrom functools import lru_cache\nfrom pathlib import Path\nfrom typing import Any\nimport json\nimport os\nfrom .core import Reference, Template\n\n'
        'from types import SimpleNamespace\n\n'
        '@dataclass(frozen=True)\nclass Property:\n    key: str\n    value: Any\n    data_type: str = "string"\n\n'
        '@dataclass(frozen=True)\nclass Resource:\n    id: str\n    type: str\n    name: str\n    config: dict[str, Any] = field(default_factory=dict)\n\n'
        '@dataclass(frozen=True)\nclass Schema:\n    name: str\n    content: str\n    source_path: str = ""\n    sample: bool = False\n\n'
        f'PROFILES = {{\n    {profile_source}\n}}\n'
        'DEFAULT_ENVIRONMENT = next(iter(PROFILES), "local")\n'
        f'RESOURCES = {{\n    {resource_source}\n}}\n'
        f'SCHEMAS = {{\n    {schema_source}\n}}\n\n'
        f'SHARED_VARIABLES = [\n    {shared_variables}\n]\n\n'
        '@lru_cache(maxsize=1)\n'
        'def deployment_overrides(file: str, inline: str) -> dict[str, Any]:\n'
        '    overrides = {}\n'
        '    for variable, source in (("MINA_SECRET_FILE", file), ("MINA_SECRET_VALUES", inline)):\n'
        '        if source:\n'
        '            try:\n'
        '                data = json.loads(Path(source).read_text(encoding="utf-8") if variable == "MINA_SECRET_FILE" else source)\n'
        '            except (OSError, ValueError):\n'
        '                raise ValueError(f"{variable} must provide a readable JSON object") from None\n'
        '            if not isinstance(data, dict):\n'
        '                raise ValueError(f"{variable} must provide a readable JSON object")\n'
        '            overrides.update(data)\n'
        '    return overrides\n\n'
        'def environment(name: str) -> tuple[dict[str, Any], dict[str, Resource]]:\n'
        '    if name not in PROFILES:\n        raise ValueError(f"Unknown environment: {name}")\n'
        '    overrides = deployment_overrides(os.environ.get("MINA_SECRET_FILE", ""), os.environ.get("MINA_SECRET_VALUES", ""))\n'
        '    properties = {}\n'
        '    for prop in PROFILES[name]:\n'
        '        value = overrides.get(prop.key, os.environ.get(prop.key, prop.value))\n'
        '        if prop.data_type in ("integer", "long") and value not in (None, ""): value = int(value)\n'
        '        elif prop.data_type == "number" and value not in (None, ""): value = float(value)\n'
        '        elif prop.data_type == "boolean" and isinstance(value, str): value = value.lower() in ("true", "1", "yes", "on")\n'
        '        elif prop.data_type == "json" and isinstance(value, str) and value: value = json.loads(value)\n'
        '        properties[prop.key] = value\n'
        '    resources = {}\n'
        '    for key, resource in RESOURCES.items():\n'
        '        config = dict(resource.config)\n'
        '        for field in config:\n'
        '            secret_key = f"resources.{key}.config.{field}"\n'
        '            if secret_key in overrides or secret_key in os.environ:\n'
        '                config[field] = overrides.get(secret_key, os.environ.get(secret_key))\n'
        '        resources[key] = Resource(resource.id, resource.type, resource.name, config)\n'
        '    return properties, resources\n'
    ).encode('utf-8')
    task_imports = '\n'.join(f'from .tasks import {module}' for module in task_modules.values())
    registry = ', '.join(f'{task_id!r}: {module}.run' for task_id, module in task_modules.items())
    task_details = {task['id']: (task['name'], task.get('package_path', 'Default'), task['kind'], task.get('library_origin'))
                    for task in project['tasks']}
    event_starters = {task['id']: activity for task in project['tasks']
                      if (activity := _starter_event(task)) is not None}
    event_source = ',\n    '.join(
        f'{task_id!r}: ({activity["id"]!r}, {activity["type"]!r}, {_direct_literal(activity.get("config") or {}, 8)}, {activity["name"]!r})'
        for task_id, activity in event_starters.items())
    files['application/registry.py'] = (
        '"""Generated task registry; callable from notebooks or another Python host."""\n'
        'from .core import Reference, Template\n'
        f'{task_imports}\nTASKS = {{{registry}}}\n'
        f'TASK_DETAILS = {task_details!r}\n'
        f'STARTERS = {repr([task["id"] for task in project["tasks"] if task["kind"] == "starter"])}\n'
        f'EVENT_STARTERS = {{\n    {event_source}\n}}\n'
    ).encode('utf-8')
    for task in project['tasks']:
        group_plans = _simple_group_plans(task)
        activities = {activity['id']: activity for activity in task['activities']}
        incoming = {edge['target'] for edge in task['transitions']}
        starts = [activity['id'] for activity in task['activities'] if activity['type'] == 'start'] or [activity['id'] for activity in task['activities'] if activity['id'] not in incoming and activity['type'] != 'catch']
        if len(starts) != 1:
            raise ValueError(f"Raw Python task {task['name']} needs exactly one entry activity")
        for edge in task['transitions']:
            if edge['source'] not in activities or edge['target'] not in activities:
                raise ValueError(f"Raw Python task {task['name']} contains a dangling transition")
        core_imports = ['Context', 'execute_with_policy', 'emit_activity_timing', 'perf_counter', 'resolve', 'Reference', 'Template']
        if any(edge.get('type') == 'success_condition' for edge in task.get('transitions', [])) or any(plan.get('expression') for plan in group_plans):
            core_imports.append('condition')
        if any(plan['type'] == 'critical_section' for plan in group_plans):
            core_imports.append('group_lock')
        lines = [
            '"""Direct async implementation of this MINA task."""',
            'import asyncio',
            *(['from copy import deepcopy'] if any(plan['config'].get('resetOnRetry') or plan['config'].get('preservePayload') for plan in group_plans) else []),
            'from application.flow_graph import parallel_plan, execute_parallel',
            *(['from application.group_execution import iteration_items'] if any(plan['type'] in {'for_each', 'iterate'} for plan in group_plans) else []),
            f'from application.core import {", ".join(core_imports)}',
            'from application.observability import instrument, messaging_carrier',
            *(['from application.native.jdbc import jdbc_adapter'] if any(plan['type'] == 'transaction_jdbc' for plan in group_plans) else []),
            '',
            f'TASK_ID = {task["id"]!r}',
            f'TASK_NAME = {task["name"]!r}',
            '',
            "@instrument('mina.task', lambda *_args, **_kwargs: {'mina.task.id': TASK_ID, 'mina.mode': 'direct'},",
            "            lambda *_args, **kwargs: messaging_carrier(kwargs.get('event_output')))",
            'async def run(ctx: Context, *, start_after: str | None = None, event_output=None, start_at: str | None = None, stop_at: str | None = None):',
            '    ctx.task_id = TASK_ID',
            f'    if start_at is None: ctx.begin_task_outputs({tuple(activities)!r})',
            '    injected_event_activity = start_after if start_at is None else None',
            f'    current = start_at if start_at is not None else ({starts[0]!r} if start_after is None else start_after)',
            '    steps = 0',
            '    handled_catches = set()',
            '    while current is not None:',
            '        if current == stop_at: return ctx.last',
            '        steps += 1',
            '        if steps > 100000:',
            '            raise RuntimeError(f"Task {TASK_NAME} exceeded its execution step limit")',
        ]
        if group_plans:
            insertion = lines.index('    while current is not None:')
            lines[insertion:insertion] = [
                '    group_items = {}', '    group_indices = {}',
                '    group_variables = {}', '    next_group = None',
                '    transaction_connections = {}', '    transaction_resources = {}',
                '    critical_locks = {}', '    retry_remaining = {}', '    retry_iterations = {}',
                '    group_payloads = {}', '    retry_snapshots = {}',
                '    group_accumulators = {}',
            ]
            lines.insert(lines.index('    while current is not None:') + 1, '        resume_group, next_group = next_group, None')
        if project.get('custom_functions'):
            lines.insert(lines.index('    while current is not None:'), f'    ctx.attributes["customFunctions"] = {project["custom_functions"]!r}')
        declarations = task.get('task_variables', [])
        task_variable_names = {variable['name'] for variable in declarations}
        scopes = {plan['id']: plan for plan in group_plans}
        for plan in group_plans:
            cfg = plan['config']
            if plan['type'] in {'for_each', 'iterate'} and cfg.get('accumulateOutput'):
                accumulator = str(cfg.get('accumulatorVariable') or f"{plan['id']}Results")
                parent = plan['parent_group_id']
                enclosing_names = set()
                while parent in scopes:
                    enclosing = scopes[parent]
                    enclosing_names.update(_direct_scope_names(enclosing))
                    if enclosing['config'].get('accumulateOutput'):
                        enclosing_names.add(str(enclosing['config'].get('accumulatorVariable') or f'{parent}Results'))
                    parent = enclosing['parent_group_id']
                if accumulator in task_variable_names or accumulator in enclosing_names:
                    plan['scopedAccumulator'] = accumulator
        task_variable_schemas = {variable['name']: (variable['schema_id'], variable.get('schema_root', ''))
                                 for variable in declarations if variable.get('schema_id')}
        task_variable_types = {variable['name']: variable['data_type'] for variable in declarations
                               if variable.get('data_type') not in (None, 'any')}
        if variables := {variable['name']: variable.get('value') for variable in declarations}:
            initialization = ['    if start_at is None:', f'        initial_variables = {variables!r}',
                              f'        ctx.task_variable_names = frozenset({tuple(sorted(task_variable_names))!r})']
            if task_variable_schemas:
                initialization.extend([
                    '        from application.config import SCHEMAS',
                    '        from application.native.variable_state import validate_variable_binding',
                    f'        for name, binding in {task_variable_schemas!r}.items():',
                    '            validate_variable_binding(name, initial_variables[name], binding, SCHEMAS)',
                ])
            initialization.append('        ctx.variables.update(initial_variables)')
            start = lines.index('    injected_event_activity = start_after if start_at is None else None')
            lines[start:start] = initialization
        for plan in group_plans:
            enclosing = [candidate for candidate in group_plans if candidate['depth'] < plan['depth']
                         and candidate['exit_source'] == plan['exit_source'] and plan['members'] <= candidate['members']]
            finish = _direct_group_exit_lines(enclosing, plan['exit_target'])
            inner_entries = tuple(candidate['id'] for candidate in group_plans if candidate['depth'] > plan['depth']
                                  and candidate['entry'] == plan['entry'] and candidate['members'] <= plan['members'])
            enter = f'current == {plan["entry"]!r}' + (f' and resume_group not in {inner_entries!r}' if inner_entries else '')
            if plan['locals']:
                names = _direct_scope_names(plan)
                group_id = plan['id']
                assignments = ', '.join(f'{item["name"]!r}: resolve({_direct_literal(item.get("value"))}, ctx)' for item in plan['locals'])
                lines.extend([
                    f'        if {enter} and {group_id!r} not in group_variables:',
                    f'            group_variables[{group_id!r}] = {{key: ctx.variables[key] for key in {names!r} if key in ctx.variables}}',
                    f'            ctx.variables.update({{{assignments}}})',
                ])
            if plan['type'] == 'if':
                lines.extend([
                    f'        if {enter} and not ({plan["expression"]}):',
                    *(f'            {line}' for line in finish),
                    '            continue',
                ])
            elif plan['type'] in {'while', 'repeat'}:
                cfg = plan['config']
                group_id = plan['id']
                index_name = str(cfg.get('indexVariable') or 'index')
                names = _direct_scope_names(plan)
                lines.extend([
                    f'        if {enter}:',
                    f'            if {group_id!r} not in group_indices:',
                    f'                group_variables[{group_id!r}] = {{key: ctx.variables[key] for key in {names!r} if key in ctx.variables}}',
                    f'                ctx.begin_task_outputs({tuple(sorted(plan["members"]))!r})',
                ])
                if plan['type'] == 'while':
                    lines.extend([
                        f'            candidate_index = group_indices.get({group_id!r}, 0) + 1',
                        f'            ctx.variables[{index_name!r}] = candidate_index',
                        "            ctx.variables['currentIndex'] = candidate_index",
                        f'            ctx.iteration_focus[{group_id!r}] = (ctx.variables.get("currentElement"), None, None, candidate_index, None)',
                    ])
                    lines.append(f'            if not ({plan["expression"]}):')
                elif plan['expression']:
                    lines.append(f'            if group_indices.get({group_id!r}, 0) > 0 and ({plan["expression"]}):')
                else:
                    lines.append(f'            if group_indices.get({group_id!r}, 0) >= int(resolve({_direct_literal(cfg.get("count", cfg.get("iterations")))}, ctx)):')
                lines.extend([
                    f'                group_indices.pop({group_id!r}, None)',
                    f'                ctx.iteration_focus.pop({group_id!r}, None)',
                    f'                for key in {names!r}: ctx.variables.pop(key, None)',
                    f'                ctx.variables.update(group_variables.pop({group_id!r}))',
                    *(f'                {line}' for line in finish),
                    '                continue',
                    f'            if group_indices.get({group_id!r}, 0) >= int(resolve({_direct_literal(cfg.get("maxIterations", 10000))}, ctx)):',
                    f'                raise RuntimeError({plan["id"]!r} + " exceeded maxIterations")',
                    f'            if group_indices.get({group_id!r}, 0): ctx.begin_task_outputs({tuple(sorted(plan["members"]))!r})',
                    f'            group_indices[{group_id!r}] = group_indices.get({group_id!r}, 0) + 1',
                    f'            ctx.variables[{index_name!r}] = group_indices[{group_id!r}]',
                    f"            ctx.variables['currentIndex'] = group_indices[{group_id!r}]",
                    f'            ctx.iteration_focus[{group_id!r}] = (ctx.variables.get("currentElement"), None, None, group_indices[{group_id!r}], None)',
                ])
            elif plan['type'] == 'transaction_jdbc':
                group_id = plan['id']
                lines.extend([
                    f'        if current == {plan["entry"]!r} and {group_id!r} not in transaction_connections:',
                    f'            transaction_resource_id = str(resolve({_direct_literal(plan["config"]["resourceId"])}, ctx))',
                    '            transaction_resource = ctx.resources.get(transaction_resource_id)',
                    '            if transaction_resource is None or transaction_resource.type != "jdbc":',
                    '                raise RuntimeError("JDBC transaction requires the configured shared connection")',
                    '            transaction_conn = await asyncio.to_thread(jdbc_adapter.connect, resolve(transaction_resource.config, ctx))',
                    f'            transaction_connections[{group_id!r}] = transaction_conn',
                    f'            transaction_resources[{group_id!r}] = transaction_resource_id',
                    '            ctx.transactions[transaction_resource_id] = transaction_conn',
                ])
            elif plan['type'] == 'critical_section':
                group_id = plan['id']
                lock_name = plan['config'].get('lockName') or f'{task["id"]}:{plan["id"]}'
                lines.extend([
                    f'        if current == {plan["entry"]!r} and {group_id!r} not in critical_locks:',
                    f'            critical_lock = group_lock(str(resolve({_direct_literal(lock_name)}, ctx)))',
                    '            await critical_lock.acquire()',
                    f'            critical_locks[{group_id!r}] = critical_lock',
                ])
            elif plan['type'] == 'repeat_on_error':
                cfg = plan['config']
                group_id = plan['id']
                index_name = str(cfg.get('indexVariable') or 'index')
                names = _direct_scope_names(plan)
                lines.extend([
                    f'        if current == {plan["entry"]!r} and {group_id!r} not in retry_remaining:',
                    *([f'            retry_snapshots[{group_id!r}] = deepcopy((ctx.last, ctx.variables))'] if cfg.get('resetOnRetry') is True else []),
                    f'            group_variables[{group_id!r}] = {{key: ctx.variables[key] for key in {names!r} if key in ctx.variables}}',
                    f'            retry_remaining[{group_id!r}] = max(0, int(resolve({_direct_literal(cfg.get("retryCount", cfg.get("retries", 3)))}, ctx)))',
                    f'            retry_iterations[{group_id!r}] = 1',
                    f'            ctx.begin_task_outputs({tuple(sorted(plan["members"]))!r})',
                    f'            ctx.variables[{index_name!r}] = retry_iterations[{group_id!r}]',
                    f"            ctx.variables['currentIndex'] = retry_iterations[{group_id!r}]",
                    f'            ctx.iteration_focus[{group_id!r}] = (ctx.variables.get("currentElement"), None, None, retry_iterations[{group_id!r}], None)',
                ])
            elif plan['type'] in {'for_each', 'iterate'}:
                cfg = plan['config']
                group_id = plan['id']
                source = cfg.get('collection', cfg.get('source'))
                if source in (None, ''):
                    start = _direct_literal(cfg.get('start', 1)); end = _direct_literal(cfg.get('end', 1)); increment = _direct_literal(cfg.get('increment', 1))
                    source_expr = f'range(int(resolve({start}, ctx)), int(resolve({end}, ctx)) + (1 if int(resolve({increment}, ctx)) > 0 else -1), int(resolve({increment}, ctx)))'
                else:
                    source_expr = f'resolve({_direct_literal(source)}, ctx)'
                item_name = str(cfg.get('currentElementName') or cfg.get('itemVariable') or 'currentElement')
                index_name = str(cfg.get('indexVariable') or 'index')
                names = _direct_scope_names(plan)
                accumulator = str(cfg.get('accumulatorVariable') or f'{plan["id"]}Results')
                lines.extend([
                    f'        if {enter}:',
                    f'            if {group_id!r} not in group_items:',
                    f'                group_source = {source_expr}',
                    f'                group_items[{group_id!r}] = iteration_items(group_source, resolve({_direct_literal(cfg.get("batchSize", 1))}, ctx), require_array={cfg.get("requireArray") is True})',
                    f'                group_variables[{group_id!r}] = {{key: ctx.variables[key] for key in {names!r} if key in ctx.variables}}',
                    *([f'                group_payloads[{group_id!r}] = deepcopy(ctx.last)'] if cfg.get('preservePayload') is True else []),
                    f'                group_indices[{group_id!r}] = 0',
                ])
                lines.append(f'                ctx.begin_task_outputs({tuple(sorted(plan["members"]))!r})')
                if cfg.get('accumulateOutput'):
                    lines.extend([f'                group_accumulators[{group_id!r}] = []',
                                  f'                ctx.variables[{accumulator!r}] = []'])
                lines.extend([
                    f'            if group_indices[{group_id!r}] >= len(group_items[{group_id!r}]):',
                    f'                group_items.pop({group_id!r}, None)',
                    f'                group_indices.pop({group_id!r}, None)',
                    f'                group_accumulators.pop({group_id!r}, None)',
                    f'                ctx.iteration_focus.pop({group_id!r}, None)',
                    f'                for key in {names!r}: ctx.variables.pop(key, None)',
                    f'                ctx.variables.update(group_variables.pop({group_id!r}))',
                    *([f'                ctx.last = group_payloads.pop({group_id!r})'] if cfg.get('preservePayload') is True else []),
                    *(f'                {line}' for line in finish),
                    '                continue',
                    f'            if group_indices[{group_id!r}] >= int(resolve({_direct_literal(cfg.get("maxIterations", 10000))}, ctx)):',
                    f'                raise RuntimeError({plan["id"]!r} + " exceeded maxIterations")',
                    f'            if group_indices[{group_id!r}]: ctx.begin_task_outputs({tuple(sorted(plan["members"]))!r})',
                    f'            current_element = group_items[{group_id!r}][group_indices[{group_id!r}]]',
                    f'            ctx.variables[{item_name!r}] = current_element',
                    "            ctx.variables['currentElement'] = current_element",
                    f'            ctx.variables[{index_name!r}] = group_indices[{group_id!r}] + 1',
                    f"            ctx.variables['currentIndex'] = group_indices[{group_id!r}] + 1",
                    f'            group_indices[{group_id!r}] += 1',
                    f'            ctx.iteration_focus[{group_id!r}] = (current_element, None, None, group_indices[{group_id!r}], None)',
                ])
        exit_fanouts = {plan['exit_source']: plan['exit_targets'] for plan in group_plans if len(plan['exit_targets']) > 1}
        graph_edges = [(edge['source'], edge['target'], _edge_type(edge)) for edge in task['transitions']]
        terminals = [node['id'] for node in task['activities'] if node['type'] in ('end', 'http_response')]

        def parallel_lines(fork):
            return [
                f'plan = parallel_plan({graph_edges!r}, targets, {terminals!r}, boundary=stop_at, fork={fork})',
                'async def run_branch(target, stop, value):',
                '    child = ctx.fork()',
                '    child.last = value',
                '    return await run(child, start_at=target, stop_at=stop)',
                'branch_results = await execute_parallel(plan, run_branch, ctx.last, stop_at)',
                'join = plan["join"]',
                'ctx.last = branch_results[-1] if branch_results else ctx.last',
                'if join is None: return ctx.last',
                'current = join',
            ]

        for index, activity in enumerate(task['activities']):
            prefix = 'if' if index == 0 else 'elif'
            config = _runtime_activity_config(activity)
            if activity.get('type') == 'flat' and config.get('dataFormatId'):
                selected = next((schema for schema in project.get('schemas', []) if config['dataFormatId'] in (schema.get('id'), schema.get('name'))), None)
                if selected:
                    config['_dataFormatText'] = selected['content']
                    try:
                        shared = json.loads(selected['content'])['dataFormat']
                        if isinstance(shared, dict) and shared.get('schemaId'):
                            config.setdefault('schemaId', shared['schemaId'])
                    except (TypeError, ValueError, KeyError):
                        pass
            if activity.get('type') in ('xml', 'json', 'flat') and config.get('schemaId'):
                selected = next((schema for schema in project.get('schemas', []) if schema.get('id') == config['schemaId'] or schema.get('name') == config['schemaId']), None)
                if selected:
                    config['schemaText'] = _selected_asset_schema(selected['content'],config.get('schemaText'))
                    config['_formatSchemaPath'] = selected.get('source_path') or selected['name']
            if activity.get('type') in ('mapper', 'transform', 'ai_transform'):
                _mapper_schema_config(config, project.get('schemas', []), activity.get('name'))
            if project.get('custom_functions'): config['customFunctions'] = list({item['name']:item for item in [*config.get('customFunctions', []), *project['custom_functions']]}.values())
            variable_access = activity['type'] == 'basic' and config.get('operation') in {'assign', 'get_process_variable'}
            other_variable_write = bool(config.get('outputName') or config.get('errorPolicy')) or activity['type'] == 'script_transform'
            if variable_access or other_variable_write:
                shadowed = set()
                for plan in group_plans:
                    if activity['id'] in plan['members']:
                        shadowed.update(_direct_scope_names(plan))
                        if plan['type'] in {'for_each', 'iterate'} and plan['config'].get('accumulateOutput'):
                            shadowed.add(str(plan['config'].get('accumulatorVariable') or f"{plan['id']}Results"))
                if variable_access:
                    config['_taskVariableTypes'] = {name: kind for name, kind in task_variable_types.items() if name not in shadowed}
                    if schemas := {name: binding for name, binding in task_variable_schemas.items() if name not in shadowed}:
                        config['_taskVariableSchemas'] = schemas
                if other_variable_write:
                    config['_protectedTaskVariables'] = [variable['name'] for variable in declarations if variable['name'] not in shadowed]
            outgoing = [edge for edge in task['transitions'] if edge['source'] == activity['id']]
            error_target = next((edge['target'] for edge in outgoing if edge.get('type') == 'error'), None)
            conditional = [edge for edge in outgoing if edge.get('type') == 'success_condition']
            ordinary = next((edge['target'] for edge in outgoing if _edge_type(edge) == 'success'), None)
            ordinary_targets = [edge['target'] for edge in outgoing if _edge_type(edge) == 'success']
            no_match = [edge['target'] for edge in outgoing if edge.get('type') == 'success_no_match']
            lines.extend([
                f'        {prefix} current == {activity["id"]!r}:',
                '            try:',
                '                if injected_event_activity == current:',
                '                    event_handoff_started = perf_counter()',
                '                    result = event_output',
                '                    injected_event_activity = None',
                f'                    emit_activity_timing({activity["type"]!r}, {config.get("operation")!r}, ctx, current, {activity["name"]!r}, event_handoff_started, event=True)',
                '                else:',
                f'                    result = await execute_with_policy({activity["type"]!r}, {_direct_literal(config, 20)}, ctx, {activity["id"]!r}, {activity["name"]!r})',
                '            except Exception as error:',
                '                ctx.record_fault(current, error)',
            ])
            for plan in sorted(group_plans, key=lambda item: item.get('depth', 0), reverse=True):
                if activity['id'] not in set(plan.get('members') or []): continue
                if plan['type'] in {'for_each', 'iterate', 'while', 'repeat'}:
                    group_id = plan['id']
                    lines.extend(f'                {state}.pop({group_id!r}, None)' for state in ('group_indices', 'group_items', 'group_payloads'))
                if plan['type'] == 'transaction_jdbc':
                    group_id = plan['id']
                    lines.extend([
                        f'                if {group_id!r} in transaction_connections:',
                        f'                    transaction_conn = transaction_connections.pop({group_id!r})',
                        f'                    transaction_resource_id = transaction_resources.pop({group_id!r})',
                        '                    await asyncio.to_thread(transaction_conn.rollback)',
                        '                    await asyncio.to_thread(transaction_conn.close)',
                        '                    ctx.transactions.pop(transaction_resource_id, None)',
                    ])
                elif plan['type'] == 'critical_section':
                    group_id = plan['id']
                    lines.extend([
                        f'                if {group_id!r} in critical_locks:',
                        f'                    critical_lock = critical_locks.pop({group_id!r})',
                        '                    critical_lock.release()',
                    ])
                elif plan['type'] == 'repeat_on_error':
                    cfg = plan['config']
                    group_id = plan['id']
                    index_name = str(cfg.get('indexVariable') or 'index')
                    delay = _direct_literal(cfg.get('retryIntervalSeconds', cfg.get('retryDelaySeconds', 0)))
                    lines.extend([
                        f'                if retry_remaining.get({group_id!r}, 0) > 0:',
                        f'                    retry_remaining[{group_id!r}] -= 1',
                        f'                    retry_iterations[{group_id!r}] += 1',
                        f'                    ctx.variables[{index_name!r}] = retry_iterations[{group_id!r}]',
                        f"                    ctx.variables['currentIndex'] = retry_iterations[{group_id!r}]",
                        f'                    if not ({plan["expression"]}):',
                    ])
                    if cfg.get('resetOnRetry') is True:
                        lines.extend([
                            f'                        ctx.last, retry_variables = deepcopy(retry_snapshots[{group_id!r}])',
                            '                        ctx.variables.clear()',
                            '                        ctx.variables.update(retry_variables)',
                            "                        if 'error' not in ctx.task_variable_names: ctx.variables['error'] = ctx.fault",
                            f'                        ctx.variables[{index_name!r}] = retry_iterations[{group_id!r}]',
                            f"                        ctx.variables['currentIndex'] = retry_iterations[{group_id!r}]",
                        ])
                    for member in sorted(plan['members']):
                        lines.append(f'                        ctx.forget_output({member!r})')
                    lines.extend([
                        f'                        ctx.iteration_focus[{group_id!r}] = (ctx.variables.get("currentElement"), None, None, retry_iterations[{group_id!r}], None)',
                        f'                        await asyncio.sleep(max(0.0, float(resolve({delay}, ctx))))',
                        f'                        next_group = {group_id!r}',
                        f'                        current = {plan["entry"]!r}',
                        '                        continue',
                    ])
                lines.extend(f'                {line}' for line in _direct_restore_scope(plan))
            lines.extend([
                f'                current = {error_target!r}',
                '                if current is None:',
                '                    fault_type = str(getattr(error, "fault_type", type(error).__name__))',
                '                    fault_code = str(getattr(error, "code", "") or "")',
            ])
            global_catches = [item for item in task['activities'] if item['type'] == 'catch' and
                              not any(edge.get('target') == item['id'] and edge.get('type') == 'error' for edge in task['transitions'])]
            for catch in global_catches:
                catch_cfg = catch.get('config') or {}
                catch_all = bool(catch_cfg.get('catchAll', True))
                catch_type = str(catch_cfg.get('errorType') or '')
                catch_code = str(catch_cfg.get('errorCode') or '')
                match = 'True' if catch_all else f'(fault_type == {catch_type!r} or (bool({catch_code!r}) and fault_code == {catch_code!r}))'
                lines.extend([
                    f'                    if current is None and {catch["id"]!r} not in handled_catches and {match}:',
                    f'                        handled_catches.add({catch["id"]!r})',
                    f'                        current = {catch["id"]!r}',
                ])
            lines.extend(['                if current is None: raise', '            else:', f'                ctx.record({activity["id"]!r}, result)'])
            exits = [plan for plan in group_plans if plan['exit_source'] == activity['id']]
            if activity['type'] in ('end', 'http_response'):
                lines.append('                return result')
            elif activity['id'] in exit_fanouts:
                lines.extend(f'                {line}' for line in _direct_group_exit_lines(exits, (activity['id'],)))
            elif conditional or no_match or len(ordinary_targets) > 1:
                lines.append('                targets = []')
                for edge in conditional:
                    lines.append(f'                if condition({edge.get("condition", "")!r}, ctx, {edge.get("bw_xpath")!r}): targets.append({edge["target"]!r})')
                if no_match and (conditional or not ordinary_targets):
                    lines.append(f'                if not targets: targets.extend({no_match!r})')
                lines.extend([f'                targets.extend({ordinary_targets!r})',
                              '                if len(targets) < 2:',
                              '                    current = targets[0] if targets else None',
                              '                    continue'])
                lines.extend(f'                {line}' for line in parallel_lines('current'))
            else:
                lines.extend(f'                {line}' for line in _direct_group_exit_lines(exits, ordinary))
        for source, targets in exit_fanouts.items():
            lines.extend([f'        elif current == {(source,)!r}:', f'            targets = {targets!r}',
                          *(f'            {line}' for line in parallel_lines(repr(source)))])
        lines.extend([
            '        else:',
            '            raise RuntimeError(f"Unknown activity {current!r} in {TASK_NAME}")',
            '    return ctx.last',
            '',
        ])
        if any(plan['type'] in {'transaction_jdbc', 'critical_section'} for plan in group_plans):
            start = lines.index('    while current is not None:')
            body = lines[start:-1]
            lines[start:-1] = ['    try:', *(f'    {line}' for line in body), '    finally:']
            lines.extend([
                '        for group_id, transaction_conn in list(transaction_connections.items()):',
                '            transaction_resource_id = transaction_resources.get(group_id)',
                '            try: await asyncio.to_thread(transaction_conn.rollback)',
                '            finally:',
                '                await asyncio.to_thread(transaction_conn.close)',
                '                if transaction_resource_id: ctx.transactions.pop(transaction_resource_id, None)',
                '        for critical_lock in list(critical_locks.values()):',
                '            if critical_lock.locked(): critical_lock.release()',
            ])
        files[f'application/tasks/{task_modules[task["id"]]}.py'] = ('\n'.join(lines)).encode('utf-8')
    files.update(_transformation_tools(project, 'application.native'))
    return _finish_python_archive(files, project, 'Direct', checks, external_files)


ENGINE_CAPABILITY_MODULES = {
    'file': 'file_operations', 'ftp': 'transfer', 'sftp': 'transfer', 'excel': 'excel_activity',
    'script_transform': 'script_transform', 'sap': 'sap', 'snowflake': 'snowflake',
    'jdbc': 'jdbc', 'amqp': 'amqp', 'ems': 'java_bridge',
    'http': 'http_transport', 'rest': 'http_transport', 'soap': 'http_transport', 'http_listener': 'http_server',
    'http_response': 'http_messages',
    'jms': 'java_bridge', 'java': 'java_activity', 'pubsub': 'google_pubsub', 'basic': 'message_state',
    'kafka': 'kafka_payload',
}


def _engine_lazy_imports(source: str, modules: set[str], package: str) -> str:
    """Defer optional connector imports until the corresponding code executes.

    Shared engine methods also serve notebooks and event listeners. Keeping
    their imports lazy allows the selected engine to load without shipping
    unrelated connectors, while preserving the original implementation.
    """
    tree = ast.parse(source)
    symbols = {}
    for node in list(tree.body):
        if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module in modules:
            for alias in node.names:
                symbols[alias.asname or alias.name] = (node.module, alias.name)
            tree.body.remove(node)

    class LazyImports(ast.NodeTransformer):
        def visit_Name(self, node):
            if isinstance(node.ctx, ast.Load) and node.id in symbols:
                module, name = symbols[node.id]
                return ast.copy_location(ast.Attribute(
                    value=ast.Call(func=ast.Name(id='_load_engine_module', ctx=ast.Load()),
                                   args=[ast.Constant(f'{package}.{module}')], keywords=[]),
                    attr=name, ctx=ast.Load()), node)
            return node

    tree = LazyImports().visit(tree)
    if symbols:
        # Insert after the module docstring and future imports.
        index = 0
        while index < len(tree.body) and (isinstance(tree.body[index], ast.Expr) or
                isinstance(tree.body[index], ast.ImportFrom) and tree.body[index].module == '__future__'):
            index += 1
        tree.body.insert(index, ast.ImportFrom(module='importlib', names=[ast.alias(name='import_module', asname='_load_engine_module')], level=0))
    return ast.unparse(ast.fix_missing_locations(tree)) + '\n'


def _has_selected_source_schema(project):
    return any(isinstance(view.get('schema'),str) and 'urn:mina:schema-selection' in view['schema']
        for task in project.get('tasks',[]) for activity in task.get('activities',[])
        for view in (activity.get('config',{}).get('sourceCoercions') or {}).values() if isinstance(view,dict))


def _has_mapper_binding(project):
    return any(a['type'] in ('mapper', 'transform', 'ai_transform') and
               (a.get('config', {}).get('xmlStylesheet') or a.get('config', {}).get('generatedXmlBinding'))
               for task in project.get('tasks', []) for a in task.get('activities', []))


def _has_native_xml_output(project):
    return any(activity['type'] in ('mapper', 'transform', 'ai_transform') and activity.get('config', {}).get('nativeXmlOutput')
               for task in project.get('tasks', []) for activity in task.get('activities', []))


def _linked_xsd(schema):
    return isinstance(schema, str) and schema.lstrip().startswith('<') and bool(
        re.search(r'<(?:[\w.-]+:)?(?:import|include|redefine|override)\b', schema))


def _has_mapper_xsd_projection(project):
    if __package__:
        from .xml_names import has_repeating_xml_compositor
    else:
        from runpy import run_path
        has_repeating_xml_compositor = run_path(str(Path(__file__).with_name('xml_names.py')))['has_repeating_xml_compositor']

    schemas = project.get('schemas', [])
    for task in project.get('tasks', []):
        for activity in task.get('activities', []):
            if activity.get('type') not in ('mapper', 'transform', 'ai_transform'):
                continue
            config = activity.get('config') or {}
            # Saved tests run outside the task graph and can parse or render
            # XML even when the runtime task has no XML connector.
            if any(isinstance(case, dict) and ('expectedXml' in case or
                    isinstance(case.get('input'), str) and case['input'].lstrip('\ufeff \t\r\n').startswith('<'))
                   for case in config.get('testCases') or []):
                return True
            reference = config.get('targetSchemaId')
            selected = next((asset for asset in schemas if reference and reference in (asset.get('id'), asset.get('name'))), None)
            schema = selected.get('content') if selected else config.get('targetSchema') or config.get('targetSchemaText')
            if _linked_xsd(schema) or has_repeating_xml_compositor(schema):
                return True
    return False


def _engine_module_files(project: dict, source_root: Path) -> dict[str, bytes]:
    """Link the connector and transitive module closure for packaged tasks."""
    kinds = {activity['type'] for task in project.get('tasks', []) for activity in task.get('activities', [])}
    groups = {group['type'] for task in project.get('tasks', []) for group in task.get('groups', [])}
    if 'transaction_jdbc' in groups:
        kinds.add('jdbc')
    for task in project.get('tasks', []):
        for activity in task.get('activities', []):
            cfg = activity.get('config') or {}
            if activity['type'] == 'sap' and cfg.get('operation') == 'idoc_listener':
                kinds.update(_sap_messaging_sources(cfg))
    optional = set(ENGINE_CAPABILITY_MODULES.values()) | {'transform_engine', 'event_contracts', 'platform_connectors', 'trading_partner', 'file_batches', 'payload_codecs', 'watermark_state'}
    pending = {'runtime', 'models', 'mapper', 'time_utils'}
    pending.update(module for kind, module in ENGINE_CAPABILITY_MODULES.items() if kind in kinds)
    if any(activity['type'] == 'file' and (activity.get('config', {}).get('operation') or '').startswith('read_batch_')
           for task in project.get('tasks', []) for activity in task.get('activities', [])):
        pending.add('file_batches')
    operations = {a.get('config', {}).get('operation') or '' for task in project.get('tasks', [])
                  for a in task.get('activities', []) if a['type'] == 'basic'}
    if operations & {'asyncapi_validate', 'cloudevent_encode', 'cloudevent_decode'}:
        pending.add('event_contracts')
    if operations & {'compress_payload', 'decompress_payload', 'transcode_payload_text', 'pack_zip_payload', 'unpack_zip_payload'}:
        pending.add('payload_codecs')
    if operations & {'watermark_read', 'watermark_save'}:
        pending.add('watermark_state')
    if any(operation.startswith(('s3_', 'sqs_', 'cdc_')) for operation in operations):
        pending.add('platform_connectors')
    if any(operation.startswith(('edi_', 'as2_')) for operation in operations):
        pending.add('trading_partner')
    transform_pipeline = 'script_transform' in kinds or any(a.get('config',{}).get('streamEnabled') for t in project.get('tasks',[]) for a in t.get('activities',[]))
    if transform_pipeline: pending.add('transform_engine')
    xsd_projection = (transform_pipeline or bool(kinds & {'xml', 'json', 'flat'}) or _has_mapper_binding(project)
                      or _has_selected_source_schema(project) or _has_native_xml_output(project) or _has_mapper_xsd_projection(project))
    if any(a['type']=='http_listener' or a['type']=='rest' and a.get('config',{}).get('operation')=='receiver' or a['type']=='soap' and a.get('config',{}).get('operation')=='service' for t in project.get('tasks',[]) for a in t.get('activities',[])):pending.add('http_server')
    files = {}
    while pending:
        module = pending.pop()
        filename = f'application/engine/{module}.py'
        if filename in files:
            continue
        source = (source_root / f'{module}.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level:
                if module == 'models' and node.module == 'integration_libraries':
                    continue  # Published applications already contain the resolved library assets.
                if node.level != 1 or not node.module or '.' in node.module:
                    raise ValueError(f'Engine dependency needs a linker rule: {module}: {ast.unparse(node)}')
                if module == 'data_formats' and node.module == 'xsd_openapi' and not xsd_projection:
                    continue  # API docs link the projection independently.
                if module == 'data_formats' and node.module == 'data_stream' and 'flat' not in kinds:
                    continue  # Nested/streaming Data helpers are only used by Data activities.
                if module == 'data_formats' and node.module == 'avro_activity' and 'avro' not in kinds:
                    continue
                # Only runtime dispatch imports are capability-dependent.
                # Adapter dependencies (e.g. SAP/JDBC -> Java bridge) are mandatory.
                if module != 'runtime' or node.module not in optional:
                    pending.add(node.module)
        if module == 'runtime':
            source = _engine_lazy_imports(source, optional, 'application.engine')
        files[filename] = source.encode('utf-8')
    return files


def _python_literal(value, indent: int) -> str:
    if isinstance(value, dict) and all(isinstance(key, str) and key.isidentifier() and not keyword.iskeyword(key) for key in value):
        if not value:
            return 'dict()'
        pad = ' ' * indent
        parts = [f'{pad}    {key}={_python_literal(item, indent + 4)},' for key, item in value.items()]
        return 'dict(\n' + '\n'.join(parts) + f'\n{pad})'
    rendered = pformat(value, width=88, sort_dicts=False)
    return rendered.replace('\n', '\n' + ' ' * indent)


def _python_call(name: str, values: dict, fields: tuple[str, ...], indent: int = 8) -> str:
    """Emit readable Python constructor arguments instead of a model-dump blob."""
    pad = ' ' * indent
    arguments = []
    for field in fields:
        if field not in values:
            continue
        rendered = _python_literal(values[field], indent + 4)
        arguments.append(f'{pad}    {field}={rendered},')
    return f'{name}(\n' + '\n'.join(arguments) + f'\n{pad})'



def _selected_asset_schema(source, snapshot):
    if not isinstance(snapshot,str) or not ('urn:mina:schema-selection' in snapshot or '"x-mina-document-contract"' in snapshot):return source
    import importlib.util
    spec=importlib.util.spec_from_file_location('_export_xsd_selection',Path(__file__).with_name('xsd_catalog.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.inherit_schema_selection(source,snapshot)


def _mapper_schema_config(config, schemas, activity_name):
    if config.get('targetSchemaId'):
        schema_id = config['targetSchemaId']
        selected = next((asset for asset in schemas if schema_id in (asset.get('id'), asset.get('name'))), None)
        if not selected: raise ValueError(f'{activity_name}: selected DataCompose target schema was not found')
        config.update(targetSchema={}, targetSchemaText=_selected_asset_schema(selected['content'],config.get('targetSchemaText')),
                      xmlTargetSchemaPath=selected.get('source_path') or selected['name'])
    if config.get('generatedXmlBinding') and config.get('sourceSchemaId'):
        source = next((asset for asset in schemas if config['sourceSchemaId'] in (asset.get('id'), asset.get('name'))), None)
        if source and source.get('content'):
            config['sourceSchemaText'] = _selected_asset_schema(source['content'], config.get('sourceSchemaText'))
    if (config.get('xmlStylesheet') or config.get('generatedXmlBinding') or config.get('sourceCoercions') or config.get('nativeXmlOutput')
            or _linked_xsd(config.get('targetSchema') or config.get('targetSchemaText'))):
        config['xmlSchemaDocuments'] = {**(config.get('xmlSchemaDocuments') or {}),
            **{asset.get('source_path') or asset['name']: asset['content'] for asset in schemas
               if (asset.get('source_path') or asset['name']).lower().endswith('.xsd')}}


def _transformation_tools(project, package):
    """Ship portable regression and JSONL tools only for transformation tasks."""
    assets = {}
    schemas = project.get('schemas', [])
    for task in project.get('tasks', []):
        for activity in task.get('activities', []):
            if activity.get('type') != 'mapper': continue
            config = {key:value for key,value in _runtime_activity_config(activity).items() if key not in {'templateHistory','contractBaseline','lastTestOutput','sampleInput'}}
            config['customFunctions'] = list({item['name']: item for item in [*config.get('customFunctions', []), *project.get('custom_functions', [])]}.values())
            _mapper_schema_config(config, schemas, activity.get('name'))
            assets[f"{task['id']}/{activity['id']}"] = config
    if not assets: return {}
    root = Path(__file__).parent
    files = {f'{package.replace(".", "/")}/transformation.py': (root / 'transformation.py').read_bytes()}
    if any('expectedXml' in case for config in assets.values() for case in config.get('testCases') or [] if isinstance(case, dict)):
        files[f'{package.replace(".", "/")}/ai_output_check.py'] = (root / 'ai_output_check.py').read_bytes()
    prefix = f'from {package}.transformation import run_cases, execute_batches\nASSETS = {assets!r}\n'
    files['run_tests.py'] = (prefix + """import json, sys
results = {name: run_cases(config) for name, config in ASSETS.items() if config.get('testCases')}
print(json.dumps(results, ensure_ascii=False, indent=2))
raise SystemExit(0 if results and all(result['passed'] for result in results.values()) else 1)
""").encode()
    files['transform_jsonl.py'] = (prefix + """import argparse, json, sys
parser = argparse.ArgumentParser(description='Stream JSON Lines through a saved DataCompose without running connectors')
parser.add_argument('--activity', required=True, choices=sorted(ASSETS))
parser.add_argument('--batch-size', type=int, default=100)
arguments = parser.parse_args()
def records():
    while True:
        line = sys.stdin.readline(1024 * 1024 + 1)
        if not line: return
        if len(line.encode()) > 1024 * 1024: raise ValueError('JSONL record exceeds 1 MB')
        if line.strip(): yield json.loads(line)
try:
    for batch in execute_batches(records(), ASSETS[arguments.activity], arguments.batch_size):
        for result in batch:
            if not result['valid']: raise ValueError('; '.join(result['validationErrors']))
            print(json.dumps(result['output'], ensure_ascii=False), flush=True)
except Exception as error:
    print(str(error), file=sys.stderr)
    raise SystemExit(1)
""").encode()
    return files

def engine_python_files(project: dict, profiles: dict[str, list[dict]]) -> dict[str, bytes]:
    """Compile every persisted activity/group to Python model constructors.

    The bundled engine is the exact Python execution implementation used by
    Studio, including its SAP JCo and EMS/JMS bridges. Vendor runtimes/JARs
    remain external licensed dependencies of the target data plane.
    """
    project = _normalize_transform_project(project)
    validate_export_mappings(project)
    source_root = Path(__file__).parent
    support = source_root / 'raw_python_support'
    files: dict[str, bytes] = {
        'application/__init__.py': (support / '__init__.py').read_bytes(),
        'application/diagnostics.py': (support / 'diagnostics.py').read_bytes(),
        'application/runtime_heartbeat.py': (source_root / 'runtime_heartbeat.py').read_bytes(),
        'application/main.py': _engine_lazy_imports(
            (support / 'engine_main.py').read_text(encoding='utf-8'),
            {'engine.sap'}, 'application').encode('utf-8'),
        'application/tasks/__init__.py': b'"""Generated task modules."""\n',
        'application/engine/__init__.py': b'"""Bundled Python execution engine."""\n',
    }
    files.update(_engine_module_files(project, source_root))
    task_imports: list[str] = []
    task_calls: list[str] = []
    for index, task in enumerate(project['tasks']):
        module = f'task_{index}_{_identifier(str(task["id"]))}'
        task_imports.append(f'from .tasks.{module} import build_task as build_task_{index}')
        task_calls.append(f'build_task_{index}()')
        attributes = {key: value for key, value in task.items() if key not in {'activities', 'transitions', 'groups'}}
        activities = ',\n        '.join(
            _python_call('Activity', {**activity, 'config': _runtime_activity_config(activity)}, ('id', 'type', 'name', 'config'))
            for activity in task['activities'])
        transitions = ',\n        '.join(
            _python_call('Transition', edge, ('id', 'source', 'target', 'label', 'type', 'condition', 'color', 'bw_xpath'))
            for edge in task['transitions'])
        groups = ',\n        '.join(
            _python_call('GroupDefinition', group, ('id', 'type', 'name', 'member_activity_ids', 'config', 'parent_group_id'))
            for group in task.get('groups', []))
        task_header = _python_call('TaskDefinition', attributes, ('id', 'name', 'kind', 'description', 'input_schema', 'output_schema', 'package_path', 'library_origin', 'task_variables'), 4)
        task_header = task_header.rsplit('\n', 1)[0] + '\n'
        files[f'application/tasks/{module}.py'] = (
            '"""Executable Python task definition and async entry point."""\n'
            'from application.engine.models import Activity, GroupDefinition, TaskDefinition, Transition\n'
            'from application.engine.runtime import WorkflowRuntime\n\n'
            'def build_task() -> TaskDefinition:\n'
            f'    return {task_header}'
            f'        activities=[{activities}],\n'
            f'        transitions=[{transitions}],\n'
            f'        groups=[{groups}],\n'
            '    )\n\n'
            'async def run(initial=None, *, resources=None, properties=None, project=None):\n'
            '    """Run this task directly from a notebook or Python caller."""\n'
            '    return await WorkflowRuntime().run(build_task(), initial or {}, resources or {}, properties or {}, project=project)\n'
        ).encode('utf-8')
    project_fields = {key: value for key, value in project.items()
                      if key not in {'tasks', 'resources', 'schemas', 'properties', 'custom_functions', 'process'}}
    default_environment = next(iter(profiles), 'local')
    project_fields['active_environment'] = default_environment
    resources = ',\n        '.join(_python_call('SharedResource', value, ('id', 'type', 'name', 'config')) for value in project['resources'])
    schemas = ',\n        '.join(_python_call('SchemaAsset', value, ('id', 'name', 'content', 'source_path', 'sample') if value.get('sample') else
                                         ('id', 'name', 'content', 'source_path')) for value in project.get('schemas', []))
    functions = ',\n        '.join(_python_call('CustomFunction', value, ('id', 'name', 'parameters', 'expression', 'description')) for value in project.get('custom_functions', []))
    profile_lines = ',\n        '.join(
        f'{name!r}: [{", ".join(_python_call("EnvironmentProperty", value, ("key", "value", "data_type")) for value in values)}]'
        for name, values in profiles.items())
    project_header = _python_call('Project', project_fields, ('id', 'name', 'description', 'active_environment', 'active_task_id', 'shared_variables'), 4).rsplit('\n', 1)[0] + '\n'
    files['application/project.py'] = (
        '"""Typed Python application assembly; no Mina descriptor is loaded."""\n'
        'from .engine.models import CustomFunction, EnvironmentProperty, Project, SchemaAsset, SharedResource\n'
        + '\n'.join(task_imports) + '\n\n'
        f'DEFAULT_ENVIRONMENT = {default_environment!r}\n\n'
        'def build_project() -> Project:\n'
        f'    return {project_header}'
        f'        resources=[{resources}],\n'
        f'        schemas=[{schemas}],\n'
        f'        custom_functions=[{functions}],\n'
        f'        properties={{ {profile_lines} }},\n'
        f'        tasks=[{", ".join(task_calls)}])\n'
    ).encode('utf-8')
    files.update(_transformation_tools(project, 'application.engine'))
    checks, external_files = python_archive_requirements(project, 'engine')
    files['application/requirements.py'] = _requirements_module(checks, external_files, profiles)
    return _finish_python_archive(files, project, 'Engine', checks, external_files)
