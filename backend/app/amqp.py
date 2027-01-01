from __future__ import annotations

import asyncio
import codecs
import re
import ssl
import threading
import time
import uuid
from concurrent.futures import Future
from contextlib import ExitStack, contextmanager
from datetime import timedelta
from queue import Empty, Queue
from typing import Any

from .text_safety import decode_received, text_bytes


class AmqpAdapterError(RuntimeError):
    def __init__(self, message: str, fault_type: str = "AMQPPluginException"):
        super().__init__(message)
        self.fault_type = fault_type


def _as_bool(value: Any) -> bool:
    return value is True or str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _host_ports(config: dict) -> list[tuple[str, int]]:
    """The brokers of a cluster, separated by commas; each connection tries them in this order."""
    result = []
    for value in str(config.get("hostPort") or config.get("host") or "").split(","):
        if value := value.strip():
            host, _, port = value.rpartition(":") if ":" in value else (value, "", "")
            result.append((host, int(port or config.get("port") or (5671 if _as_bool(config.get("sslEnabled")) else 5672))))
    if not result:
        raise AmqpAdapterError("AMQP Host:Port is required", "AMQPConnectionException")
    return result


def _rabbit_connection(config: dict):
    try:
        import pika
    except ImportError as exc:
        raise AmqpAdapterError("RabbitMQ AMQP 0.9.1 requires the pika package", "AMQPConnectionException") from exc
    credentials = pika.PlainCredentials(str(config.get("username") or "guest"), str(config.get("password") or "guest"))
    context = None
    if _as_bool(config.get("sslEnabled")):
        context = ssl.create_default_context(cafile=config.get("caFile") or None)
        if config.get("clientCertificateFile") and config.get("clientKeyFile"):
            context.load_cert_chain(config.get("clientCertificateFile"), config.get("clientKeyFile"), config.get("clientKeyPassword") or None)
    timeout = float(config.get("connectionTimeoutMsec") or 30000) / 1000
    parameters = [pika.ConnectionParameters(host=host, port=port, virtual_host=config.get("virtualHost") or "/", credentials=credentials, socket_timeout=timeout, blocked_connection_timeout=timeout, heartbeat=int(config.get("heartbeatSeconds") or 60), connection_attempts=max(1, int(config.get("retryAttempts") or 1)), retry_delay=float(config.get("retryIntervalMsec") or 3000) / 1000, ssl_options=pika.SSLOptions(context, host) if context else None) for host, port in _host_ports(config)]
    try:
        return pika.BlockingConnection(parameters if len(parameters) > 1 else parameters[0])
    except pika.exceptions.AMQPConnectionError as exc:
        # pika often raises this without any text. Keep the class: retry rules may name it.
        reason, pending = str(exc), [exc.__cause__, exc.__context__, *exc.args]
        while pending and not reason:
            nested = pending.pop(0)
            if isinstance(nested, BaseException):
                reason = nested.strerror or str(nested) if isinstance(nested, OSError) else str(nested)
                pending += [getattr(nested, 'exception', None), *getattr(nested, 'exceptions', ()), *nested.args]
        exc.args = (f"Could not connect to {', '.join(f'{item.host}:{item.port}' for item in parameters)}: {reason or 'connection refused or closed by the broker'}",)
        raise


_rabbit_lanes = []
_rabbit_lock = threading.Lock()


class _RabbitReceiveLane:
    """Own one Pika connection and at most one unsettled delivery."""
    def __init__(self, config):
        self.config = dict(config)
        self.commands = Queue()
        self.busy = True
        self.idle_since = time.monotonic()
        threading.Thread(target=self.run, name="mina-rabbit-receive", daemon=True).start()

    def call(self, operation, *args):
        result = Future()
        self.commands.put((operation, args, result))
        return result.result()

    def release(self):
        with _rabbit_lock:
            self.idle_since = time.monotonic()
            self.busy = False

    def run(self):
        connection = channel = None

        def disconnect():
            nonlocal connection, channel
            if connection is not None and connection.is_open:
                try:
                    connection.close()
                except Exception:
                    pass
            connection = channel = None

        while True:
            try:
                operation, args, result = self.commands.get(timeout=.25)
            except Empty:
                with _rabbit_lock:
                    if not self.busy and time.monotonic() - self.idle_since >= 15:
                        _rabbit_lanes.remove(self)
                        break
                if connection is not None:
                    try:
                        connection.process_data_events(time_limit=0)
                    except Exception:
                        disconnect()
                continue
            try:
                if operation == 'get':
                    if connection is None or not connection.is_open:
                        connection = _rabbit_connection(self.config)
                        channel = connection.channel()
                    queue, auto_ack = args
                    result.set_result(channel.basic_get(queue=queue, auto_ack=auto_ack))
                elif channel is None or not channel.is_open:
                    raise AmqpAdapterError("RabbitMQ connection closed before message settlement", "AMQPConnectionException")
                else:
                    tag, acknowledge, requeue = args
                    if acknowledge:
                        channel.basic_ack(tag)
                    else:
                        channel.basic_nack(tag, requeue=requeue)
                    result.set_result(None)
            except Exception as exc:
                disconnect()
                result.set_exception(exc)
        disconnect()


