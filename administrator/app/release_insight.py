"""Release insight: release history, diffs, environment comparison and conflict checks.

* ``GET /api/change-control/releases/{deploymentId}`` - the deployment's
  revisions with the *full* state at each revision (revision snapshots are
  partial; they are folded in order), plus the change requests and staged
  rollouts that touched it. Every earlier revision can be rolled back to with
  a ``revert`` change request, which restores the package version as well as
  the configuration.
* ``GET /api/change-control/diff/revisions/{deploymentId}?from=&to=`` - field
  diff between two revisions, with a package diff when the version differs.
* ``GET /api/change-control/diff/packages?from=&to=`` - two package versions:
  tasks, environments, profile properties, secret names, resources, schemas
  and code files (added, removed, changed by content hash). Values of secret
  properties are never returned.
* ``GET /api/change-control/compare/environments?packageId=`` - one package's
  environment profiles side by side with missing, blank and differing values,
  and the required secrets each deployment has (names only).
* ``GET /api/change-control/compare/deployments?left=&right=``
* ``GET /api/change-control/conflicts`` - listener-port conflicts between
  deployments on the same machine and duplicate application placements.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from . import prod_common as pc

FOLD_IGNORED = {"revertedRevision", "rolling", "deleted"}
STATE_KEYS = ("packageId", "environment", "dataPlaneId", "namespace", "instances", "healthCheckEnabled", "restartOnFailure",
              "starterStates", "configuredSecretKeys", "state")
FILE_LIMIT = 5000
OCCUPYING = {"RUNNING", "STARTING", "DEGRADED", "DEPLOYED"}
LIVE = {"RUNNING", "STARTING", "DEGRADED"}
_TOKEN = re.compile(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])")


# ----------------------------------------------------------------- packages

def team_package(package_id: str, team_id: str) -> dict[str, Any] | None:
    core = pc.core()
    return next((value for value in core.package_inventory() if value.get("packageId") == package_id
                 and value.get("teamId", core.TECHNOLOGY_TEAM_ID) == team_id), None)


def visible_package(request: Request, package_id: str, team_id: str | None) -> dict[str, Any]:
    core = pc.core()
    matches = [value for value in core.visible_assets(request, core.package_inventory(), team_id) if value.get("packageId") == package_id]
    if not matches:
        raise HTTPException(404, f"Package {package_id} not found")
    if len(matches) > 1:
        raise HTTPException(409, "Select the delivery team (teamId) for this package version")
    return matches[0]


def profile(package: dict[str, Any], environment: str) -> list[dict[str, Any]]:
    from . import insight_topology  # noqa: PLC0415

    try:
        return insight_topology.environment_profile(package, environment) or []
    except HTTPException:
        return []


def public_value(entry: dict[str, Any]) -> Any:
    """Profile values for display: secret (password) values are never returned."""
    return None if entry.get("data_type") == "password" else entry.get("value", "")


def package_files(package: dict[str, Any]) -> dict[str, dict[str, Any]]:
    core = pc.core()
    try:
        root = core.stored_package_path(package)
    except HTTPException:
        return {}
    output: dict[str, dict[str, Any]] = {}
    if not root.exists():
        return output
    for path in sorted(root.rglob("*")):
        if len(output) >= FILE_LIMIT:
            break
        if not path.is_file() or path.is_symlink() or path.name.startswith("."):
            continue
        name = path.relative_to(root).as_posix()
        try:
            body = path.read_bytes()
        except OSError:
            continue
        output[name] = {"sha256": hashlib.sha256(body).hexdigest(), "size": len(body)}
    return output


def category(name: str) -> str:
    if name.startswith("application/tasks/"):
        return "tasks"
    if name.startswith("application/resources/"):
        return "resources"
    if name.startswith("application/schemas/"):
        return "schemas"
    if name.startswith("environments/"):
        return "environments"
    if name.startswith("deployment/"):
        return "deployment descriptors"
    if name.endswith(".py"):
        return "code"
    return "other"


def tasks_of(package: dict[str, Any]) -> dict[str, dict[str, Any]]:
    try:
        values = pc.core().package_task_inventory(package)
    except HTTPException:
        values = []
    return {str(task.get("id")): task for task in values if isinstance(task, dict) and task.get("id")}


def task_signature(task: dict[str, Any]) -> list[str]:
    return [f"{activity.get('id')}:{activity.get('type')}" for activity in task.get("activities") or [] if isinstance(activity, dict)]


def keyed_diff(left: dict[str, Any], right: dict[str, Any]) -> dict[str, list[str]]:
    return {"added": sorted(set(right) - set(left)), "removed": sorted(set(left) - set(right)),
            "changed": sorted(key for key in set(left) & set(right) if left[key] != right[key])}


def package_diff(source: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    core = pc.core()
    left_tasks, right_tasks = tasks_of(source), tasks_of(target)
    left_files, right_files = package_files(source), package_files(target)
    tasks = []
    for task_id in sorted(set(left_tasks) | set(right_tasks)):
        before, after = left_tasks.get(task_id), right_tasks.get(task_id)
        if before is None or after is None:
            change = "added" if before is None else "removed"
        else:
            content = f"application/tasks/{task_id}.json"
            changed = (task_signature(before) != task_signature(after) or before.get("starter") != after.get("starter")
                       or before.get("name") != after.get("name")
                       or (content in left_files and content in right_files and left_files[content]["sha256"] != right_files[content]["sha256"]))
            change = "changed" if changed else "unchanged"
        current = after or before or {}
        detail = {"id": task_id, "name": current.get("name") or task_id, "change": change, "starter": bool(current.get("starter"))}
        if before and after and change == "changed":
            left_activities, right_activities = set(task_signature(before)), set(task_signature(after))
            detail["activitiesAdded"] = sorted(right_activities - left_activities)[:100]
            detail["activitiesRemoved"] = sorted(left_activities - right_activities)[:100]
            detail["activityCount"] = {"from": len(task_signature(before)), "to": len(task_signature(after))}
        tasks.append(detail)
    environments = sorted(set(core.package_environments(source)) | set(core.package_environments(target)))
    properties = []
    for environment in environments:
        before = {entry["key"]: entry for entry in profile(source, environment)}
        after = {entry["key"]: entry for entry in profile(target, environment)}
        for key in sorted(set(before) | set(after)):
            old, new = before.get(key), after.get(key)
            if old and new and old.get("value") == new.get("value") and old.get("data_type") == new.get("data_type"):
                continue
            secret = (old or {}).get("data_type") == "password" or (new or {}).get("data_type") == "password"
            properties.append({"environment": environment, "key": key, "change": "added" if old is None else "removed" if new is None else "changed",
                               "secret": secret, "from": None if old is None else public_value(old), "to": None if new is None else public_value(new),
                               "typeFrom": (old or {}).get("data_type"), "typeTo": (new or {}).get("data_type")})
    secrets = []
    for environment in environments:
        before, after = set(core.required_secrets(source, environment)), set(core.required_secrets(target, environment))
        if before != after:
            secrets.append({"environment": environment, "added": sorted(after - before), "removed": sorted(before - after)})
    files = []
    for name in sorted(set(left_files) | set(right_files)):
        old, new = left_files.get(name), right_files.get(name)
        if old and new and old["sha256"] == new["sha256"]:
            continue
        files.append({"path": name, "category": category(name), "change": "added" if old is None else "removed" if new is None else "changed",
                      "sizeFrom": (old or {}).get("size"), "sizeTo": (new or {}).get("size")})
    metadata = {}
    for key in ("runtime", "target", "applicationName", "formatVersion"):
        if source.get(key) != target.get(key):
            metadata[key] = {"from": source.get(key), "to": target.get(key)}
    left_libraries = {str(item.get("id") or item.get("name")): item.get("version") for item in source.get("libraries") or [] if isinstance(item, dict)}
    right_libraries = {str(item.get("id") or item.get("name")): item.get("version") for item in target.get("libraries") or [] if isinstance(item, dict)}
    by_category: dict[str, dict[str, int]] = {}
    for value in files:
        bucket = by_category.setdefault(value["category"], {"added": 0, "removed": 0, "changed": 0})
        bucket[value["change"]] += 1
    return {
        "from": {"packageId": source.get("packageId"), "version": source.get("version"), "receivedAt": source.get("receivedAt"), "sha256": source.get("sha256")},
        "to": {"packageId": target.get("packageId"), "version": target.get("version"), "receivedAt": target.get("receivedAt"), "sha256": target.get("sha256")},
        "sameApplication": core.same_application(target, {"applicationId": source.get("applicationId"), "packageId": source.get("packageId")}),
        "metadata": metadata,
        "environments": keyed_diff({name: 1 for name in core.package_environments(source)}, {name: 1 for name in core.package_environments(target)}),
        "tasks": [task for task in tasks if task["change"] != "unchanged"], "unchangedTasks": sum(task["change"] == "unchanged" for task in tasks),
        "properties": properties[:2000], "secrets": secrets, "libraries": keyed_diff(left_libraries, right_libraries),
        "files": files[:2000], "filesByCategory": by_category, "fileLimitReached": len(left_files) >= FILE_LIMIT or len(right_files) >= FILE_LIMIT,
        "summary": {"tasksChanged": sum(task["change"] != "unchanged" for task in tasks), "propertiesChanged": len(properties),
                    "filesChanged": len(files), "secretChanges": len(secrets)},
    }


# ---------------------------------------------------------------- revisions

def deployment_revisions(deployment_id: str) -> list[dict[str, Any]]:
    core = pc.core()
    values = [value for value in core.read_json(core.REVISIONS_FILE, []) if value.get("assetType") == "deployment" and value.get("assetId") == deployment_id]
    return sorted(values, key=lambda value: int(value.get("revision") or 0))


def folded(revisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each revision with the deployment state accumulated up to and including it."""
    state: dict[str, Any] = {}
    output = []
    for revision in revisions:
        snapshot = revision.get("snapshot") if isinstance(revision.get("snapshot"), dict) else {}
        before = dict(state)
        for key, value in snapshot.items():
            if key not in FOLD_IGNORED:
                state[key] = value
        changed = sorted(key for key in set(before) | set(state) if before.get(key) != state.get(key))
        output.append({"revision": revision.get("revision"), "id": revision.get("id"), "time": revision.get("time"), "action": revision.get("action"),
                       "actor": revision.get("actor"), "detail": revision.get("detail"), "state": {key: state.get(key) for key in STATE_KEYS if key in state},
                       "changed": changed})
    return output


