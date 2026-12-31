"""Notification channels: signed webhooks, Slack/Teams incoming webhooks, PagerDuty, Opsgenie and SMTP email.

Channel secrets (webhook URLs, signing secrets, SMTP passwords) are encrypted
with the Control Plane key and never returned. Deliveries run on a background
worker thread with per-attempt timeouts and exponential backoff, so request
handlers and the alert evaluator never wait on a remote endpoint.

A notification whose channel stays unreachable is not lost: it waits
(``WAITING``) in the delivery log, also over a restart, and is sent when the
channel answers again. While a channel is unreachable only its oldest message
is tried, with a growing pause; repeats of the same alert are kept once, and a
long backlog of a chat or mail channel arrives as one summary.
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
import unicodedata
import urllib.error
import urllib.request
from datetime import timedelta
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
SETTINGS = {"timeoutSeconds": 10.0, "attempts": 4, "backoffSeconds": 2.0,
            "keepHours": 72.0, "retrySeconds": 30.0, "maxRetrySeconds": 300.0}
OPEN_STATES = {"QUEUED", "RETRYING", "WAITING"}  # not finished: never pushed out of the log by newer entries
RESENDABLE = {"FAILED", "DROPPED", "EXPIRED"}
MAX_WAITING = 200  # per channel; the least severe, then the oldest, make room
SUMMARY_ABOVE = 5  # a chat or mail channel gets a longer backlog as summaries
SUMMARY_LINES = 40
RETRY_BATCH = 50  # messages per channel and pass, so that one backlog does not hold up the other channels
LATE_SECONDS = 60  # a message sent this long after the event says when it happened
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


def has_line_break(value: str | None) -> bool:
    """Characters a mail header cannot hold: control characters and every line separator."""
    return any(unicodedata.category(character) in {"Cc", "Zl", "Zp"} for character in value or "")


def build_channel(payload: ChannelRequest, existing: dict[str, Any] | None) -> dict[str, Any]:
    secrets = channel_secrets(existing) if existing and existing.get("type") == payload.type else {}
    unknown = set(payload.events) - EVENT_KINDS
    if unknown:
        raise HTTPException(422, f"Unknown event kinds: {', '.join(sorted(unknown))}")
    if not payload.name.strip():
        raise HTTPException(422, "A name is required")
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
            if "@" not in address or has_line_break(address) or any(character in address for character in ",;<>"):
                raise HTTPException(422, f"Invalid email address: {address[:80]}")
        if has_line_break(payload.subjectPrefix):
            raise HTTPException(422, "The subject prefix must be a single line without control characters")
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
    except http.client.HTTPException as error:  # e.g. BadStatusLine from a port that does not speak HTTP
        raise DeliveryError(f"Invalid HTTP answer: {type(error).__name__}") from None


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


def temporary(code: Any) -> bool:
    """A 4xx answer of a mail server: it wants the message again later."""
    return isinstance(code, int) and 400 <= code < 500


def send_email(channel: dict[str, Any], secrets: dict[str, str], event: dict[str, Any]) -> int:
    config = channel["config"]
    message = EmailMessage()
    subject = f"{config.get('subjectPrefix') or ''} [{str(event.get('severity') or 'info').upper()}] {event.get('title')}"
    message["Subject"] = " ".join(subject.split())[:250]  # a header is one line; names may hold line breaks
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
    except smtplib.SMTPAuthenticationError as error:
        raise DeliveryError("SMTP authentication failed", retryable=temporary(error.smtp_code)) from None
    except smtplib.SMTPRecipientsRefused as error:  # 4xx: "try again later", as greylisting mail servers answer
        raise DeliveryError("SMTP recipients refused", retryable=any(temporary(code) for code, _ in error.recipients.values())) from None
    except smtplib.SMTPResponseException as error:
        raise DeliveryError(f"SMTP error {error.smtp_code}: {type(error).__name__}", retryable=not 500 <= error.smtp_code < 600) from None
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


def _keep_open(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The newest finished entries and every unfinished one."""
    finished = sum(value.get("status") not in OPEN_STATES for value in values)
    surplus, output = finished - DELIVERY_LIMIT, []
    for value in values:
        if surplus > 0 and value.get("status") not in OPEN_STATES:
            surplus -= 1
            continue
        output.append(value)
    return output