def _rabbit_receive(config, activity, client_ack):
    with _rabbit_lock:
        lane = next((entry for entry in _rabbit_lanes if not entry.busy and entry.config == config), None)
        if lane:
            lane.busy = True
        elif len(_rabbit_lanes) < 32:
            lane = _RabbitReceiveLane(config)
            _rabbit_lanes.append(lane)
        else:
            # Waiters must not occupy the executor needed to settle existing deliveries.
            raise AmqpAdapterError("RabbitMQ receiver capacity is busy", "AMQPConnectionException")

    method = None
    try:
        method, props, body = lane.call('get', _address(config, activity), not client_ack)
        if not method:
            lane.release()
            return None, None
        output = _rabbit_message(method, props, body, activity)
    except Exception:
        if method and client_ack:
            try:
                lane.call('settle', method.delivery_tag, False, True)
            except Exception:
                pass
        lane.release()
        raise
    if not client_ack:
        lane.release()
        return output, None

    lock = threading.Lock()
    settled = False

    def complete(acknowledge, requeue):
        nonlocal settled
        with lock:
            if settled:
                return
            settled = True
        try:
            lane.call('settle', method.delivery_tag, acknowledge, requeue)
        finally:
            lane.release()

    def settle(dead=False, reason=None, description=None, retry=None):
        complete(not dead, False)
    settle.release = lambda: complete(False, True)
    settle.workflow_managed = True
    return output, settle


def _content_charset(props):
    """The character set in the message's contentType, or its contentEncoding property when that names one."""
    found = re.search(r'charset\s*=\s*"?([^";\s]+)', str(props.content_type or ""), re.IGNORECASE)
    for name in (found and found[1], getattr(props, "content_encoding", None)):
        try:
            if name and codecs.lookup(str(name))._is_text_encoding:
                return str(name)
        except LookupError:
            pass
    return None


def _rabbit_message(method, props, body, activity):
    return {
        "UserProperties": props.headers or {},
        "MessageProperties": {
            "deliveryMode": props.delivery_mode == 2, "messageID": props.message_id,
            "timestamp": props.timestamp, "expiration": props.expiration, "priority": props.priority,
            "type": props.type, "contentType": props.content_type, "correlationID": props.correlation_id,
            "redelivered": bool(getattr(method, "redelivered", False)),
        },
        "body": body if activity.get("messageType") == "BytesMessage" else decode_received(body, _content_charset(props)),
        "messageId": props.message_id or str(uuid.uuid4()),
    }


async def receive_message(config, activity):
    """Return a delivery to its queue if the awaiting workflow is cancelled."""
    abandoned = threading.Event()
    automatic = str(activity.get("acknowledgeMode") or "Auto").strip().lower() in ("auto", "automatic")
    # Without a client acknowledgement the receiving thread itself must know that nobody takes the message.
    managed = _rabbit_receiver(config, activity) or _as_bool(activity.get("confirmOnSuccess"))
    options = {"abandoned": abandoned} if automatic and not managed else {}
    pending = asyncio.create_task(asyncio.to_thread(amqp_adapter.get, config, activity, **options))
    try:
        await asyncio.wait((pending,))
        return pending.result()
    except asyncio.CancelledError:
        abandoned.set()

        async def give_back():
            try:
                _, callback = await pending
                if release := getattr(callback, 'release', None):
                    await asyncio.to_thread(release)
            except Exception:
                # A broken client connection already releases any unsettled delivery.
                pass
        cleanup = asyncio.create_task(give_back())
        while not cleanup.done():  # also after a second cancellation, for example by Stop
            try:
                await asyncio.wait((cleanup,))
            except asyncio.CancelledError:
                pass
        raise


