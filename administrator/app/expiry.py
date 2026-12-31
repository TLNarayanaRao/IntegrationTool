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
    name: pc.Name = Field(min_length=1, max_length=160)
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


MANAGED_SOURCES = {"team-token", "service-account"}  # tracked automatically; renewed where they are issued


def inventory() -> list[dict[str, Any]]:
    from .governance import ACCOUNTS_FILE  # noqa: PLC0415 - governance is a large module; read its file only

    values = [classify(item) for item in pc.load(ITEMS_FILE, [])]
    for token in pc.core().read_json(pc.core().TOKENS_FILE, []):
        if token.get("status") != "ACTIVE" or not token.get("expiresAt"):
            continue
        values.append(classify({"id": f"token:{token.get('id')}", "name": f"Access token {token.get('name') or token.get('id')}",
                                "kind": "api-key", "expiresAt": token.get("expiresAt"), "owner": token.get("teamId"),
                                "source": "team-token", "warningDays": 14}))
    for account in pc.load(ACCOUNTS_FILE, []):
        if account.get("status") != "ACTIVE" or not account.get("expiresAt"):
            continue
        values.append(classify({"id": f"service-account:{account.get('id')}",
                                "name": f"Service account {account.get('name') or account.get('id')}",
                                "kind": "api-key", "expiresAt": account.get("expiresAt"), "owner": account.get("teamId"),
                                "source": "service-account", "warningDays": 14}))
    return sorted(values, key=lambda item: (item["daysRemaining"] is None, item["daysRemaining"] or 0))


def expiry_facts(payload: ExpiryRequest, current: dict[str, Any] | None = None) -> dict[str, Any]:
    """Expiry date (and certificate details) from a PEM, an explicit date, or the current item."""
    if payload.certificatePem:
        return {**certificate_facts(payload.certificatePem), "source": "certificate"}
    if payload.expiresAt:
        expires = pc.require_date(payload.expiresAt, "expiresAt")  # reminders and calendars add and subtract days
        return {"expiresAt": expires.isoformat(), "source": "manual"}
    if current is not None and current.get("expiresAt"):
        return {}
    raise HTTPException(422, "Provide expiresAt or a PEM certificate")


def register(router: APIRouter) -> None:
    @router.get("/expiry")
    def list_items(request: Request):
        pc.require_technology(request)
        return inventory()

    @router.post("/expiry")
    def create_item(payload: ExpiryRequest, request: Request):
        identity = pc.require_technology(request)
        facts = expiry_facts(payload)
        item = {"id": pc.new_id(), **payload.model_dump(exclude={"certificatePem", "expiresAt"}), **facts,
                "createdBy": identity.get("name"), "createdAt": pc.stamp()}
        with pc.core().STATE_LOCK:
            values = pc.load(ITEMS_FILE, [])
            if len(values) >= 2000:
                raise HTTPException(409, "At most 2000 expiry items can be tracked")
            values.append(item)
            pc.save(ITEMS_FILE, values)
        pc.audit("expiry.track", item["id"], f"{item['kind']} {item['name']} expires {item['expiresAt']}", identity=identity)
        return classify(item)

    @router.put("/expiry/{item_id}")
    def update_item(item_id: str, payload: ExpiryRequest, request: Request):
        """Edit a tracked item or renew it: a new PEM or expiresAt replaces the expiry date;
        without either the current date is kept. Access tokens and service accounts are
        renewed where they are issued (Teams, Governance) and show up here automatically."""
        identity = pc.require_technology(request)
        if any(item_id.startswith(f"{prefix}:") for prefix in ("token", "service-account")):
            raise HTTPException(409, "Access tokens and service accounts are tracked automatically; "
                                     "rotate or renew them in Teams or Governance")
        with pc.core().STATE_LOCK:
            values = pc.load(ITEMS_FILE, [])
            item = next((value for value in values if value.get("id") == item_id), None)
            if item is None:
                raise HTTPException(404, "Tracked item not found")
            facts = expiry_facts(payload, item)
            previous = item.get("expiresAt")
            if payload.expiresAt and not payload.certificatePem:
                # A typed date replaces the certificate: its details described the old one.
                for key in ("subject", "issuer", "fingerprintSha256", "serialNumber"):
                    item.pop(key, None)
            # Fields the request leaves out (dataPlaneId, deploymentId, ...) keep their values.
            item.update(**payload.model_dump(exclude={"certificatePem", "expiresAt"}, exclude_unset=True), **facts,
                        updatedAt=pc.stamp(), updatedBy=identity.get("name"))
            if item.get("expiresAt") != previous:
                item.update(renewedAt=pc.stamp(), renewedBy=identity.get("name"), previousExpiresAt=previous)
            pc.save(ITEMS_FILE, values)
        renewed = item.get("expiresAt") != previous
        pc.audit("expiry.renew" if renewed else "expiry.update", item_id,
                 f"{item['kind']} {item['name']} expires {item['expiresAt']}" + (f" (was {previous})" if renewed else ""),
                 identity=identity)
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
