"""Access reviews: confirm on a schedule who still needs access, and remove the rest.

Starting a review takes a list of everything that gives access now: team access
keys, service accounts and directory groups. For each one a Technology Team
member chooses Keep or Remove. Remove works at once, through the same functions
as the Governance and Realms pages. A finished review is kept, unchanged, as
evidence. The admin key and machine agent keys are rotated, not reviewed.
"""
from __future__ import annotations

import csv
import io
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import governance, realms
from . import ops_common as oc
from . import prod_common as pc

STORE_FILE = "access-reviews.json"
MAX_KEPT = 60
KINDS = {"team-token": "Team access key", "service-account": "Service account", "directory-group": "Directory group"}


class StartRequest(BaseModel):
    name: str = Field(min_length=3, max_length=160)
    dueDays: int = Field(default=14, ge=1, le=180)


class DecisionRequest(BaseModel):
    decision: Literal["keep", "remove"]
    note: str = Field(default="", max_length=500)


def reviews() -> list[dict[str, Any]]:
    return pc.load(STORE_FILE, [])


def current_access() -> list[dict[str, Any]]:
    rows = [{"id": row["credentialId"], "kind": row["kind"], "name": row.get("name") or row["credentialId"], "teamId": row.get("teamId"),
             "access": sorted(str(value) for value in row.get("roles") or row.get("scopes") or []),
             "createdAt": row.get("createdAt"), "lastUsedAt": row.get("lastSeenAt"), "idleDays": row.get("idleDays"), "unused": bool(row.get("stale"))}
            for row in governance.credential_inventory() if row.get("kind") in KINDS and row.get("status") == "ACTIVE"]
    names = {realm["id"]: realm.get("name") or realm["id"] for realm in realms.realms()}
    rows += [{"id": f"directory-group:{value['id']}", "kind": "directory-group", "name": f"{value.get('name')} ({names.get(value['realmId'], value['realmId'])})",
              "teamId": value.get("teamId"), "access": realms.mapping_roles(value), "createdAt": value.get("createdAt"),
              "lastUsedAt": None, "idleDays": None, "unused": False}
             for value in realms.group_mappings() if value.get("status", "ACTIVE") == "ACTIVE"]
    return sorted(rows, key=lambda row: (not row["unused"], str(row["teamId"]), row["kind"], str(row["name"]).lower()))


def summary(value: dict[str, Any]) -> dict[str, Any]:
    items, due = value["items"], pc.parse_time(value["dueAt"])
    return {key: value.get(key) for key in ("id", "name", "startedAt", "startedBy", "dueAt", "completedAt", "completedBy")} | {
        "total": len(items), "kept": sum(item.get("decision") == "keep" for item in items),
        "removed": sum(item.get("decision") == "remove" for item in items), "waiting": sum(not item.get("decision") for item in items),
        "overdue": bool(not value.get("completedAt") and due is not None and due < pc.utcnow())}


def _open(values: list[dict[str, Any]], review_id: str) -> dict[str, Any]:
    value = next((row for row in values if row["id"] == review_id), None)
    if value is None:
        raise HTTPException(404, "Access review not found")
    if value.get("completedAt"):
        raise HTTPException(409, "This review is finished and can no longer be changed")
    return value


def _own_access(identity: dict[str, Any], item: dict[str, Any]) -> bool:
    """Whether removing this item could take away the reviewer's own way in."""
    if item["kind"] != "directory-group":
        return governance.credential_of(identity, True)[0] == item["id"]
    if item.get("teamId") != pc.core().TECHNOLOGY_TEAM_ID or not identity.get("sessionId"):
        return False
    session = next((value for value in realms.sessions() if value.get("id") == identity["sessionId"]), {})
    mapping = next((value for value in realms.group_mappings() if f"directory-group:{value['id']}" == item["id"]), {})
    return realms.normalize_dn(mapping.get("groupDn")) in {realms.normalize_dn(dn) for dn in session.get("groupDns") or []}


def _remove(item: dict[str, Any], request: Request) -> str:
    """Remove the access; the result says if someone else already had."""
    if item["id"] not in {row["id"] for row in current_access()}:
        return "Already removed"
    identity = pc.caller(request)
    if _own_access(identity, item):
        raise HTTPException(409, "This is the access you are signed in with. Ask another Technology Team member to review it")
    if item["kind"] == "directory-group":
        pc.core().delete_principal(item["id"].partition(":")[2], request)
    else:
        governance.revoke_credential_by_id(item["id"], identity)
    return "Removed"