def _rabbit_receiver(config, activity):
    operation = activity.get('operation')
    manual = str(activity.get('acknowledgeMode') or 'Auto').strip().lower() not in ('auto', 'automatic')
    return (config.get('brokerType') == 'RabbitMQ' and
            (config.get('amqpVersion') or 'AMQP-0-9-1') == 'AMQP-0-9-1' and
            (operation == 'receive' or operation == 'get' and manual))


def _address(config: dict, activity: dict) -> str:
    return str(activity.get("queueName") or activity.get("topicName") or activity.get("entityName") or config.get("entityName") or "default")


@contextmanager
def _azure_client(config: dict):
    try:
        from azure.servicebus import ServiceBusClient
        from azure.identity import ClientSecretCredential, ManagedIdentityCredential
    except ImportError as exc:
        raise AmqpAdapterError("Azure Service Bus requires azure-servicebus and azure-identity", "AMQPConnectionException") from exc
    connection_string = str(config.get("connectionString") or "").strip()
    authentication = str(config.get("authenticationType") or "SAS")
    if authentication == "SAS":
        if not connection_string:
            endpoint = str(config.get("hostPort") or "").strip()
            key_name = str(config.get("sharedAccessKeyName") or "").strip()
            key = str(config.get("sharedAccessKey") or "").strip()
            if endpoint and key_name and key:
                endpoint = endpoint if endpoint.startswith("sb://") else f"sb://{endpoint}"
                connection_string = f"Endpoint={endpoint.rstrip('/')}/;SharedAccessKeyName={key_name};SharedAccessKey={key}"
        if not connection_string:
            raise AmqpAdapterError("Azure SAS requires a connection string or endpoint and shared-access credentials", "AMQPConnectionException")
        with ServiceBusClient.from_connection_string(connection_string) as client:
            yield client
        return
    namespace = connection_string.removeprefix("sb://").split("/", 1)[0].rstrip(";")
    if not namespace:
        raise AmqpAdapterError("Azure OAuth and managed identity require a fully qualified Service Bus namespace", "AMQPConnectionException")
    client_id = str(config.get("azureClientId") or "").strip() or None
    if authentication == "OAuth":
        tenant_id = str(config.get("tenantId") or "").strip()
        secret = str(config.get("clientSecret") or "").strip()
        if not tenant_id or not client_id or not secret:
            raise AmqpAdapterError("Azure OAuth requires tenant ID, client ID, and client secret", "AMQPConnectionException")
        credential = ClientSecretCredential(tenant_id, client_id, secret)
    else:
        credential = ManagedIdentityCredential(client_id=client_id)
    try:
        with ServiceBusClient(namespace, credential) as client:
            yield client
    finally:
        credential.close()


def _azure_receiver(client, config: dict, activity: dict, receive_mode):
    entity_type = str(activity.get("entityType") or config.get("entityType") or "Queue")
    entity_name = _address(config, activity)
    # Each receive opens a receiver and takes one message. Any others fetched in advance
    # would stay locked, and reach the dead-letter queue after a few receives.
    options = {"receive_mode": receive_mode, "prefetch_count": 0}
    if _as_bool(activity.get("sessionEnabled")):
        # A queue or subscription with sessions refuses every receiver that names no session.
        if str(activity.get("receiveType") or "").strip() == "SpecificSession":
            options["session_id"] = str(activity.get("sessionId") or "").strip()
            if not options["session_id"]:
                raise AmqpAdapterError("Enter the Azure session ID to receive from a specific session")
        else:
            from azure.servicebus import NEXT_AVAILABLE_SESSION
            options["session_id"] = NEXT_AVAILABLE_SESSION
            options["max_wait_time"] = float(activity.get("receiveTimeoutSeconds") or 1)  # the wait for a free session
    if entity_type == "Topic":
        subscription = str(activity.get("subscriptionName") or config.get("entitySubscriberName") or "").strip()
        if not subscription:
            raise AmqpAdapterError("Azure topic receiving requires a subscription name")
        return client.get_subscription_receiver(topic_name=entity_name, subscription_name=subscription, **options)
    return client.get_queue_receiver(queue_name=entity_name, **options)


