"""Notification channels: signed webhooks, Slack/Teams incoming webhooks, PagerDuty, Opsgenie and SMTP email.

Channel secrets (webhook URLs, signing secrets, SMTP passwords) are encrypted
with the Control Plane key and never returned. Deliveries run on a background
worker thread with per-attempt timeouts and exponential backoff, so request
handlers and the alert evaluator never wait on a remote endpoint.
"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import queue
import smtplib
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from email.message import EmailMessage
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import prod_common as pc

CHANNEL_TYPES = {"webhook", "slack", "teams", "pagerduty", "opsgenie", "email"}
# Incident-management services: the integration key is the secret; the endpoint is fixed per region.
PAGERDUTY_URLS = {"us": "https://events.pagerduty.com/v2/enqueue", "eu": "https://events.eu.pagerduty.com/v2/enqueue"}
OPSGENIE_URLS = {"us": "https://api.opsgenie.com/v2/alerts", "eu": "https://api.eu.opsgenie.com/v2/alerts"}
# Every kind a channel can subscribe to. "change" (change requests), "release"
# (release API) and "report" (scheduled Insight reports) were sent before they
# could be subscribed to, so no channel ever received them. The lifecycle kinds
# (deployment, drift, approval, expiry, agent, recovery, anomaly) are opt-in.
EVENT_KINDS = {"alert", "rollout", "promotion", "test", "backup", "change", "release", "report",
               "deployment", "drift", "approval", "expiry", "agent", "recovery", "anomaly"}
# What a channel saved without an explicit list receives. Stored channels keep
# the list they were saved with, so new kinds never add noise to them.
DEFAULT_EVENTS = {"alert", "rollout", "promotion", "test", "backup", "change", "release", "report"}
CHANNELS_FILE = "notification-channels.json"
DELIVERIES_FILE = "notification-deliveries.json"
DELIVERY_LIMIT = 500
QUEUE_LIMIT = 1000
LOG = logging.getLogger(__name__)
SETTINGS = {"timeoutSeconds": 10.0, "attempts": 4, "backoffSeconds": 2.0}
_QUEUE: "queue.Queue[dict[str, Any] | None]" = queue.Queue(maxsize=QUEUE_LIMIT)
_WORKER: dict[str, Any] = {"threads": [], "busy": 0}
_WORKER_LOCK = threading.Lock()
_IDLE = threading.Condition(_WORKER_LOCK)


class DeliveryError(Exception):
    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


# ------------------------------------------------------------------ validation

def target_hint(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.hostname or ''}{':' + str(parts.port) if parts.port else ''}/…"


def blocked_address(address: str) -> bool:
    try:
        value = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return True
    # IPv4 reached through IPv6 (::ffff:a.b.c.d, NAT64 64:ff9b::/96) is checked as IPv4.
    if isinstance(value, ipaddress.IPv6Address):
        embedded = value.ipv4_mapped or (ipaddress.IPv4Address(int(value) & 0xFFFFFFFF)
                                         if value in ipaddress.IPv6Network("64:ff9b::/96") else None)
        if embedded is not None and blocked_address(str(embedded)):
            return True
    # Link-local covers cloud instance-metadata endpoints (169.254.169.254, fe80::/10).
    return value.is_link_local or value.is_multicast or value.is_unspecified or value.is_reserved


def validate_url(url: str) -> str:
    url = str(url or "").strip()
    try:
        parts = urlsplit(url)
        parts.port  # raises for a port outside 0-65535
    except ValueError:  # such as an unclosed IPv6 bracket
        raise HTTPException(422, "Webhook URLs must be absolute http(s) URLs") from None
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise HTTPException(422, "Webhook URLs must be absolute http(s) URLs")
    if len(url) > 2048:
        raise HTTPException(422, "Webhook URL is too long")
    if parts.hostname.lower() in {"metadata.google.internal", "metadata"}:
        raise HTTPException(422, "Webhook URL targets a blocked metadata host")
    try:
        if blocked_address(str(ipaddress.ip_address(parts.hostname))):
            raise HTTPException(422, "Webhook URL targets a blocked address")
    except ValueError:
        pass  # a hostname; checked again after DNS resolution at send time
    return url


def resolve_allowed(host: str, port: int) -> list[str]:
    """Resolve ``host`` once and return its addresses when none is blocked."""
    try:
        addresses = list(dict.fromkeys(info[4][0] for info in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)))
    except socket.gaierror as error:
        raise DeliveryError(f"DNS lookup failed: {error.strerror or error}") from None
    except UnicodeError:  # a name DNS cannot carry (empty or over-long label, invalid character)
        raise DeliveryError("The destination host name is not valid", retryable=False) from None
    if not addresses or any(blocked_address(address) for address in addresses):
        raise DeliveryError("Destination resolves to a blocked address", retryable=False)
    return addresses


def pinned_handlers(host: str, addresses: list[str]) -> list[urllib.request.BaseHandler]:
    """HTTP(S) handlers that connect to the addresses validated by resolve_allowed.

    Letting the connection resolve the name again allowed DNS rebinding: a
    resolver could answer a public address for the check and the metadata
    address for the connection. TLS still verifies the certificate for ``host``.
    A configured proxy is connected to normally (it resolves the target)."""
    def create_connection(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None, *args, **kwargs):
        if address[0] != host:
            return socket.create_connection(address, timeout, source_address)
        failure: OSError | None = None
        for candidate in addresses:
            try:
                return socket.create_connection((candidate, address[1]), timeout, source_address)
            except OSError as error:
                failure = error
        raise failure or OSError("No validated address")

    class PinnedHTTP(http.client.HTTPConnection):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._create_connection = create_connection

    class PinnedHTTPS(http.client.HTTPSConnection):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._create_connection = create_connection

    class HTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(PinnedHTTP, req)

    class HTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            options = {"context": self._context}
            if hasattr(self, "_check_hostname"):
                options["check_hostname"] = self._check_hostname
            return self.do_open(PinnedHTTPS, req, **options)

    return [HTTPHandler(), HTTPSHandler()]


# ---------------------------------------------------------------------- storage

def channels() -> list[dict[str, Any]]:
    return pc.load(CHANNELS_FILE, [])


def public(channel: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in channel.items() if key != "secret"}


def channel_secrets(channel: dict[str, Any]) -> dict[str, str]:
    return pc.decrypt(channel.get("secret"))


class ChannelRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    type: Literal["webhook", "slack", "teams", "pagerduty", "opsgenie", "email"]
    enabled: bool = True
    events: list[str] = Field(default_factory=lambda: sorted(DEFAULT_EVENTS))
    minSeverity: Literal["info", "warning", "critical"] = "info"
    url: str | None = Field(default=None, max_length=2048)
    signingSecret: str | None = Field(default=None, max_length=512)
    smtpHost: str | None = Field(default=None, max_length=255)
    smtpPort: int | None = Field(default=None, ge=1, le=65535)
    smtpSecurity: Literal["starttls", "ssl", "none"] = "starttls"
    smtpUsername: str | None = Field(default=None, max_length=255)
    smtpPassword: str | None = Field(default=None, max_length=1024)
    fromAddress: str | None = Field(default=None, max_length=255)
    toAddresses: list[str] = Field(default_factory=list, max_length=50)
    subjectPrefix: str = Field(default="[MINA]", max_length=60)
    integrationKey: str | None = Field(default=None, max_length=256)  # PagerDuty routing key / Opsgenie API key
    region: Literal["us", "eu"] = "us"


class SubscriptionRequest(BaseModel):
    events: list[str] = Field(max_length=len(EVENT_KINDS))
    minSeverity: Literal["info", "warning", "critical"] | None = None
    enabled: bool | None = None


EVENT_DESCRIPTIONS = {
    "alert": "Alert rule incidents (firing, repeat, escalation, resolved)",
    "rollout": "Staged rollout progress and results",
    "promotion": "Promotion requests and results",
    "test": "Test notifications",
    "backup": "Control Plane state backups",
    "change": "Change requests (requested, approved, executed, expired)",
    "release": "Release API results",
    "report": "Scheduled Insight reports",
    "deployment": "Deployment lifecycle: deployed, started, stopped, undeployed, redeployed, rolled back, and failures",
    "drift": "New configuration drift findings and reconciles",
    "approval": "Change requests, promotions and rollout waves waiting for approval",
    "expiry": "Tracked certificates, secrets and credentials entering their warning window or expiring",
    "agent": "Data plane agents going offline and coming back",
    "recovery": "Automatic restarts of failed applications and their result (giving up is sent as an alert)",
    "anomaly": "Applications behaving differently from their normal: no traffic, spikes, errors, slow runs",
}
SEVERITY_ORDER = {"info": 0, "warning": 1, "critical": 2}


def build_channel(payload: ChannelRequest, existing: dict[str, Any] | None) -> dict[str, Any]:
    secrets = channel_secrets(existing) if existing and existing.get("type") == payload.type else {}
    unknown = set(payload.events) - EVENT_KINDS
    if unknown:
        raise HTTPException(422, f"Unknown event kinds: {', '.join(sorted(unknown))}")
    config: dict[str, Any] = {}
    if payload.type in {"webhook", "slack", "teams"}:
        if payload.url:
            secrets["url"] = validate_url(payload.url)
        if not secrets.get("url"):
            raise HTTPException(422, "A webhook URL is required")
        if payload.type == "webhook" and payload.signingSecret is not None:
            if payload.signingSecret:
                secrets["signingSecret"] = payload.signingSecret
            else:
                secrets.pop("signingSecret", None)
        hint = target_hint(secrets["url"])
        config["signed"] = bool(secrets.get("signingSecret"))
    elif payload.type in {"pagerduty", "opsgenie"}:
        if payload.integrationKey is not None and payload.integrationKey.strip():
            key = payload.integrationKey.strip()
            if any(character.isspace() for character in key):
                raise HTTPException(422, "The integration key must not contain spaces")
            secrets["integrationKey"] = key
        if not secrets.get("integrationKey"):
            raise HTTPException(422, "PagerDuty and Opsgenie channels need an integration key")
        config.update(region=payload.region)
        hint = target_hint((PAGERDUTY_URLS if payload.type == "pagerduty" else OPSGENIE_URLS)[payload.region])
    else:
        if not payload.smtpHost or not payload.fromAddress or not payload.toAddresses:
            raise HTTPException(422, "Email channels need an SMTP host, a from address and at least one recipient")
        for address in [payload.fromAddress, *payload.toAddresses]:
            if "@" not in address or any(character in address for character in "\r\n,;<>"):
                raise HTTPException(422, f"Invalid email address: {address[:80]}")
        if payload.smtpPassword is not None:
            if payload.smtpPassword:
                secrets["password"] = payload.smtpPassword
            else:
                secrets.pop("password", None)
        config.update(smtpHost=payload.smtpHost.strip(), smtpPort=payload.smtpPort or (465 if payload.smtpSecurity == "ssl" else 587),
                      smtpSecurity=payload.smtpSecurity, smtpUsername=(payload.smtpUsername or "").strip(),
                      fromAddress=payload.fromAddress.strip(), toAddresses=[value.strip() for value in payload.toAddresses],
                      subjectPrefix=payload.subjectPrefix, passwordConfigured=bool(secrets.get("password")))
        hint = f"smtp://{config['smtpHost']}:{config['smtpPort']}"
    return {"name": payload.name.strip(), "type": payload.type, "enabled": payload.enabled, "events": sorted(set(payload.events)),
            "minSeverity": payload.minSeverity, "config": config, "target": hint, "secret": pc.encrypt(secrets)}


# --------------------------------------------------------------------- delivery

def format_text(event: dict[str, Any]) -> str:
    lines = [str(event.get("text") or "")]
    for key, value in (event.get("fields") or {}).items():
        lines.append(f"{key}: {value}")
    return "\n".join(line for line in lines if line)


def _post(url: str, body: bytes, headers: dict[str, str]) -> int:
    parts = urlsplit(url)
    addresses = resolve_allowed(parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80))

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):  # never follow redirects to unvalidated targets
            return None

    request = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "MINA-Control-Plane", **headers})
    opener = urllib.request.build_opener(NoRedirect, *pinned_handlers(parts.hostname or "", addresses))
    try:
        with opener.open(request, timeout=SETTINGS["timeoutSeconds"]) as response:
            response.read(65536)
            return int(response.status)
    except urllib.error.HTTPError as error:
        retryable = error.code >= 500 or error.code in (408, 429)
        raise DeliveryError(f"HTTP {error.code}", retryable=retryable) from None
    except urllib.error.URLError as error:
        reason = getattr(error, "reason", error)
        raise DeliveryError(f"Connection failed: {type(reason).__name__}") from None
    except (TimeoutError, socket.timeout):
        raise DeliveryError("Timed out") from None
    except OSError as error:
        raise DeliveryError(f"Network error: {type(error).__name__}") from None


def send_webhook(channel: dict[str, Any], secrets: dict[str, str], event: dict[str, Any], delivery_id: str) -> int:
    timestamp = str(int(time.time()))
    body = json.dumps({**event, "deliveryId": delivery_id, "sentAt": pc.stamp()}, sort_keys=True).encode()
    headers = {"X-MINA-Event": str(event.get("kind")), "X-MINA-Delivery": delivery_id, "X-MINA-Timestamp": timestamp}
    if secrets.get("signingSecret"):
        signature = hmac.new(secrets["signingSecret"].encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        headers["X-MINA-Signature"] = f"sha256={signature}"
    return _post(secrets["url"], body, headers)


def send_chat(channel: dict[str, Any], secrets: dict[str, str], event: dict[str, Any]) -> int:
    title = f"[{str(event.get('severity') or 'info').upper()}] {event.get('title') or 'MINA notification'}"
    text = format_text(event)
    if channel["type"] == "slack":
        body = {"text": f"*{title}*\n{text}"}
    else:  # Microsoft Teams incoming webhook (Office 365 connector MessageCard)
        colors = {"critical": "D13438", "warning": "FFB900", "info": "0078D4"}
        body = {"@type": "MessageCard", "@context": "https://schema.org/extensions", "summary": title,
                "themeColor": colors.get(str(event.get("severity")), "0078D4"), "title": title,
                "text": text.replace("\n", "<br>"), }
    return _post(secrets["url"], json.dumps(body).encode(), {})


def incident_key(event: dict[str, Any]) -> str:
    """Stable de-duplication key so a resolve closes the incident its trigger opened."""
    alert = event.get("alert") or {}
    if alert.get("ruleId"):
        return f"mina-{alert.get('ruleId')}-{alert.get('targetId') or 'all'}"[:255]
    return f"mina-{event.get('kind')}-{hashlib.sha256(str(event.get('title')).encode()).hexdigest()[:16]}"


def resolved(event: dict[str, Any]) -> bool:
    return (event.get("alert") or {}).get("phase") == "resolved"


def send_incident(channel: dict[str, Any], secrets: dict[str, str], event: dict[str, Any]) -> int:
    region = (channel.get("config") or {}).get("region", "us")
    title = str(event.get("title") or "MINA notification")[:1024]
    key = incident_key(event)
    severity = str(event.get("severity") or "info")
    if channel["type"] == "pagerduty":
        body: dict[str, Any] = {"routing_key": secrets["integrationKey"], "dedup_key": key,
                                "event_action": "resolve" if resolved(event) else "trigger"}
        if not resolved(event):
            body["payload"] = {"summary": title, "source": "MINA Control Plane", "component": str((event.get("alert") or {}).get("targetId") or ""),
                               "severity": severity if severity in {"critical", "warning", "info"} else "warning",
                               "custom_details": {**(event.get("fields") or {}), "text": event.get("text")}}
        return _post(PAGERDUTY_URLS[region], json.dumps(body, default=str).encode(), {})
    headers = {"Authorization": f"GenieKey {secrets['integrationKey']}"}
    if resolved(event):
        url = f"{OPSGENIE_URLS[region]}/{urllib.request.quote(key, safe='')}/close?identifierType=alias"
        return _post(url, json.dumps({"source": "MINA Control Plane", "note": title}).encode(), headers)
    priority = {"critical": "P1", "warning": "P3", "info": "P5"}.get(severity, "P3")
    body = {"message": title[:130], "alias": key, "description": format_text(event)[:15000], "priority": priority,
            "source": "MINA Control Plane", "details": {str(name)[:100]: str(value)[:1000] for name, value in (event.get("fields") or {}).items()}}
    return _post(OPSGENIE_URLS[region], json.dumps(body).encode(), headers)


def send_email(channel: dict[str, Any], secrets: dict[str, str], event: dict[str, Any]) -> int:
    config = channel["config"]
    message = EmailMessage()
    message["Subject"] = f"{config.get('subjectPrefix') or ''} [{str(event.get('severity') or 'info').upper()}] {event.get('title')}".strip()[:250]
    message["From"] = config["fromAddress"]
    message["To"] = ", ".join(config["toAddresses"])
    message.set_content(format_text(event) or str(event.get("title")))
    timeout = SETTINGS["timeoutSeconds"]
    resolve_allowed(config["smtpHost"], int(config["smtpPort"]))  # same address policy as webhooks
    try:
        if config.get("smtpSecurity") == "ssl":
            client: smtplib.SMTP = smtplib.SMTP_SSL(config["smtpHost"], int(config["smtpPort"]), timeout=timeout,
                                                    context=ssl.create_default_context())
        else:
            client = smtplib.SMTP(config["smtpHost"], int(config["smtpPort"]), timeout=timeout)
        with client:
            if config.get("smtpSecurity") == "starttls":
                client.starttls(context=ssl.create_default_context())
            if config.get("smtpUsername"):
                client.login(config["smtpUsername"], secrets.get("password", ""))
            client.send_message(message)
    except smtplib.SMTPAuthenticationError:
        raise DeliveryError("SMTP authentication failed", retryable=False) from None
    except smtplib.SMTPRecipientsRefused:
        raise DeliveryError("SMTP recipients refused", retryable=False) from None
    except (smtplib.SMTPException, OSError) as error:
        raise DeliveryError(f"SMTP error: {type(error).__name__}") from None
    return 250


def deliver_once(channel: dict[str, Any], event: dict[str, Any], delivery_id: str) -> int:
    secrets = channel_secrets(channel)
    if channel["type"] == "webhook":
        return send_webhook(channel, secrets, event, delivery_id)
    if channel["type"] in {"slack", "teams"}:
        return send_chat(channel, secrets, event)
    if channel["type"] in {"pagerduty", "opsgenie"}:
        return send_incident(channel, secrets, event)
    return send_email(channel, secrets, event)


def record_delivery(entry: dict[str, Any]) -> None:
    with pc.core().STATE_LOCK:
        values = pc.load(DELIVERIES_FILE, [])
        index = next((position for position, value in enumerate(values) if value.get("id") == entry["id"]), None)
        if index is None:
            values.append(entry)
        else:
            values[index] = entry
        pc.save(DELIVERIES_FILE, pc.bounded(values, DELIVERY_LIMIT))


def process(job: dict[str, Any]) -> dict[str, Any]:
    entry = job["entry"]
    channel = next((value for value in channels() if value.get("id") == entry["channelId"]), None)
    if channel is None:
        entry.update(status="FAILED", error="Channel was deleted", finishedAt=pc.stamp())
        record_delivery(entry)
        return entry
    attempts = max(1, int(SETTINGS["attempts"]))
    for attempt in range(1, attempts + 1):
        entry["attempts"] = attempt
        try:
            code = deliver_once(channel, job["event"], entry["id"])
            entry.update(status="DELIVERED", responseCode=code, error=None, finishedAt=pc.stamp())
            break
        except DeliveryError as error:
            entry.update(status="RETRYING" if error.retryable and attempt < attempts else "FAILED", error=str(error)[:300])
            if not error.retryable or attempt == attempts:
                entry["finishedAt"] = pc.stamp()
                break
            record_delivery(entry)
            time.sleep(min(60.0, SETTINGS["backoffSeconds"] * (2 ** (attempt - 1))))
        except Exception as error:  # an unexpected bug must not kill the worker
            LOG.exception("Notification delivery failed")
            entry.update(status="FAILED", error=f"Internal error: {type(error).__name__}", finishedAt=pc.stamp())
            break
    record_delivery(entry)
    return entry


def _worker() -> None:
    while True:
        job = _QUEUE.get()
        if job is None:
            break
        try:
            process(job)
        except Exception:
            LOG.exception("Notification worker error")
        finally:
            with _IDLE:
                _WORKER["busy"] -= 1
                _IDLE.notify_all()


WORKER_COUNT = 3  # a slow or failing endpoint cannot hold up every other channel


def ensure_worker() -> None:
    with _WORKER_LOCK:
        threads = [thread for thread in _WORKER.get("threads", []) if thread.is_alive()]
        while len(threads) < WORKER_COUNT:
            thread = threading.Thread(target=_worker, name=f"mina-notifications-{len(threads) + 1}", daemon=True)
            thread.start()
            threads.append(thread)
        _WORKER["threads"] = threads


def subscribed_kinds(channel: dict[str, Any]) -> set[str]:
    events = channel.get("events")
    return set(events) if isinstance(events, list) else set(DEFAULT_EVENTS)


def wants(channel: dict[str, Any], event: dict[str, Any]) -> bool:
    if not channel.get("enabled", True) or event.get("kind") not in subscribed_kinds(channel):
        return False
    return SEVERITY_ORDER.get(str(event.get("severity") or "info"), 0) >= SEVERITY_ORDER.get(channel.get("minSeverity", "info"), 0)


def subscribed(kind: str) -> bool:
    """Whether any enabled channel receives ``kind`` (lets watchers skip work nobody is notified of)."""
    return any(channel.get("enabled", True) and kind in subscribed_kinds(channel) for channel in channels())


def enabled_ids(channel_ids: list[str]) -> list[str]:
    """The enabled channels among ``channel_ids`` (explicitly chosen targets still respect a disabled channel)."""
    enabled = {value.get("id") for value in channels() if value.get("enabled", True)}
    return [value for value in channel_ids if value in enabled]


def notify(kind: str, title: str, *, severity: str = "info", text: str = "", fields: dict[str, Any] | None = None,
           **extra: Any) -> list[str]:
    """Best-effort broadcast of one event to every channel subscribed to ``kind``; never raises."""
    try:
        return enqueue(None, {"kind": kind, "severity": severity, "title": pc.text(title, 300), "text": pc.text(text),
                              "fields": {key: value for key, value in (fields or {}).items() if value not in (None, "")}, **extra})
    except Exception:
        LOG.exception("%s notification failed", kind)
        return []


def enqueue(channel_ids: list[str] | None, event: dict[str, Any], *, force: bool = False) -> list[str]:
    """Queue ``event`` for each selected channel (all when ``channel_ids`` is None)."""
    known = channels()
    selected = [value for value in known if (channel_ids is None or value.get("id") in channel_ids)
                and (force or wants(value, event))]
    identifiers = []
    for channel in selected:
        entry = {"id": pc.new_id(), "channelId": channel["id"], "channelName": channel.get("name"), "channelType": channel.get("type"),
                 "eventKind": event.get("kind"), "title": pc.text(event.get("title"), 200), "severity": event.get("severity", "info"),
                 "status": "QUEUED", "attempts": 0, "queuedAt": pc.stamp()}
        with _IDLE:
            _WORKER["busy"] += 1
        try:
            _QUEUE.put_nowait({"entry": entry, "event": event})
        except queue.Full:
            with _IDLE:
                _WORKER["busy"] -= 1
            entry.update(status="DROPPED", error="Notification queue is full", finishedAt=pc.stamp())
        record_delivery(entry)
        identifiers.append(entry["id"])
    if identifiers:
        ensure_worker()
    return identifiers


def drain(timeout: float = 30.0) -> bool:
    """Wait until queued deliveries finish (used by tests and shutdown)."""
    deadline = time.monotonic() + timeout
    with _IDLE:
        while _WORKER["busy"] > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            _IDLE.wait(remaining)
    return True


# --------------------------------------------------------------------------- API

def register(router: APIRouter) -> None:
    @router.get("/notification-channels")
    def list_channels(request: Request):
        pc.require_technology(request)
        return [public(value) for value in channels()]

    @router.post("/notification-channels")
    def create_channel(payload: ChannelRequest, request: Request):
        identity = pc.require_technology(request)
        with pc.core().STATE_LOCK:
            values = channels()
            if len(values) >= 100:
                raise HTTPException(409, "At most 100 notification channels can be configured")
            item = {"id": pc.new_id(), **build_channel(payload, None), "createdAt": pc.stamp(), "updatedAt": pc.stamp(),
                    "createdBy": identity.get("name")}
            values.append(item)
            pc.save(CHANNELS_FILE, values)
        pc.audit("notification.channel.create", item["id"], f"{item['type']} {item['name']}", identity=identity)
        return public(item)

    @router.put("/notification-channels/{channel_id}")
    def update_channel(channel_id: str, payload: ChannelRequest, request: Request):
        identity = pc.require_technology(request)
        with pc.core().STATE_LOCK:
            values = channels()
            item = next((value for value in values if value.get("id") == channel_id), None)
            if item is None:
                raise HTTPException(404, "Notification channel not found")
            item.update(build_channel(payload, item), updatedAt=pc.stamp())
            pc.save(CHANNELS_FILE, values)
        pc.audit("notification.channel.update", channel_id, f"{item['type']} {item['name']}", identity=identity)
        return public(item)

    @router.get("/notification-event-kinds")
    def list_event_kinds(request: Request):
        pc.require_technology(request)
        return [{"kind": kind, "description": EVENT_DESCRIPTIONS.get(kind, ""), "default": kind in DEFAULT_EVENTS}
                for kind in sorted(EVENT_KINDS)]

    @router.put("/notification-channels/{channel_id}/subscriptions")
    def update_subscriptions(channel_id: str, payload: SubscriptionRequest, request: Request):
        """Change which events a channel receives without re-entering its target or secrets."""
        identity = pc.require_technology(request)
        unknown = set(payload.events) - EVENT_KINDS
        if unknown:
            raise HTTPException(422, f"Unknown event kinds: {', '.join(sorted(unknown))}")
        with pc.core().STATE_LOCK:
            values = channels()
            item = next((value for value in values if value.get("id") == channel_id), None)
            if item is None:
                raise HTTPException(404, "Notification channel not found")
            item.update(events=sorted(set(payload.events)), updatedAt=pc.stamp())
            if payload.minSeverity is not None:
                item["minSeverity"] = payload.minSeverity
            if payload.enabled is not None:
                item["enabled"] = payload.enabled
            pc.save(CHANNELS_FILE, values)
        pc.audit("notification.channel.subscriptions", channel_id,
                 f"{item.get('name')}: {', '.join(item['events']) or 'none'} min {item.get('minSeverity')}", identity=identity)
        return public(item)

    @router.delete("/notification-channels/{channel_id}")
    def delete_channel(channel_id: str, request: Request):
        identity = pc.require_technology(request)
        with pc.core().STATE_LOCK:
            values = channels()
            remaining = [value for value in values if value.get("id") != channel_id]
            if len(remaining) == len(values):
                raise HTTPException(404, "Notification channel not found")
            pc.save(CHANNELS_FILE, remaining)
        pc.audit("notification.channel.delete", channel_id, identity=identity)
        return {"deleted": True, "id": channel_id}

    @router.post("/notification-channels/{channel_id}/test")
    def test_channel(channel_id: str, request: Request):
        identity = pc.require_technology(request)
        if not any(value.get("id") == channel_id for value in channels()):
            raise HTTPException(404, "Notification channel not found")
        ids = enqueue([channel_id], {"kind": "test", "severity": "info", "title": "MINA test notification",
                                     "text": f"Test notification requested by {identity.get('name')}.",
                                     "fields": {"Control Plane": pc.core().ADMIN_VERSION}}, force=True)
        pc.audit("notification.channel.test", channel_id, identity=identity)
        return {"queued": True, "deliveryIds": ids}

    @router.get("/notification-deliveries")
    def list_deliveries(request: Request, channelId: str | None = None, limit: int = 100):
        pc.require_technology(request)
        values = [value for value in pc.load(DELIVERIES_FILE, []) if not channelId or value.get("channelId") == channelId]
        return list(reversed(values))[:min(max(limit, 1), DELIVERY_LIMIT)]
