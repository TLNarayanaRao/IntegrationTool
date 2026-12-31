"""HTTP/2 and HTTP/3 hosting using Hypercorn's programmatic ASGI API."""
from __future__ import annotations
import asyncio
import socket


async def _serve_with_quic(serve, app, config, sockets, stop):
    from hypercorn.asyncio.udp_server import UDPServer
    from hypercorn.asyncio.worker_context import WorkerContext
    from hypercorn.utils import wrap_app

    loop = asyncio.get_running_loop()
    wrapped = wrap_app(app, config.wsgi_max_body_size, 'asgi')
    context = WorkerContext(None)
    endpoints = []

    class ManagedUDPServer(UDPServer):
        def connection_lost(self, exc):
            self.closed.set()

        def __init__(self):
            super().__init__(wrapped, loop, config, context, {})
            self.closed = asyncio.Event()

    try:
        async with asyncio.TaskGroup() as group:
            jobs = []
            try:
                for sock in sockets:
                    transport, protocol = await loop.create_datagram_endpoint(ManagedUDPServer, sock=sock)
                    endpoints.append((transport, protocol))
                    jobs.append(group.create_task(protocol.run()))
                await serve(app, config, shutdown_trigger=stop.wait, mode='asgi')
            finally:
                for job in jobs:
                    job.cancel()
    finally:
        # Hypercorn 0.17–0.18 leaves its UDP transports to the loop. The
        # listener owns them explicitly so Stop can wait for the socket close.
        for transport, _ in endpoints:
            transport.close()
        await asyncio.gather(*(protocol.closed.wait() for _, protocol in endpoints))


async def serve_http2(routes,handler,ready):
    from hypercorn.asyncio import serve
    from hypercorn.config import Config, Sockets
    from .http_server import ListenerApp, bind_exclusive, default_listener_host
    from .http_transport import tls_context, number, HTTPFault
    connection=routes[0][1]
    http3 = str(connection.get('httpVersion')) == '3'
    if http3:
        try:
            from aioquic.h3.connection import H3_ALPN
        except ImportError:
            raise HTTPFault('Install aioquic to host HTTP/3','HTTP_CONFIGURATION',400) from None
    transport_keys=('host','port','httpVersion','scheme','tlsEnabled','defaultConfidentiality','confidentiality','certificateFile','privateKeyFile','privateKeyPassword','identityStoreFile','identityStoreType','identityStorePassword','trustStoreFile','trustStoreType','trustStorePassword','certificateAuthorityFile','trustedCertificateFolder','clientAuthentication','tlsVersion','maximumTlsVersion','cipherSuites','crlFile','maximumQtpThreads','minimumQtpThreads','maxQueueSize','maxHeaderBytes','acceptQueueSize','idleConnectionTimeoutMs','readTimeoutMs')
    if any(any(cfg.get(key)!=connection.get(key) for key in transport_keys) for _,cfg in routes):raise HTTPFault('HTTP/2 listeners sharing a port require the same transport configuration','HTTP_CONFIGURATION',400)
    identities=set()
    import re
    for _,cfg in routes:
        methods=cfg.get('methods') or cfg.get('method') or 'POST'
        for method in methods if isinstance(methods,list) else str(methods).split(','):
            identity=(re.sub(r'\{[^}]+\}','{}',cfg['path']).rstrip('/'),method.strip().upper())
            if identity in identities:raise HTTPFault(f'Duplicate listener route and HTTP method: {identity[1]} {cfg["path"]}','HTTP_CONFIGURATION',400)
            identities.add(identity)
    context=tls_context(connection,server=True);context.set_alpn_protocols(['h2','http/1.1'])
    bound_sockets = []
    prepared = None
    class HTTP2Config(Config):
        @property
        def ssl_enabled(self):return True
        def create_ssl_context(self):
            return context
        def create_sockets(self):
            sockets = prepared
            for sock in sockets.secure_sockets:sock.listen(self.backlog)
            ready.set();return sockets
    raw_host=str(connection.get('host') or default_listener_host());port=int(connection.get('port') or 8080)
    config=HTTP2Config();host='['+raw_host+']' if ':' in raw_host else raw_host
    config.bind=[f"{host}:{port}"]
    if http3:
        config.certfile = str(connection['certificateFile'])
        config.keyfile = str(connection['privateKeyFile'])
    config.backlog=int(number(connection,'acceptQueueSize',128,1,65535))
    config.keep_alive_timeout=number(connection,'idleConnectionTimeoutMs',40000)/1000
    config.read_timeout=number(connection,'readTimeoutMs',30000,1)/1000
    config.h2_max_concurrent_streams=int(number(connection,'maximumQtpThreads',75,1,10000))+int(number(connection,'maxQueueSize',100,0,100000))
    config.h2_max_header_list_size=int(number(connection,'maxHeaderBytes',65536,1024))
    config.graceful_timeout=10;config.accesslog=None;config.errorlog=None
    app=ListenerApp(routes,handler,connection,verified_mtls=connection.get('clientAuthentication')=='required')
    stop=asyncio.Event()
    try:
        # Bind exclusively ourselves: Hypercorn sets SO_REUSEADDR, which on
        # Windows lets another user's process bind the same port and receive
        # part of this listener's traffic.
        # HTTP/3 needs the same number for TCP and UDP. With port 0 the system
        # picks the TCP port, and that UDP port may be taken or reserved, so
        # try again with another; a configured port must be free for both.
        for attempt in range(20):
            tcp_socket = bind_exclusive(raw_host, port)
            udp_socket = None
            if http3:
                try:
                    udp_socket = bind_exclusive(raw_host, tcp_socket.getsockname()[1], socket.SOCK_DGRAM)
                except HTTPFault:
                    tcp_socket.close()
                    if port == 0 and attempt < 19:
                        continue
                    raise
            break
        bound_sockets.append(tcp_socket)
        tcp_socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        tcp_socket.setblocking(False)
        prepared = Sockets([tcp_socket], [], [])
        if http3:
            bound_sockets.append(udp_socket)
            udp_socket.setblocking(False)
            quic_sockets = [udp_socket]
            config.alt_svc_headers = [f'{alpn}=\":{sock.getsockname()[1]}\"; ma=3600'
                                      for sock in quic_sockets for alpn in H3_ALPN]
            await _serve_with_quic(serve, app, config, quic_sockets, stop)
        else:
            await serve(app,config,shutdown_trigger=stop.wait,mode='asgi')
    finally:
        for sock in bound_sockets:
            sock.close()
        app.executor.shutdown(wait=False,cancel_futures=True)
