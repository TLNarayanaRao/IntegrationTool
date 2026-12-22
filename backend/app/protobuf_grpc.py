"""Protocol Buffers parse/render and gRPC calls driven by a descriptor set.

MINA does not compile ``.proto`` files. Users supply a FileDescriptorSet, made
once with ``protoc --include_imports --descriptor_set_out=api.desc api.proto``
(or exported by most build tools), either as a file path or base64 text. Message
types and services are then resolved at run time, so a flow needs no generated
code. Google's well-known types (Timestamp, Struct, Any, wrappers ...) resolve
even when the set omits them.

Operations:
  protobuf_parse   binary message (base64 text or bytes) -> JSON-style object
  protobuf_render  object -> binary message (base64)
  grpc_invoke      unary or server-streaming call; returns the response object(s)
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import threading
from collections import OrderedDict
from pathlib import Path

from .faults import RuntimeFault

OPERATIONS = frozenset({'protobuf_parse', 'protobuf_render', 'grpc_invoke'})
MAX_MESSAGE_BYTES = 64 * 1024 * 1024
MAX_DESCRIPTOR_BYTES = 32 * 1024 * 1024
MAX_STREAM_MESSAGES = 100000
_CACHE_LIMIT = 32
_cache: OrderedDict[str, object] = OrderedDict()
_cache_lock = threading.Lock()


class ProtobufFault(RuntimeFault):
    def __init__(self, message, *, fault_type='PROTOBUF_CONFIGURATION', details=None, cause=None):
        super().__init__(message, fault_type=fault_type, code=fault_type, details=details, cause=cause)


def execute(operation: str, cfg: dict, payload=None):
    cfg = cfg or {}
    if operation == 'protobuf_parse':
        return parse(cfg, payload)
    if operation == 'protobuf_render':
        return render(cfg, payload)
    if operation == 'grpc_invoke':
        return invoke(cfg, payload)
    raise ProtobufFault(f'Unsupported Protocol Buffers operation {operation!r}')


# ------------------------------------------------------------- descriptors

def _libraries():
    try:
        from google.protobuf import descriptor_pb2, descriptor_pool, json_format, message_factory
        # Register the well-known types in the default pool so sets built
        # without --include_imports can still use Timestamp, Struct, Any ...
        from google.protobuf import (any_pb2, api_pb2, duration_pb2, empty_pb2, field_mask_pb2,  # noqa: F401
                                     source_context_pb2, struct_pb2, timestamp_pb2, type_pb2, wrappers_pb2)
    except ImportError as exc:  # pragma: no cover - Studio bundles protobuf
        raise ProtobufFault('Protocol Buffers needs the protobuf package: python -m pip install "protobuf>=5,<8"',
                            cause=exc) from None
    return descriptor_pb2, descriptor_pool, json_format, message_factory


def _descriptor_bytes(cfg: dict) -> bytes:
    path = str(cfg.get('descriptorSetFile') or '').strip()
    inline = cfg.get('descriptorSet')
    if path:
        try:
            file = Path(path)
            if file.stat().st_size > MAX_DESCRIPTOR_BYTES:
                raise ProtobufFault(f'Descriptor set {path} is larger than {MAX_DESCRIPTOR_BYTES // 1048576} MB')
            return file.read_bytes()
        except OSError as exc:
            raise ProtobufFault(f'Cannot read descriptor set {path}: {exc.strerror or exc}', cause=exc) from None
    if isinstance(inline, (bytes, bytearray)):
        return bytes(inline)
    if isinstance(inline, str) and inline.strip():
        try:
            return base64.b64decode(''.join(inline.split()), validate=True)
        except (binascii.Error, ValueError):
            raise ProtobufFault('Descriptor set must be base64 text of a FileDescriptorSet '
                                '(protoc --include_imports --descriptor_set_out=FILE)') from None
    raise ProtobufFault('Set a descriptor set file or base64 descriptor set '
                        '(make one with protoc --include_imports --descriptor_set_out=api.desc api.proto)')


def _pool(cfg: dict):
    descriptor_pb2, descriptor_pool, _, _ = _libraries()
    data = _descriptor_bytes(cfg)
    key = hashlib.sha256(data).hexdigest()
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    files = descriptor_pb2.FileDescriptorSet()
    try:
        files.ParseFromString(data)
    except Exception as exc:  # DecodeError has no stable public import path
        raise ProtobufFault(f'Descriptor set is not a valid FileDescriptorSet: {exc}', cause=exc) from None
    if not files.file:
        raise ProtobufFault('Descriptor set contains no .proto files')
    pool = descriptor_pool.DescriptorPool()
    pending = {item.name: item for item in files.file}
    added: set[str] = set()

    def add(name: str, trail: tuple[str, ...] = ()):
        if name in added:
            return
        if name in trail:
            raise ProtobufFault(f'Descriptor set has an import cycle: {" -> ".join((*trail, name))}')
        item = pending.get(name)
        if item is None:
            # Well-known types ship with the protobuf library.
            try:
                known = descriptor_pool.Default().FindFileByName(name)
            except KeyError:
                raise ProtobufFault(f'Descriptor set is missing imported file {name!r}; rebuild it with '
                                    'protoc --include_imports') from None
            item = descriptor_pb2.FileDescriptorProto()
            known.CopyToProto(item)
        for dependency in item.dependency:
            add(dependency, (*trail, name))
        try:
            pool.Add(item)
        except Exception as exc:
            raise ProtobufFault(f'Cannot load {name!r} from the descriptor set: {exc}', cause=exc) from None
        added.add(name)

    for name in pending:
        add(name)
    with _cache_lock:
        _cache[key] = pool
        while len(_cache) > _CACHE_LIMIT:
            _cache.popitem(last=False)
    return pool


def _message_class(pool, name: str):
    _, _, _, message_factory = _libraries()
    name = str(name or '').strip().lstrip('.')
    if not name:
        raise ProtobufFault('Set the message type, for example acme.orders.v1.Order')
    try:
        descriptor = pool.FindMessageTypeByName(name)
    except KeyError:
        raise ProtobufFault(f'Message type {name!r} is not in the descriptor set') from None
    return message_factory.GetMessageClass(descriptor)


def _bool(value, default):
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('true', 'yes', '1', 'on')


def _number(cfg, key, default, minimum, maximum, label):
    value = cfg.get(key)
    if value is None or value == '':
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ProtobufFault(f'{label} must be a number') from None
    if not minimum <= number <= maximum:
        raise ProtobufFault(f'{label} must be between {minimum:g} and {maximum:g}')
    return number


def _to_object(message, cfg):
    _, _, json_format, _ = _libraries()
    return json_format.MessageToDict(
        message,
        preserving_proto_field_name=_bool(cfg.get('protobufProtoFieldNames'), True),
        always_print_fields_with_no_presence=_bool(cfg.get('protobufIncludeDefaults'), False),
        use_integers_for_enums=_bool(cfg.get('protobufEnumsAsNumbers'), False),
    )


def _from_object(message_class, value, cfg, label):
    _, _, json_format, _ = _libraries()
    if isinstance(value, dict) and set(value) == {'message'} and isinstance(value['message'], dict):
        value = value['message']
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ProtobufFault(f'{label} must be an object with the message fields', fault_type='PROTOBUF_RENDER')
    message = message_class()
    try:
        json_format.ParseDict(_json_safe(value), message, ignore_unknown_fields=_bool(cfg.get('protobufIgnoreUnknownFields'), False))
    except json_format.ParseError as exc:
        raise ProtobufFault(f'{label} does not match {message.DESCRIPTOR.full_name}: {exc}',
                            fault_type='PROTOBUF_RENDER', cause=exc) from None
    return message


def _json_safe(value):
    """ParseDict accepts JSON types only; mapper output may hold Decimal or bytes."""
    from decimal import Decimal
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (bytes, bytearray)):
        return base64.b64encode(bytes(value)).decode('ascii')
    return value


def _binary(value) -> bytes:
    if isinstance(value, dict):
        value = value.get('payload', value.get('data'))
    if isinstance(value, (bytes, bytearray, memoryview)):
        data = bytes(value)
    elif isinstance(value, str):
        try:
            data = base64.b64decode(''.join(value.split()), validate=True)
        except (binascii.Error, ValueError):
            raise ProtobufFault('Binary message must be base64 text or bytes', fault_type='PROTOBUF_PARSE') from None
    elif value is None:
        data = b''
    else:
        raise ProtobufFault('Binary message must be base64 text or bytes', fault_type='PROTOBUF_PARSE')
    if len(data) > MAX_MESSAGE_BYTES:
        raise ProtobufFault(f'Message is larger than {MAX_MESSAGE_BYTES // 1048576} MB', fault_type='PROTOBUF_PARSE')
    return data


# -------------------------------------------------------------- operations

def parse(cfg: dict, payload):
    message_class = _message_class(_pool(cfg), cfg.get('messageType'))
    data = _binary(cfg['protobufData'] if cfg.get('protobufData') not in (None, '') else payload)
    message = message_class()
    try:
        message.ParseFromString(data)
    except Exception as exc:
        raise ProtobufFault(f'Bytes are not a valid {message_class.DESCRIPTOR.full_name}: {exc}',
                            fault_type='PROTOBUF_PARSE', cause=exc) from None
    return {'message': _to_object(message, cfg), 'messageType': message_class.DESCRIPTOR.full_name, 'size': len(data)}


def render(cfg: dict, payload):
    message_class = _message_class(_pool(cfg), cfg.get('messageType'))
    source = cfg['protobufMessage'] if isinstance(cfg.get('protobufMessage'), dict) else payload
    message = _from_object(message_class, source, cfg, 'Message')
    data = message.SerializeToString(deterministic=True)
    return {'payload': base64.b64encode(data).decode('ascii'), 'size': len(data),
            'messageType': message_class.DESCRIPTOR.full_name}


def _method(pool, name: str):
    text = str(name or '').strip().lstrip('/')
    service, _, method = text.replace('/', '.').rpartition('.')
    if not service or not method:
        raise ProtobufFault('Set the gRPC method as package.Service/Method, for example acme.orders.v1.Orders/GetOrder')
    try:
        descriptor = pool.FindServiceByName(service)
    except KeyError:
        raise ProtobufFault(f'Service {service!r} is not in the descriptor set') from None
    found = descriptor.methods_by_name.get(method)
    if found is None:
        raise ProtobufFault(f'Service {service} has no method {method!r}; it has {", ".join(sorted(descriptor.methods_by_name)) or "none"}')
    return found


def _read(path, label):
    if not path:
        return None
    try:
        return Path(str(path)).read_bytes()
    except OSError as exc:
        raise ProtobufFault(f'Cannot read {label} {path}: {exc.strerror or exc}', cause=exc) from None


def _metadata(value):
    if isinstance(value, str) and value.strip():
        import json
        try:
            value = json.loads(value)
        except ValueError:
            raise ProtobufFault('gRPC metadata must be a JSON object, for example {"x-tenant": "acme"}') from None
    if value in (None, '', {}) or (isinstance(value, str) and not value.strip()):
        return ()
    if not isinstance(value, dict):
        raise ProtobufFault('gRPC metadata must be an object of header names and values')
    items = []
    for key, item in value.items():
        key = str(key).strip().lower()
        if not key or key.startswith(':') or any(ch.isspace() for ch in key):
            raise ProtobufFault(f'Invalid gRPC metadata key {key!r}')
        values = item if isinstance(item, list) else [item]
        for entry in values:
            if key.endswith('-bin'):
                items.append((key, entry if isinstance(entry, bytes) else base64.b64decode(str(entry))))
            else:
                items.append((key, str(entry)))
    return tuple(items)


def invoke(cfg: dict, payload):
    try:
        import grpc
    except ImportError as exc:  # pragma: no cover
        raise ProtobufFault('gRPC needs the grpcio package: python -m pip install "grpcio>=1.66,<2"', cause=exc) from None
    _, _, _, message_factory = _libraries()
    pool = _pool(cfg)
    method = _method(pool, cfg.get('grpcMethod'))
    if method.client_streaming:
        raise ProtobufFault(f'{method.full_name} is a client-streaming method; MINA calls unary and server-streaming methods')
    request_class = message_factory.GetMessageClass(method.input_type)
    response_class = message_factory.GetMessageClass(method.output_type)
    source = cfg['grpcRequest'] if isinstance(cfg.get('grpcRequest'), dict) else payload
    request = _from_object(request_class, source, cfg, 'Request')
    target = str(cfg.get('grpcTarget') or '').strip()
    if not target or '/' in target.split('://')[-1]:
        raise ProtobufFault('Set the gRPC target as host:port, for example orders.internal:443')
    timeout = _number(cfg, 'timeoutSeconds', 30, 0.1, 3600, 'Timeout')
    limit = int(_number(cfg, 'grpcMaxMessages', 1000, 1, MAX_STREAM_MESSAGES, 'Maximum stream messages'))
    size = int(_number(cfg, 'grpcMaxMessageMb', 16, 1, MAX_MESSAGE_BYTES // 1048576, 'Maximum message size')) * 1048576
    options = [('grpc.max_receive_message_length', size), ('grpc.max_send_message_length', size)]
    authority = str(cfg.get('grpcAuthority') or '').strip()
    if authority:
        options.append(('grpc.ssl_target_name_override', authority))
        options.append(('grpc.default_authority', authority))
    if _bool(cfg.get('grpcUseTls'), True):
        credentials = grpc.ssl_channel_credentials(
            root_certificates=_read(cfg.get('caFile'), 'CA file'),
            private_key=_read(cfg.get('clientKeyFile'), 'client key'),
            certificate_chain=_read(cfg.get('clientCertificateFile'), 'client certificate'))
        channel = grpc.secure_channel(target, credentials, options=options)
    else:
        channel = grpc.insecure_channel(target, options=options)
    metadata = _metadata(cfg.get('grpcMetadata'))
    path = f'/{method.containing_service.full_name}/{method.name}'
    serialize = lambda message: message.SerializeToString()  # noqa: E731
    try:
        with channel:
            if method.server_streaming:
                call = channel.unary_stream(path, request_serializer=serialize, response_deserializer=response_class.FromString)
                stream = call(request, timeout=timeout, metadata=metadata)
                responses = []
                try:
                    for item in stream:
                        responses.append(_to_object(item, cfg))
                        if len(responses) >= limit:
                            stream.cancel()
                            break
                except grpc.RpcError as exc:
                    if exc.code() != grpc.StatusCode.CANCELLED or len(responses) < limit:
                        raise
                return {'responses': responses, 'count': len(responses), 'status': 'OK',
                        'truncated': len(responses) >= limit, 'method': path}
            call = channel.unary_unary(path, request_serializer=serialize, response_deserializer=response_class.FromString)
            response, outcome = call.with_call(request, timeout=timeout, metadata=metadata)
            headers = {key: (base64.b64encode(value).decode('ascii') if isinstance(value, bytes) else value)
                       for key, value in (outcome.trailing_metadata() or ())}
            return {'response': _to_object(response, cfg), 'status': 'OK', 'trailers': headers, 'method': path}
    except grpc.RpcError as exc:
        code = exc.code() if callable(getattr(exc, 'code', None)) else None
        status = code.name if code is not None else 'UNKNOWN'
        detail = exc.details() if callable(getattr(exc, 'details', None)) else str(exc)
        fault = 'GRPC_TIMEOUT' if status == 'DEADLINE_EXCEEDED' else (
            'GRPC_UNAVAILABLE' if status == 'UNAVAILABLE' else 'GRPC_STATUS')
        raise ProtobufFault(f'gRPC {path} failed with {status}: {detail}', fault_type=fault,
                            details={'status': status, 'statusCode': code.value[0] if code is not None else 2,
                                     'message': detail, 'method': path}) from None