def _keep_locked(receiver, message, session: bool):
    """Extend the lock for as long as the job runs; an expired lock delivers the message a second time."""
    try:
        from azure.servicebus import AutoLockRenewer, ServiceBusReceivedMessage, ServiceBusSession
    except ImportError:
        return None
    renewable = receiver.session if session else message
    if not isinstance(renewable, (ServiceBusReceivedMessage, ServiceBusSession)):
        return None
    renewer = AutoLockRenewer(max_lock_renewal_duration=3600)
    renewer.register(receiver, renewable)
    return renewer


def _dead_letter(receiver, message, details: dict, retry: dict | None):
    """Move the message to the dead-letter queue; ``retry`` holds the settings of the Dead Letter activity."""
    retry = retry or {}
    attempts = max(1, int(float(retry.get("maxAttempts") or 1)))
    pause = max(0.0, float(retry.get("backoffTimeMsec") or 0) / 1000)
    deadline = time.monotonic() + max(0.0, float(retry.get("totalTimeoutSeconds") or 0))
    while True:
        try:
            return receiver.dead_letter_message(message, **details)
        except Exception as exc:
            attempts -= 1
            # Without its lock the message is already back in the queue.
            lost = type(exc).__name__ in ("MessageLockLostError", "SessionLockLostError", "MessageAlreadySettled")
            if lost or attempts < 1 or time.monotonic() + pause > deadline:
                raise
            time.sleep(pause)


def test_connection(config: dict) -> dict:
    if config.get("mode") == "memory":
        return {"ok": True, "message": "Local in-memory AMQP broker is ready"}
    broker = str(config.get("brokerType") or "Qpid-1-0")
    if broker != "AzureSB-1-0" and not str(config.get("hostPort") or config.get("host") or "").strip():
        raise AmqpAdapterError("AMQP Host:Port is required", "AMQPConnectionException")
    if broker == "AzureSB-1-0" and not str(config.get("connectionString") or "").strip():
        raise AmqpAdapterError("Azure Service Bus endpoint or connection string is required", "AMQPConnectionException")
    if broker == "AzureSB-1-0":
        try:
            from azure.servicebus import ServiceBusReceiveMode
            with ExitStack() as resources:
                client = resources.enter_context(_azure_client(config))
                receiver = resources.enter_context(_azure_receiver(client, config, config, ServiceBusReceiveMode.PEEK_LOCK))
                receiver.peek_messages(max_message_count=1)
            return {"ok": True, "message": "Azure Service Bus AMQP 1.0 connection succeeded"}
        except AmqpAdapterError:
            raise
        except Exception as exc:
            raise AmqpAdapterError(str(exc), "AMQPConnectionException") from exc
    if broker == "RabbitMQ" and str(config.get("amqpVersion") or "AMQP-0-9-1") == "AMQP-0-9-1":
        connection = _rabbit_connection(config)
        connection.close()
        return {"ok": True, "message": "RabbitMQ AMQP 0.9.1 connection succeeded"}
    try:
        from proton.utils import BlockingConnection
    except ImportError as exc:
        raise AmqpAdapterError("AMQP 1.0 brokers require python-qpid-proton", "AMQPConnectionException") from exc
    connection = _proton_connection(config)
    connection.close()
    return {"ok": True, "message": f"{broker} AMQP 1.0 connection succeeded"}


def _rabbit_ensure_queue(pika, connection, channel, queue: str, activity: dict):
    """Use an existing queue as-is; only create it when it is missing.

    Redeclaring an existing queue with different arguments (for example a
    ``durable`` flag derived from the message delivery mode) makes RabbitMQ
    close the channel with 406 PRECONDITION_FAILED, so check passively first.
    """
    closed = getattr(getattr(pika, "exceptions", None), "ChannelClosedByBroker", ())
    try:
        channel.queue_declare(queue=queue, passive=True)
        return channel
    except closed as exc:
        if getattr(exc, "reply_code", None) != 404:
            raise AmqpAdapterError(f"RabbitMQ queue {queue!r} could not be checked: {exc}") from exc
    # A failed passive declare closes the channel; continue on a fresh one.
    channel = connection.channel()
    durable = activity.get("queueDurable")
    if durable in (None, ""):
        durable = activity.get("deliveryMode", "Persistent") == "Persistent"
    channel.queue_declare(queue=queue, durable=_as_bool(durable))
    return channel


