from __future__ import annotations
from .retry_policy import retry_boolean as flag

import json
import hashlib
import os
import tempfile
from pathlib import Path
from functools import lru_cache
from typing import Any
from urllib.parse import unquote, urlparse


PUBSUB_SCOPE = "https://www.googleapis.com/auth/pubsub"
SERVICE_ACCOUNT_FIELDS = ("type", "project_id", "client_email", "private_key", "token_uri")


def _credentials_from_info(info: dict[str, Any]):
    from google.oauth2 import service_account

    return service_account.Credentials.from_service_account_info(info, scopes=[PUBSUB_SCOPE])


@lru_cache(maxsize=32)
def _ca_credentials_type(base, ca_file: str):
    """Keep the SDK constructor/copy contract and bound generated wrapper types."""
    from google.auth.transport.requests import Request
    import requests

    class CACredentials(base):
        def refresh(self, request):
            with requests.Session() as session:
                session.verify = _merged_ca_bundle(ca_file)
                return super().refresh(Request(session=session))

    return CACredentials


def _credentials_with_ca(credentials, ca_file: str):
    """Preserve signer/token state without replacing the SDK constructor.

    Google transports clone credentials with keyword constructor arguments for
    scopes, JWT access and quota projects. A two-argument wrapper constructor
    breaks those copies before the first provider request.
    """
    wrapped = object.__new__(_ca_credentials_type(type(credentials), ca_file))
    wrapped.__dict__.update(credentials.__dict__)
    return wrapped


def _merged_ca_bundle(ca_file: str) -> str:
    """Return a bundle containing public roots plus the configured corporate CA.

    Passing only a corporate CA to gRPC replaces the normal public trust store;
    that makes direct Google endpoints fail even though the corporate CA file is
    valid. Keep both trust sets available for inspected and direct connections.
    """
    custom = Path(ca_file).expanduser().read_bytes()
    try:
        import certifi
        system_bundle = Path(certifi.where()).read_bytes()
    except (ImportError, OSError):
        system_bundle = b""
    merged = system_bundle.rstrip() + b"\n" + custom.lstrip()
    identity = hashlib.sha256(merged).hexdigest()[:24]
    # The user's own data folder: a shared temp folder (/tmp on Linux) would
    # let another user plant a bundle with their CA under the expected name.
    folder = Path(os.environ.get("MINA_DATA_DIR") or Path.home() / ".mina") / "tls"
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / f"pubsub-ca-{identity}.pem"
    try:
        if destination.read_bytes() == merged:
            return str(destination)
    except OSError:
        pass
    # Write then rename, so a concurrent job never reads a half-written bundle.
    handle, temporary = tempfile.mkstemp(dir=folder, suffix=".pem")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(merged)
        os.replace(temporary, destination)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return str(destination)


def _credential_file_path(value: Any) -> Path:
    """Normalize a property-resolved credential file reference."""
    text = str(value or "").strip().strip('"').strip("'")
    if text.lower().startswith("file://"):
        parsed = urlparse(text)
        text = unquote(parsed.path)
        # file:///C:/... is a Windows path; urlparse returns /C:/...
        if len(text) >= 3 and text[0] == "/" and text[2] == ":":
            text = text[1:]
    return Path(os.path.expandvars(text)).expanduser()


def _load_service_account_file(value: Any) -> dict[str, Any]:
    path = _credential_file_path(value)
    if not path.is_file():
        raise ValueError(
            f"Service account JSON file was not found on the connection server: {path}"
        )
    try:
        parsed = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to read service account JSON file {path}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Service account JSON file must contain one JSON object")
    return parsed


def _service_account_info(config: dict[str, Any]) -> dict[str, Any] | None:
    raw = config.get("serviceAccountJson") or config.get("credentialsJson")
    if raw:
        if isinstance(raw, dict):
            info = dict(raw)
        else:
            text = str(raw).strip()
            # A property binding may resolve the credential field to a file
            # path.  Accept that form as well as the existing inline JSON
            # form, while keeping the full service-account document intact.
            if not text.startswith("{"):
                info = _load_service_account_file(text)
            else:
                try:
                    info = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"Service account JSON is invalid: {exc.msg} at line {exc.lineno}, column {exc.colno}"
                    ) from exc
        if not isinstance(info, dict):
            raise ValueError("Service account JSON must contain one JSON object")
        return info

    # Backward compatibility for projects created before inline JSON credentials.
    credentials_file = str(config.get("credentialsFile") or config.get("serviceAccountJsonFile") or "").strip()
    if credentials_file:
        return _load_service_account_file(credentials_file)
    return None


