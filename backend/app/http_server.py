"""ASGI HTTP hosting shared by Direct and Engine exports."""
from __future__ import annotations
import asyncio, re, threading
from concurrent.futures import ThreadPoolExecutor
from .http_transport import HTTPFault, boolean, number, tls_context, validate_authentication


def default_listener_host() -> str:
    """Interface a listener binds when its connection names none.

    Deployed applications listen on every interface. Studio sets
    MINA_DEFAULT_LISTENER_HOST=127.0.0.1 so a developer's Run and Debug
    listeners on a shared host are not reachable from the network unless the
    connection names a host.
    """
    import os
    return os.environ.get('MINA_DEFAULT_LISTENER_HOST') or '0.0.0.0'


def bind_exclusive(host, port, type_=None):
    """Bind a listener socket that no other process or user can share.

    On Windows SO_REUSEADDR lets a second process bind the same port and
    receive part of the first one's traffic; SO_EXCLUSIVEADDRUSE refuses it.
    A port already in use becomes a clear HTTP_CONFIGURATION fault.
    """
    import errno, socket
    type_ = type_ or socket.SOCK_STREAM
    try:
        address = socket.getaddrinfo(host, port, type=type_, flags=socket.AI_PASSIVE)[0]
    except OSError as error:
        raise HTTPFault(f'The listener host {host!r} cannot be resolved: {error.strerror or error}', 'HTTP_CONFIGURATION', 400) from None
    sock = socket.socket(address[0], address[1], address[2])
    try:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        elif type_ == socket.SOCK_STREAM:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # POSIX: only skips TIME_WAIT.
        sock.bind(address[4])
    except OSError as error:
        sock.close()
        if error.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(error, 'winerror', None) in (10048, 10013):
            raise HTTPFault(f'Port {port} on {host} is already in use by another program or another user on this machine. '
                            'Give each developer a different listener port, for example with an environment property.',
                            'HTTP_CONFIGURATION', 400) from None
        if error.errno == errno.EADDRNOTAVAIL or getattr(error, 'winerror', None) == 10049:
            raise HTTPFault(f'{host} is not an address of this machine, so the listener cannot use it. '
                            'Use 0.0.0.0 for every interface.', 'HTTP_CONFIGURATION', 400) from None
        raise
    return sock
from .rest_contract import compatible_security, listener_parameters, operation_config
from .http_contracts import listener_media_types, media_schema, schema_for_media

_ROUTE_PARAMETER = re.compile(r'\{([^\s/{}]+)\}')


def route_pattern(path):
    names=[];parts=[];start=0
    for match in _ROUTE_PARAMETER.finditer(path):
        parts.append(re.escape(path[start:match.start()]));parts.append('([^/]+)');names.append(match[1]);start=match.end()
    parts.append(re.escape(path[start:]));return re.compile('^'+''.join(parts).rstrip('/')+'/?$'),names


def route_priority(shape):
    segments=shape.strip('/').split('/')
    return ('{}' in shape, tuple(('{}' in segment, -len(segment.replace('{}', ''))) for segment in segments))


def route_shape(path):
    return _ROUTE_PARAMETER.sub('{}', path).rstrip('/')


def listener_path(base_path, path):
    return '/' + '/'.join((str(base_path or '').strip('/'), str(path or '/').strip('/'))).strip('/')