def _proton_ssl_domain(config: dict):
    """Build an SSLDomain honouring the CA and client-certificate settings, or None for defaults."""
    if not _as_bool(config.get("sslEnabled")):
        return None
    ca_file = config.get("caFile") or None
    certificate = config.get("clientCertificateFile") or None
    key = config.get("clientKeyFile") or None
    if not (ca_file or (certificate and key)):
        return None
    from proton import SSLDomain
    domain = SSLDomain(SSLDomain.MODE_CLIENT)
    if ca_file:
        domain.set_trusted_ca_db(str(ca_file))
        domain.set_peer_authentication(SSLDomain.VERIFY_PEER_NAME, str(ca_file))
    else:
        domain.set_peer_authentication(SSLDomain.VERIFY_PEER_NAME)
    if certificate and key:
        domain.set_credentials(str(certificate), str(key), config.get("clientKeyPassword") or None)
    return domain


def _proton_connection(config: dict, client_id: str = ""):
    from proton.utils import BlockingConnection
    scheme = "amqps" if _as_bool(config.get("sslEnabled")) else "amqp"
    urls = [f"{scheme}://{host}:{port}" for host, port in _host_ports(config)]
    options = {"urls": urls} if len(urls) > 1 else {}
    if client_id:
        from proton.reactor import Container
        options["container"] = Container()
        options["container"].container_id = client_id
    domain = _proton_ssl_domain(config)
    if domain is not None:
        options["ssl_domain"] = domain
    return BlockingConnection(None if len(urls) > 1 else urls[0], user=config.get("username") or None,
                              password=config.get("password") or None,
                              timeout=float(config.get("connectionTimeoutMsec") or 30000) / 1000, **options)


def _wire_body(body: Any) -> Any:
    """Text/bytes for brokers whose message body is a byte string.

    ``str()`` of a mapped object publishes a Python repr ("{'id': 1}", "True",
    "Decimal('1.10')"), which no consumer can parse; send JSON instead.
    """
    if isinstance(body, (bytes, str)):
        return body
    if isinstance(body, (bytearray, memoryview)):
        return bytes(body)
    if body is None:
        return ""
    from decimal import Decimal
    if isinstance(body, (dict, list, tuple, bool, Decimal)):
        from .json_exact import dumps_exact
        return dumps_exact(body)
    return str(body)


