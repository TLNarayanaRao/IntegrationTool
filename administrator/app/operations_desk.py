"""Operations desk for the MINA Control Plane.

``install(app, core)`` is the only hook into ``main`` (like reliability.py). It
registers ``/api/operations/*``:

* ``/search`` - one search over everything the caller may see,
* ``/recovery`` - automatic restart of failed applications (auto_recovery.py),
* ``/hours`` - stop and start applications on a timetable (operating_hours.py),
* ``/unusual`` - applications that behave differently from their normal (traffic_watch.py),
* ``/logbook``, ``/handover``, ``/owners`` - shift logbook and application ownership (logbook.py),
* ```/audit-forwarding``` - audit trail to a SIEM (audit_forwarding.py),
* ```/failures```, ```/known-errors``` - failed jobs by cause, with the recorded fix (known_errors.py),
* ```/announcements``` - messages on top of every page (announcements.py),
* ```/access-reviews``` - who still needs access (access_reviews.py),
* ``/versions``, ``/settings`` - versions per environment, and who uses a setting (fleet_lookup.py),
* ``/upcoming`` - freezes, changes, expiry dates and handovers in one list (coming_up.py),
* ``/activity``, ``/unused``, ``/labels`` - who did what, unused applications, labels (fleet_activity.py),

and four hooks on the production runner's tick. It starts no thread of its own.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, FastAPI, Request

from . import (access_reviews, alert_rules, announcements, audit_forwarding, auto_recovery, change_requests, coming_up, fleet_activity, fleet_lookup, known_errors, logbook,
               operating_hours, production, runbooks, section_access, traffic_watch)
from . import prod_common as pc

TICK_HOOKS = (operating_hours.maybe_evaluate, auto_recovery.maybe_evaluate, traffic_watch.maybe_evaluate, audit_forwarding.maybe_forward)
PER_KIND = 8
SEARCH_AREAS = {"change": "changeControl", "runbook": "runtimeOps", "known-error": "operationsDesk", "logbook": "operationsDesk"}


def configure(core: Any) -> None:
    def number(name: str, default: float, minimum: float) -> float:
        try:
            return max(minimum, float(core.env_value(name, str(default)) or default))
        except ValueError:
            return default
    auto_recovery.SETTINGS["intervalSeconds"] = number("MINA_ADMIN_RECOVERY_INTERVAL_SECONDS", 15, 5)
    operating_hours.SETTINGS["intervalSeconds"] = number("MINA_ADMIN_OPERATING_HOURS_INTERVAL_SECONDS", 30, 5)
    traffic_watch.SETTINGS["intervalSeconds"] = number("MINA_ADMIN_UNUSUAL_INTERVAL_SECONDS", 300, 60)
    traffic_watch.SETTINGS["windowMinutes"] = int(number("MINA_ADMIN_UNUSUAL_WINDOW_MINUTES", 30, 5))


def search(request: Request, text: str) -> dict[str, Any]:
    """Case-insensitive search: every word must appear. Results respect the caller's teams."""
    words = [word for word in text.lower().split() if word][:8]
    if not words:
        return {"query": "", "results": []}
    core, identity = pc.core(), pc.caller(request)
    technology, results = pc.is_technology(identity), []

    def add(kind: str, rows: list[tuple[str, str, str, list[Any]]]) -> None:
        """rows: (id, title, detail, extra text to match)."""
        if levels[SEARCH_AREAS.get(kind, "applications")] == "none":
            return
        matches = []
        for ident, title, detail, extra in rows:
            haystack = " ".join(str(value or "") for value in (ident, title, detail, *extra)).lower()
            if all(word in haystack for word in words):
                name = title.lower()
                rank = 0 if name == " ".join(words) else 1 if name.startswith(words[0]) else 2 if words[0] in name else 3
                matches.append((rank, name, {"kind": kind, "id": ident, "title": title, "detail": detail}))
        results.extend(value for _, _, value in sorted(matches, key=lambda row: row[:2])[:PER_KIND])
    owners = logbook.owners()
    levels = section_access.effective(identity, core.read_json(core.TEAMS_FILE, []))

    def owner(item: dict[str, Any]) -> dict[str, Any]:
        return logbook.owner_of(str(item.get("application")), item.get("teamId", core.TECHNOLOGY_TEAM_ID), owners) or {}
    deployments = pc.visible_deployments(request)
    add("deployment", [(item["id"], str(item.get("application") or item["id"]),
                        f"{item.get('environment')} · {pc.plane_of(item)} · {item.get('state')}",
                        [item.get("packageId"), item.get("namespace"), owner(item).get("owner"), owner(item).get("contact")]) for item in deployments])
    add("package", [(str(item.get("id")), str(item.get("applicationName") or item.get("artifact") or item.get("id")), str(item.get("version") or ""), [])
                    for item in core.visible_assets(request, core.read_json(core.PACKAGES_FILE, []))])
    if technology:
        add("machine", [(str(item.get("id")), str(item.get("name") or item.get("id")), str(item.get("status") or ""), [item.get("region")])
                        for item in core.data_plane_inventory()])
        add("team", [(str(item.get("id")), str(item.get("name") or item.get("id")), str(item.get("status") or ""), [])
                     for item in core.read_json(core.TEAMS_FILE, [])])
        add("incident", [(value["id"], str(value.get("ruleName")), f"{value.get('status')} · {value.get('targetName')} · {value.get('startedAt')}", [])
                         for value in reversed(pc.load(alert_rules.INCIDENTS_FILE, []))])
    add("change", [(value["id"], str(value.get("title")), f"{value.get('status')} {value.get('ticket') or ''}".strip(), [])
                   for value in reversed(change_requests.requests()) if change_requests.visible(identity, value)])
    add("runbook", [(value["id"], str(value["name"]), pc.text(value.get("description"), 120), value.get("steps") or [])
                    for value in runbooks.runbooks() if runbooks.visible(request, value)])
    add("known-error", [(value["id"], str(value["title"]), pc.text(value["fix"], 120), [value["messageContains"], value.get("cause"), value["fix"]])
                        for value in known_errors.visible(request)])
    add("logbook", [(value["id"], pc.text(value["text"], 120), f"{value.get('by')} · {value.get('at')}", [value["text"], value.get("target")])
                    for value in reversed(logbook.visible_entries(request))])
    return {"query": text, "results": results}