def listener_config(connection,activity):
    cfg={**connection,**activity}
    original_operation=cfg.get('operation')
    configured_type = str(cfg.get('contentType') or '').strip()
    explicit_response_type = cfg.get('_explicitResponseType', bool(str(cfg.get('responseType') or '').strip()))
    try:
        request_types = listener_media_types(cfg, 'requestContentTypes')
        response_types = listener_media_types(cfg, 'responseContentTypes')
        cfg=operation_config({**cfg,'operation':'receiver'})
    except (ValueError,KeyError,TypeError) as error:raise HTTPFault('Invalid REST contract: '+str(error),'HTTP_CONFIGURATION',400) from None
    cfg['operation']=original_operation
    cfg['_inboundHttp'] = True
    cfg['_explicitResponseType'] = explicit_response_type
    if request_types:
        cfg['requestContentTypes'] = request_types
        cfg['contentType'] = request_types[0]
        declared = cfg.get('_restRequestSchemas') or {}
        selected = {}
        for media in request_types:
            match, schema = media_schema(declared, media)
            if declared and match is None:
                raise HTTPFault(f'Request media type {media} is not declared by the OpenAPI operation', 'HTTP_CONFIGURATION', 400)
            if cfg.get('_explicitRequestSchema') or not declared:
                schema = schema_for_media(cfg.get('requestSchema'), media, len(request_types) > 1)
            selected[media] = schema
        cfg['_restRequestSchemas'] = selected
    elif configured_type:
        cfg['contentType'] = configured_type
        formats = cfg.get('_restRequestSchemas')
        if formats:
            matched, schema = media_schema(formats, configured_type)
            if matched is None:
                raise HTTPFault('Configured request content type is not declared by the OpenAPI operation', 'HTTP_CONFIGURATION', 400)
            cfg['_restRequestSchemas'] = {configured_type: schema}
    if response_types:
        declared = [formats for code, formats in (cfg.get('_restResponseContentSchemas') or {}).items()
                    if code.startswith('2') and formats]
        for media in response_types:
            if declared and not any(media_schema(formats, media)[0] is not None for formats in declared):
                raise HTTPFault(f'Response media type {media} is not declared by the OpenAPI operation', 'HTTP_CONFIGURATION', 400)
        cfg['responseContentTypes'] = response_types
        cfg['responseType'] = response_types[0]
    validate_authentication(cfg,server=True)
    if original_operation=='service':
        from .http_security import ws_security_mode
        ws_security_mode(cfg)
        if boolean(cfg.get('validateSoap')):
            from .soap_contract import contract
            try:service=contract(cfg);service and service.validator()
            except ValueError as error:raise HTTPFault(str(error),'HTTP_CONFIGURATION',400) from None
            if service is None:raise HTTPFault('Select a WSDL to validate SOAP messages','HTTP_CONFIGURATION',400)
    from .http_policy import validate_listener_policy
    validate_listener_policy(cfg)
    if cfg.get('connectorMode')=='client':raise HTTPFault('Listener requires a server shared connection','HTTP_CONFIGURATION',400)
    path=listener_path(cfg.get('basePath'),cfg.get('path'))
    cfg['path']=path
    from .api_docs import methods_for
    methods = methods_for(cfg)
    unsupported=set(methods)-{'GET','POST','PUT','PATCH','DELETE','HEAD','OPTIONS','TRACE'}
    if unsupported:
        raise HTTPFault('Unsupported listener HTTP method(s): '+', '.join(sorted(unsupported))+'. CONNECT tunnels and unimplemented methods cannot be hosted as ordinary API operations.','HTTP_CONFIGURATION',400)
    if not methods:
        raise HTTPFault('Select at least one supported HTTP method','HTTP_CONFIGURATION',400)
    cfg['methods'] = methods
    try:
        cfg['_restParameters'] = listener_parameters(cfg, route_pattern(path)[1])
        cfg['_restSecurityAlternatives'] = compatible_security(cfg)
    except (ValueError, KeyError, TypeError) as error:
        raise HTTPFault(str(error), 'HTTP_CONFIGURATION', 400) from None
    minimum=int(number(cfg,'minimumQtpThreads',10,1,10000))
    number(cfg,'maximumQtpThreads',75,minimum,10000)
    number(cfg,'port',8080,1,65535);number(cfg,'maxRequestBodyBytes',64*1024**2,1);number(cfg,'maxHeaderBytes',65536,1024)
    validate_listener_tls(cfg)
    return cfg