def send(config: dict, activity: dict) -> dict:
    broker = str(config.get("brokerType") or "Qpid-1-0")
    body = activity.get("body", activity.get("message", ""))
    message_id = str(activity.get("messageID") or uuid.uuid4())
    properties = activity.get("userProperties") or {}
    if isinstance(properties, list): properties = {str(item.get("name")): item.get("value") for item in properties}
    if isinstance(properties, dict):
        from .observability import inject_messaging
        properties = inject_messaging(dict(properties))
    if broker == "AzureSB-1-0":
        try:
            from azure.servicebus import ServiceBusMessage
            client = _azure_client(config)
            session_id = activity.get("sessionID") or activity.get("sessionId")
            ttl_ms = max(0, int(float(activity.get("expiration") or 0)))
            message = ServiceBusMessage(_wire_body(body), application_properties=properties, message_id=message_id, correlation_id=activity.get("correlationID"), content_type=activity.get("contentType"), subject=activity.get("type"), session_id=str(session_id) if session_id not in (None, "") else None,
                                        **({"time_to_live": timedelta(milliseconds=ttl_ms)} if ttl_ms else {}))
            with client as client:
                entity = _address(config, activity)
                entity_type = str(activity.get("entityType") or config.get("entityType") or "Queue")
                sender = client.get_topic_sender(entity) if entity_type == "Topic" else client.get_queue_sender(entity)
                with sender: sender.send_messages(message)
            return {"sendResult": True, "MessageId": message_id}
        except AmqpAdapterError:
            raise
        except Exception as exc:
            raise AmqpAdapterError(str(exc), "AMQPPluginException") from exc
    if broker == "RabbitMQ" and str(config.get("amqpVersion") or "AMQP-0-9-1") == "AMQP-0-9-1":
        import pika
        ttl_ms = int(activity.get("expiration") or 0)
        if ttl_ms < 0:
            raise AmqpAdapterError("RabbitMQ message expiration must be zero or a positive duration in milliseconds")
        connection = _rabbit_connection(config)
        try:
            channel = connection.channel()
            destination_type = activity.get("destinationType") or "Queue"
            exchange = str(activity.get("exchangeName") or "") if destination_type == "Exchange" else ""
            routing_key = str(activity.get("routingKey") or activity.get("queueName") or config.get("entityName") or "")
            if destination_type == "Queue" and routing_key and activity.get("declareQueue") not in (False, "false", "False"):
                channel = _rabbit_ensure_queue(pika, connection, channel, routing_key, activity)
            channel.confirm_delivery()
            wire = _wire_body(body)
            properties = pika.BasicProperties(message_id=message_id, content_type=activity.get("contentType"),
                correlation_id=activity.get("correlationID"), type=activity.get("type"),
                priority=int(activity["priority"]) if activity.get("priority") not in (None, "") else 4, expiration=str(ttl_ms) if ttl_ms else None,
                delivery_mode=2 if activity.get("deliveryMode", "Persistent") == "Persistent" else 1, headers=properties)
            channel.basic_publish(exchange=exchange, routing_key=routing_key, mandatory=True,
                                  body=wire if isinstance(wire, bytes) else text_bytes(wire, activity.get("contentType") or ""), properties=properties)
        except pika.exceptions.UnroutableError as exc:
            raise AmqpAdapterError("RabbitMQ message could not be routed to a queue") from exc
        except pika.exceptions.NackError as exc:
            raise AmqpAdapterError("RabbitMQ did not acknowledge the published message") from exc
        finally: connection.close()
        return {"sendResult": True, "MessageId": message_id}
    try:
        from proton import Message
        from proton.utils import BlockingConnection
    except ImportError as exc:
        raise AmqpAdapterError("AMQP 1.0 sending requires python-qpid-proton") from exc
    connection = _proton_connection(config)
    try:
        sender = connection.create_sender(_address(config, activity))
        # Proton expects seconds; omit TTL for no expiration (None is invalid
        # and an explicitly encoded zero can mean immediate expiry to a broker).
        ttl_ms = max(0, int(activity.get("expiration") or 0))
        optional = {key: value for key, value in {
            'correlation_id': activity.get('correlationID'), 'content_type': activity.get('contentType')
        }.items() if value is not None}
        message = Message(body=body, id=message_id, properties=properties, durable=activity.get("deliveryMode", "Persistent") == "Persistent", priority=int(activity["priority"]) if activity.get("priority") not in (None, "") else 4, **optional, **({'ttl': ttl_ms / 1000} if ttl_ms else {}))
        sender.send(message)
    finally: connection.close()
    return {"sendResult": True, "MessageId": message_id}


def _settlement(resources, acknowledge):
    owned = resources.pop_all()
    def settle(dead=False, reason=None, description=None, retry=None):
        try:
            return acknowledge(dead)
        finally:
            owned.close()
    settle.release = owned.close
    return settle