def _authentication_mode(config):
    mode = str(config.get('authenticationType') or '').strip().lower()
    if not mode and str(config.get('emulatorHost') or '').strip():
        return 'emulator'
    return mode or 'service account json'


def _connection_identity(config, mode):
    return None if mode in {'adc', 'application default credentials', 'emulator'} else _service_account_info(config)


def project_id(config: dict[str, Any]) -> str:
    """Resolve routing without constructing/signing credentials on every send.

    The client factory still validates and loads credentials when creating a
    client. A cached publisher must not reload its RSA private key per message.
    """
    value = str(config.get('projectId') or '').strip()
    if not value:
        value = _configured_project_id(config, _connection_identity(config, _authentication_mode(config)))
    if not value: raise ValueError('GCP project ID is required or must be present as project_id in the service account JSON')
    return value


def _configured_project_id(config, info):
    return str(config.get('projectId') or '').strip() or str((info or {}).get('project_id') or '').strip()


def client_configuration(config: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Build Pub/Sub client kwargs and resolve the effective Google project ID."""
    auth_type = _authentication_mode(config)
    emulator_host = str(config.get("emulatorHost") or "").strip()
    info = _connection_identity(config, auth_type)
    kwargs: dict[str, Any] = {}

    # Corporate TLS inspection commonly replaces Google's certificate with a
    # certificate signed by an internal CA.  Pass that CA to gRPC explicitly;
    # do not disable certificate verification.
    # The Studio shared-connection editor stores the corporate CA under
    # `certificateFile`; retain the API/runtime aliases as well so a saved
    # connection and its deployed activity use the same certificate.
    ca_file = str(
        config.get("caCertificateFile")
        or config.get("certificateAuthorityFile")
        or config.get("certificateFile")
        or config.get("caCertificatePath")
        or ""
    ).strip()
    if ca_file:
        ca_path = Path(ca_file).expanduser()
        if not ca_path.is_file():
            raise ValueError(f"Pub/Sub CA certificate file was not found: {ca_path}")
        try:
            import grpc
            # Keep this private marker out of the public client constructor;
            # the generated Publisher/Subscriber clients accept the TLS
            # credentials through their transport, not as a direct keyword.
            bundle = _merged_ca_bundle(str(ca_path.resolve()))
            kwargs["_ssl_channel_credentials"] = grpc.ssl_channel_credentials(root_certificates=Path(bundle).read_bytes())
            kwargs["_ca_certificate_file"] = bundle
        except OSError as exc:
            raise ValueError(f"Unable to read Pub/Sub CA certificate file: {exc}") from exc

    if auth_type == "emulator":
        from google.auth.credentials import AnonymousCredentials

        kwargs["credentials"] = AnonymousCredentials()
        kwargs["client_options"] = {"api_endpoint": emulator_host or "localhost:8085"}
    elif info is not None:
        missing = [key for key in SERVICE_ACCOUNT_FIELDS if not str(info.get(key) or "").strip()]
        if info.get("type") != "service_account":
            raise ValueError("Credential JSON type must be 'service_account'")
        if missing:
            raise ValueError(f"Service account JSON is missing: {', '.join(missing)}")
        credentials = _credentials_from_info(info)
        if ca_file:
            credentials = _credentials_with_ca(credentials, ca_file)
        kwargs["credentials"] = credentials
        endpoint = str(config.get("endpoint") or "").strip()
        if endpoint:
            kwargs["client_options"] = {"api_endpoint": endpoint}
    elif auth_type not in {"application default credentials", "adc"}:
        raise ValueError("Service account JSON is required for Google Pub/Sub authentication")
    else:
        endpoint = str(config.get("endpoint") or "").strip()
        if endpoint:
            kwargs["client_options"] = {"api_endpoint": endpoint}

    project_id = _configured_project_id(config, info)
    if not project_id:
        raise ValueError(
            "GCP project ID is required or must be present as project_id in the service account JSON"
        )
    return kwargs, project_id


def publisher_batch_delay(activity: dict, connection: dict) -> float:
    """Keep confirmed sends responsive and preserve explicitly tuned batching."""
    field = 'batchDelayThresholdMilliseconds'
    for settings in (activity, connection):
        value = settings.get(field)
        if value not in (None, ''):
            return float(value)
    confirmed = str(activity.get('waitForDelivery', False)).strip().lower() in {'true', '1', 'yes', 'on'}
    return 2.0 if confirmed else 10.0


def create_client(client_class, config: dict[str, Any], *, publisher: bool | None = None):
    """Create a Pub/Sub client, including an optional corporate CA transport."""
    kwargs, _ = client_configuration(config)
    ssl_credentials = kwargs.pop("_ssl_channel_credentials", None)
    kwargs.pop("_ca_certificate_file", None)
    if publisher is None:
        publisher = 'Publisher' in client_class.__name__
    publisher_kwargs: dict[str, Any] = {}
    if publisher:
        batch_delay = config.get('batchDelayThresholdMilliseconds')
        if batch_delay in (None, ''): batch_delay = 10
        try:
            from google.cloud import pubsub_v1
            publisher_kwargs["batch_settings"] = pubsub_v1.types.BatchSettings(
                max_messages=max(1, int(config.get("batchMaxMessages") or 100)),
                max_bytes=max(1024, int(config.get("batchMaxBytes") or 1048576)),
                  max_latency=max(0.001, float(batch_delay) / 1000),
            )
            publisher_kwargs["publisher_options"] = pubsub_v1.types.PublisherOptions(
                enable_message_ordering=flag(config.get("enableMessageOrdering", False)),
                flow_control=pubsub_v1.types.PublishFlowControl(
                    message_limit=max(1, int(config.get("flowControlMaxMessages") or 1000)),
                    byte_limit=max(1024, int(config.get("flowControlMaxBytes") or 10485760)),
                    limit_exceeded_behavior=pubsub_v1.types.LimitExceededBehavior.BLOCK,
                ),
            )
        except (AttributeError, ImportError, TypeError, ValueError):
            # Older google-cloud-pubsub versions do not expose every tuning
            # type. Client reuse and asynchronous enqueue still work there.
            publisher_kwargs = {}
    emulator = _authentication_mode(config) == 'emulator'
    if ssl_credentials is None and not emulator and not os.environ.get('PUBSUB_EMULATOR_HOST'):
        try: return client_class(**kwargs, **publisher_kwargs)
        except TypeError:
            if publisher_kwargs: return client_class(**kwargs)
            raise
    from google.pubsub_v1.services.publisher.transports import PublisherGrpcTransport
    from google.pubsub_v1.services.subscriber.transports import SubscriberGrpcTransport

    endpoint = str((kwargs.get("client_options") or {}).get("api_endpoint") or "pubsub.googleapis.com")
    endpoint = endpoint.removeprefix("https://").removeprefix("http://")
    transport_class = PublisherGrpcTransport if publisher else SubscriberGrpcTransport
    if emulator:
        import grpc

        channel = grpc.insecure_channel(endpoint)
        try:
            transport = transport_class(host=endpoint, channel=channel)
        except BaseException:
            channel.close()
            raise
    else:
        # With a prebuilt transport, the SDK's ambient emulator setting cannot
        # replace a hosted connection's endpoint and authenticated channel.
        transport = transport_class(host=endpoint, credentials=kwargs.get('credentials'),
                                    ssl_channel_credentials=ssl_credentials)
    try:
        try: return client_class(transport=transport, **publisher_kwargs)
        except TypeError:
            if publisher_kwargs: return client_class(transport=transport)
            raise
    except BaseException:
        # MINA created this explicit TLS transport; a failed client constructor
        # leaves no client whose close() could release the channel.
        try: transport.close()
        except Exception: pass
        raise


def require_connection(client, seconds: float = 5) -> None:
    """Raise ConnectionError when the gRPC channel of this client has no connection."""
    import grpc
    channel = getattr(getattr(client, 'transport', None), 'grpc_channel', None)
    if not isinstance(channel, grpc.Channel):
        return
    ready = grpc.channel_ready_future(channel)
    try:
        ready.result(timeout=seconds)
    except grpc.FutureTimeoutError:
        ready.cancel()
        raise ConnectionError('Google Pub/Sub cannot be reached. Check the endpoint, proxy and firewall settings') from None


class PubSubReceiver:
    """The subscriber client a starter keeps until it stops."""
    def __init__(self, client):
        self.client = client
        self.closed = False

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.client.close()


def credential_summary(config: dict[str, Any]) -> dict[str, str]:
    """Return safe parsed identity details without exposing the private key."""
    info = _connection_identity(config, _authentication_mode(config))
    return {
        "projectId": _configured_project_id(config, info),
        "clientEmail": str((info or {}).get("client_email") or ""),
    }