def server_tls(cfg):return str(cfg.get('scheme') or '').lower()=='https' or boolean(cfg.get('tlsEnabled')) or boolean(cfg.get('confidentiality')) or boolean(cfg.get('defaultConfidentiality'))


def validate_listener_tls(cfg):
    tls=server_tls(cfg)
    protocols=(cfg.get('_restOperation') or {}).get('x-mina-allowed-protocols')
    if protocols and ('https' if tls else 'http') not in protocols:
        raise HTTPFault('The server connection protocol is not permitted by the RAML contract','HTTP_CONFIGURATION',400)
    version = str(cfg.get('httpVersion') or '1.1')
    if version not in ('1.1','2','3'):
        raise HTTPFault('HTTP listener version must be 1.1, 2 or 3','HTTP_CONFIGURATION',400)
    if version in ('2', '3') and not tls:
        raise HTTPFault(f'Inbound HTTP/{version} requires HTTPS','HTTP_CONFIGURATION',400)
    if version == '3':
        if not cfg.get('certificateFile') or not cfg.get('privateKeyFile') or cfg.get('privateKeyPassword') or cfg.get('identityStoreFile'):
            raise HTTPFault('HTTP/3 requires a PEM certificate and an unencrypted PEM private key','HTTP_CONFIGURATION',400)
        if cfg.get('clientAuthentication') not in (None, '', 'none') or cfg.get('maximumTlsVersion') == 'TLSv1.2':
            raise HTTPFault('HTTP/3 requires TLS 1.3 and cannot use client certificates','HTTP_CONFIGURATION',400)
        if cfg.get('crlFile') or cfg.get('cipherSuites'):
            raise HTTPFault('HTTP/3 does not support custom CRLs or cipher suites','HTTP_CONFIGURATION',400)
    if str(cfg.get('authentication') or '').lower()=='certificate' and (not tls or cfg.get('clientAuthentication')!='required'):raise HTTPFault('Certificate authentication requires HTTPS and required client certificates','HTTP_CONFIGURATION',400)
    if cfg.get('clientAuthentication') == 'required' and not tls:
        raise HTTPFault('Required client certificates need HTTPS','HTTP_CONFIGURATION',400)

class ListenerApp:
    def __init__(self,routes,handler,connection,verified_mtls=False,warm_workers=True):
        self.verified_mtls=verified_mtls
        from .api_docs import HostedAPIDocs, methods_for
        self.docs=HostedAPIDocs(routes,connection)
        self.routes=routes;self.handler=handler;self.connection=connection;maximum=int(number(connection,'maximumQtpThreads',75,1,10000))
        self.gate=asyncio.Semaphore(maximum);self.queued=0;self.executor=ThreadPoolExecutor(max_workers=maximum,thread_name_prefix='mina-http')
        self.compiled=[]
        for metadata,cfg in routes:
            shape = route_shape(cfg['path'])
            self.compiled.append((*route_pattern(cfg['path']), shape, metadata, cfg, set(methods_for(cfg))))
        self.compiled.sort(key=lambda item: route_priority(item[2]))
        # Anonymous routes have no authentication work to offload. Warming
        # those pools multiplies idle threads across shared-host listeners.
        needs_workers = any(str(cfg.get('authentication') or 'none').lower() != 'none' for _, cfg in routes)
        minimum=int(number(connection,'minimumQtpThreads',10,1,maximum)) if warm_workers and needs_workers else 0
        if not minimum:
            return
        ready=threading.Barrier(minimum+1)
        try:
            jobs=[self.executor.submit(ready.wait,10) for _ in range(minimum)];ready.wait(10)
            for job in jobs:job.result(10)
        except BaseException:
            ready.abort()
            self.executor.shutdown(wait=False,cancel_futures=True)
            raise
    async def __call__(self,scope,receive,send):
        if scope['type']=='lifespan':
            while True:
                event=await receive()
                if event['type']=='lifespan.startup':await send({'type':'lifespan.startup.complete'})
                elif event['type']=='lifespan.shutdown':self.executor.shutdown(wait=False,cancel_futures=True);await send({'type':'lifespan.shutdown.complete'});return
        if scope['type']!='http':return
        if await self.docs.handle({**scope,'_mina_verified_mtls':self.verified_mtls},send):return
        from .http_listener import handle_request
        await handle_request(self,scope,receive,send)

