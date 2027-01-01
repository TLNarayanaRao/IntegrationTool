"""A small JMS broker on a loopback port for the provider in fixtures/jmstcp/Tcp.java.

It keeps queues, shared and durable subscriptions, exclusive client IDs, unacknowledged
messages per session and redelivery, which is what the MINA listener depends on.
"""
import socket
import socketserver
import threading
from collections import deque


class Broker(socketserver.ThreadingTCPServer):
    daemon_threads, allow_reuse_address, request_queue_size = True, False, 128
    def __init__(self):
        self.lock, self.queues, self.subs, self.clients, self.acked, self.connections = threading.RLock(), {}, {}, set(), [], 0
        self.unacked, self.deliveries, self.sockets = {}, 0, set()
        super().__init__(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.url = f'tcp://127.0.0.1:{self.server_address[1]}'
    def depth(self, q):
        with self.lock: return len(self.queues.get(q, ()))
    def drop(self):
        """End every connection, as a restart of the broker does."""
        with self.lock: links = list(self.sockets)
        for link in links:
            try: link.shutdown(socket.SHUT_RDWR)
            except OSError: pass
    def requeue(self, key):
        for q, corr, blob, _ in reversed(self.unacked.pop(key, [])): self.queues.setdefault(q, deque()).appendleft((corr, blob, 1))

class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        b, me, client, keys = self.server, id(self), None, set()
        with b.lock: b.connections += 1; b.sockets.add(self.connection)
        try:
            while line := self.rfile.readline():
                p = line.decode().rstrip('\n').split(' '); reply = 'OK'
                with b.lock:
                    if p[0] == 'CLIENT':
                        name = ' '.join(p[1:])
                        if name in b.clients: reply = 'ERR client ID already in use: ' + name
                        else: b.clients.add(name); client = name
                    elif p[0] == 'SUB': b.subs.setdefault(p[2], set()).add(p[1])
                    elif p[0] == 'SEND':
                        for q in (b.subs.get(p[1], ()) if p[1].startswith('t:') else (p[1],)): b.queues.setdefault(q, deque()).append((p[2], p[3], 0))
                    elif p[0] == 'RECV':
                        reply, q = 'NONE', b.queues.get(p[2], deque())
                        for i, item in enumerate(q):
                            if p[3] in ('-', item[0]):
                                del q[i]; key = (me, p[1]); keys.add(key); b.deliveries += 1
                                b.unacked.setdefault(key, []).append((p[2], *item)); reply = f'MSG {item[2]} {item[1]}'; break
                    elif p[0] == 'ACK': b.acked += b.unacked.pop((me, p[1]), [])
                    elif p[0] == 'RECOVER': b.requeue((me, p[1]))
                self.wfile.write((reply + '\n').encode())
        except OSError: pass
        finally:
            with b.lock:
                b.connections -= 1; b.sockets.discard(self.connection); b.clients.discard(client)
                for key in keys: b.requeue(key)
