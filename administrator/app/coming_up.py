"""What is planned on this Control Plane, in one list, for the Operations desk.

``/upcoming`` collects dates that are kept on seven different pages: change freezes,
maintenance windows, scheduled changes, expiring certificates and keys, on-call
handovers, access reviews and announcements. ``/upcoming.ics`` is the same list for a
calendar program. Nothing is stored here.

Every caller sees what the page of origin shows them: a delivery team its own changes,
the windows that cover its applications and its own access keys, and nothing from an
area the Admin has switched off for the team.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Request, Response

from . import access_reviews, announcements, change_control, change_requests, expiry, maintenance, oncall, section_access
from . import prod_common as pc

MAX_ROWS = 500
KINDS = {"freeze": "Change freeze", "maintenance": "Maintenance", "change": "Scheduled change", "expiry": "Expires",
         "oncall": "On-call handover", "review": "Access review due", "announcement": "Announcement"}


def _frozen(record: dict[str, Any], moment: datetime) -> tuple[str, datetime] | None:
    """The freeze that covers one of the change's deployments at ``moment``: (name, end)."""
    for row in record.get("plan") or []:
        environment, deployment = row.get("environment"), pc.deployment(str(row.get("deploymentId") or "")) or {}
        plane = pc.plane_of(deployment) if deployment else None
        rule = change_control.freeze_rule(environment=environment or deployment.get("environment"), plane_id=plane, moment=moment)
        if rule:
            return str(rule.get("name")), pc.parse_time(rule["activeUntil"])
        window = next((value for value in maintenance.active_windows(moment) if value.get("freezeChanges")
                       and maintenance.in_scope(value, deployment_id=deployment.get("id"), plane_id=plane)), None)
        if window:
            return str(window.get("name")), pc.parse_time(window.get("endsAt"))
    return None


def _change_warning(record: dict[str, Any], moment: datetime) -> str:
    if record.get("status") == "PENDING_APPROVAL":
        return "Not approved yet. It does not run without approval."
    frozen = _frozen(record, moment)
    if frozen is None:
        return ""
    name, until = frozen
    latest = pc.parse_time(record.get("notAfter"))
    if latest and until and latest <= until:
        return f"Change freeze '{name}' lasts past the end of this change's window. The change will expire."
    return f"Change freeze '{name}' is active then. The change waits until the freeze ends."


