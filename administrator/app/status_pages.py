"""Status pages per environment.

A status page groups the applications of one environment into components
(e.g. "Order intake" = the orders and order-validation applications). Each
component's status is derived from the deployments - operational, degraded,
partial outage, major outage, under maintenance - and raised by operator
notices (incident or maintenance announcements with timestamped updates).
Daily uptime is sampled on the production runner's tick (at most once per
``MINA_ADMIN_STATUS_PAGE_SAMPLE_SECONDS``, default 60; no thread of its own)
and kept for 90 days.

A page can be shared read-only through an unguessable link
(``/status/<token>`` as HTML, ``/status/<token>/json``) for business users
without a Control Plane credential. The link shows component names and
statuses, uptime and notices only - never deployment ids, machines, teams,
hosts or errors. Only a hash of the token is stored; the link is shown once
and can be rotated or revoked. ``MINA_ADMIN_STATUS_PAGES_PUBLIC=0`` turns every
shared link off.

The Technology Team manages every page; an Application Manager manages pages
of their own team (components from their own applications only).
"""
from __future__ import annotations

import hashlib
import hmac
import html
import secrets
import threading
import time
from collections import defaultdict
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from . import maintenance
from . import prod_common as pc

PAGES_FILE = "reliability/status-pages.json"
UPTIME_FILE = "reliability/status-uptime.json"
UPTIME_DAYS = 90
MAX_NOTICES = 200
SETTINGS = {"sampleSeconds": 60.0, "public": True, "publicCacheSeconds": 10.0}
_STATE = {"sampled": 0.0}
_LOCK = threading.Lock()
_PUBLIC_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
ORDER = ["operational", "maintenance", "degraded", "partial-outage", "major-outage"]
LABELS = {"operational": "Operational", "maintenance": "Under maintenance", "degraded": "Degraded performance",
          "partial-outage": "Partial outage", "major-outage": "Major outage", "unknown": "No data"}
IMPACT_STATUS = {"none": "operational", "minor": "degraded", "major": "partial-outage", "critical": "major-outage",
                 "maintenance": "maintenance"}
NOTICE_STATES = ("investigating", "identified", "monitoring", "scheduled", "in-progress", "resolved", "completed")
CLOSED = {"resolved", "completed"}
BAD_HEALTH = {"UNHEALTHY", "UNRESPONSIVE", "STALE"}


class Component(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=300)
    applications: list[str] = Field(min_length=1, max_length=20)


class PageRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    environment: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    teamId: str | None = Field(default=None, max_length=160)
    components: list[Component] = Field(default_factory=list, max_length=100)


class NoticeRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    impact: Literal["none", "minor", "major", "critical", "maintenance"] = "minor"
    status: Literal["investigating", "identified", "monitoring", "scheduled", "in-progress", "resolved", "completed"] = "investigating"
    message: str = Field(default="", max_length=2000)
    components: list[str] = Field(default_factory=list, max_length=100)


class NoticeUpdate(BaseModel):
    status: Literal["investigating", "identified", "monitoring", "scheduled", "in-progress", "resolved", "completed"]
    message: str = Field(default="", max_length=2000)


# ------------------------------------------------------------------ storage

def pages() -> list[dict[str, Any]]:
    return pc.load(PAGES_FILE, [])


def _save(values: list[dict[str, Any]]) -> None:
    pc.save(PAGES_FILE, values)
    _PUBLIC_CACHE.clear()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def public_record(page: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in page.items() if key != "publicTokenHash"} | {"publicLink": bool(page.get("publicTokenHash"))}


# --------------------------------------------------------------- derivation

def _team(page: dict[str, Any]) -> str | None:
    return page.get("teamId")


def _deployments_for(page: dict[str, Any], all_deployments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    team = _team(page)
    return [item for item in all_deployments if item.get("environment") == page.get("environment")
            and (team is None or item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID) == team)]