def overview(request: Request) -> dict[str, Any]:
    unusual = traffic_watch.report(request)["applications"]
    entries = logbook.visible_entries(request)
    owners = logbook.ownership(request)
    day = pc.window_since(86_400)
    recovered = [value for value in auto_recovery.events() if auto_recovery.visible(request, value) and (pc.parse_time(value.get("at")) or day) > day]
    return {"time": pc.stamp(), "unusual": sum(value["status"] == "UNUSUAL" for value in unusual),
            "openFollowUps": sum(bool(value.get("followUp") and not value.get("doneAt")) for value in entries),
            "restartsLast24h": sum(value["result"] == "RESTARTED" for value in recovered),
            "gaveUpLast24h": sum(value["result"] == "GAVE_UP" for value in recovered),
            "applicationsWithoutOwner": sum("owner" in value["missing"] for value in owners), "applications": len(owners)}


def install(app: FastAPI, core: Any) -> None:
    pc.bind(core)
    configure(core)
    for hook in TICK_HOOKS:
        if hook not in production.TICK_HOOKS:
            production.TICK_HOOKS.append(hook)
    router = APIRouter(prefix="/api/operations", tags=["operations"])

    @router.get("/overview")
    def operations_overview(request: Request):
        return overview(request)

    @router.get("/search")
    def global_search(request: Request, q: str = ""):
        return search(request, q[:200])

    @router.post("/tick")
    def tick(request: Request):
        """Run operating hours, recovery and the unusual-behaviour check now (Technology Team)."""
        pc.require_technology(request)
        return {"hours": len(operating_hours.evaluate()), "recovery": len(auto_recovery.evaluate()), "unusual": traffic_watch.evaluate()}

    for module in (auto_recovery, operating_hours, traffic_watch, logbook, audit_forwarding, known_errors, announcements, access_reviews, fleet_lookup, coming_up, fleet_activity):
        module.register(router)
    app.include_router(router)