def _cell(value: Any) -> str:
    """Spreadsheet programs run a cell that starts like a formula."""
    text = str(value if value is not None else "")
    return f"'{text}" if text[:1] in "=+-@\t\r" and text else text


def register(router: APIRouter) -> None:
    @router.get("/access-reviews")
    def list_reviews(request: Request):
        pc.require_technology(request)
        rows = [summary(value) for value in reversed(reviews())]
        finished = next((row for row in rows if row["completedAt"]), None)
        return {"reviews": rows, "lastCompletedAt": (finished or {}).get("completedAt"), "accessCount": len(current_access())}

    @router.post("/access-reviews")
    def start(payload: StartRequest, request: Request):
        identity = pc.require_technology(request)
        name = pc.text(payload.name, 160)
        if len(name) < 3:
            raise HTTPException(422, "Give the review a name")
        with oc.lock():
            values = reviews()
            if any(not value.get("completedAt") for value in values):
                raise HTTPException(409, "Finish the open review before starting another")
            items = current_access()
            if not items:
                raise HTTPException(409, "There is nothing to review: no team keys, service accounts or directory groups give access")
            value = {"id": pc.new_id(), "name": name, "startedAt": pc.stamp(), "startedBy": pc.actor(identity)["name"],
                     "dueAt": pc.stamp(pc.utcnow() + timedelta(days=payload.dueDays)), "items": items}
            pc.save(STORE_FILE, [*values, value][-MAX_KEPT:])
        pc.audit("access-review.start", value["id"], f"{name}: {len(items)} item(s)", identity=identity)
        return {**value, **summary(value)}

    @router.get("/access-reviews/{review_id}")
    def get_review(review_id: str, request: Request):
        pc.require_technology(request)
        value = next((row for row in reviews() if row["id"] == review_id), None)
        if value is None:
            raise HTTPException(404, "Access review not found")
        return {**value, **summary(value)}

    @router.post("/access-reviews/{review_id}/items/{item_id}")
    def decide(review_id: str, item_id: str, payload: DecisionRequest, request: Request):
        identity = pc.require_technology(request)
        with oc.lock():
            values = reviews()
            value = _open(values, review_id)
            item = next((row for row in value["items"] if row["id"] == item_id), None)
            if item is None:
                raise HTTPException(404, "This access is not part of the review")
            if item.get("decision") == "remove":
                raise HTTPException(409, "This access was already removed. Create new access if it is needed after all")
            result = _remove(item, request) if payload.decision == "remove" else "Kept"
            item.update(decision=payload.decision, note=pc.text(payload.note, 500), result=result, decidedAt=pc.stamp(),
                        decidedBy=pc.actor(identity)["name"])
            pc.save(STORE_FILE, values)
        pc.audit(f"access-review.{payload.decision}", item_id, f"{value['name']}: {item['name']}", identity=identity)
        return {**value, **summary(value)}

    @router.post("/access-reviews/{review_id}/complete")
    def complete(review_id: str, request: Request):
        identity = pc.require_technology(request)
        with oc.lock():
            values = reviews()
            value = _open(values, review_id)
            waiting = summary(value)["waiting"]
            if waiting:
                raise HTTPException(409, f"{waiting} item(s) still need a decision")
            value.update(completedAt=pc.stamp(), completedBy=pc.actor(identity)["name"])
            pc.save(STORE_FILE, values)
        pc.audit("access-review.complete", review_id, value["name"], identity=identity)
        return {**value, **summary(value)}

    @router.get("/access-reviews/{review_id}/export")
    def export(review_id: str, request: Request):
        value = get_review(review_id, request)
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(["Review", "Kind", "Name", "Team", "Access", "Created", "Last used", "Decision", "Result", "Decided by", "Decided at", "Note"])
        for item in value["items"]:
            writer.writerow([_cell(cell) for cell in (
                value["name"], KINDS[item["kind"]], item["name"], item.get("teamId"), ", ".join(item["access"]), item.get("createdAt"),
                item.get("lastUsedAt"), item.get("decision") or "waiting", item.get("result"), item.get("decidedBy"), item.get("decidedAt"), item.get("note"))])
        return Response(("\ufeff" + stream.getvalue()).encode("utf-8", "replace"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="access-review-{value["startedAt"][:10]}.csv"', "Cache-Control": "no-store"})