def _store(changed: list[dict[str, Any]]) -> None:
    """Save changed or new entries with one write."""
    with pc.core().STATE_LOCK:
        values = pc.load(DELIVERIES_FILE, [])
        positions = {value.get("id"): position for position, value in enumerate(values)}
        for entry in changed:
            if entry["id"] in positions:
                values[positions[entry["id"]]] = dict(entry)
            else:
                positions[entry["id"]] = len(values)
                values.append(dict(entry))
        pc.save(DELIVERIES_FILE, _keep_open(values))


def record_delivery(entry: dict[str, Any]) -> None:
    _store([entry])


def public_delivery(entry: dict[str, Any]) -> dict[str, Any]:
    return {**{key: value for key, value in entry.items() if key != "event"},
            "canResend": entry.get("status") in RESENDABLE and isinstance(entry.get("event"), dict)}


# ------------------------------------------------- channels that do not answer
# channel id -> {"failures", "next" (monotonic), "nextAt" (shown), "tried" (monotonic), "error"}.
# In memory only: after a restart every channel is tried at once.
_OUTAGES: dict[str, dict[str, Any]] = {}
_RETRY_LOCK = threading.Lock()  # one pass at a time, so that no message is sent twice
_RETRY_WAKE = threading.Event()
_RETRY: dict[str, Any] = {"thread": None, "stop": False}
_LIVE: set[str] = set()  # entries of this process that a worker still handles


def outage(channel_id: str) -> dict[str, Any] | None:
    with _WORKER_LOCK:
        value = _OUTAGES.get(channel_id)
        return dict(value) if value else None


def _note_failure(channel_id: str, error: str) -> None:
    with _WORKER_LOCK:
        value = _OUTAGES.setdefault(channel_id, {"failures": 0})
        value["failures"] += 1
        pause = min(float(SETTINGS["maxRetrySeconds"]), float(SETTINGS["retrySeconds"]) * 2 ** min(value["failures"] - 1, 20))
        value.update(tried=time.monotonic(), next=time.monotonic() + pause, nextAt=pc.stamp(pc.utcnow() + timedelta(seconds=pause)), error=error)


def _note_success(channel_id: str) -> None:
    with _WORKER_LOCK:
        known = _OUTAGES.pop(channel_id, None)
    if known:
        _RETRY_WAKE.set()  # the messages that wait can go now


def try_again_now(channel_id: str) -> None:
    """Forget the pause of a channel (its settings changed, or an operator asked)."""
    with _WORKER_LOCK:
        if channel_id in _OUTAGES:
            _OUTAGES[channel_id].update(failures=0, next=0.0, nextAt=None)
    _RETRY_WAKE.set()


def park(entry: dict[str, Any], error: str | None) -> dict[str, Any]:
    """Keep a notification until its channel answers again."""
    entry.update(status="WAITING", error=(error or "Channel is not reachable")[:300])
    entry.pop("finishedAt", None)
    changed = [entry]
    event = entry.get("event") or {}
    with pc.core().STATE_LOCK:
        waiting = [value for value in pc.load(DELIVERIES_FILE, [])
                   if value.get("status") == "WAITING" and value.get("channelId") == entry["channelId"] and value["id"] != entry["id"]]
        if (event.get("alert") or {}).get("phase") == "repeat":
            for value in list(waiting):
                other = value.get("event") or {}
                if (other.get("alert") or {}).get("phase") == "repeat" and incident_key(other) == incident_key(event):
                    changed.append(_finish(value, "SKIPPED", "A newer reminder about the same problem waits instead"))
                    waiting.remove(value)
        waiting.append(entry)
        # An alert outranks a report; among equals the oldest goes first.
        waiting.sort(key=lambda value: (SEVERITY_ORDER.get(str(value.get("severity")), 0), value is entry))
        for value in waiting[:max(0, len(waiting) - MAX_WAITING)]:
            changed.append(_finish(value, "DROPPED", f"More than {MAX_WAITING} notifications waited for this channel"))
        _store(changed)
    return entry


