"""Security, access, secrets and platform administration for the MINA Control Plane.

``install(app, core)`` is the only hook into ``main`` (like production.py and
runtime_ops.py). It registers ``/api/governance/*`` and:

* **Scoped service accounts** - API credentials for CI/CD and monitoring with
  scopes (read, deploy, operate, secrets, approve, admin), optional per-
  environment scopes ("deploy to test, read-only in production"), an expiry,
  an optional client-network allow-list, last-used tracking, rotation and
  revocation. Tokens (``mina-sa_...``) are shown once and stored as SHA-256
  hashes. ``main.resolve_identity`` consults :func:`resolve_service_account`
  through ``main.IDENTITY_RESOLVERS``; :func:`governance_middleware` enforces
  the scopes before the request reaches a route.
* **Credential activity and lockouts** - which credential (admin key, team
  token, service account, agent key) was used when and from where, with
  revoke; addresses throttled after failed sign-ins, with release.
* **Secret versions and rotation** - every change of a deployment secret is
  kept as an encrypted version (``main.SECRET_HOOKS``). Operators see which
  deployments use a secret name, how old each value is and whether values
  differ (keyed fingerprints), rotate one name across many deployments with an
  optional restart, and roll back to an earlier version. Values are never
  returned by the API, written to the audit trail or exported.
* **Team quotas** - maximum active deployments, worker instances and packages
  per team, enforced through ``main.DEPLOYMENT_GUARDS`` and ``main.PACKAGE_GUARDS``.
* **Security posture** - a checklist of risky settings and stale credentials.
* **Configuration export/import** - teams, principals, resources, quotas and
  governance settings as JSON without secret values, with a dry-run plan.

State lives in ``<data>/production/governance-*.json`` so state backups include it.
"""
from __future__ import annotations

import asyncio
import base64
import contextvars
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets as token_source
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import audit_ledger, insight_logs
from . import prod_common as pc

LOG = logging.getLogger(__name__)

ACCOUNTS_FILE = "governance-service-accounts.json"
ACTIVITY_FILE = "governance-credential-activity.json"
HISTORY_FILE = "governance-secret-history.json"
QUOTAS_FILE = "governance-quotas.json"
SETTINGS_FILE = "governance-settings.json"

TOKEN_PREFIX = "mina-sa_"
USERNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SCOPES = ("read", "deploy", "operate", "secrets", "approve", "admin")
DEFAULT_SETTINGS = {"serviceAccountDefaultDays": 90, "serviceAccountMaxDays": 365, "unusedCredentialDays": 90,
                    "secretRotationDays": 180, "secretVersionsKept": 10}
SETTING_LIMITS = {"serviceAccountDefaultDays": (1, 3650), "serviceAccountMaxDays": (1, 3650),
                  "unusedCredentialDays": (1, 3650), "secretRotationDays": (0, 3650), "secretVersionsKept": (1, 100)}
ENV_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$")
SECRET_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,200}$")
READ_METHODS = {"GET", "HEAD", "OPTIONS"}
OPERATE_ACTIONS = {"start", "stop", "restart", "kill", "instances", "starters"}
MAX_BODY_INSPECT = 4 * 1024 * 1024
ACTIVITY_PERSIST_SECONDS = 30
MAX_ACTIVITY = 2000
MAX_ACCOUNTS = 1000
MAX_IMPORT_BYTES = 5 * 1024 * 1024

_REQUEST: contextvars.ContextVar[Any] = contextvars.ContextVar("mina_governance_request", default=None)
_SOURCE: contextvars.ContextVar[str] = contextvars.ContextVar("mina_governance_secret_source", default="update")
_ACTIVITY: dict[str, Any] = {"path": None, "values": {}, "dirty": False, "written": 0.0}
_KEYS: dict[str, bytes] = {}
_ACTIVITY_LOCK = threading.Lock()


# =============================================================== small helpers

def core() -> Any:
    return pc.core()


def tech_id() -> str:
    return core().TECHNOLOGY_TEAM_ID


def settings() -> dict[str, Any]:
    stored = pc.load(SETTINGS_FILE, {})
    output = dict(DEFAULT_SETTINGS)
    for key, (low, high) in SETTING_LIMITS.items():
        value = stored.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
            output[key] = value
    return output


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def days_since(value: Any) -> float | None:
    seconds = pc.age_seconds(value)
    return None if seconds is None else round(seconds / 86400, 2)


def no_store(value: Any) -> JSONResponse:
    return JSONResponse(value, headers={"Cache-Control": "no-store"})


def fingerprint_key() -> bytes:
    """HMAC key for value fingerprints, derived from the Control Plane secret key."""
    marker = str(core().DATA_DIR)
    if marker not in _KEYS:
        configured = core().env_value("MINA_ADMIN_SECRET_KEY", "").encode()
        if configured:
            material = configured
        else:
            core().secret_cipher()  # creates the key file on first use
            material = core().KEY_FILE.read_bytes().strip()
        _KEYS[marker] = hashlib.sha256(b"mina-secret-fingerprint-v1|" + material).digest()
    return _KEYS[marker]


