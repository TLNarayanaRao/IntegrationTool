"""Model Context Protocol (MCP) endpoint: Sub Tasks offered to AI agents as tools.

``mcp_server`` answers one request of the MCP Streamable HTTP transport. Place
it between an HTTP Listener (``POST /mcp``) and HTTP Response, and list the Sub
Tasks to offer. Only listed Sub Tasks can be called. The endpoint is stateless:
every request is answered with one JSON document, without a server-sent stream.

The listener's authentication, rate limits and TLS protect the endpoint. As the
specification asks, a browser ``Origin`` that is not listed is refused, so a web
page cannot reach a server on a private network through its visitor's browser.
"""
from __future__ import annotations

import json
import re

from .faults import MinaFault, RuntimeFault
from .json_exact import dumps_exact, loads_exact
from .text_safety import decode_received

PROTOCOL_VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
MAX_TOOLS = 200
MAX_BATCH = 50
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602


class McpFault(RuntimeFault):
    def __init__(self, message):
        super().__init__(message, fault_type='MCP_CONFIGURATION')


def _contract(project, task):
    """The Start interface as JSON Schema. XSD and undefined interfaces accept any object."""
    start = next((activity for activity in task.activities if activity.type == 'start'), None)
    config = start.config if start else {}
    text = config.get('interfaceSchemaText') or task.input_schema
    if config.get('interfaceSchemaId'):
        from .models import find_schema
        asset = find_schema(project.schemas, config['interfaceSchemaId'])
        text = asset.content if asset else text
    if isinstance(text, str):
        try:
            text = json.loads(text)
        except ValueError:
            text = None
    if isinstance(text, dict) and (text.get('type') == 'object' or isinstance(text.get('properties'), dict)
                                   or any(text.get(key) for key in ('$ref', 'allOf', 'anyOf', 'oneOf'))):
        return {**text, 'type': 'object'}
    return {'type': 'object'}


def tools(project, value, caller_id=None):
    from .models import find_subtask, mcp_tool_lines
    result = {}
    for reference, name, description in mcp_tool_lines(value):
        task = find_subtask(project.tasks, reference, caller_id=caller_id)
        if task is None:
            raise McpFault(f'MCP tool Sub Task {reference!r} was not found')
        name = re.sub(r'[^A-Za-z0-9_.-]+', '_', name or task.name).strip('_')[:128]
        if not name:
            raise McpFault(f'Give the MCP tool for {task.name} a name of letters, digits, _ or -')
        if name in result:
            raise McpFault(f'Two MCP tools are named {name}')
        result[name] = task, description
    if not result or len(result) > MAX_TOOLS:
        raise McpFault(f'List 1 to {MAX_TOOLS} Sub Tasks to offer as MCP tools')
    return result


def _header(headers, name):
    items = headers.items() if isinstance(headers, dict) else ()
    value = next((value for key, value in items if str(key).lower() == name), None)
    return str(value[0] if isinstance(value, list) and value else value or '').strip()


def _output(status, body=None, *, method=None, tool=None, error=False):
    return {'statusCode': status, 'contentType': 'application/json', 'body': body, 'method': method, 'toolName': tool, 'isError': error}


def _problem(identity, code, message, *, status=200, method=None, tool=None):
    return _output(status, {'jsonrpc': '2.0', 'id': identity, 'error': {'code': code, 'message': message}}, method=method, tool=tool, error=True)