def _finish(entry: dict[str, Any], status: str, error: str | None) -> dict[str, Any]:
    entry.update(status=status, error=error, finishedAt=pc.stamp())
    if status not in RESENDABLE:
        entry.pop("event", None)
    return entry


def late_event(entry: dict[str, Any]) -> dict[str, Any]:
    """The event to send; after a delay it says when it happened."""
    event = entry["event"]
    if (pc.age_seconds(entry.get("queuedAt")) or 0) < LATE_SECONDS:
        return event
    return {**event, "delayed": True, "queuedAt": entry["queuedAt"], "fields": {**(event.get("fields") or {}), "Happened at": entry["queuedAt"]}}


def summary_event(entries: list[dict[str, Any]]) -> dict[str, Any]:
    worst = max((str(entry.get("severity") or "info") for entry in entries), key=lambda value: SEVERITY_ORDER.get(value, 0))
    lines = [f"{entry.get('queuedAt')}  [{str(entry.get('severity') or 'info').upper()}] {entry.get('title')}" for entry in entries]
    return {"kind": "summary", "severity": worst, "title": f"{len(entries)} notifications from the time this channel was not reachable",
            "text": "\n".join(lines), "fields": {}, "delayed": True}


def retry_waiting() -> dict[str, int]:
    """Try the channels that are due: the oldest message first, the rest only when it arrived."""
    result = {"delivered": 0, "waiting": 0}
    with _RETRY_LOCK:
        groups: dict[str, list[dict[str, Any]]] = {}
        for value in pc.load(DELIVERIES_FILE, []):
            if value.get("status") == "WAITING" and value.get("id") not in _LIVE:
                groups.setdefault(str(value.get("channelId")), []).append(value)
        if not groups:
            return result
        known = {value.get("id"): value for value in channels()}
        for channel_id, entries in groups.items():
            channel = known.get(channel_id)
            closed = []
            for entry in entries:
                if channel is None:
                    closed.append(_finish(entry, "FAILED", "Channel was deleted"))
                elif not channel.get("enabled", True):
                    closed.append(_finish(entry, "FAILED", "Channel was switched off"))
                elif not isinstance(entry.get("event"), dict):
                    closed.append(_finish(entry, "FAILED", "The message is no longer stored"))
                elif (pc.age_seconds(entry.get("keepFrom") or entry.get("queuedAt")) or 0) > float(SETTINGS["keepHours"]) * 3600:
                    closed.append(_finish(entry, "EXPIRED", f"The channel was not reachable for {SETTINGS['keepHours']:g} hours"))
            if closed:
                _store(closed)
                entries = [entry for entry in entries if entry["status"] == "WAITING"]
            down = outage(channel_id)
            if entries and (down is None or time.monotonic() >= down.get("next", 0.0)):
                result["delivered"] += _send_waiting(channel, entries)
            result["waiting"] += sum(entry["status"] == "WAITING" for entry in entries)
    return result


def _send_waiting(channel: dict[str, Any], entries: list[dict[str, Any]]) -> int:
    summarize = channel["type"] in {"slack", "teams", "email"} and len(entries) > SUMMARY_ABOVE
    size = SUMMARY_LINES if summarize else 1
    done = 0
    for start in range(0, min(len(entries), RETRY_BATCH), size):
        part = entries[start:start + size]
        event = summary_event(part) if len(part) > 1 else late_event(part[0])
        for entry in part:
            entry["attempts"] = int(entry.get("attempts") or 0) + 1
        try:
            code = deliver_once(channel, event, part[0]["id"])
        except DeliveryError as error:
            if error.retryable:
                _note_failure(channel["id"], str(error)[:300])
                for entry in entries:
                    entry["error"] = str(error)[:300]
                _store(entries)
                return done
            _store([_finish(entry, "FAILED", str(error)[:300]) for entry in part])
            continue
        except Exception as error:  # an unexpected bug must not stop the other messages
            LOG.exception("Notification delivery failed")
            _store([_finish(entry, "FAILED", f"Internal error: {type(error).__name__}") for entry in part])
            continue
        for entry in part:
            entry["responseCode"] = code
            _finish(entry, "DELIVERED", None)
            if len(part) > 1:
                entry["summary"] = True
        _store(part)
        _note_success(channel["id"])
        done += len(part)
    return done


