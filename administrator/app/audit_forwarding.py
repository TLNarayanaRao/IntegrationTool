"""Forward the audit trail to a SIEM (Technology Team).

Targets: an HTTPS endpoint (a JSON array per batch, or Splunk HTTP Event
Collector events) or a syslog server (RFC 5424 over UDP, TCP or TLS). Events
are read from the stored audit trail after the last one that was accepted, so
an outage or a restart delays them instead of losing them. The core trail keeps
5000 events; when more than that arrive during an outage the status says events
were missed (the audit ledger still has them).

Delivery is at least once: a batch that timed out is sent again. Every event
carries its ``id`` for de-duplication.
"""
from __future__ import annotations

import json
import socket
import ssl
import threading
import time
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import notifications
from . import ops_common as oc
from . import prod_common as pc

CONFIG_FILE = "audit-forwarding.json"
STATE_FILE = "audit-forwarding-state.json"
BATCH = 200
MAX_BATCHES_PER_TICK = 5
SETTINGS = {"intervalSeconds": 10.0, "timeoutSeconds": 10.0}
_RAN = {"at": 0.0}
_LOCK = threading.Lock()
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class ForwardingRequest(BaseModel):
    enabled: bool = True
    type: Literal["https", "splunk", "syslog"] = "https"
    url: str = Field(default="", max_length=2048)
    # Sent as the Authorization header. None keeps the stored value, "" removes it.
    authorization: str | None = Field(default=None, max_length=4000)
    host: str = Field(default="", max_length=253)
    port: int = Field(default=6514, ge=1, le=65535)
    protocol: Literal["udp", "tcp", "tls"] = "tls"


def config() -> dict[str, Any]:
    return pc.load(CONFIG_FILE, {})


def public(value: dict[str, Any]) -> dict[str, Any]:
    return {key: item for key, item in value.items() if key != "secret"}


# ---------------------------------------------------------------- formats

def epoch(event: dict[str, Any]) -> float:
    moment = pc.parse_time(event.get("time"))
    return moment.timestamp() if moment else time.time()


def syslog_line(event: dict[str, Any], hostname: str) -> bytes:
    """RFC 5424, facility 13 (log audit); a refused or failed action is a warning."""
    severity = 6 if event.get("outcome") == "success" else 4
    moment = pc.parse_time(event.get("time")) or pc.utcnow()
    header = f"<{13 * 8 + severity}>1 {moment.isoformat(timespec='milliseconds').replace('+00:00', 'Z')} {hostname} MINA-Control-Plane - AUDIT -"
    # JSON escapes line breaks, so one audit event can never look like two syslog messages.
    return f"{header} {json.dumps(event, ensure_ascii=True, sort_keys=True)}".encode("ascii")


def send(value: dict[str, Any], batch: list[dict[str, Any]]) -> None:
    """Deliver one batch or raise notifications.DeliveryError."""
    if value["type"] == "syslog":
        return _send_syslog(value, batch)
    secret = pc.decrypt(value.get("secret")).get("authorization")
    headers = {"Authorization": secret} if secret else {}
    if value["type"] == "splunk":
        body = "\n".join(json.dumps({"time": epoch(event), "source": "mina-control-plane", "sourcetype": "mina:audit", "event": event})
                         for event in batch).encode()
    else:
        body = json.dumps(batch).encode()
    notifications._post(value["url"], body, headers)


def _send_syslog(value: dict[str, Any], batch: list[dict[str, Any]]) -> None:
    host, port, timeout = value["host"], int(value["port"]), SETTINGS["timeoutSeconds"]
    address = notifications.resolve_allowed(host, port)[0]
    lines = [syslog_line(event, socket.gethostname()[:255] or "-") for event in batch]
    try:
        if value["protocol"] == "udp":
            with socket.socket(socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_DGRAM) as sock:
                for line in lines:
                    sock.sendto(line[:65000], (address, port))
            return
        with socket.create_connection((address, port), timeout) as raw:
            sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host) if value["protocol"] == "tls" else raw
            with sock:
                sock.sendall(b"".join(b"%d %s" % (len(line), line) for line in lines))  # octet counting, RFC 6587 / 5425
    except ssl.SSLCertVerificationError as error:
        raise notifications.DeliveryError(f"TLS certificate not trusted: {error.verify_message}") from None
    except OSError as error:
        raise notifications.DeliveryError(f"{type(error).__name__}: could not reach {host}:{port}") from None


# --------------------------------------------------------------- forwarding

