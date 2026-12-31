"""Which areas of the Control Plane each delivery team may open.

The Admin gives every delivery team one level per area: ``none``, ``view`` or
``manage``. The level is a ceiling on top of the person's role: an Application
Viewer never changes anything, whatever the team may manage. The check runs in
the authentication middleware, before any handler, for every credential that
belongs to a delivery team (directory users, team keys, service accounts).

Platform pages (data planes, capabilities, resources, telemetry, teams, access,
realms, audit trail) show every team's data and stay with the Admin.

A team without a stored level keeps ``manage``, the behaviour before levels
existed. A route that no rule names is treated as part of Applications.
"""
from __future__ import annotations

import re
from typing import Any

from . import access

LEVELS = ("none", "view", "manage")
SECTIONS = (
    ("applications", "Applications", "Upload packages, deploy, start, stop, scale and read logs"),
    ("environments", "Environments & secrets", "Profile values, deployment configuration and secrets"),
    ("workers", "Runtime workers", "Worker processes of the team's applications"),
    ("insight", "Insight hub", "Executions, log search, dashboards and reports"),
    ("production", "Rollouts & alerting", "Promotions, rollouts, alert rules and notifications"),
    ("runtimeOps", "Runtime operations", "Failed jobs, replay, intake, schedules and runbooks"),
    ("changeControl", "Change control", "Change requests, approvals and the freeze calendar"),
    ("apiManagement", "API management", "API catalog, consumers, keys and plans"),
    ("delivery", "Delivery", "Releases, delivery metrics and package retention"),
    ("reliability", "Reliability", "Scorecards, dependencies, on-call and status pages"),
    ("operationsDesk", "Operations desk", "Handover, known errors, recovery and owners"),
    ("governance", "Security & access", "Team quotas and secret rotation"),
)
IDS = tuple(item[0] for item in SECTIONS)
NAMES = {item[0]: item[1] for item in SECTIONS}
ALWAYS = None

# First match wins. A tuple means "any of these areas is enough" (shared lists).
_READ_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"/api/(applications|deployments)", ("applications", "environments")),
    (r"/api/production/notification-channels", ("production", "insight", "reliability", "runtimeOps")),
    (r"/api/production/alert-incidents(/.*)?", ("production", "reliability")),
    (r"/api/runtime-ops/failed-jobs(/.*)?", ("runtimeOps", "insight")),
    (r"/api/api-management/deployments/.*", ("apiManagement", "applications")),
)
_RULES: tuple[tuple[str, tuple[str, ...] | None], ...] = (
    (r"/api/(session|health|auth|deployment-targets|observability)(/.*)?", ALWAYS),
    (r"/api/operations/(search|announcements/active)", ALWAYS),
    (r"/api/operations/labels(/.*)?", ("applications",)),
    (r"/api/packages/[^/]+/[^/]+/environments/.*", ("environments",)),
    (r"/api/deployments/[^/]+/(secrets|configuration)", ("environments",)),
    (r"/api/governance/secrets(/.*)?", ("environments",)),
    (r"/api/operator/.*", ("workers",)),
    (r"/api/insight/.*", ("insight",)),
    (r"/api/production/.*", ("production",)),
    (r"/api/runtime-ops/.*", ("runtimeOps",)),
    (r"/api/change-control/.*", ("changeControl",)),
    (r"/api/api-management/.*", ("apiManagement",)),
    (r"/api/(delivery|releases|metrics)(/.*)?", ("delivery",)),
    (r"/api/reliability/.*", ("reliability",)),
    (r"/api/operations/.*", ("operationsDesk",)),
    (r"/api/governance/.*", ("governance",)),
    (r"/api/.*", ("applications",)),
)
# These POST routes only calculate an answer.
_CALCULATIONS = re.compile(r"/api/(change-control/plan|reliability/impact|releases/plan)")
READ_RULES = tuple((re.compile(pattern, re.DOTALL), names) for pattern, names in _READ_RULES)
RULES = tuple((re.compile(pattern, re.DOTALL), names) for pattern, names in _RULES)


