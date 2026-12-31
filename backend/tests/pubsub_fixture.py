"""A Pub/Sub server on a loopback port with a configurable ack deadline, for the real Google client."""
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import grpc
from google.protobuf import empty_pb2
from google.pubsub_v1.types import (AcknowledgeRequest, ModifyAckDeadlineRequest, PublishRequest, PublishResponse,
                                    PubsubMessage, PullRequest, PullResponse, ReceivedMessage)


class Server:
    def __init__(s, deadline):
        s.deadline, s.q, s.leased, s.acked, s.log, s.lock, s.n, s.published, s.t0 = deadline, deque(), {}, [], [], threading.Lock(), 0, [], time.monotonic()
        srv = s.srv = grpc.server(ThreadPoolExecutor(32)); E = empty_pb2.Empty.SerializeToString
        h = lambda f, q, r: grpc.unary_unary_rpc_method_handler(f, q.deserialize, r)
        srv.add_generic_rpc_handlers((grpc.method_handlers_generic_handler('google.pubsub.v1.Subscriber', {'Pull': h(s.pull, PullRequest, PullResponse.serialize), 'Acknowledge': h(s.ack, AcknowledgeRequest, E), 'ModifyAckDeadline': h(s.mod, ModifyAckDeadlineRequest, E)}),
            grpc.method_handlers_generic_handler('google.pubsub.v1.Publisher', {'Publish': h(s.publish, PublishRequest, PublishResponse.serialize)})))
        s.port = srv.add_insecure_port('127.0.0.1:0'); srv.start()
    def at(s, *a): s.log.append((round(time.monotonic() - s.t0, 1), *a))
    def expire(s):
        for k, (b, u) in list(s.leased.items()):
            if u < time.monotonic(): del s.leased[k]; s.q.append(b); s.at('lease expired', b)
    def pull(s, r, c):
        while c.is_active() and c.time_remaining() > .1:
            with s.lock:
                s.expire(); out = []
                while s.q and len(out) < r.max_messages:
                    b = s.q.popleft(); s.n += 1; k = f'a{s.n}'; s.leased[k] = (b, time.monotonic() + s.deadline); s.at('delivered', b)
                    out.append(ReceivedMessage(ack_id=k, message=PubsubMessage(data=b, message_id=str(s.n))))
                if out: return PullResponse(received_messages=out)
            time.sleep(.02)
        c.abort(grpc.StatusCode.DEADLINE_EXCEEDED, 'nothing')
    def ack(s, r, c):
        with s.lock:
            s.expire()
            for k in r.ack_ids:
                x = s.leased.pop(k, None); s.at('ack', x and x[0] or 'EXPIRED ack id ' + k); x and s.acked.append(x[0])
        return empty_pb2.Empty()
    def mod(s, r, c):
        with s.lock:
            s.expire()
            for k in r.ack_ids:
                x = s.leased.pop(k, None); s.at('modify', r.ack_deadline_seconds, x and x[0] or 'EXPIRED ' + k)
                if x and r.ack_deadline_seconds: s.leased[k] = (x[0], time.monotonic() + r.ack_deadline_seconds)
                elif x: s.q.appendleft(x[0])
        return empty_pb2.Empty()
    def publish(s, r, c):
        s.published += [(bytes(m.data), dict(m.attributes), m.ordering_key) for m in r.messages]
        return PublishResponse(message_ids=[str(i) for i in range(len(r.messages))])
def conn(s): return {'authenticationType': 'Emulator', 'emulatorHost': f'127.0.0.1:{s.port}', 'projectId': 'p'}