def get(config: dict, activity: dict, *, abandoned=None) -> tuple[dict | None, Any]:
    """One message. ``abandoned`` is set when the job was stopped: Auto then leaves the message on the queue."""
    with ExitStack() as resources:
        broker = str(config.get("brokerType") or "Qpid-1-0")
        client_ack = str(activity.get("acknowledgeMode") or "Auto").strip().lower() not in ("auto", "automatic")
        if broker == "AzureSB-1-0":
            try:
                from azure.servicebus import ServiceBusReceiveMode
                # Auto completes the message after it has arrived. The service's own "receive and
                # delete" mode forgets a message even when the connection breaks on the way here.
                client = resources.enter_context(_azure_client(config))
                session = _as_bool(activity.get("sessionEnabled"))
                receiver = _azure_receiver(client, config, activity, ServiceBusReceiveMode.PEEK_LOCK)
                try:
                    receiver = resources.enter_context(receiver)
                except Exception as exc:
                    if session and type(exc).__name__ == "OperationTimeoutError":
                        return None, None  # no session has a message
                    raise
                messages = receiver.receive_messages(max_message_count=1, max_wait_time=float(activity.get("receiveTimeoutSeconds") or 1))
                if not messages:
                    return None, None
                message = messages[0]
                def settle(dead: bool = False, reason=None, description=None, retry=None):
                    # The Dead Letter activity supplies the reason and description.
                    try:
                        if dead:
                            _dead_letter(receiver, message, {"reason": str(reason or activity.get("deadLetterReason") or "Rejected by process"), "error_description": str(description or activity.get("deadLetterErrorDescription") or activity.get("deadLetterDescription") or "")}, retry)
                        else: receiver.complete_message(message)
                    finally:
                        owned.close()
                output = {"UserProperties": dict(message.application_properties or {}), "MessageProperties": {"deliveryMode": True, "messageID": str(message.message_id or ""), "expiration": message.expires_at_utc.isoformat() if message.expires_at_utc else None, "contentType": message.content_type, "correlationID": str(message.correlation_id or ""), "type": message.subject, "sessionId": message.session_id}, "body": str(message), "messageId": str(message.message_id or uuid.uuid4()), "deliveryCount": message.delivery_count, "lockToken": str(message.lock_token or "")}
                if client_ack:
                    if renewer := _keep_locked(receiver, message, session):
                        resources.callback(renewer.close, wait=False)
                    owned = resources.pop_all()
                    def release():
                        # Closing the connection alone keeps the message locked until its lock ends.
                        try:
                            receiver.abandon_message(message)
                        finally:
                            owned.close()
                    settle.release = release
                    return output, settle
                if abandoned is not None and abandoned.is_set():
                    receiver.abandon_message(message)
                    return None, None
                receiver.complete_message(message)
                return output, None
            except AmqpAdapterError:
                raise
            except Exception as exc:
                raise AmqpAdapterError(str(exc), "AMQPPluginException") from exc
        if broker == "RabbitMQ" and str(config.get("amqpVersion") or "AMQP-0-9-1") == "AMQP-0-9-1":
            if _rabbit_receiver(config, activity):
                return _rabbit_receive(config, activity, client_ack)
            connection = _rabbit_connection(config); resources.callback(connection.close)
            channel = connection.channel(); queue = _address(config, activity)
            channel.basic_qos(prefetch_count=int(activity.get("prefetchCount") or 20)); method, props, body = channel.basic_get(queue=queue, auto_ack=not client_ack)
            if not method: return None, None
            output = _rabbit_message(method, props, body, activity)
            callback = _settlement(resources, lambda dead: channel.basic_nack(method.delivery_tag, requeue=False) if dead else channel.basic_ack(method.delivery_tag)) if client_ack else None
            return output, callback
        try:
            from proton.utils import BlockingConnection
            from proton import Timeout
        except ImportError as exc: raise AmqpAdapterError("AMQP 1.0 receiving requires python-qpid-proton") from exc
        subscription, durable = str(activity.get("subscriptionName") or "").strip(), {}
        if (_as_bool(activity.get("durableSubscription"))
                and str(activity.get("entityType") or config.get("entityType") or "Queue") == "Topic"):
            if not subscription:
                raise AmqpAdapterError("A durable subscription requires a subscription name")
            from proton.reactor import DurableSubscription
            # The broker keeps the messages for this pair of client ID and subscription name.
            durable = {"name": subscription, "options": DurableSubscription()}
        connection = _proton_connection(config, f"mina-{subscription}" if durable else "")
        resources.callback(connection.close)
        receiver = connection.create_receiver(_address(config, activity), credit=int(activity.get("prefetchCount") or 20), **durable)
        try: message = receiver.receive(timeout=float(activity.get("receiveTimeoutSeconds") or 1))
        except Timeout: return None, None
        except Exception as exc: raise AmqpAdapterError(str(exc), "AMQPPluginException") from exc
        output = {"UserProperties": message.properties or {}, "MessageProperties": {"deliveryMode": bool(message.durable), "messageID": str(message.id or ""), "expiration": int(message.ttl * 1000), "priority": message.priority, "contentType": message.content_type, "correlationID": str(message.correlation_id or "")}, "body": message.body, "messageId": str(message.id or uuid.uuid4())}
        callback = _settlement(resources, lambda dead: receiver.reject() if dead else receiver.accept()) if client_ack else None
        if not client_ack:
            if abandoned is not None and abandoned.is_set(): return None, None  # closing returns it to the queue
            receiver.accept()
        return output, callback


amqp_adapter = type("AmqpAdapter", (), {"test": staticmethod(test_connection), "send": staticmethod(send), "get": staticmethod(get)})()