def components_of(page: dict[str, Any], all_deployments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Configured components, or one per application of the environment."""
    if page.get("components"):
        return page["components"]
    names = sorted({str(item.get("application")) for item in _deployments_for(page, all_deployments) if item.get("application")})
    return [{"name": name, "description": "", "applications": [name], "automatic": True} for name in names]


def _app_keys(item: dict[str, Any]) -> set[str]:
    """A component lists applications by name, application id or package artifact."""
    artifact = str(item.get("packageId") or "").split(":", 1)[0]
    return {str(value) for value in (item.get("application"), item.get("applicationId"), artifact) if value}


def _deployment_status(item: dict[str, Any], windows: list[dict[str, Any]]) -> str:
    in_window = any(maintenance.in_scope(window, deployment_id=item["id"], plane_id=pc.plane_of(item)) for window in windows)
    state = item.get("state")
    if state != "RUNNING":
        return "maintenance" if in_window else "major-outage"
    health = pc.core().deployment_health(item).get("status")
    if health in BAD_HEALTH:
        return "maintenance" if in_window else "major-outage"
    if health == "DEGRADED":
        return "degraded"
    return "operational"


def _worst(values: list[str]) -> str:
    known = [value for value in values if value in ORDER]
    return max(known, key=ORDER.index) if known else "unknown"


def evaluate(page: dict[str, Any], all_deployments: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    all_deployments = all_deployments if all_deployments is not None else pc.deployments()
    windows = maintenance.active_windows()
    scoped = _deployments_for(page, all_deployments)
    open_notices = [value for value in page.get("notices") or [] if value.get("status") not in CLOSED]
    output = []
    for component in components_of(page, all_deployments):
        wanted = set(component.get("applications", []))
        members = [item for item in scoped if _app_keys(item) & wanted]
        statuses = [_deployment_status(item, windows) for item in members]
        if not statuses:
            derived = "unknown"
        elif all(value == "major-outage" for value in statuses):
            derived = "major-outage"
        elif "major-outage" in statuses:
            derived = "partial-outage"
        else:
            derived = _worst(statuses)
        raised = [IMPACT_STATUS[value.get("impact", "minor")] for value in open_notices
                  if value.get("status") != "scheduled"  # announced only: it has not started
                  and (not value.get("components") or component["name"] in value["components"])]
        final = _worst([derived, *raised]) if derived != "unknown" or raised else "unknown"
        output.append({"name": component["name"], "description": component.get("description") or "", "status": final,
                       "label": LABELS[final], "derivedStatus": derived, "deploymentIds": [item["id"] for item in members],
                       "deployments": [{"id": item["id"], "application": item.get("application"), "state": item.get("state"),
                                        "status": status} for item, status in zip(members, statuses)]})
    overall = _worst([value["status"] for value in output])
    return {"id": page["id"], "name": page["name"], "environment": page.get("environment"), "description": page.get("description") or "",
            "status": overall, "label": LABELS[overall], "components": output, "evaluatedAt": pc.stamp()}


def components_for(deployment_ids: set[str]) -> list[dict[str, Any]]:
    """Status-page components that contain any of ``deployment_ids`` (impact analysis)."""
    everything = pc.deployments()
    output = []
    for page in pages():
        for component in evaluate(page, everything)["components"]:
            if set(component["deploymentIds"]) & deployment_ids:
                output.append({"pageId": page["id"], "page": page["name"], "component": component["name"], "status": component["status"]})
    return output


# ------------------------------------------------------------------- uptime

def uptime() -> dict[str, Any]:
    value = pc.load(UPTIME_FILE, {})
    return value if isinstance(value, dict) else {}


def sample() -> int:
    with _LOCK:
        everything = pc.deployments()
        today = pc.utcnow().date()
        cutoff = (today - timedelta(days=UPTIME_DAYS)).isoformat()
        stored = uptime()
        known = {page["id"] for page in pages()}
        stored = {key: value for key, value in stored.items() if key in known}
        count = 0
        for page in pages():
            view = evaluate(page, everything)
            series = stored.setdefault(page["id"], {})
            for component in view["components"]:
                if component["status"] == "unknown":
                    continue
                days = {day: value for day, value in (series.get(component["name"]) or {}).items() if day >= cutoff}
                samples, up = days.get(today.isoformat(), [0, 0])
                days[today.isoformat()] = [samples + 1, up + (component["status"] in {"operational", "degraded", "maintenance"})]
                series[component["name"]] = days
                count += 1
            for name in [name for name in series if name not in {value["name"] for value in view["components"]}]:
                series.pop(name, None)
        pc.save(UPTIME_FILE, stored)
        _STATE["sampled"] = time.monotonic()
        return count


def maybe_sample() -> None:
    """production.TICK_HOOKS entry."""
    if _STATE["sampled"] and time.monotonic() - _STATE["sampled"] < float(SETTINGS["sampleSeconds"]):
        return
    sample()


def with_uptime(view: dict[str, Any], days: int = UPTIME_DAYS) -> dict[str, Any]:
    series = uptime().get(view["id"], {})
    today = pc.utcnow().date()
    for component in view["components"]:
        history = series.get(component["name"]) or {}
        bars, total, up = [], 0, 0
        for offset in range(days - 1, -1, -1):
            day = (today - timedelta(days=offset)).isoformat()
            samples, ok = history.get(day, [0, 0])
            total += samples; up += ok
            bars.append({"date": day, "uptimePercent": round(ok * 100 / samples, 2) if samples else None})
        component["uptimePercent"] = round(up * 100 / total, 3) if total else None
        component["days"] = bars
    return view


def renamed_components(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> dict[str, str]:
    """{old name: new name} of components that kept their applications and got another name."""
    names = {value["name"] for value in after}
    gone = [value for value in before if value["name"] not in names]
    known = {value["name"] for value in before}
    output = {}
    for value in after:
        if value["name"] in known:
            continue
        match = next((old for old in gone if set(old.get("applications") or []) == set(value.get("applications") or [])), None)
        if match is not None:
            gone.remove(match)
            output[match["name"]] = value["name"]
    return output


def rename_components(page: dict[str, Any], renamed: dict[str, str]) -> None:
    """Uptime history and notices follow a component to its new name. The caller holds _LOCK and saves the page."""
    for notice in page.get("notices") or []:
        notice["components"] = [renamed.get(name, name) for name in notice.get("components") or []]
    stored = uptime()
    series = stored.get(page["id"])
    if series:
        moved = {new: series.pop(old) for old, new in renamed.items() if old in series}
        series.update(moved)
        pc.save(UPTIME_FILE, stored)


# ----------------------------------------------------------------- notices

def _notices(page: dict[str, Any], days: int = 14) -> list[dict[str, Any]]:
    cutoff = pc.utcnow() - timedelta(days=days)
    values = []
    for notice in page.get("notices") or []:
        closed = pc.parse_time(notice.get("closedAtIso"))
        if notice.get("status") in CLOSED and closed and closed < cutoff:
            continue
        values.append(notice)
    return sorted(values, key=lambda value: value.get("createdAtIso") or "", reverse=True)


def public_view(page: dict[str, Any]) -> dict[str, Any]:
    """What a shared link shows: names, statuses, uptime and notices only."""
    view = with_uptime(evaluate(page))
    return {"name": page["name"], "environment": page.get("environment"), "description": page.get("description") or "",
            "status": view["status"], "label": view["label"], "updatedAt": view["evaluatedAt"],
            "components": [{"name": value["name"], "description": value["description"], "status": value["status"], "label": value["label"],
                            "uptimePercent": value["uptimePercent"], "days": value["days"]} for value in view["components"]],
            "notices": [{"title": value["title"], "impact": value["impact"], "status": value["status"], "components": value.get("components") or [],
                         "createdAt": value.get("createdAt"),
                         "updates": [{"at": update.get("at"), "status": update.get("status"), "message": update.get("message")}
                                     for update in value.get("updates") or []]} for value in _notices(page)]}


COLORS = {"operational": "#1f9d55", "maintenance": "#3478c6", "degraded": "#c79a1c", "partial-outage": "#d9762a",
          "major-outage": "#c8363d", "unknown": "#8796a5"}


def render_html(view: dict[str, Any]) -> str:
    e = html.escape

    def bar(day: dict[str, Any]) -> str:
        value = day.get("uptimePercent")
        color = "#d5dde5" if value is None else COLORS["operational"] if value >= 99.5 else COLORS["degraded"] if value >= 95 else COLORS["major-outage"]
        label = f"{day['date']}: {'no data' if value is None else str(value) + ' %'}"
        return f'<i title="{e(label)}" style="background:{color}"></i>'

    components = "".join(
        f'<section class="c"><div class="row"><b>{e(value["name"])}</b><span style="color:{COLORS.get(value["status"], "#555")}">{e(value["label"])}</span></div>'
        + (f'<p>{e(value["description"])}</p>' if value["description"] else "")
        + f'<div class="bars">{"".join(bar(day) for day in value["days"])}</div>'
        + f'<small>{e("no data" if value["uptimePercent"] is None else str(value["uptimePercent"]) + " % uptime (90 days)")}</small></section>'
        for value in view["components"]) or "<p>No components yet.</p>"
    notices = "".join(
        f'<article class="n"><b>{e(value["title"])}</b> <span class="tag">{e(value["status"])}</span> <span class="tag">{e(value["impact"])}</span>'
        + "".join(f'<p><small>{e(str(update.get("at") or ""))} · {e(str(update.get("status") or ""))}</small><br>{e(str(update.get("message") or ""))}</p>'
                  for update in reversed(value["updates"]))
        + "</article>" for value in view["notices"]) or "<p>No incidents reported in the last 14 days.</p>"
    color = COLORS.get(view["status"], "#555")
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<meta name=\"robots\" content=\"noindex\"><title>{e(view['name'])} status</title><style>"
        "body{margin:0;font:15px/1.45 system-ui,Segoe UI,Arial,sans-serif;color:#17212b;background:#f4f6f8}"
        "main{max-width:860px;margin:0 auto;padding:24px 16px}h1{font-size:24px;margin:0 0 4px}"
        ".banner{padding:14px 16px;border-radius:8px;color:#fff;font-weight:600;margin:16px 0}"
        ".c,.n{background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px 14px;margin:0 0 10px}"
        ".row{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}.c p{margin:4px 0;color:#52606d}"
        ".bars{display:flex;gap:2px;margin:8px 0 4px;height:28px}.bars i{flex:1;border-radius:2px;min-width:2px}"
        "small{color:#52606d}.tag{font-size:12px;border:1px solid #c5ced8;border-radius:4px;padding:0 5px}"
        "footer{color:#52606d;font-size:12px;margin-top:18px}</style></head><body><main>"
        f"<h1>{e(view['name'])}</h1><small>Environment {e(str(view.get('environment') or ''))}</small>"
        + (f"<p>{e(view['description'])}</p>" if view["description"] else "")
        + f"<div class=\"banner\" style=\"background:{color}\">{e(view['label'])}</div>"
        f"<h2>Components</h2>{components}<h2>Incidents and maintenance</h2>{notices}"
        f"<footer>Updated {e(str(view['updatedAt']))}. Refresh the page for the latest status.</footer></main></body></html>")


PUBLIC_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                  "X-Robots-Tag": "noindex", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"}


def _by_token(token: str) -> dict[str, Any] | None:
    if not SETTINGS["public"] or not token or len(token) > 128:
        return None
    digest = token_hash(token)
    return next((page for page in pages() if page.get("publicTokenHash") and hmac.compare_digest(page["publicTokenHash"], digest)), None)


def cached_public(token: str) -> dict[str, Any] | None:
    digest = token_hash(token)
    hit = _PUBLIC_CACHE.get(digest)
    if hit and time.monotonic() - hit[0] < float(SETTINGS["publicCacheSeconds"]) and SETTINGS["public"]:
        return hit[1]
    page = _by_token(token)
    if page is None:
        return None
    view = public_view(page)
    if len(_PUBLIC_CACHE) > 500:
        _PUBLIC_CACHE.clear()
    _PUBLIC_CACHE[digest] = (time.monotonic(), view)
    return view


# ---------------------------------------------------------------------- API

def _check_page(payload: PageRequest, identity: dict[str, Any]) -> dict[str, Any]:
    core = pc.core()
    team = payload.teamId
    if not pc.is_technology(identity):
        team = identity.get("teamId")
    elif team:
        core.team_record(team)
    if not pc.text(payload.name, 160):
        raise HTTPException(422, "Enter a name for the status page")
    names = [pc.text(value.name, 120) for value in payload.components]
    if not all(names):
        raise HTTPException(422, "Every component needs a name")
    if len(set(names)) != len(names):
        raise HTTPException(422, "Component names must be unique")
    return {"name": pc.text(payload.name, 160), "environment": pc.text(payload.environment, 120), "description": pc.text(payload.description, 1000),
            "teamId": team, "components": [{**value.model_dump(), "name": pc.text(value.name, 120),
                                             "applications": [pc.text(name, 160) for name in value.applications]} for value in payload.components]}


def _can_see(identity: dict[str, Any], page: dict[str, Any]) -> bool:
    return pc.reads_team(identity, page.get("teamId"))


def _writable(request: Request, page_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    identity = pc.require_manager(request)
    values = pages()
    page = next((value for value in values if value.get("id") == page_id), None)
    if page is None or not _can_see(identity, page):
        raise HTTPException(404, "Status page not found")
    return identity, values, page


def register(router: APIRouter, app: FastAPI) -> None:
    @router.get("/status-pages")
    def list_pages(request: Request):
        identity = pc.caller(request)
        everything = pc.deployments()
        output = []
        for page in pages():
            if _can_see(identity, page):
                view = evaluate(page, everything)
                output.append({**public_record(page), "status": view["status"], "label": view["label"],
                               "openNotices": sum(1 for value in page.get("notices") or [] if value.get("status") not in CLOSED),
                               "componentCount": len(view["components"])})
        return output

    @router.post("/status-pages")
    def create_page(payload: PageRequest, request: Request):
        identity = pc.require_manager(request)
        value = {"id": pc.new_id(), **_check_page(payload, identity), "notices": [], "createdAt": pc.stamp(),
                 "createdBy": pc.actor(identity)["name"]}
        with pc.core().STATE_LOCK:
            _save(pages() + [value])
        pc.audit("status-page.create", value["id"], f"{value['name']} ({value['environment']})", identity=identity, team_id=value.get("teamId"))
        return public_record(value)

    @router.get("/status-pages/{page_id}")
    def get_page(page_id: str, request: Request):
        identity = pc.caller(request)
        page = next((value for value in pages() if value.get("id") == page_id), None)
        if page is None or not _can_see(identity, page):
            raise HTTPException(404, "Status page not found")
        view = with_uptime(evaluate(page), 30)
        return {**public_record(page), **view, "notices": _notices(page, 30)}

    @router.put("/status-pages/{page_id}")
    def update_page(page_id: str, payload: PageRequest, request: Request):
        with _LOCK, pc.core().STATE_LOCK:  # in the order of sample(), which drops the history of unknown names
            identity, values, page = _writable(request, page_id)
            everything = pc.deployments()
            before = components_of(page, everything)
            page.update(_check_page(payload, identity), updatedAt=pc.stamp())
            renamed = renamed_components(before, components_of(page, everything))
            if renamed:
                rename_components(page, renamed)
            _save(values)
        pc.audit("status-page.update", page_id, page["name"], identity=identity, team_id=page.get("teamId"))
        return public_record(page)

    @router.delete("/status-pages/{page_id}")
    def delete_page(page_id: str, request: Request):
        with pc.core().STATE_LOCK:
            identity, values, page = _writable(request, page_id)
            _save([value for value in values if value["id"] != page_id])
        pc.audit("status-page.delete", page_id, page["name"], identity=identity, team_id=page.get("teamId"))
        return {"deleted": page_id}

    @router.post("/status-pages/{page_id}/public-link")
    def share(page_id: str, request: Request):
        """Create or rotate the read-only link. The token is returned once."""
        if not SETTINGS["public"]:
            raise HTTPException(409, "Shared status links are disabled (MINA_ADMIN_STATUS_PAGES_PUBLIC=0)")
        token = secrets.token_urlsafe(24)
        with pc.core().STATE_LOCK:
            identity, values, page = _writable(request, page_id)
            rotated = bool(page.get("publicTokenHash"))
            page.update(publicTokenHash=token_hash(token), publicSince=pc.stamp())
            _save(values)
        pc.audit("status-page.share", page_id, "Shared link rotated" if rotated else "Shared link created", identity=identity,
                 team_id=page.get("teamId"))
        return JSONResponse({"path": f"/status/{token}", "jsonPath": f"/status/{token}/json", "rotated": rotated},
                            headers={"Cache-Control": "no-store"})

    @router.delete("/status-pages/{page_id}/public-link")
    def unshare(page_id: str, request: Request):
        with pc.core().STATE_LOCK:
            identity, values, page = _writable(request, page_id)
            page.pop("publicTokenHash", None); page.pop("publicSince", None)
            _save(values)
        pc.audit("status-page.unshare", page_id, "Shared link revoked", identity=identity, team_id=page.get("teamId"))
        return public_record(page)

    @router.post("/status-pages/{page_id}/notices")
    def add_notice(page_id: str, payload: NoticeRequest, request: Request):
        with pc.core().STATE_LOCK:
            identity, values, page = _writable(request, page_id)
            unknown = [name for name in payload.components if name not in {value["name"] for value in components_of(page, pc.deployments())}]
            if unknown:
                raise HTTPException(422, f"Unknown components: {', '.join(unknown)}")
            now = pc.utcnow()
            notice = {"id": pc.new_id(), "title": pc.text(payload.title, 200), "impact": payload.impact, "status": payload.status,
                      "components": payload.components, "createdAt": pc.stamp(), "createdAtIso": now.isoformat(),
                      "createdBy": pc.actor(identity)["name"],
                      "updates": [{"at": pc.stamp(), "status": payload.status, "message": pc.text(payload.message, 2000),
                                   "by": pc.actor(identity)["name"]}]}
            if payload.status in CLOSED:
                notice["closedAtIso"] = now.isoformat()
            page["notices"] = pc.bounded((page.get("notices") or []) + [notice], MAX_NOTICES)
            _save(values)
        pc.audit("status-page.notice", page_id, f"{notice['title']} ({payload.impact}, {payload.status})", identity=identity,
                 team_id=page.get("teamId"))
        return notice

    @router.post("/status-pages/{page_id}/notices/{notice_id}/updates")
    def update_notice(page_id: str, notice_id: str, payload: NoticeUpdate, request: Request):
        with pc.core().STATE_LOCK:
            identity, values, page = _writable(request, page_id)
            notice = next((value for value in page.get("notices") or [] if value.get("id") == notice_id), None)
            if notice is None:
                raise HTTPException(404, "Notice not found")
            if notice.get("status") in CLOSED:
                raise HTTPException(409, "The notice is closed")
            notice["status"] = payload.status
            notice["updates"] = pc.bounded((notice.get("updates") or []) + [
                {"at": pc.stamp(), "status": payload.status, "message": pc.text(payload.message, 2000), "by": pc.actor(identity)["name"]}], 100)
            if payload.status in CLOSED:
                notice["closedAtIso"] = pc.utcnow().isoformat()
            _save(values)
        pc.audit("status-page.notice-update", page_id, f"{notice['title']}: {payload.status}", identity=identity, team_id=page.get("teamId"))
        return notice

    # Shared links live outside /api (no Control Plane credential) and before the console's static mount.
    @app.get("/status/{token}", include_in_schema=False)
    def public_html(token: str):
        view = cached_public(token)
        if view is None:
            return HTMLResponse("<!doctype html><title>Not found</title><p>This status page does not exist or is no longer shared.</p>",
                                status_code=404, headers=PUBLIC_HEADERS)
        return HTMLResponse(render_html(view), headers=PUBLIC_HEADERS)

    @app.get("/status/{token}/json", include_in_schema=False)
    def public_json(token: str):
        view = cached_public(token)
        if view is None:
            return JSONResponse({"detail": "Not found"}, status_code=404, headers=PUBLIC_HEADERS)
        return JSONResponse(view, headers=PUBLIC_HEADERS)
