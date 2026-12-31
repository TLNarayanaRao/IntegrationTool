"""The "Awaiting my approval" inbox: one list of everything the caller may approve now.

``GET /api/change-control/inbox`` aggregates

* change requests in PENDING_APPROVAL,
* promotions in PENDING_APPROVAL (a release waiting for approval is shown as
  the release, approved through its promotion),
* staged rollouts in WAITING_APPROVAL (the next wave needs a promote),

and keeps only the items the caller can decide on: the same approver rules as
the approve endpoints (Technology Team or the team's ``Release Approver`` role;
Application Manager for rollout waves), not the requester unless the policy or
stage allows self-approval, and not someone who already decided. Every item
names the existing endpoints that approve or reject it; nothing is decided here.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from . import change_requests, promotions, releases, rollouts
from . import prod_common as pc


def decided(identity: dict[str, Any], approvals: list[dict[str, Any]]) -> bool:
    return any(promotions.same_person(identity, value.get("by") or {}) for value in approvals or [])


def change_items(identity: dict[str, Any]) -> list[dict[str, Any]]:
    output = []
    for record in change_requests.requests():
        if record.get("status") != "PENDING_APPROVAL" or not change_requests.visible(identity, record):
            continue
        if not change_requests.can_approve(pc.as_team(identity, record.get("teamId")), record) or decided(identity, record.get("approvals") or []):
            continue
        if promotions.same_person(identity, record.get("requestedBy") or {}) and not record.get("allowSelfApproval"):
            continue
        summary = change_requests.summary(record)
        output.append({"type": "change", "id": record["id"], "title": record.get("title"), "teamId": record.get("teamId"),
                       "requestedBy": summary["requestedBy"], "requestedAt": record.get("requestedAt"),
                       "approvals": summary["approvals"], "requiredApprovals": summary["requiredApprovals"],
                       "risk": record.get("risk"), "ticket": record.get("ticket"), "scheduledFor": record.get("scheduledFor"),
                       "notAfter": record.get("notAfter"), "applications": summary["applications"],
                       "environments": summary["environments"], "protected": summary["protected"],
                       "detail": f"{summary['actions']} action(s)",
                       "approvePath": f"/api/change-control/requests/{record['id']}/approve",
                       "rejectPath": f"/api/change-control/requests/{record['id']}/reject", "rejectNeedsReason": True})
    return output


def promotion_items(identity: dict[str, Any]) -> list[dict[str, Any]]:
    pending_releases = {value.get("promotionId"): value for value in releases.releases()
                        if value.get("status") == "PENDING_APPROVAL" and value.get("promotionId")}
    stages = {stage["name"]: stage for stage in promotions.pipeline()["stages"]}
    output = []
    for promotion in promotions.promotions():
        if promotion.get("status") != "PENDING_APPROVAL" or not promotions.visible(identity, promotion):
            continue
        if not promotions.can_approve(pc.as_team(identity, promotion.get("teamId")), promotion) or decided(identity, promotion.get("approvals") or []):
            continue
        stage = stages.get(promotion.get("toStage")) or {}
        if promotions.same_person(identity, promotion.get("requestedBy") or {}) and not stage.get("allowSelfApproval"):
            continue
        approvals = sum(value.get("decision") == "approve" for value in promotion.get("approvals") or [])
        release = pending_releases.get(promotion["id"])
        failed = [check["check"] for check in promotion.get("checks") or [] if not check.get("passed")]
        item = {"type": "release" if release else "promotion", "id": release["id"] if release else promotion["id"],
                "promotionId": promotion["id"], "teamId": promotion.get("teamId"),
                "title": (f"Release {promotion['packageId']} to {release.get('environment')}" if release
                          else f"Promote {promotion['packageId']} to {promotion.get('toStage')}"),
                "requestedBy": (promotion.get("requestedBy") or {}).get("name"), "requestedAt": promotion.get("requestedAt"),
                "approvals": approvals, "requiredApprovals": promotion.get("requiredApprovals"),
                "packageId": promotion.get("packageId"), "environments": [promotion.get("targetEnvironment")],
                "detail": promotion.get("comment") or "", "failedChecks": failed,
                "approvePath": f"/api/production/promotions/{promotion['id']}/approve",
                "rejectPath": f"/api/production/promotions/{promotion['id']}/reject", "rejectNeedsReason": False}
        if release:
            item.update(source=(release.get("source") or {}).get("runUrl") or (release.get("source") or {}).get("commit") or "")
        output.append(item)
    return output


def rollout_items(identity: dict[str, Any]) -> list[dict[str, Any]]:
    output = []
    for rollout in rollouts.rollouts():
        if rollout.get("status") != "WAITING_APPROVAL" or not pc.reads_team(identity, rollout.get("teamId")):
            continue
        if not pc.is_technology(identity) and "Application Manager" not in (pc.as_team(identity, rollout.get("teamId")).get("roles") or []):
            continue  # the roles of the rollout's own team decide
        pending = rollout.get("request")
        if pending and pending.get("id") != (rollout.get("handledRequest") or {}).get("id"):
            continue  # a promote or abort is already queued for the runner
        waves = rollout.get("waves") or []
        current = int(rollout.get("currentWave") or 0)
        output.append({"type": "rollout", "id": rollout["id"], "title": f"Next wave of {rollout.get('name')}",
                       "teamId": rollout.get("teamId"), "requestedBy": (rollout.get("createdBy") or {}).get("name"),
                       "requestedAt": rollout.get("updatedAt") or rollout.get("createdAt"),
                       "packageId": rollout.get("targetPackageId"),
                       "detail": f"Wave {current + 1} of {len(waves)} passed its gates; promote to start wave {current + 2}",
                       "approvePath": f"/api/production/rollouts/{rollout['id']}/promote",
                       "rejectPath": f"/api/production/rollouts/{rollout['id']}/abort", "rejectNeedsReason": False,
                       "rejectLabel": "Abort"})
    return output


def inbox(identity: dict[str, Any]) -> dict[str, Any]:
    items = change_items(identity) + promotion_items(identity) + rollout_items(identity)
    items.sort(key=lambda value: pc.parse_time(value.get("requestedAt")) or pc.utcnow())
    counts: dict[str, int] = {}
    for item in items:
        counts[item["type"]] = counts.get(item["type"], 0) + 1
    return {"time": pc.stamp(), "count": len(items), "counts": counts, "items": items}


def register(router: APIRouter) -> None:
    @router.get("/inbox")
    def approvals_inbox(request: Request):
        """Everything waiting for the caller's approval (change requests, promotions, releases, rollout waves)."""
        return inbox(pc.caller(request))
