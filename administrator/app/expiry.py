"""Certificate, secret and credential expiry tracking.

Operators register what expires (TLS certificates, partner certificates, API
keys, passwords with rotation dates). A PEM certificate can be uploaded so the
expiry date, subject and fingerprint are read from it; the PEM itself is not
stored. Delivery-team access tokens with an expiry are tracked automatically.
The ``certificate-expiry`` alert metric reads :func:`inventory`.
"""
from __future__ import annotations

from datetime import timezone
from typing import Any, Literal

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import prod_common as pc

ITEMS_FILE = "expiry-items.json"
WARNING_DAYS = 30


class ExpiryRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    kind: Literal["certificate", "secret", "api-key", "password", "license", "other"] = "certificate"
    expiresAt: str | None = None
    certificatePem: str | None = Field(default=None, max_length=65536)
    owner: str = Field(default="", max_length=160)
    dataPlaneId: str | None = Field(default=None, max_length=160)
    deploymentId: str | None = Field(default=None, max_length=160)
    notes: str = Field(default="", max_length=1000)
    warningDays: int = Field(default=WARNING_DAYS, ge=1, le=365)


def certificate_facts(pem: str) -> dict[str, Any]:
    try:
        certificate = x509.load_pem_x509_certificate(pem.encode())
    except ValueError as error:
        raise HTTPException(422, "certificatePem is not a PEM-encoded X.509 certificate") from error
    expires = getattr(certificate, "not_valid_after_utc", None) or certificate.not_valid_after.replace(tzinfo=timezone.utc)
    return {"expiresAt": expires.isoformat(), "subject": certificate.subject.rfc4514_string()[:500],
            "issuer": certificate.issuer.rfc4514_string()[:500],
            "fingerprintSha256": certificate.fingerprint(hashes.SHA256()).hex(), "serialNumber": format(certificate.serial_number, "x")}


def classify(item: dict[str, Any]) -> dict[str, Any]:
    expires = pc.parse_time(item.get("expiresAt"))
    if expires is None:
        return {**item, "daysRemaining": None, "status": "UNKNOWN"}
    days = round((expires - pc.utcnow()).total_seconds() / 86400, 2)
    warning = int(item.get("warningDays") or WARNING_DAYS)
    return {**item, "daysRemaining": days, "status": "EXPIRED" if days <= 0 else "EXPIRING" if days <= warning else "OK"}


def inventory() -> list[dict[str, Any]]:
    values = [classify(item) for item in pc.load(ITEMS_FILE, [])]
    for token in pc.core().read_json(pc.core().TOKENS_FILE, []):
        if token.get("status") != "ACTIVE" or not token.get("expiresAt"):
            continue
        values.append(classify({"id": f"token:{token.get('id')}", "name": f"Access token {token.get('name') or token.get('id')}",
                                "kind": "api-key", "expiresAt": token.get("expiresAt"), "owner": token.get("teamId"),
                                "source": "team-token", "warningDays": 14}))
    return sorted(values, key=lambda item: (item["daysRemaining"] is None, item["daysRemaining"] or 0))


def register(router: APIRouter) -> None:
    @router.get("/expiry")
    def list_items(request: Request):
        pc.require_technology(request)
        return inventory()

    @router.post("/expiry")
    def create_item(payload: ExpiryRequest, request: Request):
        identity = pc.require_technology(request)
        facts: dict[str, Any] = {}
        if payload.certificatePem:
            facts = certificate_facts(payload.certificatePem)
        elif payload.expiresAt:
            facts = {"expiresAt": pc.require_time(payload.expiresAt, "expiresAt").isoformat()}
        else:
            raise HTTPException(422, "Provide expiresAt or a PEM certificate")
        item = {"id": pc.new_id(), **payload.model_dump(exclude={"certificatePem", "expiresAt"}), **facts,
                "source": "certificate" if payload.certificatePem else "manual", "createdBy": identity.get("name"),
                "createdAt": pc.stamp()}
        with pc.core().STATE_LOCK:
            values = pc.load(ITEMS_FILE, [])
            if len(values) >= 2000:
                raise HTTPException(409, "At most 2000 expiry items can be tracked")
            values.append(item)
            pc.save(ITEMS_FILE, values)
        pc.audit("expiry.track", item["id"], f"{item['kind']} {item['name']} expires {item['expiresAt']}", identity=identity)
        return classify(item)

    @router.delete("/expiry/{item_id}")
    def delete_item(item_id: str, request: Request):
        identity = pc.require_technology(request)
        with pc.core().STATE_LOCK:
            values = pc.load(ITEMS_FILE, [])
            remaining = [value for value in values if value.get("id") != item_id]
            if len(values) == len(remaining):
                raise HTTPException(404, "Tracked item not found")
            pc.save(ITEMS_FILE, remaining)
        pc.audit("expiry.untrack", item_id, identity=identity)
        return {"deleted": True, "id": item_id}