def clean(value: dict[str, str] | None) -> dict[str, str]:
    """Validated levels; raises ValueError with a message for the Admin."""
    output = {}
    for name, level in (value or {}).items():
        if name not in NAMES:
            raise ValueError(f"Unknown area: {str(name)[:60]}")
        if level not in LEVELS:
            raise ValueError(f"{NAMES[name]} must be none, view or manage")
        output[name] = level
    return output


def levels(team: dict[str, Any] | None) -> dict[str, str]:
    stored = (team or {}).get("sections") or {}
    return {name: stored.get(name) if stored.get(name) in LEVELS else "manage" for name in IDS}


def is_read(method: str, path: str) -> bool:
    return method.upper() in access.READ_METHODS or bool(_CALCULATIONS.fullmatch(path))


def areas_for(method: str, path: str) -> tuple[str, ...] | None:
    path = path.rstrip("/") or "/"
    if method.upper() in access.READ_METHODS:
        for pattern, names in READ_RULES:
            if pattern.fullmatch(path):
                return names
    for pattern, names in RULES:
        if pattern.fullmatch(path):
            return names
    return ALWAYS


def permits(team_levels: dict[str, str], names: tuple[str, ...], read: bool) -> bool:
    return any(team_levels[name] == "manage" or (read and team_levels[name] == "view") for name in names)



def without_hidden(items: list[dict[str, Any]], identity: dict[str, Any], teams: list[dict[str, Any]], *names: str) -> list[dict[str, Any]]:
    """The items whose team may view at least one of these areas, for a route that every team may call."""
    if identity.get("teamKind") != "delivery":
        return items
    shown = {team.get("id") for team in teams if permits(levels(team), names, True)}
    return [item for item in items if item.get("teamId") in shown]


def effective(identity: dict[str, Any], teams: list[dict[str, Any]]) -> dict[str, str]:
    """Levels the console uses to build its menu: the best level over the teams in view."""
    if identity.get("teamKind") != "delivery":
        return {name: "manage" for name in IDS}
    by_id = {team.get("id"): levels(team) for team in teams}
    wanted = [identity["teamFilter"]] if identity.get("teamFilter") else identity.get("teamIds") or [identity.get("teamId")]
    found = [by_id[team] for team in wanted if team in by_id]
    return {name: max((item[name] for item in found), key=LEVELS.index, default="none") for name in IDS}


def authorize(identity: dict[str, Any], method: str, path: str, teams: list[dict[str, Any]]) -> tuple[dict[str, Any], str | None]:
    """(identity to use for this request, reason for a refusal or None)."""
    if identity.get("teamKind") != "delivery":
        return identity, None
    names = areas_for(method, path)
    if names is ALWAYS:
        return identity, None
    read = is_read(method, path)
    by_id = {team.get("id"): levels(team) for team in teams}

    def allowed(team_id: Any) -> bool:
        return team_id in by_id and permits(by_id[team_id], names, read)

    area = NAMES[names[0]]
    active = identity.get("teamId")
    if not read or identity.get("teamFilter") or not identity.get("teamIds"):
        if allowed(active):
            return identity, None
        can_view = active in by_id and permits(by_id[active], names, True)
        return identity, (f"Your team can view {area} but not change it. Ask the Admin for Manage access." if can_view and not read
                          else f"Your team has no access to {area}. Ask the Admin to enable it.")
    # A read by someone in several teams shows only the teams that may open this area.
    team_ids = [team for team in identity["teamIds"] if allowed(team)]
    if not team_ids:
        return identity, f"Your team has no access to {area}. Ask the Admin to enable it."
    if len(team_ids) == len(identity["teamIds"]):
        return identity, None
    current = active if active in team_ids else team_ids[0]
    return {**identity, "teamIds": team_ids, "teamId": current, "roles": access.team_roles(identity, current)}, None