def folded_state(deployment_id: str, revision: int) -> dict[str, Any] | None:
    return next((value["state"] for value in folded(deployment_revisions(deployment_id)) if int(value.get("revision") or 0) == int(revision)), None)


def current_state(item: dict[str, Any]) -> dict[str, Any]:
    from . import change_requests  # noqa: PLC0415

    secrets = sorted(change_requests.configured_secret_names(item))
    return {"packageId": item.get("packageId"), "environment": item.get("environment"), "dataPlaneId": pc.plane_of(item),
            "namespace": item.get("namespace", "default"), "instances": item.get("desiredInstances"),
            "healthCheckEnabled": item.get("healthCheckEnabled", True), "restartOnFailure": item.get("restartOnFailure", False),
            "starterStates": item.get("starterStates", {}), "configuredSecretKeys": secrets, "state": item.get("state")}


def state_diff(left: dict[str, Any], right: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"field": key, "from": left.get(key), "to": right.get(key)} for key in STATE_KEYS
            if key in left or key in right if left.get(key) != right.get(key)]


def readable_deployment(request: Request, deployment_id: str) -> dict[str, Any]:
    item = pc.deployment(deployment_id)
    if item is None:
        raise HTTPException(404, "Deployment not found")
    pc.core().require_asset(request, item)
    return item


