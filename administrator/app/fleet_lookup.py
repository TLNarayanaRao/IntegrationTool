"""Fleet lookups for the Operations desk: which version runs where, and which
applications use a setting.

* ``/versions`` - one row per application, one column per environment, in the order
  of the promotion pipeline, with the environments that are behind,
* ``/settings`` - applications whose environment values contain a text, for example
  the host of a database that will move.

Secrets are never returned or matched: password properties and credential-like
names are listed by name only, and credentials inside a value are masked before
the search looks at it.
"""
from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from . import promotions, release_insight, section_access
from . import prod_common as pc

MAX_ROWS = 500
_CREDENTIAL_IN_URL = re.compile(r"(//)[^/@\s]+@")
_CREDENTIAL_PAIR = re.compile(
    r"((?:password|passwd|pwd|secret|token|api[-_]?key|access[-_]?key|signature|sig)\s*[=:]\s*)[^;&,\s]+", re.I)


def _team(item: dict[str, Any]) -> str:
    return item.get("teamId") or pc.core().TECHNOLOGY_TEAM_ID


def _version_key(version: str) -> tuple:
    return tuple((1, int(part), "") if part.isdecimal() else (0, 0, part) for part in re.split(r"[.\-+_]", version))


def _environment_order(names: set[str]) -> list[str]:
    stages = [str(stage.get("environment")) for stage in promotions.pipeline()["stages"]]
    return sorted(names, key=lambda name: (stages.index(name) if name in stages else len(stages), name.lower()))


def versions(request: Request) -> dict[str, Any]:
    core = pc.core()
    with pc.batch():
        received: dict[tuple[str, str, str], str] = {}
        newest: dict[tuple[str, str], str] = {}

        def rank(key: tuple[str, str], version: str) -> tuple:
            return received.get((*key, version), ""), _version_key(version)
        for package in core.visible_assets(request, core.package_inventory()):
            version = str(package.get("version") or str(package.get("packageId")).partition(":")[2])
            key = (_team(package), str(package.get("applicationName") or package.get("artifact")))
            received[(*key, version)] = str(package.get("receivedAt") or "")
            if key not in newest or rank(key, version) > rank(key, newest[key]):
                newest[key] = version
        rows: dict[tuple[str, str], dict[str, dict[str, dict[str, Any]]]] = {}
        for item in pc.visible_deployments(request):
            if item.get("state") == "UNDEPLOYED":
                continue
            key = (_team(item), str(item.get("applicationName") or item.get("application") or item["id"]))
            version = str(item.get("packageId")).partition(":")[2] or "?"
            cell = rows.setdefault(key, {}).setdefault(str(item.get("environment") or ""), {})
            entry = cell.setdefault(version, {"version": version, "deployments": 0, "running": 0})
            entry["deployments"] += 1
            entry["running"] += item.get("state") == "RUNNING"
        environments = _environment_order({name for cells in rows.values() for name in cells})
    output = []
    for key, cells in sorted(rows.items(), key=lambda row: (row[0][1].lower(), row[0][0])):
        columns, ahead = {}, None
        for name in environments:
            if name not in cells:
                continue
            found = sorted(cells[name].values(), key=lambda value: rank(key, value["version"]), reverse=True)
            behind = ahead if ahead is not None and rank(key, found[-1]["version"]) < rank(key, ahead) else None
            columns[name] = {"versions": found, "mixed": len(found) > 1, "behind": behind}
            if ahead is None or rank(key, found[0]["version"]) > rank(key, ahead):
                ahead = found[0]["version"]
        latest = newest.get(key)
        output.append({"teamId": key[0], "application": key[1], "environments": columns, "latest": latest,
                       "latestDeployed": latest is None or any(latest in cell for cell in cells.values())})
    return {"environments": environments, "applications": output[:MAX_ROWS], "total": len(output)}


def shown(entry: dict[str, Any]) -> str | None:
    """The value as text without credentials, or None for a secret."""
    core, key = pc.core(), str(entry.get("key"))
    if entry.get("data_type") == "password" or (core._PROFILE_SECRET_NAME.search(key)
                                                and not key.lower().endswith(core._PROFILE_NOT_SECRET_SUFFIX)):
        return None
    value = entry.get("value", "")
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if text.lstrip()[:1] in ("{", "[") and re.search(r"private.?key|password|secret|token|credential", text, re.I):
        return None
    if "PRIVATE KEY-----" in text:
        return None
    return _CREDENTIAL_PAIR.sub(r"\1***", _CREDENTIAL_IN_URL.sub(r"\1***@", text))


def settings(request: Request, query: str, environment: str = "") -> dict[str, Any]:
    words = query.lower().split()[:8]
    if len("".join(words)) < 2:
        raise HTTPException(422, "Enter at least two characters")
    core, identity = pc.core(), pc.caller(request)
    # Values belong to the Environments & secrets area, so that level applies here too.
    by_team = None
    if identity.get("teamKind") == "delivery":
        by_team = {team.get("id"): section_access.levels(team) for team in core.read_json(core.TEAMS_FILE, [])}
    rows: dict[tuple, dict[str, Any]] = {}
    searched = hidden = 0
    with pc.batch():
        for item in pc.visible_deployments(request):
            name = str(item.get("environment") or "")
            if item.get("state") == "UNDEPLOYED" or (environment and name != environment):
                continue
            if by_team is not None and by_team.get(_team(item), {}).get("environments", "none") == "none":
                hidden += 1
                continue
            package = pc.package_of(item)
            if package is None:
                continue
            searched += 1
            for entry in release_insight.profile(package, name):
                value = shown(entry)
                haystack = f"{entry['key']} {value or ''}".lower()
                if not all(word in haystack for word in words):
                    continue
                application = str(item.get("applicationName") or item.get("application"))
                key = (_team(item), application, str(item.get("packageId")), name, str(entry["key"]))
                row = rows.setdefault(key, {"teamId": key[0], "application": application, "packageId": key[2], "environment": name,
                                            "key": key[4], "value": None if value is None else value[:500],
                                            "secret": value is None, "deployments": 0})
                row["deployments"] += 1
    if hidden and not searched:
        raise HTTPException(403, "Your team has no access to Environments & secrets. Ask the Admin to enable it.")
    found = sorted(rows.values(), key=lambda row: (row["application"].lower(), row["environment"], row["key"], row["packageId"]))
    return {"query": query, "results": found[:MAX_ROWS], "total": len(found), "searched": searched,
            "applications": len({(row["teamId"], row["application"]) for row in found})}


def register(router: APIRouter) -> None:
    @router.get("/versions")
    def version_matrix(request: Request):
        return versions(request)

    @router.get("/settings")
    def find_setting(request: Request, q: str = "", environment: str = ""):
        return settings(request, q[:200], environment[:120])