def recover() -> int:
    """After a restart: messages that were not finished wait for the first retry pass."""
    with pc.core().STATE_LOCK:
        values = [value for value in pc.load(DELIVERIES_FILE, [])
                  if value.get("status") in {"QUEUED", "RETRYING"} and value.get("id") not in _LIVE]
        for value in values:
            if isinstance(value.get("event"), dict):
                value.update(status="WAITING", error="The Control Plane restarted before this was sent")
            else:
                _finish(value, "FAILED", "The Control Plane restarted before this was sent")
        if values:
            _store(values)
    return len(values)


def _retry_loop() -> None:
    while not _RETRY["stop"]:
        try:
            retry_waiting()
        except Exception:
            LOG.exception("Notification retry failed")
        _RETRY_WAKE.wait(5.0)
        _RETRY_WAKE.clear()


def start() -> None:
    """Startup of the Control Plane: pick up unfinished messages and keep retrying."""
    recover()
    with _WORKER_LOCK:
        if _RETRY["thread"] is None or not _RETRY["thread"].is_alive():
            _RETRY.update(stop=False, thread=threading.Thread(target=_retry_loop, name="mina-notifications-retry", daemon=True))
            _RETRY["thread"].start()


def stop() -> None:
    thread, _RETRY["stop"] = _RETRY["thread"], True
    _RETRY_WAKE.set()
    if thread is not None:
        thread.join(2.0)


def process(job: dict[str, Any]) -> dict[str, Any]:
    entry = job["entry"]
    entry["event"] = job["event"]
    channel = next((value for value in channels() if value.get("id") == entry["channelId"]), None)
    if channel is None:
        record_delivery(_finish(entry, "FAILED", "Channel was deleted"))
        return entry
    test = job["event"].get("kind") == "test"  # somebody waits for the answer: tried now, and never later
    down = None if test else outage(channel["id"])
    if down is not None:
        park(entry, down.get("error"))
        if time.monotonic() - down.get("tried", 0.0) >= float(SETTINGS["retrySeconds"]):
            try_again_now(channel["id"])  # something new to say: worth a look whether the channel is back
        return entry
    attempts = max(1, int(SETTINGS["attempts"]))
    for attempt in range(1, attempts + 1):
        entry["attempts"] = attempt
        try:
            code = deliver_once(channel, job["event"], entry["id"])
            entry["responseCode"] = code
            _finish(entry, "DELIVERED", None)
            _note_success(channel["id"])
            break
        except DeliveryError as error:
            if not error.retryable:
                _finish(entry, "FAILED", str(error)[:300])
                break
            if attempt == attempts:
                _note_failure(channel["id"], str(error)[:300])
                if not test:
                    return park(entry, str(error))
                _finish(entry, "FAILED", str(error)[:300])
                break
            entry.update(status="RETRYING", error=str(error)[:300])
            record_delivery(entry)
            time.sleep(min(60.0, SETTINGS["backoffSeconds"] * (2 ** (attempt - 1))))
        except Exception as error:  # an unexpected bug must not kill the worker
            LOG.exception("Notification delivery failed")
            _finish(entry, "FAILED", f"Internal error: {type(error).__name__}")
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
            _LIVE.discard(job["entry"]["id"])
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
    severity, alert = event.get("severity"), event.get("alert")
    if isinstance(alert, dict) and alert.get("phase") == "resolved":
        severity = alert.get("severity") or severity  # whoever was told about the problem is told that it ended
    return SEVERITY_ORDER.get(str(severity or "info"), 0) >= SEVERITY_ORDER.get(channel.get("minSeverity", "info"), 0)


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
    event = json.loads(json.dumps(event, default=str))  # it is stored until it is delivered
    known = channels()
    selected = [value for value in known if (channel_ids is None or value.get("id") in channel_ids)
                and (force or wants(value, event))]
    identifiers = []
    for channel in selected:
        entry = {"id": pc.new_id(), "channelId": channel["id"], "channelName": channel.get("name"), "channelType": channel.get("type"),
                 "eventKind": event.get("kind"), "title": pc.text(event.get("title"), 200), "severity": event.get("severity", "info"),
                 "status": "QUEUED", "attempts": 0, "queuedAt": pc.stamp(), "event": event}
        _LIVE.add(entry["id"])
        record_delivery(entry)  # before a worker has it: a crash now does not lose it
        with _IDLE:
            _WORKER["busy"] += 1
        try:
            _QUEUE.put_nowait({"entry": entry, "event": event})
        except queue.Full:
            with _IDLE:
                _WORKER["busy"] -= 1
            _LIVE.discard(entry["id"])
            park(entry, "Many notifications at once: this one waits for its turn")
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


