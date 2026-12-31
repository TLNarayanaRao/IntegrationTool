"""Generate one executable, engine-backed Python application for Studio and CI."""
from __future__ import annotations

import ast
import base64
import functools
import json
import keyword
import posixpath
import re
import sys
from pathlib import Path
from pprint import pformat
from urllib.parse import unquote

if __package__:
    from .flow_intake import graph_starters, starter_mode
else:
    from runpy import run_path
    _intake = run_path(str(Path(__file__).with_name('flow_intake.py')))
    graph_starters, starter_mode = _intake['graph_starters'], _intake['starter_mode']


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
    if __spec__ is None and (sys.flags.isolated or getattr(sys.flags, 'safe_path', False)):
        # Isolated script execution omits the script directory. Resolve only
        # the packaged sibling modules, never the caller's working directory.
        from pathlib import Path
        root = Path(__file__).resolve().parent
        if (root / 'application' / '__init__.py').is_file():
            sys.path.insert(0, str(root))
    if '--check' in sys.argv[1:]:
        from application.diagnostics import main
    else:
        from application.main import main
    raise SystemExit(main())
'''


@functools.lru_cache(maxsize=512)
def _syntax_problem(body, name):
    """Compile-check one archive file. Engine sources repeat across exports,
    so identical (body, name) pairs are checked once per process."""
    try:
        compile(body, name, 'exec')
    except SyntaxError as error:
        return str(error)
    return None


def _finish_python_archive(files, project, kind, checks, external_files):
    files.update({'run.py': _PYTHON_LAUNCHER, '__main__.py': _PYTHON_LAUNCHER})
    for name, body in files.items():
        if name.startswith('project_files/'):
            continue  # Resources > Files: data of any type
        if not name.endswith('.py'):
            raise ValueError(f'Python archive contains a non-Python application file: {name}')
        if problem := _syntax_problem(body, name):
            raise ValueError(f'Generated Python is invalid in {name}: {problem}')
    files.update(_archive_legal_files(files, project, kind, checks, external_files))
    # The Dockerfile copies this folder: keep the settings (app.env can hold secrets), logs and
    # the virtual environment that service.sh leaves here out of the image.
    files['.dockerignore'] = b'.venv\napp.env\n*.env\nlogs\nservice.pid\n**/__pycache__\nDockerfile\n.dockerignore\n'
    return files


# Webhook, hash, schedule-window, template, JSON Patch and record-query activities (integration_toolkit.py).
TOOLKIT_OPERATIONS = ('webhook_verify', 'webhook_sign', 'hash_payload', 'schedule_window', 'render_template',
                      'json_patch', 'query_records')
# Message store, change detection and golden record activities (integration_stores.py).
STORE_OPERATIONS = ('store_message', 'take_message', 'settle_message', 'find_changes', 'confirm_changes', 'golden_match', 'golden_get')
SUPPORTED = {
    ('start', ''), ('end', ''), ('log', ''), ('mapper', ''), ('confirm', ''), ('confirm', 'acknowledge'),
    # Older and AI-built projects save DataCompose as "transform"/"ai_transform"; the runtime maps them alike.
    ('transform', ''), ('ai_transform', ''),
    ('call_task', ''), ('catch', ''), ('throw', ''), ('rethrow', ''),
    ('basic', 'empty'), ('basic', 'assign'), ('basic', 'get_process_variable'), ('basic', 'sleep'), ('basic', 'checkpoint'),
    *((('basic', operation) for operation in ('deduplicate', 'message_receipt', 'replay_messages', 'aggregate_messages', 'split_records'))),
    *(('basic', operation) for operation in ('compress_payload', 'decompress_payload', 'transcode_payload_text',
                                             'pack_zip_payload', 'unpack_zip_payload')),
    ('basic', 'join_records'), ('basic', 'compare_records'),
    ('basic', 'control_totals'), ('basic', 'watermark_read'), ('basic', 'watermark_save'), ('basic', 'mcp_server'),
    *((('basic', operation) for operation in STORE_OPERATIONS)),
    *((('basic', operation) for operation in ('cache_get', 'cache_put', 'cache_delete', 'rate_limit', 'claim_check_store',
                                              'claim_check_retrieve', 'claim_check_delete', 'resequence'))),
    *((('basic', operation) for operation in ('s3_list', 's3_get', 's3_put', 's3_event', 'sqs_send', 'sqs_receive', 'sqs_ack', 'cdc_receive', 'cdc_ack'))),
    *((('basic', operation) for operation in ('email_send', 'email_receive', 'email_parse', 'graphql_invoke', 'ldap_search', 'ldap_modify'))),
    *((('basic', operation) for operation in ('asyncapi_validate', 'cloudevent_encode', 'cloudevent_decode'))),
    *((('basic', operation) for operation in ('jwt_sign', 'jwt_verify', 'encrypt_payload', 'decrypt_payload',
                                              'sign_payload', 'verify_signature', 'data_mask', 'validate_document'))),
    *((('basic', operation) for operation in ('edi_parse', 'edi_split', 'edi_render', 'edi_ack_create', 'edi_ack_read', 'as2_send', 'as2_receive', 'as2_receipt', 'as2_lookup', 'as2_mdn_receive', 'as2_mdn_deliver'))),
    *((('basic', operation) for operation in TOOLKIT_OPERATIONS)), ('basic', 'odata_query'),
    *((('basic', operation) for operation in ('hl7_parse', 'hl7_render', 'hl7_ack', 'mllp_send', 'mllp_receive', 'mllp_reply', 'mqtt_publish', 'mqtt_receive',
                                              'yaml_parse', 'yaml_render', 'signal_wait', 'signal_notify',
                                              'copybook_parse', 'copybook_render', 'copybook_layout',
                                              'protobuf_parse', 'protobuf_render', 'grpc_invoke'))),
    ('basic', 'get_shared_variable'), ('basic', 'set_shared_variable'), ('basic', 'external_command'),
    ('basic', 'get_context'), ('basic', 'set_context'),
    *((('file', operation) for operation in ('read', 'write', 'list', 'delete', 'rename', 'copy', 'poll', 'checksum', 'mkdir', 'exists',
                                           'read_batch_delimited', 'read_batch_text', 'read_batch_xml', 'read_batch_json', 'path_parts', 'compare_content', 'wait'))),
    *((('ftp', operation) for operation in ('get', 'put', 'delete', 'dir', 'change_dir'))),
    *((('sftp', operation) for operation in ('get', 'put', 'delete', 'dir', 'change_dir'))),
    ('http_listener', 'listen'), ('http', 'request'), ('rest', 'receiver'), ('rest', 'invoke'),
    ('http', 'sse_read'), ('http', 'websocket_exchange'), ('http', 'write_precondition'),
    ('soap', 'service'), ('soap', 'request_reply'), ('http_response', 'response'), ('http_response', ''),
    ('xml', 'parse'), ('xml', 'render'), ('json', 'parse'), ('json', 'render'),
    ('flat', 'parse'), ('flat', 'render'), ('avro', 'parse'), ('avro', 'render'), ('excel', 'read'), ('excel', 'write'), ('script_transform', 'transform'), ('script_transform', ''),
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
# HL7/MLLP, MQTT, YAML and Wait/Notify activities and the engine module each one links.
NEW_PROTOCOL_MODULES = {'hl7_parse': 'hl7', 'hl7_render': 'hl7', 'hl7_ack': 'hl7', 'mllp_send': 'hl7',
                        'mllp_receive': 'mllp_listener', 'mllp_reply': 'mllp_listener',
                        'mqtt_publish': 'mqtt_connector', 'mqtt_receive': 'mqtt_connector',
                        'yaml_parse': 'yaml_documents', 'yaml_render': 'yaml_documents',
                        'signal_wait': 'signals', 'signal_notify': 'signals',
                        'copybook_parse': 'copybook', 'copybook_render': 'copybook', 'copybook_layout': 'copybook',
                        'protobuf_parse': 'protobuf_grpc', 'protobuf_render': 'protobuf_grpc', 'grpc_invoke': 'protobuf_grpc'}
# Email, GraphQL and LDAP activities: shared connection type and engine module.
CONNECTIVITY_RESOURCE_TYPES = {'email_send': 'smtp', 'email_receive': 'imap', 'graphql_invoke': 'http', 'odata_query': 'http',
                               'ldap_search': 'ldap', 'ldap_modify': 'ldap'}
CONNECTIVITY_MODULES = {'email_send': 'email_connectors', 'email_receive': 'email_connectors', 'email_parse': 'email_connectors',
                        'graphql_invoke': 'graphql_connector', 'ldap_search': 'directory_connectors', 'ldap_modify': 'directory_connectors'}
STRUCTURAL ={'start', 'end', 'log', 'mapper', 'call_task', 'catch', 'throw', 'rethrow'}
STRUCTURAL_ONLY = {'start', 'end', 'catch'}
SUPPORTED_GROUP_TYPES = {'if', 'for_each', 'iterate', 'while', 'repeat', 'repeat_on_error',
                         'critical_section', 'transaction_jdbc', 'scope', 'none',
                         # Routed groups run through the same engine scheduler as Studio.
                         'parallel_for_each', 'pick_first', 'first_successful', 'scatter_gather', 'async'}
ACTIVITY_CAPABILITY_BY_KIND = {
    'timer': 'timer', 'confirm': 'confirm', 'throw': 'faults', 'rethrow': 'faults',
    'log': 'log', 'basic': 'basic', 'mapper': 'mapper', 'transform': 'mapper', 'ai_transform': 'mapper',
    'call_task': 'call_task',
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


def validate_export_support(project: dict) -> None:
    """Refuse activity and group types the engine cannot execute, naming each
    task and element, instead of failing later with an internal registry error."""
    problems = []
    for task in project.get('tasks', []):
        task_name = task.get('name') or task.get('id')
        for activity in task.get('activities', []):
            kind = str(activity.get('type') or '')
            operation = str((activity.get('config') or {}).get('operation') or '')
            if _activity_capabilities(kind, operation) is None:
                problems.append(f'{task_name} / {activity.get("name") or activity.get("id")}: activity type '
                                f'"{kind}" is not supported by the Python engine')
        for group in task.get('groups') or []:
            if group.get('type') not in SUPPORTED_GROUP_TYPES:
                problems.append(f'{task_name} / loop {group.get("name") or group.get("id")}: loop type '
                                f'"{group.get("type")}" is not supported by the Python engine')
    if problems:
        raise ValueError('The Python engine cannot export this project:\n' + '\n'.join(problems))


# Import names whose installable package has another name.
_IMPORT_PACKAGES = {'yaml': 'PyYAML', 'PIL': 'Pillow', 'cv2': 'opencv-python', 'sklearn': 'scikit-learn', 'bs4': 'beautifulsoup4',
                    'dateutil': 'python-dateutil', 'dotenv': 'python-dotenv', 'jwt': 'PyJWT', 'Crypto': 'pycryptodome',
                    'serial': 'pyserial', 'docx': 'python-docx', 'pptx': 'python-pptx', 'psycopg2': 'psycopg2-binary',
                    'win32com': 'pywin32', 'attr': 'attrs', 'OpenSSL': 'pyOpenSSL', 'fitz': 'PyMuPDF', 'MySQLdb': 'mysqlclient'}
_MAX_LINKED_SOURCE = 1024 * 1024


def _invoke_uses_file(activity: dict) -> bool:
    """Follow the runtime's Source mode rule: a selected file wins over stale inline source."""
    cfg = activity.get('config') or {}
    file_mode = {'python': 'Python file / package', 'java': 'JAR / class'}.get(activity.get('type'))
    return bool(file_mode and str(cfg.get('artifactPath') or '').strip()
                and (not cfg.get('sourceCode') or cfg.get('mode') == file_mode))


def _linked_source(activity: dict) -> str | None:
    """Text of a selected single-file source that behaves the same when carried in the archive."""
    if not _invoke_uses_file(activity):
        return None
    cfg = activity['config']
    path_text = str(cfg['artifactPath']).strip()
    path, kind = Path(path_text).expanduser(), activity['type']
    if '${' in path_text or path.suffix.lower() != ('.py' if kind == 'python' else '.java'):
        return None  # Environment-specific paths, packages and JARs stay external.
    try:
        if not path.is_file() or path.stat().st_size > _MAX_LINKED_SOURCE:
            return None
        if kind == 'python':
            import tokenize
            with tokenize.open(path) as stream:
                source = stream.read()
        else:
            source = path.read_text(encoding='utf-8-sig')
            if path.stem != str(cfg.get('className') or '').rsplit('.', 1)[-1] or any(
                    other != path and other.suffix.lower() in ('.java', '.class') for other in path.parent.iterdir()):
                return None  # May depend on the classes beside it.
    except (OSError, SyntaxError, UnicodeError):
        return None
    # "${" would be read as a mapping; __file__ needs the original location.
    return None if not source.strip() or '${' in source or '__file__' in source else source


def _link_invoke_sources(project: dict) -> dict:
    """Carry selected .py/.java files inside the archive instead of a path on the build machine."""
    tasks, changed = [], False
    for task in project.get('tasks', []):
        activities = []
        for activity in task.get('activities', []):
            source = _linked_source(activity)
            if source is not None:
                changed = True
                config = {**activity['config'], 'mode': 'Inline source', 'sourceCode': source, 'artifactPath': ''}
                if activity['type'] == 'python' and not config.get('moduleName'):
                    config['moduleName'] = Path(str(activity['config']['artifactPath']).strip()).stem
                activity = {**activity, 'config': config}
            activities.append(activity)
        tasks.append({**task, 'activities': activities})
    return {**project, 'tasks': tasks} if changed else project


def _invoke_imports(source: str, function: str) -> list[str]:
    """Third-party modules needed to load inline Python and enter its function.

    Imports guarded by try are optional by the author's own choice.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    found = set()

    def visit(body):
        for node in body:
            if isinstance(node, ast.Import):
                found.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                found.add(node.module.split('.')[0])
            elif isinstance(node, (ast.With, ast.ClassDef)) or (
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function):
                visit(node.body)
    visit(tree.body)
    return sorted(found - set(sys.stdlib_module_names) - {'application', '__main__'})


def validate_invoke_sources(project: dict) -> None:
    """Report broken inline Python at export instead of at the first message."""
    problems = []
    for task in project.get('tasks', []):
        for activity in task.get('activities', []):
            cfg = activity.get('config') or {}
            source = str(cfg.get('sourceCode') or '')
            if activity.get('type') != 'python' or not source or '${' in source or _invoke_uses_file(activity):
                continue
            try:
                compile(source, '<inline>', 'exec')
            except (SyntaxError, ValueError) as error:
                where = f' on line {error.lineno}' if getattr(error, 'lineno', None) else ''
                problems.append(f'{task.get("name") or task.get("id")} / {activity.get("name") or activity.get("id")}: '
                                f'inline Python has a syntax error{where}: {getattr(error, "msg", None) or error}')
    if problems:
        raise ValueError('The Python engine cannot export this project:\n' + '\n'.join(problems))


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


def _schema_index(assets):
    # Match runtime resolution for stable IDs and legacy filename selectors.
    index = {asset['id']: asset for asset in assets if asset.get('id')}
    for asset in assets:
        if asset.get('name'):
            index.setdefault(asset['name'], asset)
    return index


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
            if kind == 'basic' and operation in CONNECTIVITY_RESOURCE_TYPES:
                resource_types['resourceid'] = {CONNECTIVITY_RESOURCE_TYPES[operation]}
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
    known_schemas = _schema_index(project.get('schemas') or [])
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


def property_names(source) -> tuple[set[str], set[str]]:
    """The ``${...}`` expressions in a project part, and the property names it
    reads through ``getMinaProperty('name')`` in XPath and stylesheets."""
    expressions, named, pending = set(), set(), [source]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, (list, tuple)):
            pending.extend(value)
        elif isinstance(value, str):
            if '${' in value:
                expressions.update(re.findall(r'\$\{([^{}]+)\}', value))
            if 'getMinaProperty' in value:
                from html import unescape
                # A call inside another call has escaped quotes.
                text = unescape(value).replace(r'\"', '"').replace(r"\'", "'")
                named.update(match[2] for match in re.finditer(r""":getMinaProperty\s*\(\s*(['"])([^'"]+)\1\s*\)""", text))
    return expressions, named


def property_keys(expressions, named, keys) -> set[str]:
    """The declared properties behind those names, in every form the runtime
    accepts: ``${properties.key}``, ``${connections.key}`` and a path inside a
    JSON property such as ``${properties.limits.max}``."""
    found = {name for name in named if name in keys}
    for expression in expressions:
        if expression in keys:
            found.add(expression)
        if not expression.startswith('properties.'):
            continue
        name = expression.removeprefix('properties.')
        while name not in keys and max(name.rfind('.'), name.rfind('[')) > 0:
            name = name[:max(name.rfind('.'), name.rfind('['))]
        if name in keys:
            found.add(name)
    return found


def _profile_closure(project: dict, profiles: dict[str, list[dict]]) -> dict[str, list[dict]]:
    if __package__:
        from .retry_policy import outbound_activity
    else:
        from runpy import run_path
        outbound_activity = run_path(str(Path(__file__).with_name('retry_policy.py')))['outbound_activity']

    includes_outbound = any(outbound_activity(activity['type'], (activity.get('config') or {}).get('operation', ''))
                            for task in project.get('tasks') or [] for activity in task.get('activities') or [])
    referenced = {key: project.get(key) or [] for key in ('tasks', 'resources', 'schemas', 'custom_functions')}
    expressions, explicit_properties = property_names(referenced)
    result = {}
    for environment, values in profiles.items():
        by_key = {str(item.get('key') or ''): item for item in values}
        # Studio accepts both `${properties.connections.sap.host}` and the
        # concise `${connections.sap.host}` form.  Treat an expression as a
        # profile reference when it exactly matches a declared property key;
        # expressions such as `${input.id}` remain runtime expressions.
        required = property_keys(expressions, explicit_properties, by_key)
        if 'advanced.logPayload' in by_key:
            required.add('advanced.logPayload')
        if includes_outbound:
            required.update(key for key in by_key if key.startswith('advanced.retry'))
        pending = list(required)
        while pending:
            item = by_key.get(pending.pop())
            if not item: continue
            for alias in property_keys(*property_names(item.get('value')), by_key):
                if alias not in required: required.add(alias); pending.append(alias)
        result[environment] = [item for item in values if str(item.get('key') or '') in required]
    return result


def referenced_secret_keys(project: dict, keys: list[str]) -> list[str]:
    """The secret properties this application can read.

    A project often declares secrets that only its other tasks use. Asking for
    them would keep a complete deployment from passing its preflight. A key is
    dropped only when its name appears nowhere outside its own definition and
    nothing reads properties by a calculated name.
    """
    text = repr({key: value for key, value in project.items() if key != 'properties'})
    text += repr([item.get('value') for values in (project.get('properties') or {}).values() for item in values])
    computed = re.search(r"\$\{\s*properties\s*\}|\bproperties\s*\[|\bproperties\.(?:get|items|keys|values)\b|getMinaProperty\s*\(\s*(?:[^\s'\"\\&]|\\\\)", text)
    if computed:
        return list(keys)
    return [key for key in keys if key.startswith(('resources.', 'runtime.', 'advanced.')) or key in text]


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
        # Keep the previously supported form of a Starter Task
        # with a Start wrapper for a single downstream event activity.
        outgoing = [edge for edge in task.get('transitions', []) if edge['source'] == candidate['id']]
        if len(outgoing) == 1 and _edge_type(outgoing[0]) == 'success':
            candidate = activities.get(outgoing[0]['target'], candidate)
    return candidate if mode(candidate) in ('http', 'listener', 'schedule') else None


def _task_modules(tasks: list[dict]) -> dict[str, str]:
    """Module name per Task. The number keeps it unique; a long ID is cut, or Windows (260 characters
    for a whole path) and Linux (255 for a file name) cannot unpack the archive."""
    return {task['id']: f'task_{index}_{_identifier(str(task["id"]))[:64]}' for index, task in enumerate(tasks)}


def _identifier(value: str) -> str:
    result = re.sub(r'[^A-Za-z0-9_]', '_', value).strip('_') or 'task'
    return f'_{result}' if result[0].isdigit() else result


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


def raw_python_requirements(project: dict, *, mode: str = 'engine') -> tuple[list[dict], list[str]]:
    """Return optional runtime requirements actually used by the task closure."""
    activity_pairs = {(str(activity.get('type') or ''), str(activity.get('config', {}).get('operation') or ''))
                      for task in project.get('tasks', []) for activity in task.get('activities', [])}
    resources: dict[str, list[dict]] = {}
    for item in project.get('resources', []): resources.setdefault(str(item.get('type') or ''), []).append(item.get('config') or {})
    def needs_external(kind: str) -> bool:
        configured = resources.get(kind) or []
        # Only SAP recognizes "mock". Messaging adapters use exactly "memory".
        # Unknown or mixed profile settings must retain the live dependencies.
        def simulated(item):
            mode = item.get('mode')
            return str(mode).strip().lower() == 'mock' if kind == 'sap' else mode == 'memory'
        return not configured or not all(map(simulated, configured))
    checks: list[dict] = []
    def add(name: str, modules: list[str], install: str, *, any_module: bool = False, java: bool = False,
            executables: tuple[str, ...] = ()):
        if not any(item['name'] == name for item in checks):
            entry = {'name': name, 'modules': modules, 'install': install, 'any': any_module, 'java': java}
            if executables:
                entry['executables'] = list(executables)
            checks.append(entry)
    # Older callers may still pass a mode. All exports use the same engine.
    add('Compatibility engine', ['pydantic', 'httpx', 'lxml.etree'],
            'python -m pip install "pydantic>=2.12,<3" "httpx==0.28.1" "lxml>=6,<7"')
    if _has_variable_schemas(project):
        add('Variable schemas', ['lxml.etree', 'jsonschema', 'regex'], 'python -m pip install lxml jsonschema regex')

    def add_kafka():
        add('Kafka client', ['confluent_kafka'], 'python -m pip install "confluent-kafka>=2.6,<3"')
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
    if any(kind == 'basic' and operation in ('yaml_parse', 'yaml_render') for kind, operation in activity_pairs):
        add('YAML documents', ['yaml'], 'python -m pip install PyYAML')
    if any(kind == 'basic' and operation in ('protobuf_parse', 'protobuf_render') for kind, operation in activity_pairs):
        add('Protocol Buffers', ['google.protobuf'], 'python -m pip install "protobuf>=5,<8"')
    if ('basic', 'grpc_invoke') in activity_pairs:
        add('gRPC client', ['google.protobuf', 'grpc'], 'python -m pip install "protobuf>=5,<8" "grpcio>=1.66,<2"')
    if any(kind == 'basic' and operation in ('jwt_sign', 'jwt_verify') for kind, operation in activity_pairs):
        add('JWT activities', ['jwt', 'cryptography'], 'python -m pip install "PyJWT[crypto]>=2.15,<3" "cryptography>=50"')
    if any(kind == 'basic' and operation in ('encrypt_payload', 'decrypt_payload', 'sign_payload', 'verify_signature')
           for kind, operation in activity_pairs):
        add('Payload cryptography', ['cryptography'], 'python -m pip install "cryptography>=50"')
    if ('basic', 'validate_document') in activity_pairs:
        add('Document validation', ['jsonschema', 'regex', 'lxml.etree'], 'python -m pip install jsonschema regex lxml')
    if any(kind == 'basic' and operation.startswith('as2_') and operation != 'as2_lookup' for kind, operation in activity_pairs):
        add('AS2 CMS and transport', ['cryptography', 'asn1crypto', 'httpx'], 'python -m pip install "cryptography>=50" "asn1crypto>=1.5,<2" httpx')
    if any(kind == 'basic' and operation in ('ldap_search', 'ldap_modify') for kind, operation in activity_pairs):
        add('LDAP directory client', ['ldap3'], 'python -m pip install ldap3')
    if ('basic', 'graphql_invoke') in activity_pairs or ('basic', 'odata_query') in activity_pairs:
        add('HTTP transport', ['httpx'], 'python -m pip install httpx')
        add('HTTP contracts', ['jsonschema','yaml','regex','lxml.etree'], 'python -m pip install jsonschema PyYAML regex lxml')
    if any('postgresql' in setting_values(config.get('reconciliationBackend')) for config in resources.get('trading_partner', [])):
        add('AS2 shared reconciliation', ['psycopg'], 'python -m pip install "psycopg[binary]>=3.2"')
    if any(kind == 'basic' and operation.startswith('cdc_') for kind, operation in activity_pairs) or any(
        (activity.get('type') == 'basic' and 'postgresql' in setting_values(activity.get('config', {}).get('stateBackend')))
        or (activity.get('config', {}).get('deliveryRecovery') or {}).get('stateBackend') == 'postgresql'
        for task in project.get('tasks', []) for activity in task.get('activities', [])
    ):
        add('PostgreSQL state and change capture', ['psycopg'], 'python -m pip install "psycopg[binary]>=3.2"')
    if any(kind in {'xml','json'} for kind,_ in activity_pairs):add('Data schema validation',['jsonschema','regex'],'python -m pip install jsonschema regex')
    if any(kind=='xml' for kind,_ in activity_pairs):add('XML schema validation',['lxml.etree'],'python -m pip install lxml')
    if any(kind == 'avro' for kind, _ in activity_pairs) or _uses_kafka_avro(project):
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
        # http1_protocol imports h11 directly (uvicorn installs it).
        add('HTTP server', ['uvicorn', 'h11'], 'python -m pip install uvicorn')
    authentications = set().union(*(setting_values(c.get('authentication') or '') for c in http_configs))
    if 'jwt' in authentications or any( 'private_key_jwt' in setting_values(c.get('oauthClientAuthentication') or '') for c in http_configs):add('JWT authentication',['jwt','cryptography'],'python -m pip install "PyJWT[crypto]>=2.15,<3" "cryptography>=50"')
    if 'ldap' in authentications:add('LDAP authentication',['ldap3'],'python -m pip install ldap3')
    if 'ntlm' in authentications:add('NTLM authentication',['httpx_ntlm'],'python -m pip install httpx-ntlm')
    http_versions = set().union(*(setting_values(config.get('httpVersion')) for config in http_configs))
    if '2' in http_versions:
        add('HTTP/2', ['h2'], 'python -m pip install h2')
        if any(kind == 'http_listener' or (kind, op) in {('rest', 'receiver'), ('soap', 'service')} for kind, op in activity_pairs):
            add('HTTP/2 server', ['hypercorn'], 'python -m pip install hypercorn')
    if '3' in http_versions:
        add('HTTP/3 transport',['hypercorn','aioquic'],'python -m pip install hypercorn aioquic')
    if ('http', 'websocket_exchange') in activity_pairs:
        add('WebSocket client',['websockets'],'python -m pip install "websockets>=15,<18"')
    if any('redis' in setting_values(c.get('policyStore') or '') for c in http_configs):add('Distributed HTTP policies',['redis'],'python -m pip install redis')
    pattern_configs = [a.get('config') or {} for t in project.get('tasks', []) for a in t.get('activities', [])
                       if a.get('type') == 'basic' and str((a.get('config') or {}).get('operation') or '').startswith(('cache_', 'rate_limit', 'claim_check_'))]
    if any('redis' in setting_values(c.get(key) or '') for c in pattern_configs for key in ('cacheStore', 'rateLimitStore')):
        add('Distributed integration patterns', ['redis'], 'python -m pip install "redis>=5.2,<7"')
    if any('s3' in setting_values(c.get('claimStore') or '') for c in pattern_configs):
        add('AWS S3 and SQS', ['boto3'], 'python -m pip install "boto3>=1.36,<2"')
    if any('jks' in setting_values(c.get(key) or '') for c in http_configs for key in ('trustStoreType','identityStoreType')):add('JKS stores',[],'Provision Java keytool or convert JKS stores to PKCS12.',java=True)
    if any({'pkcs12','p12','pfx'} & setting_values(c.get(key) or '') for c in http_configs for key in ('trustStoreType','identityStoreType')):add('PKCS12 stores',['cryptography'],'python -m pip install cryptography')
    if 'pattern' in repr(project.get('schemas', [])) or 'pattern' in repr([a.get('config', {}) for t in project.get('tasks', []) for a in t.get('activities', [])]):
        add('Schema patterns', ['regex'], 'python -m pip install regex')
    if re.search(r'''\b(?:matches|replace|tokenize|split|regexExtract|regexExtractAll)(?:\s*\(|['"])''', repr(project.get('tasks', [])) + repr(project.get('custom_functions', [])), re.I):
        add('Bounded text patterns', ['regex'], 'python -m pip install regex')
    if any(kind == 'kafka' for kind, _ in activity_pairs) and needs_external('kafka'): add_kafka()
    if any(kind == 'pubsub' for kind, _ in activity_pairs) and needs_external('pubsub'):
        add('Google Pub/Sub client', ['google.cloud.pubsub_v1', 'google.oauth2'], 'python -m pip install google-cloud-pubsub google-auth')
    if any(kind == 'sftp' for kind, _ in activity_pairs): add('SFTP client', ['paramiko'], 'python -m pip install "paramiko>=5.1,<6" "PyNaCl>=1.6.2,<2" "cryptography>=50"')
    excel_configs = [activity.get('config') or {} for task in project.get('tasks', [])
                     for activity in task.get('activities', []) if activity.get('type') == 'excel']
    if excel_configs:
        excel_paths = set().union(*(setting_values(config.get('filePath') or config.get('path') or '') for config in excel_configs))
        if any(path.endswith('.xls') for path in excel_paths):
            add('Legacy Excel reader', ['xlrd'], 'python -m pip install xlrd')
        if not excel_paths or any(not path.endswith('.xls') for path in excel_paths):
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
        # A property may refer to another one. One this profile lacks says nothing about the driver.
        for _ in range(6):
            binding=re.fullmatch(r'\$\{(?:properties\.)?([^{}]+)\}',str(value))
            if not binding:break
            value=profile.get(binding[1])
        return str(value).lower() if value is not None else None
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
        add('Java vendor bridge', [], 'Provision Java, the MINA Java bridge classes (set MINA_JAVA_BRIDGE_HOME) and the '
            'licensed vendor JARs in the configured driver directory.', java=True)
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
            if kind == 'python' and not _invoke_uses_file(activity):
                for module in _invoke_imports(str(cfg.get('sourceCode') or ''), str(cfg.get('function') or '')):
                    add(f'Python Invoke import {module}', [module], f'python -m pip install {_IMPORT_PACKAGES.get(module, module)}')
            if _invoke_uses_file(activity):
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


def python_archive_requirements(project: dict, mode: str = 'engine') -> tuple[list[dict], list[str]]:
    project = _link_invoke_sources(_normalize_transform_project(project))
    resources, schemas = _project_artifact_closure(project)
    return raw_python_requirements({**project, 'resources': resources, 'schemas': schemas}, mode=mode)


def python_archive_resource_ids(project: dict) -> set[str]:
    resources, _ = _project_artifact_closure(_normalize_transform_project(project))
    return {resource['id'] for resource in resources}


def _setting_paths(value, path: str):
    """Every name that --set accepts in a connection setting (as connection_probe._paths)."""
    yield path
    for key, item in value.items() if isinstance(value, dict) else ():
        yield from _setting_paths(item, f'{path}.{key}')
    for index, item in enumerate(value) if isinstance(value, list) else ():
        yield from _setting_paths(item, f'{path}[{index}]')


def _requirements_module(checks, external_files, profiles, required_secrets=None, resources=()):
    # Preflight must run before optional libraries are installed. Store only
    # the profile values needed to check paths, rather than importing the app.
    # Required secrets are names only: their values are supplied at deployment.
    references = {name for path in external_files for name in re.findall(r'\$\{([^}]+)\}', path)}
    path_keys = references | {name.removeprefix('properties.') for name in references}
    path_properties = {
        name: {item['key']: item.get('value') for item in values
               if item.get('key') in path_keys and item.get('data_type') != 'password'}
        for name, values in profiles.items()
    }
    declared_keys = {name: tuple(sorted({item['key'] for item in values if item.get('key') in path_keys}))
                     for name, values in profiles.items()}
    typed_overrides = {
        name: {item['key']: item['data_type'] for item in values
               if item.get('data_type') in ('integer', 'long', 'number', 'boolean', 'json')}
        for name, values in profiles.items()
    }
    connection_names = {name for resource in resources for field, value in (resource.get('config') or {}).items()
                        for name in _setting_paths(value, f"resources.{resource['id']}.config.{field}")}
    setting_names = {name: tuple(sorted({item['key'] for item in values if item.get('key')} | connection_names))
                     for name, values in profiles.items()}
    return ('"""Generated deployment requirements for this application."""\n'
            f'CHECKS = {pformat(checks, width=100, sort_dicts=False)}\n'
            f'EXTERNAL_FILES = {pformat(external_files, width=100, sort_dicts=False)}\n'
            f'TYPED_OVERRIDES = {pformat(typed_overrides, width=100, sort_dicts=False)}\n'
            f'PATH_PROPERTIES = {pformat(path_properties, width=100, sort_dicts=False)}\n'
            f'PATH_PROPERTY_KEYS = {pformat(declared_keys, width=100, sort_dicts=False)}\n'
            f'SETTING_NAMES = {pformat(setting_names, width=100, sort_dicts=False)}\n'
            f'REQUIRED_SECRETS = {pformat({name: sorted((required_secrets or {}).get(name, [])) for name in profiles}, width=100, sort_dicts=False)}\n').encode('utf-8')


def validate_export_mappings(project: dict) -> None:
    """Apply the same literal/type rules to both Python archive builders."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('_export_mapper_validation', Path(__file__).with_name('mapper.py'))
    validator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validator)
    schemas = {key: asset.get('content') for key, asset in _schema_index(project.get('schemas', [])).items()}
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


ENGINE_CAPABILITY_MODULES = {
    'file': 'file_operations', 'ftp': 'transfer', 'sftp': 'transfer', 'excel': 'excel_activity',
    'script_transform': 'script_transform', 'sap': 'sap', 'snowflake': 'snowflake',
    'jdbc': 'jdbc', 'amqp': 'amqp', 'ems': 'java_bridge',
    'http': 'http_transport', 'rest': 'http_transport', 'soap': 'http_transport', 'http_listener': 'http_server',
    'http_response': 'http_messages',
    'jms': 'java_bridge', 'java': 'java_activity', 'pubsub': 'google_pubsub', 'basic': 'message_state',
    'kafka': 'kafka_payload', 'python': 'thread_stop',
}


def _uses_kafka_avro(project) -> bool:
    fields = ('keySerializer', 'valueSerializer', 'keyDeserializer', 'valueDeserializer')
    return any(str(value).strip().lower() == 'avro schema' or '${' in str(value)
               for task in project.get('tasks', []) for activity in task.get('activities', []) if activity.get('type') in ('kafka', 'sap')
               for value in ((activity.get('config') or {}).get(field) or '' for field in fields))


def _engine_lazy_imports(source: str, modules: set[str], package: str) -> str:
    return _engine_lazy_imports_cached(source, frozenset(modules), package)


@functools.lru_cache(maxsize=256)
def _relative_imports(source: str) -> tuple:
    """(level, module, text) for every relative import, parsed once per source."""
    return tuple((node.level, node.module, ast.unparse(node)) for node in ast.walk(ast.parse(source))
                 if isinstance(node, ast.ImportFrom) and node.level)


@functools.lru_cache(maxsize=16)
def _engine_lazy_imports_cached(source: str, modules: frozenset, package: str) -> str:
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

    schemas = _schema_index(project.get('schemas', []))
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
            selected = schemas.get(reference) if reference else None
            schema = selected.get('content') if selected else config.get('targetSchema') or config.get('targetSchemaText')
            if _linked_xsd(schema) or has_repeating_xml_compositor(schema):
                return True
    return False


def _uses_record_validation(project: dict) -> bool:
    """validateRecords anywhere in a mapping, condition or custom function (names ignore case, - and _)."""
    text = json.dumps(project, ensure_ascii=False, default=str).lower()
    return 'validaterecords' in re.sub(r'[-_\s]', '', text)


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
    # The runtime's write-precondition branch is HTTP-only. HTTP transport
    # still links its policy module transitively for every real HTTP client.
    optional = set(ENGINE_CAPABILITY_MODULES.values()) | {'http_policy', 'transform_engine', 'event_contracts', 'platform_connectors', 'trading_partner', 'file_batches', 'payload_codecs', 'watermark_state', 'control_totals', 'record_tools'}
    pending = {'runtime', 'models', 'mapper', 'time_utils'}
    optional.add('delivery_recovery')
    optional.update({'kafka_client', 'schema_registry'})
    if 'kafka' in kinds:
        pending.add('kafka_client')
        if _uses_kafka_avro(project):
            pending.add('schema_registry')
    # Message and WSDL handling belong to the HTTP family only.
    optional.update({'http_messages', 'soap_contract'})
    if kinds & {'http', 'http_listener', 'http_response', 'rest', 'soap'}:
        pending.add('http_messages')
    if 'soap' in kinds:
        pending.add('soap_contract')
    if any(a.get('config', {}).get('deliveryRecovery') for t in project.get('tasks', []) for a in t.get('activities', [])):
        pending.add('delivery_recovery')
    pending.update(module for kind, module in ENGINE_CAPABILITY_MODULES.items() if kind in kinds)
    if any(activity['type'] == 'file' and (activity.get('config', {}).get('operation') or '').startswith('read_batch_')
           for task in project.get('tasks', []) for activity in task.get('activities', [])):
        pending.add('file_batches')
    operations = {a.get('config', {}).get('operation') or '' for task in project.get('tasks', [])
                  for a in task.get('activities', []) if a['type'] == 'basic'}
    if operations & {'asyncapi_validate', 'cloudevent_encode', 'cloudevent_decode'}:
        pending.add('event_contracts')
    optional.update({'security_activities', 'data_quality'})
    if operations & {'jwt_sign', 'jwt_verify', 'encrypt_payload', 'decrypt_payload', 'sign_payload', 'verify_signature'}:
        pending.add('security_activities')
    if operations & {'data_mask', 'validate_document'}:
        pending.add('data_quality')
    if operations & {'compress_payload', 'decompress_payload', 'transcode_payload_text', 'pack_zip_payload', 'unpack_zip_payload'}:
        pending.add('payload_codecs')
    if operations & {'join_records', 'compare_records'}:
        pending.add('record_tools')
    if 'control_totals' in operations:
        pending.add('control_totals')
    if operations & {'watermark_read', 'watermark_save'}:
        pending.add('watermark_state')
    optional.update({'integration_patterns', 'integration_stores', 'mcp_server'})
    if operations & set(STORE_OPERATIONS):
        pending.add('integration_stores')
    if 'mcp_server' in operations:
        pending.add('mcp_server')
    if operations & {'cache_get', 'cache_put', 'cache_delete', 'rate_limit', 'claim_check_store',
                     'claim_check_retrieve', 'claim_check_delete', 'resequence'}:
        pending.add('integration_patterns')
    if any(operation.startswith(('s3_', 'sqs_', 'cdc_')) for operation in operations):
        pending.add('platform_connectors')
    if any(operation.startswith(('edi_', 'as2_')) for operation in operations):
        pending.add('trading_partner')
    optional.update(NEW_PROTOCOL_MODULES.values())
    pending.update(module for operation, module in NEW_PROTOCOL_MODULES.items() if operation in operations)
    optional.update(CONNECTIVITY_MODULES.values())
    pending.update(CONNECTIVITY_MODULES[operation] for operation in operations & CONNECTIVITY_MODULES.keys())
    optional.update({'integration_toolkit', 'odata_connector'})
    if operations & set(TOOLKIT_OPERATIONS):
        pending.add('integration_toolkit')
    if 'odata_query' in operations:
        pending.add('odata_connector')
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
        for level, imported, text in _relative_imports(source):
            if module == 'models' and imported == 'integration_libraries':
                continue  # Published applications already contain the resolved library assets.
            if level != 1 or not imported or '.' in imported:
                raise ValueError(f'Engine dependency needs a linker rule: {module}: {text}')
            if module == 'data_formats' and imported == 'xsd_openapi' and not xsd_projection:
                continue  # API docs link the projection independently.
            if module == 'data_formats' and imported == 'data_stream' and 'flat' not in kinds:
                continue  # Nested/streaming Data helpers are only used by Data activities.
            if module == 'data_formats' and imported == 'avro_activity' and 'avro' not in kinds:
                continue
            if module == 'mapping_shapes' and imported == 'data_quality' and not _uses_record_validation(project):
                continue  # Only the DataCompose validateRecords function needs the Validate Document rules.
            # Only runtime dispatch imports are capability-dependent.
            # Adapter dependencies (e.g. SAP/JDBC -> Java bridge) are mandatory.
            if module != 'runtime' or imported not in optional:
                pending.add(imported)
        if module == 'runtime':
            source = _engine_lazy_imports(source, optional, 'application.engine')
        files[filename] = source.encode('utf-8')
    return files


def _python_literal(value, indent: int) -> str:
    if isinstance(value, list) and value and all(isinstance(row, dict) for row in value):
        pad = ' ' * indent
        rows = [f'{pad}    {_python_literal(row, indent + 4)},' for row in value]
        return '[\n' + '\n'.join(rows) + f'\n{pad}]'
    # Python normalizes Unicode identifiers. Keep arbitrary business keys literal.
    if isinstance(value, dict) and all(isinstance(key, str) and key.isascii() and key.isidentifier()
                                       and not keyword.iskeyword(key) and key != '__debug__' for key in value):
        if not value:
            return 'dict()'
        pad = ' ' * indent
        parts = [f'{pad}    {key}={_python_literal(item, indent + 4)},' for key, item in value.items()]
        return 'dict(\n' + '\n'.join(parts) + f'\n{pad})'
    rendered = pformat(value, width=max(40, 100 - indent), sort_dicts=False)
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


def _mapper_schema_config(config, schemas, activity_name, index=None):
    if index is None:
        index = _schema_index(schemas)
    if config.get('targetSchemaId'):
        schema_id = config['targetSchemaId']
        selected = index.get(schema_id)
        if not selected: raise ValueError(f'{activity_name}: selected DataCompose target schema was not found')
        config.update(targetSchema={}, targetSchemaText=_selected_asset_schema(selected['content'],config.get('targetSchemaText')),
                      xmlTargetSchemaPath=selected.get('source_path') or selected['name'])
    if config.get('generatedXmlBinding') and config.get('sourceSchemaId'):
        source = index.get(config['sourceSchemaId'])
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
    index = _schema_index(schemas)
    for task in project.get('tasks', []):
        for activity in task.get('activities', []):
            if activity.get('type') not in ('mapper', 'transform', 'ai_transform'): continue
            config = {key:value for key,value in _runtime_activity_config(activity).items() if key not in {'templateHistory','contractBaseline','lastTestOutput','sampleInput'}}
            config['customFunctions'] = list({item['name']: item for item in [*config.get('customFunctions', []), *project.get('custom_functions', [])]}.values())
            _mapper_schema_config(config, schemas, activity.get('name'), index)
            assets[f"{task['id']}/{activity['id']}"] = config
    if not assets: return {}
    root = Path(__file__).parent
    files = {f'{package.replace(".", "/")}/transformation.py': (root / 'transformation.py').read_bytes()}
    if any('expectedXml' in case for config in assets.values() for case in config.get('testCases') or [] if isinstance(case, dict)):
        files[f'{package.replace(".", "/")}/ai_output_check.py'] = (root / 'ai_output_check.py').read_bytes()
    prefix = f'from {package}.transformation import run_cases, execute_batches\nASSETS = {assets!r}\n'
    if project.get('lookup_tables'):
        prefix += """from application.project import build_project
from application.engine.runtime import WorkflowRuntime
_project = build_project()
for _task in _project.tasks:
    _tables = WorkflowRuntime.lookup_scope({'project': _project, '_process': _task})
    for _step in _task.activities:
        _cfg = ASSETS.get(f'{_task.id}/{_step.id}')
        if _cfg is not None:
            _cfg['lookupTables'] = {**_tables, **(_cfg.get('lookupTables') or {})}
"""
    files['run_tests.py'] = (prefix + """import json, sys
sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
results = {name: run_cases(config) for name, config in ASSETS.items() if config.get('testCases')}
print(json.dumps(results, ensure_ascii=False, indent=2))
raise SystemExit(0 if results and all(result['passed'] for result in results.values()) else 1)
""").encode()
    files['transform_jsonl.py'] = (prefix + f"from {package}.json_exact import dumps_exact, loads_exact\n" + """import argparse, sys
parser = argparse.ArgumentParser(description='Stream JSON Lines through a saved DataCompose without running connectors')
parser.add_argument('--activity', required=True, choices=sorted(ASSETS))
parser.add_argument('--batch-size', type=int, default=100)
arguments = parser.parse_args()
# JSON Lines are UTF-8, whatever code page the console has.
sys.stdin.reconfigure(encoding='utf-8-sig')
sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
sys.stderr.reconfigure(encoding='utf-8', errors='backslashreplace')
def records():
    while True:
        line = sys.stdin.readline(1024 * 1024 + 1)
        if not line: return
        if len(line.encode()) > 1024 * 1024: raise ValueError('JSONL record exceeds 1 MB')
        if line.strip(): yield loads_exact(line)
try:
    for batch in execute_batches(records(), ASSETS[arguments.activity], arguments.batch_size):
        for result in batch:
            if not result['valid']: raise ValueError('; '.join(result['validationErrors']))
            print(dumps_exact(result['output'], ensure_ascii=False), flush=True)
except Exception as error:
    print(str(error), file=sys.stderr)
    raise SystemExit(1)
""").encode()
    return files

_ENGINE_ROUTES = b'''"""Construct typed routes. The engine evaluates conditions and dispatches activities."""
from ..engine.models import Activity, Transition


def success(source: Activity, target: Activity, **fields) -> Transition:
    return Transition(source=source.id, target=target.id, type="success", **fields)


def when(source: Activity, target: Activity, **fields) -> Transition:
    return Transition(source=source.id, target=target.id, type="success_condition", **fields)


def otherwise(source: Activity, target: Activity, **fields) -> Transition:
    return Transition(source=source.id, target=target.id, type="success_no_match", **fields)


def on_error(source: Activity, target: Activity, **fields) -> Transition:
    return Transition(source=source.id, target=target.id, type="error", **fields)
'''


def _engine_names(items, prefix):
    """Stable Python bindings even when display names collide after sanitization."""
    names, used, counts = {}, set(), {}
    for item in items:
        if item['id'] in names:
            raise ValueError(f"Duplicate identifier {item['id']!r} in Python export")
        label = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', str(item.get('name') or item['id']))
        stem = prefix + _identifier(label).lower()[:64]
        number = counts.get(stem, 0) + 1
        candidate = stem if number == 1 else f'{stem}_{number}'
        while candidate in used:
            number += 1
            candidate = f'{stem}_{number}'
        used.add(candidate)
        counts[stem] = number
        names[item['id']] = candidate
    return names


def _engine_route(edge, steps):
    route = {'success': 'success', 'success_condition': 'when',
             'success_no_match': 'otherwise', 'error': 'on_error'}.get(_edge_type(edge))
    if not route or edge['source'] not in steps or edge['target'] not in steps:
        raise ValueError(f"Cannot export invalid transition {edge.get('id')!r}")
    args = [steps[edge['source']], steps[edge['target']]]
    for key in ('condition', 'id', 'label', 'color', 'bw_xpath'):
        if key in edge and (key == 'id' or edge[key] != (None if key == 'bw_xpath' else '')):
            args.append(f"{key}={_python_literal(edge[key], 12)}")
    line = f"{route}({', '.join(args)})"
    if len(line) <= 94 and '\n' not in line:
        return line
    return route + '(\n            ' + ',\n            '.join(args) + ',\n        )'


def _engine_task_source(task, modules):
    steps = _engine_names(task['activities'], 'step_')
    groups = _engine_names(task.get('groups', []), 'group_')
    lines = [repr(f"{task.get('kind', 'task')}: {task['name']}"), 'import os', '',
             'from application.engine.models import Activity, GroupDefinition, TaskDefinition',
             'from . import success, when, otherwise, on_error', '', '',
             'def build_task() -> TaskDefinition:',
             '    """Build fresh steps and routes. The engine follows the routes in declared order."""']
    factories = []
    for item in task['activities']:
        name = steps[item['id']]
        config = _runtime_activity_config(item)
        call = f'    {name} = make_{name}()'
        if item['type'] == 'call_task' and not config.get('dynamicTaskId'):
            module = modules.get(str(config.get('taskId')))
            if module:
                call += f'  # Calls {module}.py'
        lines.append(call)
        constructor = _python_call('Activity', {**item, 'config': config}, ('id', 'type', 'name', 'config'), 4)
        factories.extend(['', '', f'def make_{name}() -> Activity:', '    return ' + constructor])
    lines.extend(['', '    routes = ['])
    edges = task.get('transitions') or []
    route_ids = {edge.get('id') for edge in edges}
    for index, edge in enumerate(edges):
        if not edge.get('id'):
            route_id = f'route_{index}'
            while route_id in route_ids:
                route_id += '_'
            route_ids.add(route_id)
            edge = {**edge, 'id': route_id}
        lines.append('        ' + _engine_route(edge, steps) + ',')
    lines.append('    ]')
    if groups:
        lines.append('')
        for key, name in groups.items():
            lines.append(f'    id_{name} = {key!r}')
        by_id = {group['id']: group for group in task['groups']}
        for group in task['groups']:
            name = groups[group['id']]
            # Older designers also stored nested group IDs in the member list.
            # Parent links already include their descendants in the runtime.
            children = {g['id'] for g in task['groups'] if g.get('parent_group_id') == group['id']}
            keys = [key for key in group.get('member_activity_ids', []) if key not in children]
            if not keys and not children:
                raise ValueError(f"{task['name']}: loop is empty ({group['id']})")
            if any(key not in steps for key in keys):
                raise ValueError(f"{task['name']}: unknown activity in loop {group['id']}")
            members = ', '.join(steps[key] + '.id' for key in keys)
            parent = group.get('parent_group_id')
            ancestor, seen = parent, {group['id']}
            while ancestor:
                if ancestor not in by_id or ancestor in seen:
                    raise ValueError(f"{task['name']}: invalid loop parent {ancestor}")
                seen.add(ancestor)
                outer = by_id[ancestor]
                resource = (group.get('config') or {}).get('resourceId')
                if (resource and group['type'] == outer['type'] == 'transaction_jdbc'
                        and resource == (outer.get('config') or {}).get('resourceId')):
                    raise ValueError('nested JDBC transactions cannot reuse the same connection')
                ancestor = outer.get('parent_group_id')
            parent_ref = 'id_' + groups[parent] if parent in groups else repr(parent)
            lines.extend([f'    {name} = GroupDefinition(', f'        id=id_{name},',
                          f"        type={group['type']!r}, name={group.get('name') or group['id']!r},",
                          f'        member_activity_ids=[{members}],', f'        parent_group_id={parent_ref},',
                          f"        config={_python_literal(group.get('config', {}), 8)},", '    )'])
    lines.extend(['', '    return TaskDefinition('])
    for field in ('id', 'name', 'kind', 'package_path'):
        if field in task:
            lines.append(f'        {field}={task[field]!r},')
    lines.extend(['        activities=[', *[f'            {step},' for step in steps.values()],
                  '        ],', '        transitions=routes,', f"        groups=[{', '.join(groups.values())}],"])
    for field in ('description', 'input_schema', 'output_schema', 'library_origin', 'task_variables', 'tracked_fields'):
        if field in task:
            lines.append(f'        {field}={_python_literal(task[field], 8)},')
    lines.append('    )')
    return '\n'.join(lines + factories) + '\n\n\n'


def engine_python_files(project: dict, profiles: dict[str, list[dict]],
                        required_secrets: dict[str, list[str]] | None = None) -> dict[str, bytes]:
    """Compile every persisted activity/group to Python model constructors.

    The bundled engine is the exact Python execution implementation used by
    Studio, including its SAP JCo and EMS/JMS bridges. Vendor runtimes/JARs
    remain external licensed dependencies of the target data plane.
    ``required_secrets`` names, per environment, the secret values removed
    from the archive; preflight reports those not supplied at deployment.
    """
    project = dict(_link_invoke_sources(_normalize_transform_project(project)))
    project_files = project.pop('files', None) or []
    project.pop('file_folders', None)
    if project.get('lookup_tables'):
        project['lookup_tables'] = {name: {env: entries for env, entries in layers.items()
                                           if env == '*' or env in (profiles or {'local': []})}
                                    for name, layers in project['lookup_tables'].items()}
    validate_export_support(project)
    validate_invoke_sources(project)
    validate_export_mappings(project)
    source_root = Path(__file__).parent
    support = source_root / 'raw_python_support'
    files: dict[str, bytes] = {
        'application/__init__.py': (support / '__init__.py').read_bytes(),
        'application/diagnostics.py': (support / 'diagnostics.py').read_bytes(),
        'application/command_line.py': (support / 'command_line.py').read_bytes(),
        'application/deployment_values.py': (support / 'deployment_values.py').read_bytes(),
        'application/qualification.py': (support / 'qualification.py').read_bytes(),
        'application/runtime_ops.py': (support / 'runtime_ops.py').read_bytes(),
        'application/batch_file.py': (support / 'batch_file.py').read_bytes(),
        'application/connection_probe.py': (support / 'connection_probe.py').read_bytes(),
        'application/health_port.py': (support / 'health_port.py').read_bytes(),
        'application/runtime_heartbeat.py': (source_root / 'runtime_heartbeat.py').read_bytes(),
        'application/live_starters.py': (source_root / 'live_starters.py').read_bytes(),
        'application/main.py': _engine_lazy_imports(
            (support / 'engine_main.py').read_text(encoding='utf-8'),
            {'engine.sap'}, 'application').encode('utf-8'),
        'application/tasks/__init__.py': _ENGINE_ROUTES,
        'application/engine/__init__.py': b'"""Bundled Python execution engine."""\n',
    }
    files.update(_engine_module_files(project, source_root))
    task_imports: list[str] = []
    task_calls: list[str] = []
    builders = _engine_names(project['tasks'], 'build_task_')
    modules = _task_modules(project['tasks'])
    for task in project['tasks']:
        module = modules[task['id']]
        builder = builders[task['id']]
        task_imports.append(f'from .tasks.{module} import build_task as {builder}')
        task_calls.append(f'{builder}()')
        files[f'application/tasks/{module}.py'] = (
            _engine_task_source(task, modules) +
            '_MISSING_INPUT = object()\n\n'
            'async def run(initial=_MISSING_INPUT, *, resources=None, properties=None, project=None):\n'
            '    """Run this task directly from a notebook or Python caller."""\n'
            '    from application.main import DEFAULT_ENVIRONMENT, RUNTIME, prepare\n'
            '    if project is None:\n'
            '        project = prepare(os.environ.get("MINA_ENVIRONMENT") or DEFAULT_ENVIRONMENT)\n'
            '    if resources is None:\n'
            '        resources = {r.id: r for r in project.resources}\n'
            '    if properties is None:\n'
            '        properties = {p.key: p.value for p in project.properties.get(project.active_environment, [])}\n'
            '    return await RUNTIME.run(build_task(), {} if initial is _MISSING_INPUT else initial, resources, properties, project=project)\n'
        ).encode('utf-8')
    project_fields = {key: value for key, value in project.items()
                      if key not in {'tasks', 'resources', 'schemas', 'properties', 'custom_functions', 'process'}}
    default_environment = next(iter(profiles), 'local')
    project_fields['active_environment'] = default_environment
    # The version is ${context.applicationVersion} and part of every log entry's identity. The other packaging choices stay in Studio.
    version = str((project.get('packaging') or {}).get('version') or '')
    project_fields['packaging'] = {'version': version}
    event_ids = {task['id']: event['id'] for task in project['tasks']
                 if (event := _starter_event(task)) is not None}
    resources = ',\n        '.join(_python_call('SharedResource', value, ('id', 'type', 'name', 'config')) for value in project.get('resources', []))
    schemas = ',\n        '.join(_python_call('SchemaAsset', value, ('id', 'name', 'content', 'source_path', 'sample') if value.get('sample') else
                                         ('id', 'name', 'content', 'source_path')) for value in project.get('schemas', []))
    functions = ',\n        '.join(_python_call('CustomFunction', value, ('id', 'name', 'parameters', 'expression', 'description')) for value in project.get('custom_functions', []))
    profile_lines = ',\n        '.join(
        f'{name!r}: [{", ".join(_python_call("EnvironmentProperty", value, ("key", "value", "data_type")) for value in values)}]'
        for name, values in profiles.items())
    file_support = file_models = ''
    if project_files:
        # The files stay ordinary files in the archive. They are read from the package, which also works in a zipped application.
        rows = []
        files['project_files/__init__.py'] = b'"""Files of the project (Resources > Files)."""\n'
        for number, item in enumerate(project_files, 1):
            path = f"{number:04d}{Path(item['name']).suffix if re.fullmatch(r'[.][A-Za-z0-9]{1,12}', Path(item['name']).suffix) else ''}"
            files[f'project_files/{path}'] = base64.b64decode(item['content'])
            rows.append(f"ProjectFile(folder={item['folder']!r}, name={item['name']!r}, content=_project_file({path!r})"
                        + (f", library_origin={item['library_origin']!r})" if item.get('library_origin') else ')'))
        file_support = ('from base64 import b64encode\nfrom functools import lru_cache\nfrom pkgutil import get_data\n'
                        'from .engine.models import ProjectFile\n\n\n@lru_cache(maxsize=None)\ndef _project_file(path):\n'
                        "    return b64encode(get_data('project_files', path)).decode('ascii')\n\n")
        file_models = '        files=[' + ',\n            '.join(rows) + '],\n'
    project_header = _python_call('Project', project_fields, ('id', 'name', 'description', 'packaging', 'active_environment', 'active_task_id', 'shared_variables', 'lookup_tables'), 4).rsplit('\n', 1)[0] + '\n'
    files['application/project.py'] = (
        '"""Typed Python application assembly; no Mina descriptor is loaded."""\n'
        'from .engine.models import CustomFunction, EnvironmentProperty, Project, SchemaAsset, SharedResource\n'
        + '\n'.join(task_imports) + '\n\n' + file_support +
        f'DEFAULT_ENVIRONMENT = {default_environment!r}\n'
        f'EVENT_IDS = {event_ids!r}\n'
        f'PACKAGED_ENVIRONMENTS = {tuple(profiles) or (default_environment,)!r}\n\n'
        'def build_project() -> Project:\n'
        f'    return {project_header}'
        f'        resources=[{resources}],\n'
        f'        schemas=[{schemas}],\n'
        + file_models +
        f'        custom_functions=[{functions}],\n'
        f'        properties={{ {profile_lines} }},\n'
        '        tasks=[\n            ' + ',\n            '.join(task_calls) + ',\n        ],\n    )\n'
    ).encode('utf-8')
    files['application/capabilities.py'] = (
        f'CAPABILITIES = {tuple(sorted(_project_capabilities(project)))!r}\n'
    ).encode('utf-8')
    files['application/registry.py'] = (
        '"""Inspect tasks or call TASKS[task_id](payload) from an async host."""\n'
        'from functools import partial\n'
        'from .main import run_task\n'
        'from .project import build_project, EVENT_IDS\n\n'
        '_tasks = build_project().tasks\n'
        'TASKS = {t.id: partial(run_task, t.id, raw_output=True) for t in _tasks}\n'
        'TASK_DETAILS = {t.id: (t.name, t.package_path, t.kind, t.library_origin) for t in _tasks}\n'
        'STARTERS = [t.id for t in _tasks if t.kind == "starter"]\n'
        'EVENT_STARTERS = {t.id: (e.id, e.type, e.config, e.name) for t in _tasks if t.kind == "starter"\n'
        '                  for e in t.activities if e.id == EVENT_IDS.get(t.id)}\n'
        'del _tasks\n'
    ).encode('utf-8')
    files['application/config.py'] = (
        '"""Inspect packaged profiles and resolve typed deployment overrides."""\n'
        'from .diagnostics import deployment_overrides\n'
        'from .main import prepare\n'
        'from .project import DEFAULT_ENVIRONMENT, PACKAGED_ENVIRONMENTS, build_project\n\n'
        '_project = build_project()\n'
        'PROFILES = {name: _project.properties[name] for name in PACKAGED_ENVIRONMENTS}\n'
        'RESOURCES = {item.id: item for item in _project.resources}\n'
        'del _project\n\n'
        'def environment(name=None):\n'
        '    project = prepare(name)\n'
        '    return ({p.key: p.value for p in project.properties[project.active_environment]},\n'
        '            {item.id: item for item in project.resources})\n'
    ).encode('utf-8')
    files.update(_transformation_tools(project, 'application.engine'))
    checks, external_files = python_archive_requirements(project, 'engine')
    files['application/requirements.py'] = _requirements_module(checks, external_files, profiles, required_secrets,
                                                                  project.get('resources') or [])
    return _finish_python_archive(files, project, 'Engine', checks, external_files)


# Existing Python callers use the same implementation as Studio and CI.
raw_python_files = engine_python_files