# Uvicorn counts open connections, idle ones included, against this limit. Requests in
# progress have their own limit (maximumQtpThreads + maxQueueSize, see handle_request),
# so clients that only keep a connection open must not make the listener answer 503.
CONNECTION_LIMIT = 20000

TRANSPORT_KEYS=('tlsEnabled','scheme','confidentiality','defaultConfidentiality','certificateFile','privateKeyFile','privateKeyPassword','identityStoreFile','identityStoreType','identityStorePassword','trustedCertificateFolder','trustStoreFile','trustStoreType','trustStorePassword','certificateAuthorityFile','crlFile','tlsVersion','maximumTlsVersion','cipherSuites','clientAuthentication','maximumQtpThreads','minimumQtpThreads','maxQueueSize','acceptQueueSize','idleConnectionTimeoutMs','maxHeaderBytes')


def check_transport(members):
    connection=members[0][1]
    if any(any(cfg.get(key)!=connection.get(key) for key in TRANSPORT_KEYS) for _,cfg in members):raise HTTPFault('Listeners on the same port must share the same transport configuration','HTTP_CONFIGURATION',400)


def _starter_name(metadata):
    """The Starter Task of a route, for messages; its metadata starts with the task."""
    return getattr(metadata[0],'name',None) if isinstance(metadata,(tuple,list)) and metadata else None


def check_duplicate_routes(members,port=None):
    owners={}
    for metadata,cfg in members:
        methods=cfg.get('methods') or cfg.get('method') or 'POST';methods=methods if isinstance(methods,list) else str(methods).split(',')
        for method in methods:
            identity=(route_shape(cfg['path']),str(method).strip().upper());name=_starter_name(metadata)
            if identity in owners:
                where=f' on port {port}' if port is not None else ''
                who=f'. Starter Tasks {owners[identity]} and {name} both answer it: change the path or the method of one of them.' if name and owners[identity] else ''
                raise HTTPFault(f'Duplicate listener route and HTTP method: {identity[1]} {cfg["path"]}{where}{who}','HTTP_CONFIGURATION',400)
            owners[identity]=name


def check_routes(routes):
    """Refuse routes that cannot share one server: the checks of ``serve`` without opening a port."""
    members=[(metadata,listener_config(connection,activity)) for metadata,connection,activity in routes]
    if len({str(cfg.get('httpVersion') or '1.1') for _,cfg in members})!=1:raise HTTPFault('Listeners sharing a port must use the same HTTP version','HTTP_CONFIGURATION',400)
    check_transport(members);check_duplicate_routes(members,members[0][1].get('port') or 8080)


def routes_fit(routes):
    try:check_routes(routes)
    except Exception:return False
    return True


async def _serve_http1(routes,handler,ready=None):
    members = [(metadata, listener_config(connection, activity)) for metadata, connection, activity in routes]
    await _serve_prepared_http1(members, handler, ready)