def forward(force: bool = False) -> dict[str, Any]:
    """Send events recorded since the last accepted one."""
    with _LOCK:
        value = config()
        if not value.get("enabled"):
            return {"sent": 0, "enabled": False}
        state = pc.load(STATE_FILE, {})
        if not force and time.time() < float(state.get("retryAt") or 0):
            return {"sent": 0, "waiting": True}
        events = pc.core().read_json(pc.core().AUDIT_FILE, [])
        position = next((index for index in range(len(events) - 1, -1, -1) if events[index].get("id") == state.get("lastId")), None)
        if position is None and state.get("lastId") and events:
            state["missedEvents"] = True
        pending, sent = events[(position + 1 if position is not None else 0):], 0
        if not pending:
            return {"sent": 0}
        try:
            for start in range(0, min(len(pending), BATCH * MAX_BATCHES_PER_TICK), BATCH):
                batch = pending[start:start + BATCH]
                send(value, batch)
                sent += len(batch)
                state.update(lastId=batch[-1]["id"], lastSentAt=pc.stamp(), error=None, failures=0, retryAt=0)
        except notifications.DeliveryError as error:
            failures = int(state.get("failures") or 0) + 1
            state.update(error=pc.text(error, 300), failures=failures, failedAt=pc.stamp(), retryAt=time.time() + min(900, 10 * 2 ** min(failures, 7)))
        state["sentTotal"] = int(state.get("sentTotal") or 0) + sent
        state["pending"] = len(pending) - sent
        pc.save(STATE_FILE, state)
        return {"sent": sent, "pending": state["pending"], "error": state.get("error")}


def maybe_forward() -> None:
    if time.monotonic() - _RAN["at"] < SETTINGS["intervalSeconds"] and _RAN["at"]:
        return
    _RAN["at"] = time.monotonic()
    forward()


def build(payload: ForwardingRequest) -> dict[str, Any]:
    existing = config()
    value: dict[str, Any] = {"enabled": payload.enabled, "type": payload.type}
    if payload.type == "syslog":
        host = payload.host.strip()
        if not host or any(character.isspace() or character in "/@?#" for character in host):
            raise HTTPException(422, "Give the syslog server's host name or address")
        notifications.validate_url(f"http://{f'[{host}]' if ':' in host else host}")
        return {**value, "host": host, "port": payload.port, "protocol": payload.protocol}
    url = notifications.validate_url(payload.url)
    target = urlsplit(url)
    if target.username or target.password or target.query:
        raise HTTPException(422, "Put credentials in the Authorization value, not in the URL")
    if target.scheme != "https" and target.hostname not in LOOPBACK:
        raise HTTPException(422, "Audit events are only sent over https")
    secrets = {}
    if payload.authorization:
        if any(character in payload.authorization for character in "\r\n"):
            raise HTTPException(422, "The Authorization value must be one line")
        secrets = {"authorization": payload.authorization.strip()}
    elif payload.authorization is None and existing.get("secret"):
        old = urlsplit(str(existing.get("url") or ""))
        if (old.scheme, old.netloc) != (target.scheme, target.netloc):
            # Otherwise changing the address would hand the stored credential to another server.
            raise HTTPException(422, "Enter the Authorization value again: the address changed")
        secrets = pc.decrypt(existing.get("secret"))
    return {**value, "url": url, "authorizationConfigured": bool(secrets), **({"secret": pc.encrypt(secrets)} if secrets else {})}


def register(router: APIRouter) -> None:
    @router.get("/audit-forwarding")
    def get_forwarding(request: Request):
        pc.require_technology(request)
        state = pc.load(STATE_FILE, {})
        return {"config": public(config()), "status": {key: state.get(key) for key in
                ("lastSentAt", "sentTotal", "pending", "error", "failedAt", "failures", "missedEvents")}}

    @router.put("/audit-forwarding")
    def save_forwarding(payload: ForwardingRequest, request: Request):
        identity = pc.require_technology(request)
        with _LOCK:
            value, before = build(payload), config()
            pc.save(CONFIG_FILE, value)
            state = pc.load(STATE_FILE, {})
            if not before:
                # Start with what happens from now on, not with up to 5000 old events.
                events = pc.core().read_json(pc.core().AUDIT_FILE, [])
                state["lastId"] = events[-1]["id"] if events else None
            state.update(error=None, failures=0, retryAt=0)
            pc.save(STATE_FILE, state)
        pc.audit("audit-forwarding.update", "audit-forwarding",
                 f"{value['type']} {'enabled' if value['enabled'] else 'disabled'} {value.get('host') or notifications.target_hint(value.get('url', ''))}",
                 identity=identity)
        return public(value)

    @router.post("/audit-forwarding/test")
    def test_forwarding(request: Request):
        identity = pc.require_technology(request)
        value = config()
        if not value:
            raise HTTPException(409, "Save the forwarding target first")
        try:
            send(value, [{"id": pc.new_id(), "time": pc.stamp(), "actor": pc.actor(identity)["name"], "teamId": identity.get("teamId"),
                          "action": "audit-forwarding.test", "target": "audit-forwarding", "outcome": "success", "detail": "Test event"}])
        except notifications.DeliveryError as error:
            raise HTTPException(502, f"The test event was not accepted: {error}") from None
        return {"accepted": True, "confirmed": value.get("protocol") != "udp"}

    @router.post("/audit-forwarding/send")
    def send_now(request: Request):
        pc.require_technology(request)
        return forward(force=True)

    @router.delete("/audit-forwarding")
    def delete_forwarding(request: Request):
        identity = pc.require_technology(request)
        with _LOCK:
            pc.save(CONFIG_FILE, {})
            pc.save(STATE_FILE, {})
        pc.audit("audit-forwarding.delete", "audit-forwarding", "", identity=identity)
        return {"deleted": True}