# ---------------------------------------------------------------- conflicts

def port_key(key: str) -> bool:
    tokens = [token.casefold() for part in re.split(r"[._\-\s/:]+", key) for token in _TOKEN.findall(part)]
    return bool(tokens) and tokens[-1] == "port"


def listener_ports(item: dict[str, Any], environment: str | None = None, package: dict[str, Any] | None = None) -> dict[int, str]:
    """Ports a deployment listens on: those of its Starter Tasks, or port-named properties when the package has no readable listener."""
    from . import listeners  # noqa: PLC0415

    package = package if package is not None else pc.package_of(item)
    if not package:
        return {}
    output: dict[int, str] = {}
    found = listeners.of(item, environment, package)
    if found and all(value["port"] for value in found):
        for value in found:
            output.setdefault(value["port"], value["key"])
        return output
    for entry in profile(package, environment or item.get("environment") or ""):
        if entry.get("data_type") == "password" or not port_key(str(entry["key"])):
            continue
        text = str(entry.get("value", "")).strip()
        if text.isdecimal() and 0 < int(text) < 65536:
            output.setdefault(int(text), str(entry["key"]))
    return output


def plane_types() -> dict[str, str]:
    return {plane["id"]: str(plane.get("type") or "") for plane in pc.core().data_plane_inventory()}


