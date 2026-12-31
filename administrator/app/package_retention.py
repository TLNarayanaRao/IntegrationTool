"""Package retention: remove old, unused package versions from the repository.

CI pipelines upload a package for every build, so the repository (and the
Control Plane's disk) grows without bound. The policy keeps, per team and
artifact, the newest ``keepVersions`` versions and everything younger than
``minAgeDays``, and never removes a version that is

* used by a deployment (any state but UNDEPLOYED; UNDEPLOYED too unless
  ``protectUndeployed`` is off, so their backups stay restorable),
* the previous version of a deployment (its rollback / revert target),
* the target or previous version of an active or recent (30 days) rollout,
* in an open promotion or release, or needed by an open change request,
* pinned in the policy (``"<teamId>/<artifact>:<version>"``).

``GET`` previews; ``POST .../apply`` deletes (``dryRun`` defaults to true) with
the normal package-delete path, so every removal is audited per package.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import change_requests, promotions, rollouts
from . import prod_common as pc

POLICY_FILE = "package-retention.json"
DEFAULT_POLICY = {"keepVersions": 5, "minAgeDays": 14, "protectUndeployed": True, "pinned": []}
APPLY_LIMIT = 200


class PolicyRequest(BaseModel):
    keepVersions: int = Field(default=5, ge=1, le=1000)
    minAgeDays: int = Field(default=14, ge=0, le=3650)
    protectUndeployed: bool = True
    pinned: list[str] = Field(default_factory=list, max_length=500)


class ApplyRequest(BaseModel):
    dryRun: bool = True
    teamId: str | None = Field(default=None, max_length=160)
    packageIds: list[str] = Field(default_factory=list, max_length=APPLY_LIMIT)


def policy() -> dict[str, Any]:
    stored = pc.load(POLICY_FILE, {})
    return {**DEFAULT_POLICY, **{key: value for key, value in stored.items() if key in DEFAULT_POLICY}}


def _previous_versions() -> set[tuple[str, str]]:
    """(team, packageId) a live deployment ran before its current version (its revert target)."""
    core = pc.core()
    live = {item["id"]: item for item in core.read_json(core.DEPLOYMENTS_FILE, []) if item.get("id") and item.get("state") != "UNDEPLOYED"}
    history: dict[str, list[str]] = defaultdict(list)
    for revision in core.read_json(core.REVISIONS_FILE, []):
        if revision.get("assetType") != "deployment" or revision.get("assetId") not in live:
            continue
        package_id = (revision.get("snapshot") or {}).get("packageId")
        stack = history[revision["assetId"]]
        if package_id and (not stack or stack[-1] != package_id):
            stack.append(package_id)
    output = set()
    for deployment_id, stack in history.items():
        current = live[deployment_id].get("packageId")
        earlier = [value for value in stack if value != current]
        if earlier:
            output.add((live[deployment_id].get("teamId", core.TECHNOLOGY_TEAM_ID), earlier[-1]))
    return output


def protected_versions(settings: dict[str, Any]) -> dict[tuple[str, str], str]:
    core = pc.core()
    reasons: dict[tuple[str, str], str] = {}

    def protect(team: str | None, package_id: str | None, reason: str) -> None:
        if package_id:
            reasons.setdefault((team or core.TECHNOLOGY_TEAM_ID, package_id), reason)

    for item in core.read_json(core.DEPLOYMENTS_FILE, []):
        if item.get("state") != "UNDEPLOYED":
            protect(item.get("teamId"), item.get("packageId"), f"used by deployment {item.get('application')} ({item.get('state')})")
        elif settings.get("protectUndeployed", True):
            protect(item.get("teamId"), item.get("packageId"), f"referenced by undeployed {item.get('application')} (restorable)")
    for team, package_id in _previous_versions():
        protect(team, package_id, "rollback target of a running deployment")
    recent = pc.utcnow() - timedelta(days=30)
    for rollout in rollouts.rollouts():
        finished = pc.parse_time(rollout.get("finishedAt") or rollout.get("updatedAt"))
        if rollout.get("status") in rollouts.ACTIVE or (finished and finished >= recent):
            protect(rollout.get("teamId"), rollout.get("targetPackageId"), f"rollout {rollout.get('status')}")
            for entry in (rollout.get("deployments") or {}).values():
                protect(rollout.get("teamId"), entry.get("previousPackageId"), "previous version in a recent rollout")
    for promotion in promotions.promotions():
        if promotion.get("status") in promotions.OPEN:
            protect(promotion.get("teamId"), promotion.get("packageId"), f"promotion {promotion.get('status')}")
    try:
        from . import releases
        for release in releases.releases():
            if release.get("status") in releases.OPEN:
                protect(release.get("teamId"), release.get("packageId"), f"release {release.get('status')}")
    except Exception:  # pragma: no cover - releases not installed
        pass
    for (team, package_id), change in change_requests.needed_packages().items():
        protect(team, package_id, f"change request {change.get('title')} ({change.get('status')})")
    for pin in settings.get("pinned") or []:
        team, _, package_id = str(pin).partition("/")
        if package_id:
            protect(team, package_id, "pinned in the retention policy")
    return reasons


def preview(identity: dict[str, Any], team_id: str | None = None) -> dict[str, Any]:
    core = pc.core()
    settings = policy()
    readable = pc.readable_teams(identity)  # None: every team
    if team_id and readable is not None and team_id not in readable:
        raise HTTPException(403, "A delivery team can manage only its own packages")
    scope = team_id or (None if pc.is_technology(identity) else identity.get("teamId"))
    protected = protected_versions(settings)
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for package in core.package_inventory():
        team = package.get("teamId", core.TECHNOLOGY_TEAM_ID)
        if team_id and team != team_id or readable is not None and team not in readable:
            continue
        artifact = package.get("artifact") or str(package.get("packageId", "")).partition(":")[0]
        groups[(team, artifact)].append(package)
    keep_count, min_age = int(settings["keepVersions"]), int(settings["minAgeDays"])
    candidates, kept = [], []
    for (team, artifact), packages in sorted(groups.items()):
        packages.sort(key=lambda value: pc.parse_time(value.get("receivedAt")) or pc.utcnow(), reverse=True)
        for index, package in enumerate(packages):
            age = pc.age_seconds(package.get("receivedAt"))
            age_days = round(age / 86400, 1) if age is not None else None
            row = {"teamId": team, "packageId": package.get("packageId"), "artifact": artifact,
                   "version": package.get("version") or str(package.get("packageId", "")).partition(":")[2],
                   "applicationName": package.get("applicationName"), "receivedAt": package.get("receivedAt"),
                   "ageDays": age_days, "bytes": int(package.get("expandedBytes") or package.get("archiveBytes") or 0)}
            reason = protected.get((team, package.get("packageId")))
            if reason is None and index < keep_count:
                reason = f"one of the newest {keep_count} versions"
            if reason is None and (age_days is None or age_days < min_age):
                reason = f"younger than {min_age} days"
            if reason is None:
                candidates.append(row)
            else:
                kept.append({**row, "reason": reason})
    return {"policy": settings, "teamId": scope, "candidates": candidates, "kept": kept,
            "reclaimableBytes": sum(row["bytes"] for row in candidates), "checkedAt": pc.stamp()}


def apply(identity: dict[str, Any], payload: ApplyRequest) -> dict[str, Any]:
    core = pc.core()
    plan = preview(identity, payload.teamId)
    chosen = plan["candidates"]
    if payload.packageIds:
        wanted = set(payload.packageIds)
        chosen = [row for row in chosen if row["packageId"] in wanted or f"{row['teamId']}/{row['packageId']}" in wanted]
    chosen = chosen[:APPLY_LIMIT]
    if payload.dryRun:
        return {"dryRun": True, "wouldDelete": chosen, "reclaimableBytes": sum(row["bytes"] for row in chosen)}
    request = pc.service_request(identity)
    deleted, errors = [], []
    for row in chosen:
        artifact, version = row["packageId"].partition(":")[0], row["packageId"].partition(":")[2]
        try:
            with core.STATE_LOCK:
                # Re-check under the lock: a deployment or rollout may have started using it meanwhile.
                if (row["teamId"], row["packageId"]) in protected_versions(policy()):
                    errors.append({"packageId": row["packageId"], "teamId": row["teamId"], "error": "now in use; kept"})
                    continue
                core._delete_package(artifact, version, request, row["teamId"])
            deleted.append(row)
        except HTTPException as error:
            errors.append({"packageId": row["packageId"], "teamId": row["teamId"], "error": pc.text(error.detail, 300)})
    pc.audit("package-retention.apply", "package-repository",
             f"{len(deleted)} version(s) deleted, {len(errors)} kept; {sum(row['bytes'] for row in deleted)} bytes",
             identity=identity, team_id=payload.teamId or identity.get("teamId"))
    return {"dryRun": False, "deleted": deleted, "errors": errors, "reclaimedBytes": sum(row["bytes"] for row in deleted)}


def register(router: APIRouter) -> None:
    @router.get("/package-retention")
    def get_retention(request: Request, teamId: str | None = None):
        return preview(pc.caller(request), teamId)

    @router.put("/package-retention")
    def put_retention(payload: PolicyRequest, request: Request):
        identity = pc.require_technology(request)
        pins = []
        for pin in payload.pinned:
            team, separator, package_id = str(pin).strip().partition("/")
            if not separator or not team or ":" not in package_id:
                raise HTTPException(422, f"Pins look like <teamId>/<artifact>:<version>, not {str(pin)[:80]}")
            pins.append(f"{team}/{package_id}")
        value = {**payload.model_dump(), "pinned": sorted(set(pins))}
        pc.save(POLICY_FILE, value)
        pc.audit("package-retention.policy", "package-repository",
                 f"keep {value['keepVersions']} versions, {value['minAgeDays']} days, {len(value['pinned'])} pin(s)", identity=identity)
        return value

    @router.post("/package-retention/apply")
    def apply_retention(request: Request, payload: ApplyRequest | None = None):
        identity = pc.require_manager(request)
        return apply(identity, payload or ApplyRequest())