def fingerprint(value: str) -> str:
    """Short keyed fingerprint: equal values match, the value cannot be recovered without the key."""
    return hmac.new(fingerprint_key(), value.encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()[:16]


def caller_name(identity: dict[str, Any]) -> str:
    return pc.text(identity.get("name") or "administrator", 200)


def active_teams() -> list[dict[str, Any]]:
    return [team for team in core().read_json(core().TEAMS_FILE, []) if team.get("status") == "ACTIVE"]


def all_deployments() -> list[dict[str, Any]]:
    return core().read_json(core().DEPLOYMENTS_FILE, [])


# ============================================================ service accounts

def accounts() -> list[dict[str, Any]]:
    return pc.load(ACCOUNTS_FILE, [])


def public_account(account: dict[str, Any], activity: dict[str, Any] | None = None) -> dict[str, Any]:
    output = {key: value for key, value in account.items() if key != "tokenHash"}
    output["username"] = username_of(account)
    usage = (activity or {}).get(f"service-account:{account.get('id')}") or {}
    output["lastUsedAt"] = usage.get("lastSeenAt") or account.get("lastUsedAt")
    output["lastUsedFrom"] = usage.get("lastAddress") or account.get("lastUsedFrom")
    expires = pc.parse_time(account.get("expiresAt"))
    if account.get("status") == "ACTIVE" and expires is not None and expires <= pc.utcnow():
        output["status"] = "EXPIRED"
    return output


def roles_for(team_kind: str, scopes: set[str]) -> list[str]:
    if team_kind == "technology":
        return ["Owner"] if "admin" in scopes else ["Service Account"]
    roles = ["Application Manager"] if scopes & {"deploy", "operate", "secrets"} else ["Application Viewer"]
    if "approve" in scopes:
        roles.append("Release Approver")
    return roles


def account_identity(account: dict[str, Any], team: dict[str, Any]) -> dict[str, Any]:
    scopes = set(account.get("scopes") or [])
    environment_scopes = {env: list(values) for env, values in (account.get("environmentScopes") or {}).items()}
    every = scopes | {scope for values in environment_scopes.values() for scope in values}
    technology = team.get("id") == tech_id()
    return {"principalId": f"service-account:{account['id']}", "name": f"{account.get('name') or account['id']} (service account)",
            "teamId": team["id"], "teamKind": team.get("kind") or ("technology" if technology else "delivery"),
            "controlPlaneAccess": bool(technology and team.get("controlPlaneAccess", True)),
            "roles": roles_for("technology" if technology else "delivery", every),
            "serviceAccountId": account["id"], "scopes": sorted(scopes), "environmentScopes": environment_scopes,
            "allowedNetworks": list(account.get("allowedNetworks") or [])}


def resolve_service_account(presented: str) -> dict[str, Any] | None:
    """main.IDENTITY_RESOLVERS entry: identity for an active, unexpired service-account token."""
    if not presented.startswith(TOKEN_PREFIX):
        return None
    digest = core().token_hash(presented)
    match = None
    for account in accounts():
        # Compare every stored hash in constant time; do not stop at the first match.
        if hmac.compare_digest(str(account.get("tokenHash") or ""), digest):
            match = account
    if match is None or match.get("status") != "ACTIVE":
        return None
    expires = pc.parse_time(match.get("expiresAt"))
    if expires is None or expires <= pc.utcnow():
        return None
    team = next((value for value in active_teams() if value.get("id") == match.get("teamId")), None)
    if team is None:
        return None
    return account_identity(match, team)


def username_of(account: dict[str, Any]) -> str:
    """The HTTP Basic username. Accounts made before usernames existed use their id."""
    return str(account.get("username") or account.get("id") or "")


def new_username(wanted: str, name: str, values: list[dict[str, Any]]) -> str:
    taken = {username_of(value).casefold() for value in values}
    if wanted:
        if not USERNAME.fullmatch(wanted):
            raise HTTPException(422, "A username uses letters, digits, dots, hyphens and underscores (at most 64)")
        if wanted.casefold() in taken:
            raise HTTPException(409, f"The username {wanted} is already used by another service account")
        return wanted
    base = re.sub(r"[^a-z0-9._-]+", "-", name.casefold()).strip("-._")[:56] or "deployer"
    username, index = base, 2
    while username in taken:
        username, index = f"{base}-{index}", index + 1
    return username


def basic_credential(header: str) -> str | None:
    """The service-account token inside an ``Authorization: Basic`` header.

    Only service accounts can use Basic. Any other password (a reverse proxy's
    own Basic sign-in, for example) is ignored, never treated as a credential."""
    scheme, _, value = header.partition(" ")
    if scheme.casefold() != "basic":
        return None
    try:
        username, separator, password = base64.b64decode(value.strip(), validate=True).decode("utf-8").partition(":")
    except ValueError:
        return None
    if not separator or not password.startswith(TOKEN_PREFIX):
        return None
    digest = core().token_hash(password)
    for account in accounts():
        if hmac.compare_digest(str(account.get("tokenHash") or ""), digest):
            if hmac.compare_digest(username_of(account).casefold().encode(), username.strip().casefold().encode()):
                return password
            break
    # Answered with 401 and counted by the sign-in throttle, like a wrong key.
    return f"{TOKEN_PREFIX}refused-{digest[:24]}"


class BasicCredentials:
    """Turns HTTP Basic sign-in into the header every other layer reads."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/api/"):
            headers = dict(scope["headers"])
            supplied = headers.get(b"authorization")
            if supplied and not headers.get(b"x-control-plane-key") and not headers.get(b"x-admin-key"):
                token = await asyncio.to_thread(basic_credential, supplied.decode("latin-1"))
                if token:
                    scope = {**scope, "headers": [*scope["headers"], (b"x-control-plane-key", token.encode("latin-1", "replace"))]}
        await self.app(scope, receive, send)


class ServiceAccountRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    username: str = Field(default="", max_length=64)
    description: str = Field(default="", max_length=1000)
    teamId: str | None = Field(default=None, max_length=160)
    scopes: list[str] = Field(default_factory=lambda: ["read"], max_length=len(SCOPES))
    environmentScopes: dict[str, list[str]] = Field(default_factory=dict)
    allowedNetworks: list[str] = Field(default_factory=list, max_length=50)
    expiresInDays: int | None = Field(default=None, ge=1, le=3650)


class ServiceAccountUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    scopes: list[str] = Field(default_factory=lambda: ["read"], max_length=len(SCOPES))
    environmentScopes: dict[str, list[str]] = Field(default_factory=dict)
    allowedNetworks: list[str] = Field(default_factory=list, max_length=50)


class RotateTokenRequest(BaseModel):
    expiresInDays: int | None = Field(default=None, ge=1, le=3650)


def checked_scopes(values: list[str], technology: bool, field: str = "scopes") -> list[str]:
    output = sorted(set(str(value) for value in values))
    unknown = [value for value in output if value not in SCOPES]
    if unknown:
        raise HTTPException(422, f"Unknown {field}: {', '.join(unknown)}. Use {', '.join(SCOPES)}")
    if "admin" in output and not technology:
        raise HTTPException(422, "Only Technology Team service accounts can hold the admin scope")
    return output


def checked_environment_scopes(values: dict[str, list[str]], technology: bool) -> dict[str, list[str]]:
    if len(values) > 50:
        raise HTTPException(422, "At most 50 environments can be listed")
    output = {}
    for env, scopes in values.items():
        if not ENV_NAME.fullmatch(str(env)):
            raise HTTPException(422, f"Invalid environment name: {str(env)[:60]}")
        listed = checked_scopes(list(scopes or []), technology, f"scopes for {env}")
        if "admin" in listed:
            raise HTTPException(422, "The admin scope applies to every environment; grant it in scopes instead")
        output[str(env)] = listed
    return output


def checked_networks(values: list[str]) -> list[str]:
    output = []
    for value in values:
        try:
            output.append(str(ipaddress.ip_network(str(value).strip(), strict=False)))
        except ValueError as error:
            raise HTTPException(422, f"Invalid network {str(value)[:80]}: use an address or CIDR range") from error
    return sorted(set(output))


def expiry_for(days: int | None) -> str:
    policy = settings()
    chosen = days or policy["serviceAccountDefaultDays"]
    if chosen > policy["serviceAccountMaxDays"]:
        raise HTTPException(422, f"Service-account tokens can live at most {policy['serviceAccountMaxDays']} days (governance settings)")
    return iso(pc.utcnow() + timedelta(days=chosen))


def new_token() -> tuple[str, str, str]:
    raw = TOKEN_PREFIX + token_source.token_urlsafe(32)
    return raw, core().token_hash(raw), raw[:len(TOKEN_PREFIX) + 4] + "..." + raw[-4:]


def find_account(values: list[dict[str, Any]], account_id: str) -> dict[str, Any]:
    account = next((value for value in values if value.get("id") == account_id), None)
    if account is None:
        raise HTTPException(404, "Service account not found")
    return account


# ================================================================ enforcement

def classify(method: str, path: str, body: dict[str, Any]) -> tuple[list[str], bool]:
    """(scopes the request needs, whether it acts on specific environments)."""
    parts = [part for part in path.split("/") if part][1:]  # drop "api"
    if method in READ_METHODS:
        if parts[:2] == ["production", "backups"] and len(parts) > 2:
            return ["admin"], False  # state backups hold encrypted secrets and token hashes
        if parts[:3] == ["governance", "config", "export"]:
            return ["admin"], False
        return ["read"], False
    if parts[:2] == ["deployments", "preflight"]:
        return ["read"], False
    if parts[:1] == ["integration-libraries"] or parts == ["packages"] or (parts[:1] == ["packages"] and method == "DELETE" and len(parts) == 3):
        return ["deploy"], False
    if parts[:1] == ["packages"] and len(parts) == 5 and parts[3] == "environments":
        return ["deploy"], True
    if parts == ["deployments"]:
        return ["deploy"], True
    if parts == ["deployments", "bulk"]:
        return (["deploy"] if body.get("action") == "undeploy" else ["operate"]), True
    if parts[:1] == ["deployments"] and len(parts) >= 2:
        tail = parts[2:]
        if tail == ["secrets"]:
            return ["secrets"], True
        if tail and tail[0] in OPERATE_ACTIONS:
            return ["operate"], True
        if tail == ["configuration"] and body.get("secrets"):
            return ["deploy", "secrets"], True
        return ["deploy"], True
    if parts[:2] == ["production", "promotions"]:
        if len(parts) == 4 and parts[3] in {"approve", "reject"}:
            return ["approve"], True
        return ["deploy"], True
    if parts[:2] == ["production", "rollouts"]:
        return ["deploy"], True
    if parts[:1] == ["runtime-ops"]:
        return ["operate"], True
    if parts == ["releases", "plan"] or parts == ["reliability", "impact"] or parts == ["reliability", "oncall", "route"]:
        return ["read"], False  # dry runs: nothing changes
    if parts[:1] == ["releases"]:
        create = body.get("create") if isinstance(body.get("create"), dict) else {}
        return (["deploy", "secrets"] if create.get("secrets") else ["deploy"]), True
    if parts[:2] == ["delivery", "runtime-residue"] and len(parts) >= 4:
        return ["operate"], True
    if parts[:3] == ["delivery", "package-retention", "apply"]:
        return ["deploy"], False
    if parts[:2] == ["governance", "secrets"]:
        # Rotating or rolling back with restart also restarts workers.
        return (["secrets", "operate"] if body.get("restart") else ["secrets"]), True
    return ["admin"], False


# The body fields each route group really acts on. Any other field is ignored by the
# route, so it must not say which environment the request is about: an extra
# "environment": "dev" let a dev-only account act on production records.
BODY_TARGETS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("deployments", "bulk"), ("deploymentIds",)),
    (("deployments",), ("environment",)),
    (("releases",), ("environment",)),
    (("production", "rollouts"), ("deploymentIds",)),
    (("production", "promotions"), ("toStage",)),
    (("runtime-ops", "failed-jobs"), ("deploymentId",)),
    (("runtime-ops", "runbooks"), ("deploymentId",)),
    (("governance", "secrets", "rotate"), ("deploymentIds",)),
)


def body_targets(parts: list[str], body: dict[str, Any]) -> dict[str, Any]:
    fields = next((names for prefix, names in BODY_TARGETS if tuple(parts[:len(prefix)]) == prefix), ())
    return {name: body[name] for name in fields if name in body}


def request_environments(path: str, body: dict[str, Any]) -> set[str]:
    """Environments a request acts on, from path ids, linked records and the JSON fields the route uses.

    Empty when they cannot be determined, also when the stored record the path names has no known environment."""
    parts = [part for part in path.split("/") if part][1:]
    sent, body = body, body_targets(parts, body)
    deployments = {str(item.get("id")): item for item in all_deployments()}
    found: set[str] = set()
    ids: set[str] = set()
    if parts[:1] == ["packages"] and len(parts) == 5 and parts[3] == "environments":
        found.add(parts[4])
    if isinstance(body.get("environment"), str) and body["environment"]:
        found.add(body["environment"])
    if isinstance(body.get("deploymentId"), str):
        ids.add(body["deploymentId"])
    if parts[:2] in (["runtime-ops", "commands"], ["runtime-ops", "runbooks"]) and len(parts) >= 3:
        target = runtime_record_target(parts, sent)
        if target not in deployments:
            return set()
        ids.add(target)
    for key in ("deploymentIds",):
        if isinstance(body.get(key), list):
            ids.update(str(value) for value in body[key])
    ids.update(part for part in parts if part in deployments)
    if isinstance(body.get("toStage"), str):
        try:
            from . import promotions
            stage = next((value for value in promotions.pipeline().get("stages", []) if value.get("name") == body["toStage"]), None)
            if stage and stage.get("environment"):
                found.add(str(stage["environment"]))
        except Exception:  # pragma: no cover - promotions not installed
            pass
    if parts[:1] == ["releases"] and len(parts) >= 2:
        try:
            from . import releases
            record = releases.find(parts[1])
            if record:
                ids.update(str(value) for value in record.get("deploymentIds") or [])
                if record.get("environment"):
                    found.add(str(record["environment"]))
        except Exception:  # pragma: no cover - releases not installed
            pass
    if parts[:2] in (["production", "rollouts"], ["production", "promotions"]) and len(parts) >= 3:
        try:
            from . import promotions, rollouts
            records = rollouts.rollouts() if parts[1] == "rollouts" else promotions.promotions()
            record = next((value for value in records if value.get("id") == parts[2]), None)
            if record:
                # A rollout stores its deployments by id; without them no environment-scoped
                # account could promote, abort or roll back even its own rollout.
                ids.update(str(value) for value in record.get("deployments") or {})
                for key in ("targetEnvironment", "environment"):
                    if record.get(key):
                        found.add(str(record[key]))
        except Exception:  # pragma: no cover
            pass
    for deployment_id in ids:
        item = deployments.get(deployment_id)
        if item and item.get("environment"):
            found.add(str(item["environment"]))
    return found


def runtime_record_target(parts: list[str], body: dict[str, Any]) -> str | None:
    """The deployment a stored runtime command or runbook acts on."""
    from . import alert_rules, runbooks, runtime_commands
    if parts[1] == "commands":
        record = next((value for value in runtime_commands.commands() if value.get("id") == parts[2]), None)
        return (record or {}).get("deploymentId")
    record = next((value for value in runbooks.runbooks() if value.get("id") == parts[2]), None) or {}
    if parts[3:] != ["run"] or record.get("deploymentId"):
        return record.get("deploymentId")
    incident = next((value for value in pc.load(alert_rules.INCIDENTS_FILE, []) if value.get("id") == body.get("incidentId")), None) \
        if isinstance(body.get("incidentId"), str) else None
    chosen = body.get("deploymentId") or ((incident or {}).get("scope") or {}).get("deploymentId")
    return chosen if isinstance(chosen, str) else None


def require_target_scopes(request: Request, environment: str, required: tuple[str, ...], action: str) -> None:
    """Scope check for a target only the route can see: a backup file or a stored revision.

    The middleware judges the deployment's current environment; a restore or revert can
    move it into another one, where an environment-scoped account may have no rights."""
    identity = getattr(request.state, "identity", None) or {}
    if not identity.get("serviceAccountId") or "admin" in (identity.get("scopes") or []):
        return
    by_environment = identity.get("environmentScopes") or {}
    granted = by_environment.get(environment) or [] if by_environment else identity.get("scopes") or []
    missing = [scope for scope in required if scope not in granted]
    if missing:
        reason = f"This service account lacks the {', '.join(missing)} scope in environment {environment} for {action}"
        pc.audit("service-account.denied", identity["serviceAccountId"], reason, identity=identity, outcome="failure")
        raise HTTPException(403, reason)


def authorize(identity: dict[str, Any], method: str, path: str, body: dict[str, Any],
              client_host: str | None) -> str | None:
    """None when the service account may make this request, otherwise the reason it may not."""
    networks = identity.get("allowedNetworks") or []
    if networks:
        try:
            address = ipaddress.ip_address(client_host or "")
            address = getattr(address, "ipv4_mapped", None) or address  # an IPv4 client of a dual-stack listener
            allowed = any(address in ipaddress.ip_network(value, strict=False) for value in networks)
        except ValueError:
            allowed = False
        if not allowed:
            return "This service account is not allowed from this network address"
    scopes = set(identity.get("scopes") or [])
    if "admin" in scopes:
        return None
    required, environment_bound = classify(method, path, body)
    if required == ["read"]:
        return None
    by_environment = identity.get("environmentScopes") or {}
    if not environment_bound or not by_environment:
        missing = [scope for scope in required if scope not in scopes]
        if missing:
            return f"This service account lacks the {', '.join(missing)} scope for {method} {path}"
        return None
    environments = request_environments(path, body)
    if not environments:
        return ("This service account has environment-specific scopes and the environment of this request "
                "could not be determined")
    for env in sorted(environments):
        granted = set(by_environment.get(env) or [])
        missing = [scope for scope in required if scope not in granted]
        if missing:
            return f"This service account lacks the {', '.join(missing)} scope in environment {env}"
    return None


async def json_body(request: Request) -> dict[str, Any]:
    """The JSON body the route will parse; raises pc.UninspectableBody when it cannot be checked."""
    if request.method in READ_METHODS:
        return {}
    value = await pc.read_json_body(request, MAX_BODY_INSPECT)
    return value if isinstance(value, dict) else {}


def presented_credential(request: Request) -> str:
    return (request.headers.get("x-control-plane-key") or request.headers.get("x-admin-key") or "").strip()


async def governance_middleware(request: Request, call_next):
    path = request.url.path
    if not path.startswith("/api/") or path == "/api/health":
        return await call_next(request)
    token = _REQUEST.set(request)
    try:
        credential = presented_credential(request)
        client = request.client.host if request.client else "unknown"
        locked = bool(credential) and core().auth_retry_after(client) > 0
        if credential.startswith(TOKEN_PREFIX) and not locked:
            identity = await asyncio.to_thread(resolve_service_account, credential)
            if identity:  # an unknown token falls through: the authentication middleware answers 401
                try:
                    body = await json_body(request)
                except pc.UninspectableBody as error:
                    # Scopes depend on the body (undeploy vs restart); never authorize what was not read.
                    return JSONResponse(status_code=error.status, content={"detail": error.detail})
                reason = await asyncio.to_thread(authorize, identity, request.method, path, body,
                                                 request.client.host if request.client else None)
                if reason:
                    await asyncio.to_thread(pc.audit, "service-account.denied", identity["serviceAccountId"],
                                            f"{request.method} {path}: {reason}"[:500], identity=identity, outcome="failure")
                    return JSONResponse(status_code=403, content={"detail": reason})
        response = await call_next(request)
        identity = getattr(request.state, "identity", None)
        if identity:
            await asyncio.to_thread(record_activity, identity, bool(credential), client,
                                    request.headers.get("user-agent") or "", response.status_code)
        return response
    finally:
        _REQUEST.reset(token)


# ========================================================= credential activity

def activity_values() -> dict[str, dict[str, Any]]:
    path = str(pc.data_path(ACTIVITY_FILE))
    if _ACTIVITY["path"] != path:
        stored = pc.load(ACTIVITY_FILE, {})
        _ACTIVITY.update(path=path, values={key: value for key, value in stored.items() if isinstance(value, dict)},
                         dirty=False, written=time.monotonic())
    return _ACTIVITY["values"]


def credential_of(identity: dict[str, Any], presented: bool) -> tuple[str, str]:
    if identity.get("serviceAccountId"):
        return f"service-account:{identity['serviceAccountId']}", "service-account"
    if identity.get("tokenId"):
        return f"team-token:{identity['tokenId']}", "team-token"
    if identity.get("planeId"):
        return f"agent:{identity['planeId']}", "agent"
    if presented:
        return "admin-key", "admin-key"
    return "local-owner", "local-owner"


def record_activity(identity: dict[str, Any], presented: bool, address: str, agent: str, status_code: int) -> None:
    credential_id, kind = credential_of(identity, presented)
    with _ACTIVITY_LOCK:
        values = activity_values()
        stamp = pc.stamp()
        row = values.get(credential_id)
        if row is None:
            if len(values) >= MAX_ACTIVITY:
                oldest = min(values, key=lambda key: str(values[key].get("lastSeenAt") or ""))
                values.pop(oldest, None)
            row = values[credential_id] = {"credentialId": credential_id, "kind": kind, "firstSeenAt": stamp,
                                           "requests": 0, "denied": 0, "addresses": []}
        row.update(name=pc.text(identity.get("name"), 200), teamId=identity.get("teamId"), lastSeenAt=stamp,
                   lastAddress=pc.text(address, 80), lastUserAgent=pc.text(agent, 200))
        row["requests"] = int(row.get("requests") or 0) + 1
        if status_code in (401, 403):
            row["denied"] = int(row.get("denied") or 0) + 1
        if address and address not in row["addresses"]:
            row["addresses"] = (row["addresses"] + [pc.text(address, 80)])[-10:]
        _ACTIVITY["dirty"] = True
        due = time.monotonic() - _ACTIVITY["written"] >= ACTIVITY_PERSIST_SECONDS
    if due:
        flush_activity()


def flush_activity() -> None:
    with _ACTIVITY_LOCK:
        if not _ACTIVITY["dirty"] or _ACTIVITY["path"] is None:
            return
        snapshot = json.loads(json.dumps(_ACTIVITY["values"]))
        _ACTIVITY.update(dirty=False, written=time.monotonic())
    try:
        pc.save(ACTIVITY_FILE, snapshot)
    except OSError:
        LOG.warning("Could not persist credential activity", exc_info=True)


def credential_inventory() -> list[dict[str, Any]]:
    """Every credential the Control Plane knows, with its recent use (no secret material)."""
    activity = activity_values()
    unused = settings()["unusedCredentialDays"]
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(row: dict[str, Any]) -> None:
        usage = activity.get(row["credentialId"]) or {}
        merged = {**row, **{key: usage.get(key) for key in ("lastSeenAt", "firstSeenAt", "lastAddress", "lastUserAgent",
                                                            "requests", "denied", "addresses")}}
        idle = days_since(merged.get("lastSeenAt") or row.get("createdAt"))
        merged["idleDays"] = idle
        merged["stale"] = bool(row.get("status") == "ACTIVE" and idle is not None and idle >= unused)
        rows.append(merged)
        seen.add(row["credentialId"])

    add({"credentialId": "admin-key", "kind": "admin-key", "name": "Technology admin key (MINA_ADMIN_API_KEY)",
         "teamId": tech_id(), "status": "ACTIVE" if core().API_KEY else "NOT_CONFIGURED", "revocable": False})
    for token in core().read_json(core().TOKENS_FILE, []):
        status = token.get("status") or "UNKNOWN"
        expires = pc.parse_time(token.get("expiresAt"))
        if status == "ACTIVE" and expires is not None and expires <= pc.utcnow():
            status = "EXPIRED"
        add({"credentialId": f"team-token:{token.get('id')}", "kind": "team-token", "name": token.get("name") or token.get("id"),
             "teamId": token.get("teamId"), "roles": token.get("roles") or [], "status": status,
             "createdAt": token.get("createdAt"), "expiresAt": token.get("expiresAt"), "revocable": status == "ACTIVE"})
    for account in accounts():
        public = public_account(account)
        add({"credentialId": f"service-account:{account.get('id')}", "kind": "service-account", "name": account.get("name"),
             "teamId": account.get("teamId"), "scopes": account.get("scopes") or [], "status": public["status"],
             "createdAt": account.get("createdAt"), "expiresAt": account.get("expiresAt"),
             "revocable": public["status"] == "ACTIVE"})
    for plane in core().read_json(core().MACHINES_FILE, []):
        if plane.get("agentKeyHash"):
            add({"credentialId": f"agent:{plane.get('id')}", "kind": "agent", "name": f"Agent key of {plane.get('name') or plane.get('id')}",
                 "teamId": tech_id(), "status": "ACTIVE", "revocable": False})
    for credential_id, usage in activity.items():
        if credential_id not in seen:
            rows.append({**usage, "status": "UNKNOWN", "revocable": False, "idleDays": days_since(usage.get("lastSeenAt"))})
    return rows


def lockouts() -> list[dict[str, Any]]:
    module = core()
    output = []
    with module.METRICS_LOCK:
        current = time.monotonic()
        window = module.FAILED_AUTH_WINDOW_SECONDS
        for address, failures in module.FAILED_AUTH.items():
            recent = [stamp for stamp in failures.values() if current - stamp < window]
            if not recent:
                continue
            locked = bool(module.FAILED_AUTH_LIMIT) and len(recent) >= module.FAILED_AUTH_LIMIT
            output.append({"address": address, "failedCredentials": len(recent), "limit": module.FAILED_AUTH_LIMIT,
                           "locked": locked, "retryAfterSeconds": max(0, int(window - (current - min(recent)))) if locked else 0,
                           "lastFailureSecondsAgo": int(current - max(recent))})
    return sorted(output, key=lambda row: (not row["locked"], -row["failedCredentials"]))


# ====================================================== secret version history

def history() -> dict[str, Any]:
    return pc.load(HISTORY_FILE, {})


def on_secrets_saved(deployment_id: str, previous: dict[str, str], values: dict[str, str]) -> None:
    """main.SECRET_HOOKS entry (STATE_LOCK held): keep an encrypted version per changed secret."""
    store = history()
    entry = store.setdefault(deployment_id, {})
    cipher = core().secret_cipher()
    keep = settings()["secretVersionsKept"]
    request = _REQUEST.get()
    identity = getattr(getattr(request, "state", None), "identity", None) or {}
    actor = caller_name(identity) if identity else "system"
    source = _SOURCE.get()
    changed = False
    for key, value in values.items():
        versions = entry.setdefault(key, [])
        mark = fingerprint(value)
        if not versions and previous.get(key):
            try:
                old = cipher.decrypt(previous[key].encode()).decode()
            except Exception:  # unreadable under the current key: no baseline
                old = None
            if old is not None and fingerprint(old) != mark:
                versions.append({"version": 1, "fingerprint": fingerprint(old), "cipher": cipher.encrypt(old.encode()).decode(),
                                 "setAt": None, "setBy": None, "source": "before-history"})
        if versions and versions[-1].get("fingerprint") == mark:
            continue
        versions.append({"version": int(versions[-1]["version"]) + 1 if versions else 1, "fingerprint": mark,
                         "cipher": cipher.encrypt(value.encode()).decode(), "setAt": pc.stamp(), "setBy": actor, "source": source})
        entry[key] = versions[-keep:]
        changed = True
    if changed:
        live = {str(item.get("id")) for item in all_deployments() if item.get("state") != "UNDEPLOYED"} | {deployment_id}
        for stale in [key for key in store if key not in live]:
            store.pop(stale, None)  # undeployed: their secrets are gone, so is their history
        pc.save(HISTORY_FILE, store)


def on_secrets_removed(deployment_id: str) -> None:
    """main.SECRETS_REMOVED_HOOKS entry (STATE_LOCK held): an undeployed or deleted deployment's secrets are
    gone, so are their encrypted versions (before, they stayed until another deployment's secret changed)."""
    store = history()
    if store.pop(deployment_id, None) is not None:
        pc.save(HISTORY_FILE, store)


def public_version(row: dict[str, Any], current: bool) -> dict[str, Any]:
    return {**{key: value for key, value in row.items() if key != "cipher"}, "current": current}


def secret_inventory(request: Request) -> dict[str, Any]:
    module = core()
    policy = settings()
    visible = module.visible_assets(request, [item for item in all_deployments() if item.get("state") != "UNDEPLOYED"])
    store = module.read_json(module.SECRETS_FILE, {})
    cipher = module.secret_cipher()
    versions = history()
    packages = {(item.get("teamId", tech_id()), item.get("packageId")): item for item in module.package_inventory()}
    groups: dict[str, dict[str, Any]] = {}
    for item in visible:
        package = packages.get((item.get("teamId", tech_id()), item.get("packageId")))
        required = set(item.get("requiredSecrets") or []) | set(module.required_secrets(package, item.get("environment")) if package else [])
        configured = store.get(item.get("id"), {}) or {}
        for key in sorted(required | set(configured)):
            kept = (versions.get(item.get("id"), {}) or {}).get(key) or []
            mark = None
            if configured.get(key):
                if kept:
                    mark = kept[-1].get("fingerprint")
                else:
                    try:
                        mark = fingerprint(cipher.decrypt(configured[key].encode()).decode())
                    except Exception:
                        mark = "unreadable"
            changed = kept[-1].get("setAt") if kept else None
            age = days_since(changed)
            row = {"deploymentId": item.get("id"), "application": item.get("application"), "environment": item.get("environment"),
                   "teamId": item.get("teamId", tech_id()), "state": item.get("state"), "dataPlaneId": pc.plane_of(item),
                   "configured": bool(configured.get(key)), "required": key in required,
                   "version": kept[-1]["version"] if kept else (1 if configured.get(key) else None),
                   "versions": len(kept), "lastChangedAt": changed, "lastChangedBy": kept[-1].get("setBy") if kept else None,
                   "ageDays": age, "fingerprint": mark, "configurationPending": bool(item.get("configurationPending")),
                   "rotationDue": bool(policy["secretRotationDays"] and configured.get(key)
                                       and (age is None or age >= policy["secretRotationDays"]))}
            groups.setdefault(key, {"key": key, "deployments": []})["deployments"].append(row)
    output = []
    for key, group in sorted(groups.items()):
        rows = group["deployments"]
        marks = {row["fingerprint"] for row in rows if row["fingerprint"]}
        output.append({"key": key, "deployments": rows, "deploymentCount": len(rows),
                       "missing": sum(row["required"] and not row["configured"] for row in rows),
                       "distinctValues": len(marks), "rotationDue": sum(row["rotationDue"] for row in rows),
                       "environments": sorted({str(row["environment"]) for row in rows})})
    return {"secrets": output, "policy": {"secretRotationDays": policy["secretRotationDays"],
                                          "secretVersionsKept": policy["secretVersionsKept"]}}


class RotateRequest(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=65536)
    deploymentIds: list[str] = Field(min_length=1, max_length=200)
    restart: bool = False
    reason: str = Field(default="", max_length=500)


class RollbackRequest(BaseModel):
    version: int = Field(ge=1)
    restart: bool = False
    reason: str = Field(default="", max_length=500)


def apply_secret(request: Request, deployment_id: str, key: str, value: str, source: str) -> dict[str, Any]:
    module = core()
    token = _SOURCE.set(source)
    try:
        with module.STATE_LOCK:
            module.apply_deployment_secrets(deployment_id, module.SecretRequest(values={key: value}), request)
            item = pc.deployment(deployment_id) or {}
    finally:
        _SOURCE.reset(token)
    return item


def restart_if_running(request: Request, item: dict[str, Any]) -> bool:
    if item.get("state") != "RUNNING":
        return False
    core().lifecycle(item["id"], "restart", request)
    return True


# ===================================================================== quotas

class QuotaRequest(BaseModel):
    maxDeployments: int | None = Field(default=None, ge=0, le=100_000)
    maxInstances: int | None = Field(default=None, ge=0, le=1_000_000)
    maxPackages: int | None = Field(default=None, ge=0, le=100_000)


def quotas() -> dict[str, Any]:
    return pc.load(QUOTAS_FILE, {})


def team_usage(team_id: str) -> dict[str, int]:
    deployments = [item for item in all_deployments() if (item.get("teamId") or tech_id()) == team_id and item.get("state") != "UNDEPLOYED"]
    packages = [item for item in core().package_inventory() if item.get("teamId", tech_id()) == team_id]
    return {"deployments": len(deployments), "instances": sum(int(item.get("desiredInstances") or 1) for item in deployments),
            "packages": len(packages)}


def usage_by_team() -> dict[str, dict[str, int]]:
    """``team_usage`` of every team with one read of each inventory."""
    output: dict[str, dict[str, int]] = {}
    def team(value: Any) -> dict[str, int]:
        return output.setdefault(value, {"deployments": 0, "instances": 0, "packages": 0})
    for item in all_deployments():
        if item.get("state") != "UNDEPLOYED":
            usage = team(item.get("teamId") or tech_id())
            usage["deployments"] += 1
            usage["instances"] += int(item.get("desiredInstances") or 1)
    for item in core().package_inventory():
        team(item.get("teamId", tech_id()))["packages"] += 1
    return output


def quota_guard(team_id: str, item: dict[str, Any] | None, instances: int | None) -> None:
    """main.DEPLOYMENT_GUARDS entry (STATE_LOCK held)."""
    limits = quotas().get(team_id) or {}
    if not any(limits.get(key) is not None for key in ("maxDeployments", "maxInstances")):
        return
    others = [value for value in all_deployments() if (value.get("teamId") or tech_id()) == team_id
              and value.get("state") != "UNDEPLOYED" and (item is None or value.get("id") != item.get("id"))]
    activating = item is None or item.get("state") == "UNDEPLOYED"
    limit = limits.get("maxDeployments")
    if limit is not None and activating and len(others) + 1 > limit:
        raise HTTPException(409, f"Team quota reached: team {team_id} may have at most {limit} active deployments. "
                                 "Undeploy one or ask the Technology Team to raise the quota.")
    limit = limits.get("maxInstances")
    if limit is not None and instances is not None:
        current = int(item.get("desiredInstances") or 1) if item and not activating else 0
        total = sum(int(value.get("desiredInstances") or 1) for value in others) + int(instances)
        if total > limit and (activating or int(instances) > current):
            raise HTTPException(409, f"Team quota reached: team {team_id} may run at most {limit} worker instances "
                                     f"(this change needs {total}). Ask the Technology Team to raise the quota.")


def package_quota_guard(team_id: str) -> None:
    """main.PACKAGE_GUARDS entry (STATE_LOCK held); not called when an upload replaces a stored version."""
    limit = (quotas().get(team_id) or {}).get("maxPackages")
    if limit is not None and team_usage(team_id)["packages"] >= limit:
        raise HTTPException(409, f"Team quota reached: team {team_id} may store at most {limit} packages. "
                                 "Delete unused package versions or ask the Technology Team to raise the quota.")


# ==================================================================== posture

def posture(request: Request) -> dict[str, Any]:
    module = core()
    checks: list[dict[str, Any]] = []

    def check(check_id: str, title: str, level: str, detail: str, remedy: str = "") -> None:
        checks.append({"id": check_id, "title": title, "status": level, "detail": detail, "remediation": remedy})

    if not module.API_KEY:
        check("admin-key", "Technology admin key", "critical" if module.ALLOW_LOCAL_OWNER else "warning",
              "MINA_ADMIN_API_KEY is not set." + (" Loopback requests are trusted without a credential." if module.ALLOW_LOCAL_OWNER else ""),
              "Set MINA_ADMIN_API_KEY to a long random value and restart the Control Plane.")
    elif len(module.API_KEY) < 24:
        check("admin-key", "Technology admin key", "warning", "The admin key is shorter than 24 characters.",
              "Use at least 32 random characters.")
    else:
        check("admin-key", "Technology admin key", "ok", "An admin key of adequate length is configured.")
    if module.env_value("MINA_ADMIN_SECRET_KEY", ""):
        check("secret-key", "Secret encryption key", "ok", "MINA_ADMIN_SECRET_KEY supplies the encryption key outside the data folder.")
    else:
        check("secret-key", "Secret encryption key", "warning",
              "Secrets are encrypted with the key file in the data folder; state backups never include it.",
              "Back up .secret.key separately, or set MINA_ADMIN_SECRET_KEY from a secret store.")
    if not module.FAILED_AUTH_LIMIT:
        check("auth-throttle", "Failed sign-in protection", "warning", "MINA_ADMIN_AUTH_FAILURE_LIMIT=0 disables the lockout.",
              "Remove the setting or set a limit such as 30.")
    else:
        locked = [row for row in lockouts() if row["locked"]]
        check("auth-throttle", "Failed sign-in protection", "warning" if locked else "ok",
              f"An address is locked after {module.FAILED_AUTH_LIMIT} different wrong credentials in "
              f"{module.FAILED_AUTH_WINDOW_SECONDS} s. {len(locked)} address(es) locked now.",
              "Review the lockouts; persistent guessing should be blocked at the firewall." if locked else "")
    if module.ALLOW_ADMIN_KEY_FOR_AGENTS:
        check("agent-admin-key", "Agents using the admin key", "warning", "MINA_ADMIN_ALLOW_ADMIN_KEY_FOR_AGENTS=1 lets agents use the admin key.",
              "Issue per-machine agent keys and remove the setting.")
    legacy = [plane.get("id") for plane in module.read_json(module.MACHINES_FILE, [])
              if plane.get("id") != "localhost" and not plane.get("agentKeyHash")]
    check("agent-keys", "Per-machine agent keys", "warning" if legacy else "ok",
          f"Machines without an agent key: {', '.join(map(str, legacy[:20]))}" if legacy else "Every remote machine has its own agent key.",
          "Issue an agent key for each machine and configure MINA_AGENT_KEY on its agent." if legacy else "")
    if module.ALLOW_DELIVERY_TEAMS_ON_LOCALHOST:
        check("localhost-teams", "Delivery teams on the local data plane", "warning",
              "MINA_ADMIN_ALLOW_DELIVERY_TEAMS_ON_LOCALHOST=1: delivery-team workers run as the Control Plane user.",
              "Give delivery teams remote data planes and remove the setting.")
    tokens = [token for token in module.read_json(module.TOKENS_FILE, []) if token.get("status") == "ACTIVE"]
    endless = [token for token in tokens if not token.get("expiresAt")]
    check("token-expiry", "Team tokens without expiry", "warning" if endless else "ok",
          f"{len(endless)} active team token(s) never expire." if endless else "Every active team token expires.",
          "Issue replacement tokens with an expiry and revoke the old ones." if endless else "")
    soon = []
    for row in [*tokens, *[account for account in accounts() if account.get("status") == "ACTIVE"]]:
        expires = pc.parse_time(row.get("expiresAt"))
        if expires is not None and pc.utcnow() < expires <= pc.utcnow() + timedelta(days=14):
            soon.append(row.get("name") or row.get("id"))
    check("credential-expiry", "Credentials expiring within 14 days", "warning" if soon else "ok",
          f"{len(soon)} credential(s): {', '.join(map(str, soon[:10]))}" if soon else "No credential expires within 14 days.",
          "Rotate them before they expire." if soon else "")
    stale = [row for row in credential_inventory() if row.get("stale") and row["kind"] in {"team-token", "service-account"}]
    check("unused-credentials", "Unused credentials", "warning" if stale else "ok",
          f"{len(stale)} active credential(s) unused for {settings()['unusedCredentialDays']}+ days." if stale else "No idle credentials.",
          "Revoke credentials nobody uses." if stale else "")
    try:
        inventory = secret_inventory(request)["secrets"]
        due = sum(group["rotationDue"] for group in inventory)
        missing = sum(group["missing"] for group in inventory)
        check("secret-rotation", "Secret rotation", "warning" if due else "ok",
              f"{due} secret value(s) older than {settings()['secretRotationDays']} days or of unknown age." if due else "No secret is due for rotation.",
              "Rotate them from Security & access > Secrets." if due else "")
        if missing:
            check("secret-missing", "Missing required secrets", "warning", f"{missing} required secret value(s) are not configured.",
                  "Configure them before the next start.")
    except HTTPException as error:
        check("secret-rotation", "Secret rotation", "critical", str(error.detail), "Restore the matching secret key.")
    ledger = audit_ledger.verify()
    check("audit-ledger", "Audit ledger integrity", "ok" if ledger.get("valid") else "critical",
          f"{ledger.get('entries', 0)} entries verified." if ledger.get("valid") else str(ledger.get("reason")),
          "" if ledger.get("valid") else "Investigate who changed the ledger files; restore them from a backup.")
    if request.url.scheme != "https" and request.client and not _loopback(request.client.host):
        check("transport", "Encrypted transport", "warning", "This console is reached over plain HTTP from another host.",
              "Serve the Control Plane behind a TLS-terminating proxy.")
    order = {"critical": 0, "warning": 1, "ok": 2}
    checks.sort(key=lambda row: order.get(row["status"], 3))
    summary = {level: sum(row["status"] == level for row in checks) for level in ("critical", "warning", "ok")}
    return {"checkedAt": pc.stamp(), "summary": summary, "checks": checks}


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "testclient"


# ====================================================== configuration transfer

SECRETISH = re.compile(r"(pass|secret|token|credential|private|apikey|api[-_]key|auth)", re.IGNORECASE)
EXPORT_FORMAT = "mina-control-plane-config"


def redact(value: Any) -> tuple[Any, list[str]]:
    removed: list[str] = []

    def walk(node: Any, path: str) -> Any:
        if isinstance(node, dict):
            output = {}
            for key, child in node.items():
                where = f"{path}.{key}" if path else str(key)
                if SECRETISH.search(str(key)):
                    removed.append(where)
                    continue
                output[key] = walk(child, where)
            return output
        if isinstance(node, list):
            return [walk(child, f"{path}[{index}]") for index, child in enumerate(node)]
        if isinstance(node, str):  # credentials inside a value, e.g. amqp://user:password@host
            masked = insight_logs.redact_text(node)
            if masked != node:
                removed.append(path)
            return masked
        return node
    return walk(value, ""), removed


def export_configuration() -> dict[str, Any]:
    module = core()
    teams = [{key: team.get(key) for key in ("id", "name", "description", "namespaceScopes", "sections")}
             for team in active_teams() if team.get("kind") == "delivery"]
    principals = [{key: value for key, value in principal.items() if key in ("id", "name", "type", "teamId", "permissions")}
                  for principal in module.read_json(module.PRINCIPALS_FILE, []) if principal.get("status", "ACTIVE") == "ACTIVE"]
    resources = []
    for resource in module.read_json(module.RESOURCES_FILE, []):
        configuration, removed = redact(resource.get("configuration") or {})
        resources.append({"name": resource.get("name"), "type": resource.get("type"), "dataPlaneId": resource.get("dataPlaneId", "*"),
                          "scope": resource.get("scope", "data-plane"), "tags": resource.get("tags") or [],
                          "configuration": configuration, "redactedFields": removed})
    planes = [{key: plane.get(key) for key in ("id", "name", "type", "host", "region", "namespaces", "environments", "capacity", "tags",
                                               "acceptDeployments")}
              for plane in module.read_json(module.MACHINES_FILE, [])]
    service_accounts = [{key: account.get(key) for key in ("id", "name", "description", "teamId", "scopes", "environmentScopes",
                                                           "allowedNetworks")}
                        for account in accounts() if account.get("status") == "ACTIVE"]
    return {"format": EXPORT_FORMAT, "version": 1, "exportedAt": pc.stamp(), "source": {"version": getattr(module, "ADMIN_VERSION", "")},
            "notes": "No secret values, token hashes, agent keys or encryption keys are included.",
            "sections": {"dataPlanes": planes, "teams": teams, "principals": principals, "resources": resources,
                         "quotas": quotas(), "governanceSettings": settings(), "auditLedgerPolicy": audit_ledger.policy(),
                         "serviceAccounts": service_accounts}}


def check_sections(sections: dict[str, Any]) -> None:
    """Refuse an edited or damaged export: ids are used as keys and lists are walked while planning."""
    def rows(name: str) -> list[dict[str, Any]]:
        values = sections.get(name)
        if values is not None and not isinstance(values, list):
            raise HTTPException(422, f"sections.{name} must be a list")
        return [value for value in values or [] if isinstance(value, dict)]

    def texts(name: str, row: dict[str, Any], *keys: str) -> None:
        for key in keys:
            if row.get(key) is not None and not isinstance(row[key], str):
                raise HTTPException(422, f"sections.{name}: {key} must be text")

    for name in ("dataPlanes", "serviceAccounts"):
        for row in rows(name):
            texts(name, row, "id")
    for row in rows("teams"):
        texts("teams", row, "id")
        scopes = row.get("namespaceScopes")
        if scopes is not None and not (isinstance(scopes, list) and all(isinstance(scope, dict) for scope in scopes)):
            raise HTTPException(422, "sections.teams: namespaceScopes must be a list of data plane namespaces")
        for scope in scopes or []:
            texts("teams", scope, "dataPlaneId", "namespace")
    for row in rows("principals"):
        texts("principals", row, "id", "teamId")
    for row in rows("resources"):
        texts("resources", row, "dataPlaneId")
        if row.get("redactedFields") is not None and not isinstance(row["redactedFields"], list):
            raise HTTPException(422, "sections.resources: redactedFields must be a list")


def import_plan(document: dict[str, Any]) -> dict[str, Any]:
    module = core()
    if not isinstance(document, dict) or document.get("format") != EXPORT_FORMAT or document.get("version") != 1:
        raise HTTPException(422, "This is not a MINA Control Plane configuration export (format version 1)")
    sections = document.get("sections")
    if not isinstance(sections, dict):
        raise HTTPException(422, "The export has no sections")
    check_sections(sections)
    plan: dict[str, list[dict[str, Any]]] = {}
    planes = {plane.get("id"): plane for plane in module.read_json(module.MACHINES_FILE, [])}
    for plane in sections.get("dataPlanes") or []:
        if not isinstance(plane, dict):
            continue
        exists = plane.get("id") in planes
        plan.setdefault("dataPlanes", []).append({"id": plane.get("id"), "action": "unchanged" if exists else "skip",
                                                  "reason": "" if exists else "Register this machine on the target and start its agent with a new agent key"})
    teams = {team.get("id"): team for team in module.read_json(module.TEAMS_FILE, [])}
    for team in sections.get("teams") or []:
        if not isinstance(team, dict) or not team.get("id"):
            continue
        current = teams.get(team["id"])
        unknown = [scope for scope in team.get("namespaceScopes") or [] if scope.get("dataPlaneId") not in planes
                   or scope.get("namespace") not in (planes[scope.get("dataPlaneId")].get("namespaces") or [])]
        if unknown:
            action, reason = "skip", "Namespaces are not registered on this Control Plane: " + ", ".join(
                f"{scope.get('dataPlaneId')}/{scope.get('namespace')}" for scope in unknown[:5])
        elif current is None or current.get("status") != "ACTIVE":
            action, reason = ("skip", "A deleted team with this id exists") if current else ("create", "")
        elif all(current.get(key) == team.get(key) for key in ("name", "description", "namespaceScopes")) \
                and ("sections" not in team or (current.get("sections") or {}) == (team.get("sections") or {})):
            action, reason = "unchanged", ""
        else:
            action, reason = "update", ""
        plan.setdefault("teams", []).append({"id": team["id"], "action": action, "reason": reason})
    principals = {principal.get("id"): principal for principal in module.read_json(module.PRINCIPALS_FILE, [])}
    importing_teams = {row["id"] for row in plan.get("teams", []) if row["action"] in {"create", "update", "unchanged"}} | {tech_id()}
    for principal in sections.get("principals") or []:
        if not isinstance(principal, dict) or not principal.get("id"):
            continue
        current = principals.get(principal["id"])
        if principal.get("teamId") not in importing_teams and principal.get("teamId") not in {team.get("id") for team in active_teams()}:
            action, reason = "skip", "Its team does not exist on this Control Plane"
        elif current is None:
            action, reason = "create", ""
        elif all(current.get(key) == principal.get(key) for key in ("name", "type", "teamId", "permissions")):
            action, reason = "unchanged", ""
        else:
            action, reason = "update", ""
        plan.setdefault("principals", []).append({"id": principal["id"], "action": action, "reason": reason})
    resources = module.read_json(module.RESOURCES_FILE, [])
    for index, resource in enumerate(sections.get("resources") or []):
        if not isinstance(resource, dict):
            continue
        exists = any(value.get("name") == resource.get("name") and value.get("type") == resource.get("type")
                     and value.get("dataPlaneId", "*") == resource.get("dataPlaneId", "*") for value in resources)
        missing_plane = resource.get("dataPlaneId", "*") != "*" and resource.get("dataPlaneId") not in planes
        action = "unchanged" if exists else "skip" if missing_plane else "create"
        reason = "Its data plane is not registered" if missing_plane and not exists else ""
        if action == "create" and resource.get("redactedFields"):
            reason = "Re-enter redacted fields: " + ", ".join(map(str, resource["redactedFields"][:10]))
        plan.setdefault("resources", []).append({"id": f"{resource.get('type')}:{resource.get('name')}", "index": index,
                                                 "action": action, "reason": reason})
    current_quotas = quotas()
    known_teams = importing_teams | {team.get("id") for team in active_teams()}
    imported_quotas = sections.get("quotas") if isinstance(sections.get("quotas"), dict) else {}
    for team_id, limits in imported_quotas.items():
        if team_id not in known_teams or not isinstance(limits, dict):
            plan.setdefault("quotas", []).append({"id": team_id, "action": "skip", "reason": "Its team does not exist on this Control Plane"})
            continue
        action = "unchanged" if current_quotas.get(team_id) == limits else "update"
        plan.setdefault("quotas", []).append({"id": team_id, "action": action, "reason": ""})
    if isinstance(sections.get("governanceSettings"), dict):
        plan["governanceSettings"] = [{"id": "settings", "action": "unchanged" if sections["governanceSettings"] == settings() else "update", "reason": ""}]
    if isinstance(sections.get("auditLedgerPolicy"), dict):
        plan["auditLedgerPolicy"] = [{"id": "policy", "action": "unchanged" if sections["auditLedgerPolicy"] == audit_ledger.policy() else "update", "reason": ""}]
    for account in sections.get("serviceAccounts") or []:
        if isinstance(account, dict):
            plan.setdefault("serviceAccounts", []).append({"id": account.get("id"), "action": "skip",
                                                           "reason": "Create service accounts on the target: tokens are never exported"})
    totals = {action: sum(row["action"] == action for rows in plan.values() for row in rows)
              for action in ("create", "update", "unchanged", "skip")}
    return {"plan": plan, "totals": totals}


def apply_import(document: dict[str, Any], request: Request) -> dict[str, Any]:
    module = core()
    planned = import_plan(document)
    sections = document["sections"]
    results: list[dict[str, Any]] = []

    def attempt(section: str, item_id: Any, action) -> None:
        try:
            action()
            results.append({"section": section, "id": item_id, "result": "applied"})
        except HTTPException as error:
            results.append({"section": section, "id": item_id, "result": "failed", "error": str(error.detail)})
        except Exception as error:  # pydantic validation and the like
            results.append({"section": section, "id": item_id, "result": "failed", "error": str(error)[:300]})

    by_id = {team.get("id"): team for team in sections.get("teams") or [] if isinstance(team, dict)}
    for row in planned["plan"].get("teams", []):
        team = by_id.get(row["id"])
        payload = {"id": row["id"], "name": team.get("name") or row["id"], "kind": "delivery",
                   "description": team.get("description") or "", "namespaceScopes": team.get("namespaceScopes") or [],
                       "sections": team.get("sections")}
        if row["action"] == "create":
            attempt("teams", row["id"], lambda payload=payload: module.create_team(module.TeamRequest(**payload), request))
        elif row["action"] == "update":
            attempt("teams", row["id"], lambda payload=payload: module.update_team(payload["id"], module.TeamRequest(**payload), request))
    principals = {value.get("id"): value for value in sections.get("principals") or [] if isinstance(value, dict)}
    for row in planned["plan"].get("principals", []):
        value = principals[row["id"]]
        payload = {key: value.get(key) for key in ("id", "name", "type", "teamId", "permissions") if value.get(key) is not None}
        if row["action"] == "create":
            attempt("principals", row["id"], lambda payload=payload: module.create_principal(module.PrincipalRequest(**payload), request))
        elif row["action"] == "update":
            attempt("principals", row["id"], lambda payload=payload: module.update_principal(payload["id"], module.PrincipalRequest(**payload), request))
    resources = sections.get("resources") or []
    for row in planned["plan"].get("resources", []):
        if row["action"] != "create":
            continue
        value = resources[row["index"]]
        payload = {"name": value.get("name"), "type": value.get("type"), "dataPlaneId": value.get("dataPlaneId", "*"),
                   "scope": value.get("scope", "data-plane"), "configuration": value.get("configuration") or {}, "tags": value.get("tags") or []}
        attempt("resources", row["id"], lambda payload=payload: module.create_resource(module.ResourceRequest(**payload), request))
    for row in planned["plan"].get("quotas", []):
        if row["action"] == "update":
            limits = sections["quotas"][row["id"]]
            attempt("quotas", row["id"], lambda team_id=row["id"], limits=limits: save_quota(team_id, QuotaRequest(**(limits or {}))))
    if planned["plan"].get("governanceSettings", [{}])[0].get("action") == "update":
        attempt("governanceSettings", "settings", lambda: save_settings(SettingsRequest(**sections["governanceSettings"])))
    if planned["plan"].get("auditLedgerPolicy", [{}])[0].get("action") == "update":
        def policy_update() -> None:
            value = audit_ledger.PolicyRequest(**sections["auditLedgerPolicy"]).model_dump()
            pc.save("audit-ledger-policy.json", value)
        attempt("auditLedgerPolicy", "policy", policy_update)
    return {**planned, "results": results}


class SettingsRequest(BaseModel):
    serviceAccountDefaultDays: int = Field(default=90, ge=1, le=3650)
    serviceAccountMaxDays: int = Field(default=365, ge=1, le=3650)
    unusedCredentialDays: int = Field(default=90, ge=1, le=3650)
    secretRotationDays: int = Field(default=180, ge=0, le=3650)
    secretVersionsKept: int = Field(default=10, ge=1, le=100)


def save_settings(payload: SettingsRequest) -> dict[str, Any]:
    if payload.serviceAccountDefaultDays > payload.serviceAccountMaxDays:
        raise HTTPException(422, "The default service-account lifetime cannot exceed the maximum")
    value = payload.model_dump()
    pc.save(SETTINGS_FILE, value)
    return value


def save_quota(team_id: str, payload: QuotaRequest) -> dict[str, Any]:
    with core().STATE_LOCK:
        values = quotas()
        limits = {key: value for key, value in payload.model_dump().items() if value is not None}
        if limits:
            values[team_id] = limits
        else:
            values.pop(team_id, None)
        pc.save(QUOTAS_FILE, values)
    return limits


class RevokeCredentialRequest(BaseModel):
    credentialId: str = Field(min_length=3, max_length=300)


class ImportRequest(BaseModel):
    document: dict[str, Any]
    dryRun: bool = True


# ===================================================================== routes

def checked_name(value: str) -> str:
    name = pc.text(value, 120)
    if not name:
        raise HTTPException(422, "A name is required")
    return name


def register(router: APIRouter) -> None:
    # ---------------------------------------------------------- service accounts
    @router.get("/service-accounts")
    def list_accounts(request: Request):
        pc.require_technology(request)
        activity = activity_values()
        return [public_account(account, activity) for account in accounts()]

    @router.post("/service-accounts")
    def create_account(payload: ServiceAccountRequest, request: Request):
        identity = pc.require_technology(request)
        name = checked_name(payload.name)
        team_id = payload.teamId or tech_id()
        team = next((value for value in active_teams() if value.get("id") == team_id), None)
        if team is None:
            raise HTTPException(404, "Team not found")
        technology = team_id == tech_id()
        scopes = checked_scopes(payload.scopes, technology)
        environment_scopes = checked_environment_scopes(payload.environmentScopes, technology)
        networks = checked_networks(payload.allowedNetworks)
        raw, digest, hint = new_token()
        account = {"id": pc.new_id(), "name": name, "description": pc.text(payload.description, 1000),
                   "teamId": team_id, "scopes": scopes, "environmentScopes": environment_scopes, "allowedNetworks": networks,
                   "tokenHash": digest, "tokenHint": hint, "status": "ACTIVE", "createdAt": pc.stamp(),
                   "createdBy": caller_name(identity), "expiresAt": expiry_for(payload.expiresInDays)}
        with core().STATE_LOCK:
            values = accounts()
            if len(values) >= MAX_ACCOUNTS:
                raise HTTPException(409, f"At most {MAX_ACCOUNTS} service accounts can exist; delete revoked ones first")
            account["username"] = new_username(payload.username.strip(), payload.name, values)
            values.append(account)
            pc.save(ACCOUNTS_FILE, values)
        pc.audit("service-account.create", account["id"],
                 f"{account['name']} team={team_id} scopes={','.join(scopes) or 'read'} "
                 f"environments={','.join(sorted(environment_scopes)) or 'all'} expires={account['expiresAt']}", identity=identity)
        return no_store({"account": public_account(account), "token": raw, "shownOnce": True})

    @router.put("/service-accounts/{account_id}")
    def update_account(account_id: str, payload: ServiceAccountUpdate, request: Request):
        identity = pc.require_technology(request)
        with core().STATE_LOCK:
            values = accounts()
            account = find_account(values, account_id)
            technology = account.get("teamId") == tech_id()
            account.update(name=checked_name(payload.name), description=pc.text(payload.description, 1000),
                           scopes=checked_scopes(payload.scopes, technology),
                           environmentScopes=checked_environment_scopes(payload.environmentScopes, technology),
                           allowedNetworks=checked_networks(payload.allowedNetworks), updatedAt=pc.stamp(),
                           updatedBy=caller_name(identity))
            pc.save(ACCOUNTS_FILE, values)
        pc.audit("service-account.update", account_id,
                 f"scopes={','.join(account['scopes'])} environments={','.join(sorted(account['environmentScopes'])) or 'all'}",
                 identity=identity)
        return public_account(account)

    @router.post("/service-accounts/{account_id}/rotate")
    def rotate_account(account_id: str, payload: RotateTokenRequest, request: Request):
        identity = pc.require_technology(request)
        raw, digest, hint = new_token()
        with core().STATE_LOCK:
            values = accounts()
            account = find_account(values, account_id)
            if account.get("status") != "ACTIVE":
                raise HTTPException(409, "Only an active service account can get a new token")
            account.update(tokenHash=digest, tokenHint=hint, rotatedAt=pc.stamp(), rotatedBy=caller_name(identity),
                           expiresAt=expiry_for(payload.expiresInDays))
            pc.save(ACCOUNTS_FILE, values)
        pc.audit("service-account.rotate", account_id, f"new token expires {account['expiresAt']}", identity=identity)
        return no_store({"account": public_account(account), "token": raw, "shownOnce": True})

    @router.post("/service-accounts/{account_id}/revoke")
    def revoke_account(account_id: str, request: Request):
        identity = pc.require_technology(request)
        account = revoke_service_account(account_id, identity)
        return public_account(account)

    @router.delete("/service-accounts/{account_id}")
    def delete_account(account_id: str, request: Request):
        identity = pc.require_technology(request)
        with core().STATE_LOCK:
            values = accounts()
            account = find_account(values, account_id)
            if account.get("status") == "ACTIVE":
                raise HTTPException(409, "Revoke the service account before deleting it")
            pc.save(ACCOUNTS_FILE, [value for value in values if value.get("id") != account_id])
        pc.audit("service-account.delete", account_id, account.get("name") or "", identity=identity)
        return {"deleted": True, "id": account_id}

    # ------------------------------------------------ credentials and lockouts
    @router.get("/credentials")
    def list_credentials(request: Request):
        pc.require_technology(request)
        return {"credentials": credential_inventory(), "lockouts": lockouts(),
                "throttle": {"limit": core().FAILED_AUTH_LIMIT, "windowSeconds": core().FAILED_AUTH_WINDOW_SECONDS},
                "settings": {"unusedCredentialDays": settings()["unusedCredentialDays"]}}

    @router.post("/credentials/revoke")
    def revoke_credential(payload: RevokeCredentialRequest, request: Request):
        identity = pc.require_technology(request)
        revoke_credential_by_id(payload.credentialId, identity)
        return {"revoked": True, "credentialId": payload.credentialId}

    @router.delete("/lockouts")
    def release_lockout(address: str, request: Request):
        identity = pc.require_technology(request)
        module = core()
        with module.METRICS_LOCK:
            found = module.FAILED_AUTH.pop(address, None) is not None
        if not found:
            raise HTTPException(404, "No failed sign-ins are recorded for this address")
        pc.audit("auth.lockout.release", pc.text(address, 80), identity=identity)
        return {"released": True, "address": address}

    # ------------------------------------------------------------------ secrets
    @router.get("/secrets")
    def list_secrets(request: Request):
        pc.caller(request)
        return secret_inventory(request)

    @router.get("/secrets/{deployment_id}/{key}/versions")
    def secret_versions(deployment_id: str, key: str, request: Request):
        item = pc.deployment(deployment_id)
        if item is None:
            raise HTTPException(404, "Deployment not found")
        core().require_asset(request, item)
        versions = (history().get(deployment_id) or {}).get(key) or []
        return {"deploymentId": deployment_id, "key": key,
                "versions": [public_version(row, index == len(versions) - 1) for index, row in enumerate(versions)][::-1]}

    @router.post("/secrets/rotate")
    def rotate_secret(payload: RotateRequest, request: Request):
        identity = pc.require_manager(request)
        if not SECRET_NAME.fullmatch(payload.key):
            raise HTTPException(422, "Invalid secret name")
        results = []
        for deployment_id in list(dict.fromkeys(payload.deploymentIds)):
            row: dict[str, Any] = {"deploymentId": deployment_id, "updated": False, "restarted": False}
            try:
                item = apply_secret(request, deployment_id, payload.key, payload.value, "rotate")
                row.update(updated=True, version=((history().get(deployment_id) or {}).get(payload.key) or [{}])[-1].get("version"))
                if payload.restart:
                    row["restarted"] = restart_if_running(request, item)
            except HTTPException as error:
                row["error"] = str(error.detail)
            results.append(row)
        done = [row["deploymentId"] for row in results if row["updated"]]
        pc.audit("secret.rotate", payload.key,
                 f"{len(done)}/{len(results)} deployment(s) updated; restart={payload.restart}; {pc.text(payload.reason, 300)}",
                 identity=identity, outcome="success" if len(done) == len(results) else "failure")
        return {"key": payload.key, "results": results, "valuesExposed": False}

    @router.post("/secrets/{deployment_id}/{key}/rollback")
    def rollback_secret(deployment_id: str, key: str, payload: RollbackRequest, request: Request):
        identity = pc.require_manager(request)
        item = pc.deployment(deployment_id)
        if item is None:
            raise HTTPException(404, "Deployment not found")
        core().require_application_write(request, item)
        versions = (history().get(deployment_id) or {}).get(key) or []
        chosen = next((row for row in versions if row.get("version") == payload.version), None)
        if chosen is None:
            raise HTTPException(404, "Secret version not found (only the most recent versions are kept)")
        if versions and versions[-1] is chosen:
            raise HTTPException(409, "This version is already current")
        try:
            value = core().secret_cipher().decrypt(chosen["cipher"].encode()).decode()
        except Exception as error:
            raise HTTPException(409, "This version cannot be decrypted with the current secret key") from error
        item = apply_secret(request, deployment_id, key, value, f"rollback-to-v{payload.version}")
        restarted = restart_if_running(request, item) if payload.restart else False
        pc.audit("secret.rollback", deployment_id, f"{key} -> version {payload.version}; restart={payload.restart}; "
                                                   f"{pc.text(payload.reason, 300)}", identity=identity,
                 team_id=item.get("teamId"))
        current = ((history().get(deployment_id) or {}).get(key) or [{}])[-1]
        return {"deploymentId": deployment_id, "key": key, "restoredVersion": payload.version,
                "currentVersion": current.get("version"), "restarted": restarted, "valuesExposed": False}

    # ------------------------------------------------------------------- quotas
    @router.get("/quotas")
    def list_quotas(request: Request):
        own = pc.caller_teams(request)
        values = quotas()
        teams = [team for team in active_teams() if own is None or team.get("id") in own]
        usage = usage_by_team()
        return [{"teamId": team["id"], "name": team.get("name"), "kind": team.get("kind"), "limits": values.get(team["id"]) or {},
                 "usage": usage.get(team["id"]) or {"deployments": 0, "instances": 0, "packages": 0}} for team in teams]

    @router.put("/quotas/{team_id}")
    def put_quota(team_id: str, payload: QuotaRequest, request: Request):
        identity = pc.require_technology(request)
        if not any(team.get("id") == team_id for team in active_teams()):
            raise HTTPException(404, "Team not found")
        limits = save_quota(team_id, payload)
        pc.audit("team.quota.update", team_id, json.dumps(limits, sort_keys=True), identity=identity)
        return {"teamId": team_id, "limits": limits, "usage": team_usage(team_id)}

    # ------------------------------------------------------- posture & settings
    @router.get("/posture")
    def security_posture(request: Request):
        pc.require_technology(request)
        return posture(request)

    @router.get("/settings")
    def get_settings(request: Request):
        pc.require_technology(request)
        return settings()

    @router.put("/settings")
    def put_settings(payload: SettingsRequest, request: Request):
        identity = pc.require_technology(request)
        value = save_settings(payload)
        pc.audit("governance.settings.update", "governance", json.dumps(value, sort_keys=True), identity=identity)
        return value

    # ------------------------------------------------- configuration transfer
    @router.get("/config/export")
    def export_config(request: Request):
        identity = pc.require_technology(request)
        document = export_configuration()
        pc.audit("governance.config.export", "control-plane", "configuration exported without secret values", identity=identity)
        name = f"mina-control-plane-config-{pc.utcnow().strftime('%Y%m%dT%H%M%SZ')}.json"
        return pc.core().ConsoleJSON(document, headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    @router.post("/config/import")
    async def import_config(request: Request):
        identity = await asyncio.to_thread(pc.require_technology, request)
        raw = await request.body()
        if len(raw) > MAX_IMPORT_BYTES:
            raise HTTPException(413, "The configuration document is larger than 5 MB")
        try:
            payload = ImportRequest(**json.loads(raw or b"{}"))
        except (ValueError, TypeError) as error:
            raise HTTPException(422, "Send {\"document\": <export>, \"dryRun\": true|false}") from error
        if payload.dryRun:
            return await asyncio.to_thread(import_plan, payload.document)
        result = await asyncio.to_thread(apply_import, payload.document, request)
        applied = sum(row["result"] == "applied" for row in result["results"])
        failed = sum(row["result"] == "failed" for row in result["results"])
        await asyncio.to_thread(pc.audit, "governance.config.import", "control-plane", f"{applied} applied, {failed} failed",
                                identity=identity, outcome="success" if not failed else "failure")
        return result


def revoke_credential_by_id(value: str, identity: dict[str, Any]) -> None:
    """Revoke a team token or service account (Technology Team; also used by access reviews)."""
    kind, _, credential_id = value.partition(":")
    if kind == "service-account":
        revoke_service_account(credential_id, identity)
    elif kind == "team-token":
        with core().STATE_LOCK:
            values = core().read_json(core().TOKENS_FILE, [])
            token = next((value for value in values if value.get("id") == credential_id), None)
            if token is None:
                raise HTTPException(404, "Team token not found")
            if token.get("status") != "ACTIVE":
                raise HTTPException(409, "The token is not active")
            token.update(status="REVOKED", revokedAt=core().now())
            core().write_json(core().TOKENS_FILE, values)
        pc.audit("team.token.revoke", credential_id, str(token.get("teamId") or ""), identity=identity)
    else:
        raise HTTPException(422, "Only team tokens and service accounts can be revoked here. Rotate the admin key with "
                                 "MINA_ADMIN_API_KEY and agent keys from the machine settings.")


def revoke_service_account(account_id: str, identity: dict[str, Any]) -> dict[str, Any]:
    with core().STATE_LOCK:
        values = accounts()
        account = find_account(values, account_id)
        if account.get("status") != "ACTIVE":
            raise HTTPException(409, "The service account is already revoked")
        account.update(status="REVOKED", revokedAt=pc.stamp(), revokedBy=caller_name(identity))
        pc.save(ACCOUNTS_FILE, values)
    pc.audit("service-account.revoke", account_id, account.get("name") or "", identity=identity)
    return account


def install(app: FastAPI, module: Any) -> None:
    pc.bind(module)
    router = APIRouter(prefix="/api/governance", tags=["governance"])
    register(router)
    app.include_router(router)
    app.middleware("http")(governance_middleware)
    if resolve_service_account not in module.IDENTITY_RESOLVERS:
        module.IDENTITY_RESOLVERS.append(resolve_service_account)
    if on_secrets_saved not in module.SECRET_HOOKS:
        module.SECRET_HOOKS.append(on_secrets_saved)
    if on_secrets_removed not in module.SECRETS_REMOVED_HOOKS:
        module.SECRETS_REMOVED_HOOKS.append(on_secrets_removed)
    if quota_guard not in module.DEPLOYMENT_GUARDS:
        module.DEPLOYMENT_GUARDS.append(quota_guard)
    if package_quota_guard not in module.PACKAGE_GUARDS:
        module.PACKAGE_GUARDS.append(package_quota_guard)

    async def stop() -> None:
        await asyncio.to_thread(flush_activity)

    app.router.on_shutdown.append(stop)
