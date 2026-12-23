"""Announcements: a message from the Technology Team shown on top of every console page.

For planned work, known problems and reminders. A message has a start and an end,
and can be limited to delivery teams. Critical messages cannot be hidden.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import ops_common as oc
from . import prod_common as pc

STORE_FILE = "announcements.json"
MAX_KEPT = 200


class AnnouncementRequest(BaseModel):
    text: str = Field(min_length=3, max_length=600)
    severity: Literal["info", "warning", "critical"] = "info"
    startsAt: str | None = Field(default=None, max_length=64)
    hours: float = Field(default=24, gt=0, le=24 * 90)
    teamIds: list[str] = Field(default_factory=list, max_length=200)


def values() -> list[dict[str, Any]]:
    return pc.load(STORE_FILE, [])


def state(value: dict[str, Any]) -> str:
    now = pc.utcnow()
    start, end = pc.parse_time(value["startsAt"]), pc.parse_time(value["endsAt"])
    return "ENDED" if end is None or end <= now else "PLANNED" if start is not None and start > now else "SHOWING"


def active(request: Request) -> list[dict[str, Any]]:
    teams = pc.caller_teams(request)
    order = {"critical": 0, "warning": 1, "info": 2}
    rows = [{key: value[key] for key in ("id", "text", "severity", "startsAt", "endsAt")} for value in values()
            if state(value) == "SHOWING" and (teams is None or not value["teamIds"] or teams & set(value["teamIds"]))]
    return sorted(rows, key=lambda row: (order[row["severity"]], row["startsAt"]))


def register(router: APIRouter) -> None:
    @router.get("/announcements/active")
    def showing(request: Request):
        return active(request)

    @router.get("/announcements")
    def list_all(request: Request):
        pc.require_technology(request)
        return [{**value, "state": state(value)} for value in reversed(values())]

    @router.post("/announcements")
    def create(payload: AnnouncementRequest, request: Request):
        identity = pc.require_technology(request)
        text = pc.text(payload.text, 600)
        if len(text) < 3:
            raise HTTPException(422, "Write a message")
        known = {team.get("id") for team in pc.core().read_json(pc.core().TEAMS_FILE, [])}
        if unknown := sorted(set(payload.teamIds) - known):
            raise HTTPException(422, f"Unknown team: {', '.join(unknown)}")
        start = pc.require_time(payload.startsAt, "startsAt") if payload.startsAt else pc.utcnow()
        end = start + timedelta(hours=payload.hours)
        if end <= pc.utcnow():
            raise HTTPException(422, "The announcement would already be over. Choose a later start or a longer time")
        value = {"id": pc.new_id(), "text": text, "severity": payload.severity, "startsAt": pc.stamp(start), "endsAt": pc.stamp(end),
                 "teamIds": sorted(set(payload.teamIds)), "createdAt": pc.stamp(), "createdBy": pc.actor(identity)["name"]}
        with oc.lock():
            kept = [*values(), value]
            if len(kept) > MAX_KEPT:  # drop ended messages first, never one that is showing or planned
                ended = [row["id"] for row in kept if state(row) == "ENDED"][:len(kept) - MAX_KEPT]
                kept = [row for row in kept if row["id"] not in ended]
                if len(kept) > MAX_KEPT:
                    raise HTTPException(409, "Too many announcements are showing or planned. End some first")
            pc.save(STORE_FILE, kept)
        pc.audit("announcement.create", value["id"], f"{value['severity']}: {text[:200]}", identity=identity)
        return value

    @router.post("/announcements/{entry_id}/end")
    def end(entry_id: str, request: Request):
        identity = pc.require_technology(request)
        with oc.lock():
            kept = values()
            value = next((row for row in kept if row["id"] == entry_id), None)
            if value is None:
                raise HTTPException(404, "Announcement not found")
            if state(value) == "ENDED":
                raise HTTPException(409, "The announcement is already over")
            value.update(endsAt=pc.stamp(), endedBy=pc.actor(identity)["name"])
            pc.save(STORE_FILE, kept)
        pc.audit("announcement.end", entry_id, value["text"][:200], identity=identity)
        return {**value, "state": "ENDED"}