def items(request: Request, days: int = 14) -> list[dict[str, Any]]:
    core, identity = pc.core(), pc.caller(request)
    technology, now = pc.is_technology(identity), pc.utcnow()
    end = now + timedelta(days=max(1, min(days, 90)))
    levels = section_access.effective(identity, core.read_json(core.TEAMS_FILE, []))
    output: list[dict[str, Any]] = []

    def add(kind: str, ident: Any, title: Any, starts: datetime | None, ends: datetime | None = None, *,
            detail: str = "", warning: str = "", overdue: bool = False, page: str = "") -> None:
        if starts is None or starts > end or (ends is not None and ends <= now) or (ends is None and starts < now and not overdue):
            return
        output.append({"id": f"{kind}:{ident}", "kind": kind, "label": KINDS[kind], "title": str(title or ident), "detail": detail,
                       "startsAt": pc.stamp(starts), "endsAt": pc.stamp(ends) if ends else None,
                       "active": ends is not None and starts <= now, "overdue": overdue, "warning": warning, "page": page})

    def allowed(area: str) -> bool:
        return technology or levels.get(area, "none") != "none"

    if allowed("changeControl"):
        for value in change_control.upcoming(days):
            add("freeze", f"{value['ruleId']}:{value['startsAt']}", value["name"], pc.parse_time(value["startsAt"]), pc.parse_time(value["endsAt"]),
                detail=" · ".join(filter(None, [", ".join(value["environments"]) or "Every environment", pc.text(value["reason"], 200)])),
                page="changeControl/calendar")
        for record in change_requests.requests():
            if record.get("status") not in {"PENDING_APPROVAL", "APPROVED"} or not change_requests.visible(identity, record):
                continue
            moment = pc.parse_time(record.get("scheduledFor"))
            if moment is None:
                continue
            summary = change_requests.summary(record)
            add("change", record["id"], record.get("title"), moment, overdue=moment < now, warning=_change_warning(record, max(moment, now)),
                detail=" · ".join(filter(None, [", ".join(summary["applications"]), ", ".join(summary["environments"]), str(record.get("ticket") or "")])),
                page="changeControl/changes")
    if allowed("production"):
        own = [] if technology else pc.visible_deployments(request)
        for window in maintenance.windows():
            scoped = bool(window.get("dataPlaneIds") or window.get("deploymentIds"))
            if window.get("cancelledAt") or (not technology and scoped and not any(
                    maintenance.in_scope(window, deployment_id=item["id"], plane_id=pc.plane_of(item)) for item in own)):
                continue
            effects = [text for key, text in (("suppressAlerts", "alerts are silent"), ("freezeChanges", "changes are frozen")) if window.get(key)]
            add("maintenance", window["id"], window.get("name"), pc.parse_time(window.get("startsAt")), pc.parse_time(window.get("endsAt")),
                detail=" and ".join(effects).capitalize(), page="production/maintenance")
    for item in expiry.inventory():
        # Tracked certificates are Technology-only; a team sees the end of its own access keys.
        if not technology and (item.get("source") not in expiry.MANAGED_SOURCES or not pc.reads_team(identity, item.get("owner"))):
            continue
        moment = pc.parse_time(item.get("expiresAt"))
        overdue = moment is not None and moment <= now
        if overdue and item.get("source") in expiry.MANAGED_SOURCES:
            continue  # an ended key already does nothing and needs no action
        add("expiry", item["id"], item.get("name"), moment, overdue=overdue, detail=str(item.get("owner") or ""),
            warning="Expired" if overdue else "", page="production/expiry" if technology else "")
    if allowed("reliability"):
        for schedule in oncall.schedules():
            if not oncall._visible_schedule(identity, schedule):
                continue
            previous = None
            for shift in oncall.timeline(schedule, max(1, min(days, 90))):
                if previous is not None and shift["name"] != previous:
                    add("oncall", f"{schedule['id']}:{shift['since']}", f"{shift['name']} takes over from {previous}", pc.parse_time(shift["since"]),
                        detail=str(schedule.get("name") or ""), page="reliability/oncall")
                previous = shift["name"]
    if technology:
        for value in access_reviews.reviews():
            if value.get("completedAt"):
                continue
            summary = access_reviews.summary(value)
            add("review", value["id"], value.get("name"), pc.parse_time(value.get("dueAt")), overdue=summary["overdue"],
                warning="Overdue" if summary["overdue"] else "", detail=f"{summary['waiting']} of {summary['total']} still to decide",
                page="operationsDesk/reviews")
        for value in announcements.values():
            if announcements.state(value) != "ENDED":
                add("announcement", value["id"], pc.text(value["text"], 160), pc.parse_time(value["startsAt"]), pc.parse_time(value["endsAt"]),
                    page="operationsDesk/announcements")
    return sorted(output, key=lambda row: (row["startsAt"], row["kind"], row["id"]))


def _escape(value: str) -> str:
    """Text of an iCalendar property (RFC 5545, 3.3.11)."""
    text = "".join(char for char in value if char in "\n\t" or ord(char) >= 32)
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """Lines may hold 75 octets; a continued line starts with a space (RFC 5545, 3.1)."""
    parts, current, size = [], "", 0
    for char in line:
        width = len(char.encode("utf-8", "replace"))
        if size + width > 74:
            parts.append(current)
            current, size = "", 0
        current += char
        size += width
    return "\r\n ".join([*parts, current])


def calendar(rows: list[dict[str, Any]]) -> str:
    def moment(value: str) -> str:
        return pc.parse_time(value).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//MINA//Control Plane//EN", "CALSCALE:GREGORIAN", "X-WR-CALNAME:MINA Control Plane"]
    for row in rows:
        lines += ["BEGIN:VEVENT", f"UID:{_escape(row['id'])}@mina-control-plane", f"DTSTAMP:{moment(pc.stamp())}", f"DTSTART:{moment(row['startsAt'])}"]
        if row["endsAt"]:
            lines.append(f"DTEND:{moment(row['endsAt'])}")
        lines.append(f"SUMMARY:{_escape(row['label'] + ': ' + row['title'])}")
        if text := "\n".join(filter(None, [row["detail"], row["warning"]])):
            lines.append(f"DESCRIPTION:{_escape(text)}")
        lines += ["TRANSP:TRANSPARENT", "END:VEVENT"]
    return "\r\n".join(_fold(line) for line in [*lines, "END:VCALENDAR"]) + "\r\n"


def register(router: APIRouter) -> None:
    @router.get("/upcoming")
    def upcoming(request: Request, days: int = 14):
        with pc.batch():
            rows = items(request, days)
        return {"time": pc.stamp(), "days": max(1, min(days, 90)), "items": rows[:MAX_ROWS], "total": len(rows)}

    @router.get("/upcoming.ics")
    def upcoming_calendar(request: Request, days: int = 90):
        with pc.batch():
            rows = [row for row in items(request, days) if not row["overdue"]]
        return Response(calendar(rows[:2000]).encode("utf-8", "replace"), media_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="mina-control-plane.ics"', "Cache-Control": "no-store"})