def port_conflicts_for(item: dict[str, Any], *, package: dict[str, Any] | None = None, environment: str | None = None,
                       deployments: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Live deployments on the same (non-Kubernetes) machine that listen on a port ``item`` would use."""
    plane = pc.plane_of(item)
    if plane_types().get(plane) == "kubernetes":
        return []
    ports = listener_ports(item, environment, package)
    if not ports:
        return []
    output = []
    with pc.batch():
        for other in deployments if deployments is not None else pc.deployments():
            if other.get("id") == item.get("id") or pc.plane_of(other) != plane or other.get("state") not in LIVE:
                continue
            for port, key in listener_ports(other).items():
                if port in ports:
                    output.append({"port": port, "key": ports[port], "otherKey": key, "deploymentId": other["id"],
                                   "application": other.get("application"), "environment": other.get("environment")})
    return output


def conflicts(request: Request, plane_id: str | None = None) -> dict[str, Any]:
    with pc.batch():
        return _conflicts(request, plane_id)


def _conflicts(request: Request, plane_id: str | None) -> dict[str, Any]:
    core = pc.core()
    visible_ids = {item["id"] for item in pc.visible_deployments(request)}
    technology = pc.is_technology(pc.caller(request))
    types = plane_types()
    everything = [item for item in pc.deployments() if item.get("state") in OCCUPYING and (not plane_id or pc.plane_of(item) == plane_id)]
    by_plane: dict[str, list[dict[str, Any]]] = {}
    for item in everything:
        by_plane.setdefault(pc.plane_of(item), []).append(item)
    ports, duplicates = [], []
    for plane, items in sorted(by_plane.items()):
        if types.get(plane) != "kubernetes":
            usage: dict[int, list[dict[str, Any]]] = {}
            for item in items:
                for port, key in listener_ports(item).items():
                    usage.setdefault(port, []).append({"deploymentId": item["id"], "application": item.get("application"),
                                                        "environment": item.get("environment"), "state": item.get("state"), "key": key,
                                                        "teamId": item.get("teamId", core.TECHNOLOGY_TEAM_ID)})
            for port, users in sorted(usage.items()):
                if len(users) < 2 or not any(user["deploymentId"] in visible_ids for user in users):
                    continue
                live = sum(user["state"] in LIVE for user in users)
                shown = [user if user["deploymentId"] in visible_ids or technology else
                         {"deploymentId": None, "application": "another team's deployment", "environment": None, "state": user["state"], "key": None}
                         for user in users]
                ports.append({"dataPlaneId": plane, "port": port, "severity": "conflict" if live >= 2 else "warning",
                              "detail": f"{live} running deployment(s) use port {port}" if live >= 2 else
                              f"Port {port} is configured for {len(users)} deployments; only one can run at a time",
                              "deployments": shown})
        placements: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for item in items:
            if item["id"] in visible_ids:
                placements.setdefault((str(item.get("applicationId") or item.get("application")), str(item.get("environment"))), []).append(item)
        for (application, environment), values in placements.items():
            if len(values) > 1:
                duplicates.append({"dataPlaneId": plane, "application": values[0].get("application"), "environment": environment,
                                   "deployments": [{"deploymentId": value["id"], "packageId": value.get("packageId"), "state": value.get("state")} for value in values]})
    return {"checkedAt": pc.stamp(), "portConflicts": ports, "duplicatePlacements": duplicates,
            "count": sum(value["severity"] == "conflict" for value in ports)}


# ------------------------------------------------------------------- routes

def register(router: APIRouter) -> None:
    @router.get("/releases/{deployment_id}")
    def releases(deployment_id: str, request: Request):
        from . import change_requests, rollouts  # noqa: PLC0415

        identity = pc.caller(request)
        item = readable_deployment(request, deployment_id)
        history = folded(deployment_revisions(deployment_id))
        current = item.get("packageId")
        for entry in history:
            entry["current"] = False
            entry["rollbackable"] = bool(entry["state"].get("packageId") or entry["state"].get("environment"))
        if history:
            history[-1]["current"] = True
            history[-1]["rollbackable"] = False
        changes = [change_requests.summary(value) for value in change_requests.requests()
                   if change_requests.visible(identity, value) and any(action.get("deploymentId") == deployment_id for action in value.get("actions") or [])]
        staged = [{"id": value["id"], "name": value.get("name"), "status": value.get("status"), "targetPackageId": value.get("targetPackageId"),
                   "createdAt": value.get("createdAt"), "previousPackageId": (value.get("deployments") or {}).get(deployment_id, {}).get("previousPackageId")}
                  for value in rollouts.rollouts() if deployment_id in (value.get("deployments") or {})]
        versions = []
        for entry in history:
            package_id = entry["state"].get("packageId")
            if package_id and (not versions or versions[-1]["packageId"] != package_id):
                versions.append({"packageId": package_id, "since": entry["time"], "revision": entry["revision"], "by": entry["actor"]})
        first = int(history[0]["revision"] or 0) if history else 0
        return {"deploymentId": deployment_id, "application": item.get("application"), "environment": item.get("environment"),
                "dataPlaneId": pc.plane_of(item), "state": item.get("state"), "packageId": current, "teamId": item.get("teamId"),
                "historyTruncated": first > 1, "current": current_state(item), "revisions": list(reversed(history)),
                "versions": list(reversed(versions)), "changeRequests": list(reversed(changes)), "rollouts": list(reversed(staged))}

    @router.get("/diff/revisions/{deployment_id}")
    def revision_diff(deployment_id: str, request: Request, to: str = "current"):
        item = readable_deployment(request, deployment_id)
        source_value = request.query_params.get("from")
        if not source_value:
            raise HTTPException(422, "from (a revision number) is required")
        history = {int(value["revision"] or 0): value["state"] for value in folded(deployment_revisions(deployment_id))}
        try:
            source = history[int(source_value)]
        except (KeyError, ValueError) as error:
            raise HTTPException(404, f"Revision {source_value} not found") from error
        if to == "current":
            # Only fields the revision history recorded: older snapshots do not carry every field.
            target = {key: value for key, value in current_state(item).items() if key in source}
        else:
            try:
                target = history[int(to)]
            except (KeyError, ValueError) as error:
                raise HTTPException(404, f"Revision {to} not found") from error
        output: dict[str, Any] = {"deploymentId": deployment_id, "from": source_value, "to": to, "changes": state_diff(source, target)}
        team = item.get("teamId", pc.core().TECHNOLOGY_TEAM_ID)
        if source.get("packageId") and target.get("packageId") and source["packageId"] != target["packageId"]:
            left, right = team_package(source["packageId"], team), team_package(target["packageId"], team)
            output["packageDiff"] = package_diff(left, right) if left and right else None
            output["packageDiffUnavailable"] = None if left and right else "One of the package versions is no longer in the repository"
        return output

    @router.get("/diff/packages")
    def diff_packages(request: Request, to: str, teamId: str | None = None):
        source_id = request.query_params.get("from")
        if not source_id:
            raise HTTPException(422, "from (a package id) is required")
        source = visible_package(request, source_id, teamId)
        target = visible_package(request, to, teamId or source.get("teamId"))
        return package_diff(source, target)

    @router.get("/compare/environments")
    def compare_environments(request: Request, packageId: str, teamId: str | None = None, environments: str = ""):
        core = pc.core()
        package = visible_package(request, packageId, teamId)
        available = core.package_environments(package)
        chosen = [value.strip() for value in environments.split(",") if value.strip()] or available
        unknown = [value for value in chosen if value not in available]
        if unknown:
            raise HTTPException(404, f"Environment profile not found: {', '.join(unknown)}")
        profiles = {environment: {entry["key"]: entry for entry in profile(package, environment)} for environment in chosen}
        rows = []
        for key in sorted({key for values in profiles.values() for key in values}):
            entries = {environment: profiles[environment].get(key) for environment in chosen}
            secret = any((entry or {}).get("data_type") == "password" for entry in entries.values())
            missing = [environment for environment, entry in entries.items() if entry is None]
            blank = [environment for environment, entry in entries.items() if entry is not None and entry.get("data_type") != "password"
                     and str(entry.get("value", "")).strip() == ""]
            present = [public_value(entry) for entry in entries.values() if entry is not None]
            differs = not secret and len({repr(value) for value in present}) > 1
            types = sorted({str(entry.get("data_type") or "string") for entry in entries.values() if entry is not None})
            rows.append({"key": key, "secret": secret, "types": types, "missingIn": missing, "blankIn": blank, "differs": differs,
                         "typeMismatch": len(types) > 1,
                         "values": {environment: None if entry is None else {"value": public_value(entry), "type": entry.get("data_type") or "string"}
                                    for environment, entry in entries.items()}})
        team = package.get("teamId", core.TECHNOLOGY_TEAM_ID)
        # One read of the secret store for all rows: it was parsed twice for each deployment.
        store, cipher = core.read_json(core.SECRETS_FILE, {}), core.secret_cipher()
        deployments = []
        for item in pc.deployments():
            if item.get("packageId") != packageId or item.get("teamId", core.TECHNOLOGY_TEAM_ID) != team or item.get("environment") not in chosen:
                continue
            values = core.deployment_secret_values(item["id"], store, cipher)
            required, missing = core.missing_deployment_secrets(item, item["environment"], package, values=values)
            deployments.append({"deploymentId": item["id"], "application": item.get("application"), "environment": item.get("environment"),
                                "dataPlaneId": pc.plane_of(item), "state": item.get("state"), "requiredSecrets": required,
                                "missingSecrets": missing, "configuredSecrets": sorted(name for name, value in values.items() if value)})
        secrets = {environment: core.required_secrets(package, environment) for environment in chosen}
        return {"packageId": packageId, "teamId": team, "environments": chosen, "properties": rows, "requiredSecrets": secrets,
                "summary": {"properties": len(rows), "missing": sum(bool(row["missingIn"]) for row in rows),
                            "blank": sum(bool(row["blankIn"]) for row in rows), "differs": sum(row["differs"] for row in rows),
                            "typeMismatch": sum(row["typeMismatch"] for row in rows)},
                "deployments": deployments}

    @router.get("/compare/deployments")
    def compare_deployments(request: Request, left: str, right: str):
        core = pc.core()
        first, second = readable_deployment(request, left), readable_deployment(request, right)
        a, b = current_state(first), current_state(second)
        output: dict[str, Any] = {"left": {"deploymentId": left, "application": first.get("application"), **a},
                                  "right": {"deploymentId": right, "application": second.get("application"), **b},
                                  "changes": state_diff(a, b)}
        package_a, package_b = core.deployment_package(first), core.deployment_package(second)
        properties = []
        if package_a and package_b:
            values_a = {entry["key"]: entry for entry in profile(package_a, first.get("environment") or "")}
            values_b = {entry["key"]: entry for entry in profile(package_b, second.get("environment") or "")}
            for key in sorted(set(values_a) | set(values_b)):
                x, y = values_a.get(key), values_b.get(key)
                if x and y and x.get("value") == y.get("value") and x.get("data_type") == y.get("data_type"):
                    continue
                properties.append({"key": key, "secret": (x or {}).get("data_type") == "password" or (y or {}).get("data_type") == "password",
                                   "left": None if x is None else public_value(x), "right": None if y is None else public_value(y),
                                   "missingIn": "left" if x is None else "right" if y is None else None})
        output["properties"] = properties
        output["secretNames"] = {"onlyLeft": sorted(set(a["configuredSecretKeys"]) - set(b["configuredSecretKeys"])),
                                 "onlyRight": sorted(set(b["configuredSecretKeys"]) - set(a["configuredSecretKeys"]))}
        return output

    @router.get("/conflicts")
    def list_conflicts(request: Request, dataPlaneId: str | None = None):
        return conflicts(request, dataPlaneId)