async def execute(cfg, last, project, caller_id, call):
    """``call(task, arguments)`` runs one Sub Task and returns its output."""
    request = cfg.get('request') if cfg.get('request') is not None else last
    request = request if isinstance(request, dict) else {'body': request}
    headers = request.get('headers')
    offered = tools(project, cfg.get('mcpTools'), caller_id)
    origin = _header(headers, 'origin')
    allowed = {value.strip().rstrip('/').lower() for value in re.split(r'[\s,]+', str(cfg.get('allowedOrigins') or '')) if value.strip()}
    if origin and origin.rstrip('/').lower() not in allowed:
        return _problem(None, INVALID_REQUEST, 'This origin may not use the MCP endpoint', status=403)
    received = 'body' in request or 'jsonrpc' not in request  # otherwise the message itself was mapped
    if received and str(request.get('method') or 'POST').upper() != 'POST':
        return _problem(None, INVALID_REQUEST, 'This MCP endpoint accepts POST only', status=405)
    version = _header(headers, 'mcp-protocol-version')
    if version and version not in PROTOCOL_VERSIONS:
        return _problem(None, INVALID_REQUEST, f'Unsupported MCP protocol version {version[:40]}', status=400)
    message = request.get('body') if received else request
    if isinstance(message, (bytes, bytearray)):
        message = decode_received(message)
    if isinstance(message, str):
        try:
            message = loads_exact(message)
        except ValueError:
            return _problem(None, PARSE_ERROR, 'The request body is not valid JSON', status=400)
    if not isinstance(message, list):
        return await _answer(cfg, project, offered, message, call)
    # Revisions up to 2025-03-26 allow several messages in one request.
    if version in PROTOCOL_VERSIONS[:2] or not 1 <= len(message) <= MAX_BATCH:
        return _problem(None, INVALID_REQUEST, f'Send one JSON-RPC request, or 1 to {MAX_BATCH} for protocol 2025-03-26 and older', status=400)
    answers = [await _answer(cfg, project, offered, item, call) for item in message]
    bodies = [item['body'] for item in answers if item['body'] is not None]
    return _output(200 if bodies else 202, bodies or None, method='batch', tool=next((item['toolName'] for item in answers if item['toolName']), None),
                   error=any(item['isError'] for item in answers))


async def _answer(cfg, project, offered, message, call):
    if not isinstance(message, dict) or message.get('jsonrpc') != '2.0' or not isinstance(message.get('method'), str):
        return _problem(None, INVALID_REQUEST, 'Send one JSON-RPC 2.0 request', status=400)
    method, identity = message['method'], message.get('id')
    params = message.get('params') if message.get('params') is not None else {}
    if 'id' not in message:
        return _output(202, method=method)  # a notification has no answer
    if isinstance(identity, bool) or not isinstance(identity, (str, int)):
        return _problem(None, INVALID_REQUEST, 'The request id must be text or a whole number', status=400, method=method)
    if not isinstance(params, dict):
        return _problem(identity, INVALID_PARAMS, 'params must be an object', method=method)

    def answer(result, **extra):
        return _output(200, {'jsonrpc': '2.0', 'id': identity, 'result': result}, method=method, **extra)

    if method == 'initialize':
        wanted = params.get('protocolVersion')
        result = {'protocolVersion': wanted if wanted in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0], 'capabilities': {'tools': {}},
                  'serverInfo': {'name': str(cfg.get('serverName') or getattr(project, 'name', '') or 'MINA'), 'version': str(cfg.get('serverVersion') or '1.0.0')}}
        if cfg.get('instructions'):
            result['instructions'] = str(cfg['instructions'])
        return answer(result)
    if method == 'ping':
        return answer({})
    if method == 'tools/list':
        return answer({'tools': [{'name': name, 'description': description or f'Runs {task.name}', 'inputSchema': _contract(project, task)}
                                 for name, (task, description) in offered.items()]})
    if method != 'tools/call':
        return _problem(identity, METHOD_NOT_FOUND, f'Method {method[:80]} is not supported', method=method)
    name = params.get('name')
    if not isinstance(name, str) or name not in offered:
        return _problem(identity, INVALID_PARAMS, 'Unknown tool', method=method)
    arguments = params.get('arguments') if params.get('arguments') is not None else {}
    if not isinstance(arguments, dict):
        return _problem(identity, INVALID_PARAMS, 'arguments must be an object', method=method, tool=name)
    task = offered[name][0]
    from .schema_validation import schema_errors
    errors = schema_errors(arguments, _contract(project, task))
    if errors:  # told to the model, so it can correct its call
        return answer({'content': [{'type': 'text', 'text': 'Invalid arguments: ' + '; '.join(str(error) for error in errors[:10])}],
                       'isError': True}, tool=name, error=True)
    try:
        output = await call(task, arguments)
    except (MinaFault, RuntimeFault) as error:
        text = str(error) if str(cfg.get('includeErrorDetails') or '').lower() == 'true' else 'The tool failed. The application log has the details.'
        return answer({'content': [{'type': 'text', 'text': text}], 'isError': True}, tool=name, error=True)
    text = output if isinstance(output, str) else dumps_exact(output, ensure_ascii=False, default=str)
    result = {'content': [{'type': 'text', 'text': text}], 'isError': False}
    if isinstance(output, dict):
        result['structuredContent'] = loads_exact(text)
    return answer(result, tool=name)