def delivery_states() -> dict[str, dict[str, Any]]:
    """Per channel: how many messages wait since when, the next attempt, and the last one that arrived."""
    output: dict[str, dict[str, Any]] = {}
    for entry in pc.load(DELIVERIES_FILE, []):
        value = output.setdefault(str(entry.get("channelId")), {"waiting": 0})
        if entry.get("status") == "WAITING":
            value["waiting"] += 1
            value.setdefault("waitingSince", entry.get("queuedAt"))
            value["error"] = entry.get("error")
        elif entry.get("status") == "DELIVERED":
            value["lastDeliveredAt"] = entry.get("finishedAt")
    for channel_id, value in output.items():
        down = outage(channel_id)
        if value["waiting"]:
            value["nextAttemptAt"] = (down or {}).get("nextAt")
    return output


def waiting_count() -> int:
    return sum(value["waiting"] for value in delivery_states().values())


# --------------------------------------------------------------------------- API

def register(router: APIRouter) -> None:
    @router.get("/notification-channels")
    def list_channels(request: Request):
        pc.require_technology(request)
        states = delivery_states()
        return [{**public(value), "delivery": states.get(value.get("id")) or {"waiting": 0}} for value in channels()]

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
        try_again_now(channel_id)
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
        return [public_delivery(value) for value in list(reversed(values))[:min(max(limit, 1), DELIVERY_LIMIT)]]

    @router.post("/notification-channels/{channel_id}/retry")
    def retry_channel(channel_id: str, request: Request):
        """Try the messages that wait for this channel now."""
        identity = pc.require_technology(request)
        if not any(value.get("id") == channel_id for value in channels()):
            raise HTTPException(404, "Notification channel not found")
        try_again_now(channel_id)
        retry_waiting()
        value = delivery_states().get(channel_id) or {"waiting": 0}
        pc.audit("notification.channel.retry", channel_id, f"{value['waiting']} still waiting", identity=identity)
        return value

    @router.post("/notification-deliveries/{delivery_id}/resend")
    def resend(delivery_id: str, request: Request):
        """Send a notification again that was given up (for example after the channel was corrected)."""
        identity = pc.require_technology(request)
        with _RETRY_LOCK, pc.core().STATE_LOCK:
            entry = next((value for value in pc.load(DELIVERIES_FILE, []) if value.get("id") == delivery_id), None)
            if entry is None:
                raise HTTPException(404, "Notification not found")
            if not public_delivery(entry)["canResend"]:
                raise HTTPException(409, "Only a notification that was given up can be sent again")
            if not any(value.get("id") == entry["channelId"] and value.get("enabled", True) for value in channels()):
                raise HTTPException(409, "The channel of this notification is deleted or switched off")
            entry.update(status="WAITING", error=None, keepFrom=pc.stamp())
            entry.pop("finishedAt", None)
            record_delivery(entry)
        pc.audit("notification.resend", delivery_id, pc.text(entry.get("title"), 200), identity=identity)
        try_again_now(entry["channelId"])
        retry_waiting()
        return public_delivery(next((value for value in pc.load(DELIVERIES_FILE, []) if value.get("id") == delivery_id), entry))
