"""The single Admin account and the sign-in policy of the Control Plane.

One person manages the whole platform: the Admin. The account has a username
and a password, stored only as a salted scrypt hash, and signs in on the same
form as directory users. A second Admin cannot be created. While an Admin
exists, directory groups give access to delivery teams only; they no longer
make anyone a Control Plane owner.

The owner key (``MINA_ADMIN_API_KEY``) stays valid: scripts use it, and it is
the way back in when the Admin password is lost.

The sign-in policy can turn delivery-team access keys (``ifcp_``) off, so teams
sign in only with their directory accounts. Keys are refused, not deleted.
Service accounts (``mina-sa_``) keep working for CI/CD.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import section_access

REALM_ID = "mina-admin"
ADMIN_FILE = "admin-account.json"
POLICY_FILE = "sign-in-policy.json"
TEAM_KEY_PREFIX = "ifcp_"
TEAM_KEYS_OFF = ("Delivery-team access keys are turned off. Sign in with your directory account, "
                 "or use a service account for automation")
_SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024, "dklen": 32}
_CORE: Any = None


def bind(module: Any) -> None:
    global _CORE
    _CORE = module


def account() -> dict[str, Any] | None:
    value = _CORE.read_json(_CORE.DATA_DIR / ADMIN_FILE, None)
    return value if isinstance(value, dict) and value.get("username") and value.get("passwordHash") else None


def exists() -> bool:
    return account() is not None


def hash_password(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode("utf-8", "surrogatepass"), salt=salt, **_SCRYPT).hex()


def verify(username: str, password: str) -> dict[str, Any] | None:
    found = account()
    # Hash even for an unknown name, so response time does not reveal it.
    digest = hash_password(password, bytes.fromhex(found["salt"]) if found else b"0" * 16)
    if found and hmac.compare_digest(digest, found["passwordHash"]) and username.casefold() == found["username"].casefold():
        return found
    return None


def store(username: str, display_name: str, password: str, created_at: str | None = None) -> None:
    salt = secrets.token_bytes(16)
    target = _CORE.DATA_DIR / ADMIN_FILE
    _CORE.write_json(target, {"username": username, "displayName": display_name or username, "salt": salt.hex(),
                              "passwordHash": hash_password(password, salt), "createdAt": created_at or _CORE.now(),
                              "passwordChangedAt": _CORE.now()})
    try:
        target.chmod(0o600)
    except OSError:
        pass


def policy() -> dict[str, Any]:
    value = _CORE.read_json(_CORE.DATA_DIR / POLICY_FILE, {})
    return {"teamKeysEnabled": True, **(value if isinstance(value, dict) else {})}


def team_keys_enabled() -> bool:
    return policy().get("teamKeysEnabled") is not False


def refuses(credential: str) -> bool:
    return credential.startswith(TEAM_KEY_PREFIX) and not team_keys_enabled()


def require_team_keys() -> None:
    if not team_keys_enabled():
        raise HTTPException(409, TEAM_KEYS_OFF)


def readiness() -> dict[str, Any]:
    """Can delivery teams sign in with directory accounts, and who would be left without access?"""
    from . import realms
    enabled = {item["id"] for item in realms.realms() if item.get("enabled", True)}
    mapped = {item.get("teamId") for item in realms.group_mappings()
              if item.get("realmId") in enabled and item.get("status", "ACTIVE") == "ACTIVE"}
    teams = [team for team in _CORE.read_json(_CORE.TEAMS_FILE, []) if team.get("status") == "ACTIVE" and team.get("kind") == "delivery"]
    keys = [item for item in _CORE.read_json(_CORE.TOKENS_FILE, []) if item.get("status") == "ACTIVE"]
    covered = [team for team in teams if team["id"] in mapped]
    return {"realms": len(enabled), "teamsWithGroups": len(covered), "activeTeamKeys": len(keys),
            "teamsWithoutGroups": [{"id": team["id"], "name": team.get("name") or team["id"]} for team in teams if team["id"] not in mapped],
            "ready": bool(enabled and covered)}


class AdminRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._@-]*$")
    displayName: str = Field(default="", max_length=120)
    password: str = Field(min_length=12, max_length=256)


class PasswordRequest(BaseModel):
    currentPassword: str = Field(default="", max_length=1024)
    newPassword: str = Field(min_length=12, max_length=256)


class PolicyRequest(BaseModel):
    teamKeysEnabled: bool


def public_account() -> dict[str, Any]:
    found = account()
    if not found:
        return {"configured": False}
    return {"configured": True, **{key: found.get(key) for key in ("username", "displayName", "createdAt", "passwordChangedAt")}}


def register(router: APIRouter) -> None:
    from . import realms

    @router.get("/auth/admin")
    def get_admin(request: Request):
        _CORE.require_technology(request)
        return {**public_account(), "policy": {**policy(), **readiness()}}

    @router.post("/auth/admin")
    def create_admin(payload: AdminRequest, request: Request):
        caller = _CORE.require_technology(request)
        if caller.get("authMethod") or caller.get("serviceAccountId"):
            raise HTTPException(403, "Sign in with the owner key to create the Admin account")
        with _CORE.STATE_LOCK:
            if exists():
                raise HTTPException(409, "The Admin account already exists. Only one Admin manages the Control Plane")
            store(payload.username, payload.displayName.strip(), payload.password)
        # People who were owners through a directory group stop being owners now.
        realms.revoke_sessions(lambda value: value.get("realmId") != REALM_ID and realms.build_identity(value) is None,
                               "one Admin manages the Control Plane")
        _CORE.audit("auth.admin.create", payload.username, actor=caller["name"])
        return public_account()

    @router.put("/auth/admin/password")
    def change_password(payload: PasswordRequest, request: Request):
        """The Admin changes the password with the current one; the owner key resets a lost one."""
        caller = _CORE.require_technology(request)
        if caller.get("serviceAccountId"):
            raise HTTPException(403, "A service account cannot change the Admin password")
        signed_in = bool(caller.get("authMethod"))
        with _CORE.STATE_LOCK:
            found = account()
            if not found:
                raise HTTPException(404, "The Admin account has not been created")
            if signed_in:
                client = realms.client_address(request)
                if not verify(found["username"], payload.currentPassword):
                    _CORE.record_auth_failure(client, f"admin-password\0{payload.currentPassword}")
                    raise HTTPException(403, "The current password is not correct")
            store(found["username"], found.get("displayName") or "", payload.newPassword, found.get("createdAt"))
        realms.revoke_sessions(lambda value: value.get("realmId") == REALM_ID and value.get("id") != caller.get("sessionId"),
                               "Admin password changed")
        _CORE.audit("auth.admin.password", found["username"], detail="changed" if signed_in else "reset with the owner key",
                    actor=caller["name"])
        return public_account()

    @router.put("/auth/policy")
    def put_policy(payload: PolicyRequest, request: Request):
        caller = _CORE.require_technology(request)
        if not payload.teamKeysEnabled:
            if not readiness()["ready"]:
                raise HTTPException(409, "First add a directory realm and import a group for at least one delivery team")
            mapped = {value.get("realmId") for value in realms.group_mappings()}
            if not any(answers(realms, item) for item in realms.realms() if item.get("enabled", True) and item["id"] in mapped):
                raise HTTPException(409, "The directory does not answer. Use Test connection on the realm before turning access keys off")
        with _CORE.STATE_LOCK:
            _CORE.write_json(_CORE.DATA_DIR / POLICY_FILE, {"teamKeysEnabled": payload.teamKeysEnabled, "updatedAt": _CORE.now(),
                                                           "updatedBy": caller["name"]})
        _CORE.audit("auth.policy.update", "team-keys", detail="allowed" if payload.teamKeysEnabled else "refused", actor=caller["name"])
        return {**policy(), **readiness()}

    @router.get("/access/sections")
    def list_sections(request: Request):
        _CORE.require_technology(request)
        return {"levels": list(section_access.LEVELS),
                "sections": [{"id": ident, "name": name, "description": text} for ident, name, text in section_access.SECTIONS]}


def answers(realms: Any, realm: dict[str, Any]) -> bool:
    try:
        realms.service_connection(realm).unbind()
        return True
    except realms.DirectoryUnavailable:
        return False