async def _serve_prepared_http1(routes,handler,ready=None):
    import uvicorn
    from .http1_protocol import StatusLineProtocol
    grouped={}
    for metadata,cfg in routes:
        key=(str(cfg.get('host') or default_listener_host()),int(number(cfg,'port',8080,1,65535)))
        grouped.setdefault(key,[]).append((metadata,cfg))
    servers=[];sockets=[];jobs=[];apps=[];signals=[]
    try:
        for (host,port),members in grouped.items():
            connection=members[0][1]
            check_transport(members)
            check_duplicate_routes(members,port)
            app=ListenerApp(members,handler,connection,verified_mtls=server_tls(connection) and connection.get('clientAuthentication')=='required')
            apps.append(app)
            options=uvicorn.Config(app,host=host,port=port,proxy_headers=False,server_header=False,backlog=int(number(connection,'acceptQueueSize',128,1,65535)),limit_concurrency=CONNECTION_LIMIT,timeout_keep_alive=max(1,int(number(connection,'idleConnectionTimeoutMs',40000)/1000)),h11_max_incomplete_event_size=int(number(connection,'maxHeaderBytes',65536,1024)),log_config=None,lifespan='off')
            if any(location == 'query' for _, cfg in members
                   for _, _, keys in cfg.get('_restSecurityAlternatives', []) for _, location, _ in keys):
                options.access_log = False
            options.http=StatusLineProtocol
            options.load()
            if server_tls(connection):options.ssl=tls_context(connection,server=True)
            try:
                # On Windows SO_REUSEADDR can hand traffic to either process
                # when two developers reuse the same configured port.
                sock=bind_exclusive(host,port)
            except Exception:app.executor.shutdown(wait=False,cancel_futures=True);raise
            try:sock.listen(options.backlog);sock.setblocking(False)
            except Exception:sock.close();app.executor.shutdown(wait=False,cancel_futures=True);raise
            from contextlib import nullcontext
            signal = asyncio.Event()
            class EmbeddedServer(uvicorn.Server):
                def capture_signals(self):return nullcontext()
                async def startup(self, sockets=None):
                    await super().startup(sockets=sockets)
                    if self.started:
                        self.ready.set()
            sockets.append(sock);server=EmbeddedServer(options);servers.append(server)
            server.ready = signal
            signals.append(signal)
            jobs.append(asyncio.create_task(server.serve(sockets=[sock])))
        if ready is not None:
            await _wait_until_listening(jobs, signals)
            ready.set()
        await asyncio.gather(*jobs)
    finally:
        for server in servers:server.should_exit=True
        for job in jobs:
            if not job.done():job.cancel()
        await asyncio.gather(*jobs,return_exceptions=True)
        for server in servers:
            if server.started:
                try:await asyncio.wait_for(server.shutdown(),timeout=10)
                except Exception:pass
        for app in apps:app.executor.shutdown(wait=False,cancel_futures=True)
        for sock in sockets:sock.close()

async def _wait_until_listening(jobs, signals):
    async def wait_for_binds():
        await asyncio.gather(*(signal.wait() for signal in signals))

    waiter = asyncio.create_task(wait_for_binds())
    try:
        done, _ = await asyncio.wait([waiter, *jobs], return_when=asyncio.FIRST_COMPLETED)
        for job in jobs:
            if job in done:
                await job
                raise RuntimeError('HTTP listener exited during startup')
        await waiter
    finally:
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)


async def serve(routes,handler,ready=None):
    """Select Uvicorn HTTP/1.1 or Hypercorn HTTP/2 and HTTP/3 per bind address."""
    groups={}
    for metadata,connection,activity in routes:
        cfg=listener_config(connection,activity)
        groups.setdefault((str(cfg.get('host') or default_listener_host()),int(cfg.get('port') or 8080)),[]).append((metadata,cfg))
    jobs=[];signals=[]
    try:
        for members in groups.values():
            versions={str(cfg.get('httpVersion') or '1.1') for _,cfg in members}
            if len(versions)!=1:raise HTTPFault('Listeners sharing a port must use the same HTTP version','HTTP_CONFIGURATION',400)
            signal=asyncio.Event();signals.append(signal)
            if versions & {'2', '3'}:
                from .http2_server import serve_http2
                job=serve_http2(members,handler,signal)
            else:job=_serve_prepared_http1(members,handler,signal)
            jobs.append(asyncio.create_task(job))
        await _wait_until_listening(jobs, signals)
        if ready is not None:ready.set()
        await asyncio.gather(*jobs)
    finally:
        for job in jobs:
            if not job.done():job.cancel()
        await asyncio.gather(*jobs,return_exceptions=True)
