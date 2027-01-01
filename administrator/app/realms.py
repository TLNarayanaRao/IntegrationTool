"""Directory realms (LDAP / Active Directory), imported groups and sign-in sessions.

* A realm describes one directory: server URLs (``ldaps://`` or ``ldap://`` with
  StartTLS; plain LDAP only when ``allowInsecure`` is set for a test bed), an
  optional CA bundle, a service bind DN whose password is encrypted with the
  Control Plane secret key, and where to find users and groups.
* The Technology Team searches a realm's groups and imports them. Each imported
  group is an ``idp-group`` principal (principals.json) that maps the group to
  one team and roles: Application Viewer / Manager / Release Approver for a
  delivery team, or Owner for the Technology Team. Import can provision the
  delivery team in the same step.
* ``POST /api/auth/login`` finds the user with the service bind, verifies the
  password by binding as the user (an empty password is refused: LDAP treats
  it as an anonymous bind), reads the user's groups and issues a short-lived
  session token (``mina-sess_``; only its SHA-256 hash is stored). Group
  membership is read again at every sign-in; the group-to-team mapping is
  applied on every request, so deleting a mapping takes effect at once.
* Sessions resolve through ``main.IDENTITY_RESOLVERS``. A user whose groups map
  to several delivery teams gets ``teamIds``/``teamRoles`` (see access.py).

Tests inject an in-process directory through :data:`CONNECTION_FACTORY`
(ldap3's MOCK_SYNC strategy).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import ssl
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import access, admin_account
from .ldap_tls import ldap_tls

LOG = logging.getLogger(__name__)
TOKEN_PREFIX = "mina-sess_"
REALMS_FILE = "realms.json"
SESSIONS_FILE = "sessions.json"
MAX_SESSIONS = 5000
MAX_GROUP_RESULTS = 200
ATTRIBUTE = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,63}")
LDAP_URL = re.compile(r"(ldaps?)://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(:\d{1,5})?/?", re.IGNORECASE)
AD_NESTED_RULE = "1.2.840.113556.1.4.1941"  # LDAP_MATCHING_RULE_IN_CHAIN
DEFAULTS = {
    "active-directory": {"userFilter": "(&(objectClass=user)(sAMAccountName={username}))", "groupFilter": "(objectClass=group)",
                         "usernameAttribute": "sAMAccountName"},
    "openldap": {"userFilter": "(&(objectClass=inetOrgPerson)(uid={username}))",
                 "groupFilter": "(|(objectClass=groupOfNames)(objectClass=groupOfUniqueNames)(objectClass=posixGroup))",
                 "usernameAttribute": "uid"},
}
_CORE: Any = None


class DirectoryUnavailable(Exception):
    """The directory could not be reached or refused the service account."""


class InvalidCredentials(Exception):
    """The directory rejected a bind (wrong password, locked or unknown account)."""


def core() -> Any:
    if _CORE is None:
        raise RuntimeError("Directory realms are not installed")
    return _CORE


def session_hours() -> int:
    try:
        return max(1, min(24 * 7, int(core().env_value("MINA_ADMIN_SESSION_HOURS", "8") or 8)))
    except ValueError:
        return 8


# ----------------------------------------------------------------- storage

def path(name: str) -> Path:
    return core().DATA_DIR / name


def realms() -> list[dict[str, Any]]:
    value = core().read_json(path(REALMS_FILE), [])
    return value if isinstance(value, list) else []


def realm_record(realm_id: str) -> dict[str, Any]:
    item = next((value for value in realms() if value.get("id") == realm_id), None)
    if item is None:
        raise HTTPException(404, "Realm not found")
    return item


def public_realm(item: dict[str, Any]) -> dict[str, Any]:
    output = {key: value for key, value in item.items() if key != "bindPasswordEncrypted"}
    output["bindPasswordConfigured"] = bool(item.get("bindPasswordEncrypted"))
    mappings = [value for value in group_mappings() if value.get("realmId") == item.get("id")]
    output["importedGroups"] = len(mappings)
    return output


def sessions() -> list[dict[str, Any]]:
    value = core().read_json(path(SESSIONS_FILE), [])
    return value if isinstance(value, list) else []


def group_mappings() -> list[dict[str, Any]]:
    return [value for value in core().read_json(core().PRINCIPALS_FILE, [])
            if value.get("type") == "idp-group" and value.get("realmId")]


def bind_password(item: dict[str, Any]) -> str:
    token = item.get("bindPasswordEncrypted")
    if not token:
        return ""
    try:
        return core().secret_cipher().decrypt(token.encode()).decode()
    except Exception:  # InvalidToken after a key change
        raise DirectoryUnavailable("The stored bind password cannot be decrypted; enter it again") from None


def normalize_dn(value: Any) -> str:
    """One spelling per DN: servers write an escaped comma as ``\\,`` or ``\\2C`` and vary case and spaces."""
    text = re.sub(r"\\([,+\"\\<>;=# ])", lambda match: f"\\{ord(match[1]):02x}", str(value or ""))
    return ",".join("=".join(piece.strip() for piece in part.split("=", 1)) for part in text.split(",")).casefold()


# ------------------------------------------------------------ connections

def connection_problem(error: Exception, url: str) -> str:
    """What an administrator should check, without echoing credentials."""
    text = str(error).casefold()
    if "certificate" in text:
        return (f"The certificate of {url} is not trusted. Set the CA certificate file of the authority that issued it, "
                "and use the host name written in the certificate")
    if "refused" in text or "10061" in text:
        return f"{url} refused the connection. Check the host, port and firewall"
    if "timed out" in text or "10060" in text:
        return f"{url} did not answer in time. Check the host, port and firewall"
    if "invalid server address" in text or "getaddrinfo" in text:
        return f"The host name in {url} was not found"
    return f"Directory error on {url}: {type(error).__name__}"


def default_connection(realm: dict[str, Any], url: str, user: str | None, password: str | None):
    """Open and bind a connection; raise InvalidCredentials or DirectoryUnavailable."""
    from ldap3 import NONE, SIMPLE, Connection, Server
    from ldap3.core.exceptions import LDAPException

    secure = url.lower().startswith("ldaps://")
    timeout = int(realm.get("timeoutSeconds") or 10)
    tls = None
    if secure or realm.get("startTls"):
        tls = ldap_tls(urlsplit(url).hostname, validate=ssl.CERT_REQUIRED, ca_certs_file=realm.get("caFile") or None)
    server = Server(url, use_ssl=secure, tls=tls, connect_timeout=timeout, get_info=NONE)
    connection = Connection(server, user=user or None, password=password or None,
                            authentication=SIMPLE if user else None, receive_timeout=timeout,
                            read_only=True, raise_exceptions=False, auto_referrals=False)
    try:
        # open() returns nothing for a real server and raises when it cannot connect.
        connection.open(read_server_info=False)
        if connection.closed:
            raise DirectoryUnavailable("Could not connect to the directory")
        if not secure and realm.get("startTls") and not connection.start_tls(read_server_info=False):
            raise DirectoryUnavailable("StartTLS negotiation failed")
        if connection.bind():
            return connection
        code = (connection.result or {}).get("result")
    except LDAPException as error:
        connection.unbind()
        raise DirectoryUnavailable(connection_problem(error, url)) from None
    connection.unbind()
    if code == 49:  # invalidCredentials
        raise InvalidCredentials()
    raise DirectoryUnavailable(f"Directory bind failed (result {code})")


# (realm, url, bind DN or None, password or None) -> bound ldap3 Connection
CONNECTION_FACTORY: Callable[..., Any] = default_connection


def connect(realm: dict[str, Any], user: str | None, password: str | None):
    """Bind to the first reachable server of ``realm`` (failover in listed order)."""
    failure: Exception | None = None
    for url in realm.get("serverUrls") or []:
        try:
            return CONNECTION_FACTORY(realm, url, user, password)
        except InvalidCredentials:
            raise
        except DirectoryUnavailable as error:
            failure = error
        except Exception as error:  # socket and TLS errors from the client library
            failure = DirectoryUnavailable(f"Directory error: {type(error).__name__}")
    raise failure or DirectoryUnavailable("The realm has no server URL")


def service_connection(realm: dict[str, Any]):
    try:
        return connect(realm, realm.get("bindDn") or None, bind_password(realm) if realm.get("bindDn") else None)
    except InvalidCredentials:
        raise DirectoryUnavailable("The directory rejected the realm's bind DN or password") from None


def escape(value: str) -> str:
    from ldap3.utils.conv import escape_filter_chars
    return escape_filter_chars(value)


def entries(connection) -> list[dict[str, Any]]:
    return [item for item in (connection.response or []) if item.get("type") == "searchResEntry"]


def values(entry: dict[str, Any], attribute: str) -> list[str]:
    if not attribute:
        return []
    found = None
    for key, value in (entry.get("attributes") or {}).items():
        if key.casefold() == attribute.casefold():
            found = value
            break
    if found is None or found == []:
        return []
    return [str(item) for item in found] if isinstance(found, (list, tuple)) else [str(found)]


def search(connection, base: str, query: str, attributes: list[str], limit: int = 0) -> list[dict[str, Any]]:
    from ldap3 import SUBTREE
    if not limit or limit <= 2:  # lookups that expect one entry
        connection.search(base, query, SUBTREE, attributes=attributes, size_limit=limit)
        return entries(connection)
    found: list[dict[str, Any]] = []
    cookie = None
    while len(found) < limit:  # servers return one page at a time
        connection.search(base, query, SUBTREE, attributes=attributes, paged_size=min(limit - len(found), MAX_GROUP_RESULTS),
                          paged_cookie=cookie)
        found += entries(connection)
        control = ((connection.result or {}).get("controls") or {}).get("1.2.840.113556.1.4.319") or {}
        cookie = (control.get("value") or {}).get("cookie")
        if not cookie:
            break
    return found


def find_user(connection, realm: dict[str, Any], username: str) -> dict[str, Any] | None:
    query = realm["userFilter"].replace("{username}", escape(username))
    attributes = [name for name in {realm.get("memberOfAttribute") or "", realm.get("usernameAttribute") or "",
                                    "displayName", "mail", "cn"} if name]
    found = search(connection, realm["userBaseDn"], query, attributes, limit=2)
    return found[0] if len(found) == 1 else None


def directory_name(realm: dict[str, Any], user: dict[str, Any], username: str) -> str:
    """The user name as the directory spells it. Directories match names case-insensitively (and a filter may
    accept a mail address), so the typed text would give one person several identities."""
    return next((value.strip() for value in values(user, realm.get("usernameAttribute") or "") if value.strip()), username)


def user_groups(connection, realm: dict[str, Any], user: dict[str, Any], username: str) -> set[str]:
    """Normalized DNs of the user's groups (direct memberOf plus a member search under the group base)."""
    groups = {normalize_dn(value) for value in values(user, realm.get("memberOfAttribute") or "")}
    base = realm.get("groupBaseDn")
    if base:
        member = realm.get("memberAttribute") or "member"
        subject = username if member.casefold() == "memberuid" else user["dn"]
        if realm.get("nestedGroups") and realm.get("type") == "active-directory":
            clause = f"({member}:{AD_NESTED_RULE}:={escape(subject)})"
        else:
            clause = f"({member}={escape(subject)})"
        for entry in search(connection, base, f"(&{realm['groupFilter']}{clause})", ["cn"], limit=1000):
            groups.add(normalize_dn(entry.get("dn")))
    return groups


# ------------------------------------------------------------- validation

class RealmRequest(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    type: Literal["active-directory", "openldap"] = "active-directory"
    serverUrls: list[str] = Field(min_length=1, max_length=5)
    startTls: bool = False
    allowInsecure: bool = False
    caFile: str = Field(default="", max_length=1024)
    bindDn: str = Field(default="", max_length=1024)
    bindPassword: str | None = Field(default=None, max_length=1024)  # None or "" on update keeps the stored one
    userBaseDn: str = Field(min_length=1, max_length=1024)
    userFilter: str = Field(default="", max_length=1024)
    usernameAttribute: str = Field(default="", max_length=64)
    groupBaseDn: str = Field(default="", max_length=1024)
    groupFilter: str = Field(default="", max_length=1024)
    groupNameAttribute: str = Field(default="cn", max_length=64)
    memberAttribute: str = Field(default="member", max_length=64)
    memberOfAttribute: str = Field(default="memberOf", max_length=64)
    nestedGroups: bool = False
    timeoutSeconds: int = Field(default=10, ge=1, le=60)
    sessionHours: int | None = Field(default=None, ge=1, le=168)
    enabled: bool = True
    description: str = Field(default="", max_length=500)


def check_filter(value: str, field: str) -> str:
    text = value.strip()
    if not (text.startswith("(") and text.endswith(")")) or text.count("(") != text.count(")"):
        raise HTTPException(422, f"{field} must be a parenthesized LDAP filter")
    return text


def server_key(url: str) -> str:
    """One spelling per server: ldaps://DC and ldaps://dc:636 are the same."""
    scheme, _, host = url.lower().rstrip("/").partition("://")
    return f"{scheme}://{host}" if re.search(r":\d+$", host) else f"{scheme}://{host}:{636 if scheme == 'ldaps' else 389}"


def build_realm(payload: RealmRequest, existing: dict[str, Any] | None) -> dict[str, Any]:
    defaults = DEFAULTS[payload.type]
    urls = []
    for url in payload.serverUrls:
        match = LDAP_URL.fullmatch(url.strip())
        if not match:
            raise HTTPException(422, f"Server URLs must look like ldaps://host:636 or ldap://host:389 (got {url[:80]})")
        urls.append(url.strip().rstrip("/"))
    plain = [url for url in urls if url.lower().startswith("ldap://")]
    if plain and not payload.startTls and not payload.allowInsecure:
        raise HTTPException(422, "Plain ldap:// sends passwords in clear text. Use ldaps://, enable StartTLS, "
                                 "or set allowInsecure for an isolated test directory only")
    if payload.caFile and not Path(payload.caFile).is_file():
        raise HTTPException(422, "The CA certificate file does not exist on the Control Plane host")
    for name in ("usernameAttribute", "groupNameAttribute", "memberAttribute", "memberOfAttribute"):
        value = getattr(payload, name)
        if value and not ATTRIBUTE.fullmatch(value):
            raise HTTPException(422, f"{name} is not a valid LDAP attribute name")
    user_filter = check_filter(payload.userFilter or defaults["userFilter"], "userFilter")
    if "{username}" not in user_filter:
        raise HTTPException(422, "userFilter must contain the {username} placeholder")
    if not payload.name.strip():
        raise HTTPException(422, "A name is required")
    item = {
        "name": payload.name.strip(), "type": payload.type, "serverUrls": urls, "startTls": payload.startTls,
        "allowInsecure": payload.allowInsecure, "caFile": payload.caFile.strip(), "bindDn": payload.bindDn.strip(),
        "userBaseDn": payload.userBaseDn.strip(), "userFilter": user_filter,
        "usernameAttribute": (payload.usernameAttribute or (existing or {}).get("usernameAttribute") if (existing or {}).get("type") == payload.type
                              else payload.usernameAttribute) or defaults["usernameAttribute"],
        "groupBaseDn": payload.groupBaseDn.strip(), "groupFilter": check_filter(payload.groupFilter or defaults["groupFilter"], "groupFilter"),
        "groupNameAttribute": payload.groupNameAttribute or "cn", "memberAttribute": payload.memberAttribute or "member",
        "memberOfAttribute": payload.memberOfAttribute, "nestedGroups": payload.nestedGroups,
        "timeoutSeconds": payload.timeoutSeconds, "sessionHours": payload.sessionHours, "enabled": payload.enabled,
        "description": payload.description.strip(),
    }
    if payload.bindPassword:
        item["bindPasswordEncrypted"] = core().secret_cipher().encrypt(payload.bindPassword.encode()).decode()
    elif existing and existing.get("bindPasswordEncrypted") and payload.bindDn.strip() == existing.get("bindDn"):
        # The stored password goes only to servers it was entered for, at least as protected as before.
        if (not {server_key(url) for url in urls} <= {server_key(url) for url in existing.get("serverUrls") or []} or existing.get("startTls") and not payload.startTls
                or payload.allowInsecure and not existing.get("allowInsecure") or item["caFile"] != (existing.get("caFile") or "")):
            raise HTTPException(422, "Enter the bind password again: the servers or the connection security of this realm changed")
        item["bindPasswordEncrypted"] = existing["bindPasswordEncrypted"]
    if item["bindDn"] and not item.get("bindPasswordEncrypted"):
        raise HTTPException(422, "A bind password is required with a bind DN")
    return item


# ---------------------------------------------------------------- grants

def grants_for(realm_id: str, group_dns: set[str]) -> tuple[bool, dict[str, list[str]], list[str]]:
    """(technology owner, {team: roles}, matched principal ids) for a user's groups."""
    active_teams = {team.get("id") for team in core().read_json(core().TEAMS_FILE, []) if team.get("status") == "ACTIVE"}
    technology, team_roles, matched = False, {}, []
    single_admin = admin_account.exists()  # then only the Admin owns the Control Plane
    for mapping in group_mappings():
        if mapping.get("realmId") != realm_id or mapping.get("status", "ACTIVE") != "ACTIVE":
            continue
        if normalize_dn(mapping.get("groupDn")) not in group_dns:
            continue
        team_id = mapping.get("teamId")
        if team_id not in active_teams:
            continue
        matched.append(mapping["id"])
        roles = mapping_roles(mapping)
        if team_id == access.TECHNOLOGY_TEAM_ID:
            technology = technology or ("Owner" in roles and not single_admin)
            continue
        merged = set(team_roles.get(team_id, [])) | {role for role in roles if role in access.DELIVERY_ROLES}
        if merged:
            team_roles[team_id] = sorted(merged)
    return technology, team_roles, matched


def mapping_roles(mapping: dict[str, Any]) -> list[str]:
    roles = mapping.get("roles")
    if isinstance(roles, list) and roles:
        return [str(role) for role in roles]
    return [str(item.get("role")) for item in mapping.get("permissions") or [] if item.get("role")]


def build_identity(session: dict[str, Any]) -> dict[str, Any] | None:
    if session.get("realmId") == admin_account.REALM_ID:
        found = admin_account.account()
        if not found or found["username"] != session.get("username"):
            return None
        return {"principalId": f"admin:{found['username']}", "name": found["username"], "displayName": found.get("displayName") or found["username"],
                "email": "", "sessionId": session["id"], "realmId": admin_account.REALM_ID, "realmName": "MINA Admin", "username": found["username"],
                "authMethod": "admin", "expiresAt": session.get("expiresAt"), "teamId": access.TECHNOLOGY_TEAM_ID, "teamKind": "technology",
                "controlPlaneAccess": True, "roles": ["Owner"], "teamIds": [access.TECHNOLOGY_TEAM_ID], "teamRoles": {access.TECHNOLOGY_TEAM_ID: ["Owner"]}}
    realm = next((value for value in realms() if value.get("id") == session.get("realmId")), None)
    if realm is None or not realm.get("enabled", True):
        return None
    technology, team_roles, _ = grants_for(realm["id"], {normalize_dn(dn) for dn in session.get("groupDns") or []})
    base = {"principalId": f"ldap:{realm['id']}:{session.get('username')}", "name": session.get("username"),
            "displayName": session.get("displayName") or session.get("username"), "email": session.get("email") or "",
            "sessionId": session["id"], "realmId": realm["id"], "realmName": realm.get("name"), "username": session.get("username"),
            "authMethod": "ldap", "expiresAt": session.get("expiresAt")}
    if technology:
        return {**base, "teamId": access.TECHNOLOGY_TEAM_ID, "teamKind": "technology", "controlPlaneAccess": True,
                "roles": ["Owner"], "teamIds": [access.TECHNOLOGY_TEAM_ID], "teamRoles": {access.TECHNOLOGY_TEAM_ID: ["Owner"]}}
    if not team_roles:
        return None
    teams = sorted(team_roles)
    active = next((team for team in teams if access.MANAGER in team_roles[team]), teams[0])
    return {**base, "teamId": active, "teamKind": "delivery", "controlPlaneAccess": False, "roles": team_roles[active],
            "teamIds": teams, "teamRoles": team_roles}


def resolve_session(presented: str) -> dict[str, Any] | None:
    """main.IDENTITY_RESOLVERS entry for directory sign-in sessions."""
    if not presented.startswith(TOKEN_PREFIX):
        return None
    digest = core().token_hash(presented)
    match = None
    for item in sessions():
        if hmac.compare_digest(str(item.get("tokenHash") or ""), digest):
            match = item
    if match is None or match.get("status") != "ACTIVE":
        return None
    try:
        if datetime.fromisoformat(match["expiresAt"]) <= datetime.now(timezone.utc):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return build_identity(match)


def store_session(item: dict[str, Any]) -> None:
    current = datetime.now(timezone.utc)
    with core().STATE_LOCK:
        kept = []
        for value in sessions():
            try:
                live = value.get("status") == "ACTIVE" and datetime.fromisoformat(value["expiresAt"]) > current
            except (KeyError, TypeError, ValueError):
                live = False
            if live:
                kept.append(value)
        kept.append(item)
        core().write_json(path(SESSIONS_FILE), kept[-MAX_SESSIONS:])


def revoke_sessions(predicate: Callable[[dict[str, Any]], bool], reason: str) -> int:
    with core().STATE_LOCK:
        values = sessions()
        count = 0
        for value in values:
            if value.get("status") == "ACTIVE" and predicate(value):
                value.update(status="REVOKED", revokedAt=core().now(), revokedReason=reason)
                count += 1
        if count:
            core().write_json(path(SESSIONS_FILE), values)
    return count


# -------------------------------------------------------------------- API

class LoginRequest(BaseModel):
    realm: str = Field(min_length=1, max_length=80)
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(default="", max_length=1024)


class ImportGroup(BaseModel):
    dn: str = Field(min_length=3, max_length=1024)
    name: str = Field(default="", max_length=200)


class ProvisionTeam(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    namespaceScopes: list[dict[str, str]] = Field(default_factory=list)


class ImportRequest(BaseModel):
    groups: list[ImportGroup] = Field(min_length=1, max_length=100)
    teamId: str | None = Field(default=None, max_length=160)
    roles: list[str] = Field(default_factory=lambda: [access.VIEWER], max_length=3)
    provisionTeam: ProvisionTeam | None = None


def checked_roles(team_id: str, roles: list[str]) -> list[str]:
    roles = sorted(set(roles))
    if team_id == access.TECHNOLOGY_TEAM_ID:
        if admin_account.exists():
            raise HTTPException(409, "One Admin manages the Control Plane; import directory groups into delivery teams")
        if roles != ["Owner"]:
            raise HTTPException(422, "Groups mapped to the Technology Team receive the Owner role (full Control Plane access)")
        return roles
    if not roles or any(role not in access.DELIVERY_ROLES for role in roles):
        raise HTTPException(422, "Delivery-team groups take Application Viewer, Application Manager and/or Release Approver")
    return roles


def mapping_id(realm_id: str, dn: str) -> str:
    return f"grp-{realm_id}-{hashlib.sha256(normalize_dn(dn).encode()).hexdigest()[:12]}"


def upsert_mapping(realm_id: str, dn: str, name: str, team_id: str, roles: list[str], actor: str) -> dict[str, Any]:
    principals = core().read_json(core().PRINCIPALS_FILE, [])
    identifier = mapping_id(realm_id, dn)
    item = next((value for value in principals if value.get("id") == identifier), None)
    fields = {"name": name or dn.split(",", 1)[0].split("=", 1)[-1], "type": "idp-group", "realmId": realm_id, "groupDn": dn.strip(),
              "teamId": team_id, "roles": roles, "permissions": [{"role": role, "scope": "team", "resourceId": team_id} for role in roles],
              "status": "ACTIVE", "updatedAt": core().now(), "updatedBy": actor}
    if item is None:
        item = {"id": identifier, **fields, "createdAt": core().now()}
        principals.append(item)
    else:
        item.update(fields)
    core().write_json(core().PRINCIPALS_FILE, principals)
    return item


def start_session(fields: dict[str, Any], hours: int, client: str) -> JSONResponse:
    """Store a session and answer the sign-in; the token is returned once and only its hash is kept."""
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    session = {"id": str(uuid4()), "tokenHash": core().token_hash(token), **fields, "status": "ACTIVE", "createdAt": core().now(), "client": client,
               "expiresAt": (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat(timespec="seconds")}
    store_session(session)
    identity = build_identity(session) or {}
    core().audit("auth.login", fields["username"], detail=f"{fields['realmId']}: {', '.join(identity.get('teamIds') or [])}", actor=fields["username"],
                 team_id=identity.get("teamId") or access.TECHNOLOGY_TEAM_ID)
    return JSONResponse({"token": token, "expiresAt": session["expiresAt"], "identity": me_payload(identity)}, headers={"Cache-Control": "no-store"})


def client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def register(router: APIRouter) -> None:
    # ------------------------------------------------------------ realms
    @router.get("/realms")
    def list_realms(request: Request):
        core().require_technology(request)
        return [public_realm(item) for item in realms()]

    @router.post("/realms")
    def create_realm(payload: RealmRequest, request: Request):
        caller = core().require_technology(request)
        realm_id = core().safe(payload.id or payload.name.lower())
        if realm_id == admin_account.REALM_ID:
            raise HTTPException(409, "This realm ID is reserved for the Admin account")
        with core().STATE_LOCK:
            values = realms()
            if any(value.get("id") == realm_id for value in values):
                raise HTTPException(409, "Realm already exists")
            item = {"id": realm_id, **build_realm(payload, None), "createdAt": core().now(), "updatedAt": core().now()}
            core().write_json(path(REALMS_FILE), [*values, item])
        core().audit("realm.create", realm_id, detail=f"{item['type']} {', '.join(item['serverUrls'])}", actor=caller["name"])
        return public_realm(item)

    @router.get("/realms/{realm_id}")
    def get_realm(realm_id: str, request: Request):
        core().require_technology(request)
        return public_realm(realm_record(realm_id))

    @router.put("/realms/{realm_id}")
    def update_realm(realm_id: str, payload: RealmRequest, request: Request):
        caller = core().require_technology(request)
        with core().STATE_LOCK:
            values = realms()
            item = next((value for value in values if value.get("id") == realm_id), None)
            if item is None:
                raise HTTPException(404, "Realm not found")
            built = build_realm(payload, item)
            item.pop("bindPasswordEncrypted", None)
            item.update(built, updatedAt=core().now())
            core().write_json(path(REALMS_FILE), values)
        if not item.get("enabled", True):
            revoke_sessions(lambda value: value.get("realmId") == realm_id, "realm disabled")
        core().audit("realm.update", realm_id, detail=item["name"], actor=caller["name"])
        return public_realm(item)

    @router.delete("/realms/{realm_id}")
    def delete_realm(realm_id: str, request: Request):
        caller = core().require_technology(request)
        with core().STATE_LOCK:
            values = realms()
            if not any(value.get("id") == realm_id for value in values):
                raise HTTPException(404, "Realm not found")
            core().write_json(path(REALMS_FILE), [value for value in values if value.get("id") != realm_id])
            principals = core().read_json(core().PRINCIPALS_FILE, [])
            removed = [value for value in principals if value.get("realmId") == realm_id]
            core().write_json(core().PRINCIPALS_FILE, [value for value in principals if value.get("realmId") != realm_id])
        revoked = revoke_sessions(lambda value: value.get("realmId") == realm_id, "realm deleted")
        core().audit("realm.delete", realm_id, detail=f"{len(removed)} group mapping(s) removed, {revoked} session(s) revoked", actor=caller["name"])
        return {"deleted": True, "realmId": realm_id, "groupMappingsRemoved": len(removed), "sessionsRevoked": revoked}

    @router.post("/realms/{realm_id}/test")
    def test_realm(realm_id: str, request: Request):
        caller = core().require_technology(request)
        item = realm_record(realm_id)
        started = time.monotonic()
        checks: list[dict[str, Any]] = []
        try:
            connection = service_connection(item)
        except DirectoryUnavailable as error:
            core().audit("realm.test", realm_id, outcome="failure", detail=str(error), actor=caller["name"])
            return {"ok": False, "message": str(error), "checks": [{"name": "Service bind", "ok": False, "detail": str(error)}]}
        try:
            checks.append({"name": "Service bind", "ok": True, "detail": item.get("bindDn") or "anonymous"})
            for label, base in (("User base", item["userBaseDn"]), ("Group base", item.get("groupBaseDn"))):
                if not base:
                    checks.append({"name": label, "ok": False, "detail": "Not configured; group search and import need it"})
                    continue
                from ldap3 import BASE
                found = connection.search(base, "(objectClass=*)", BASE, attributes=["objectClass"])
                checks.append({"name": label, "ok": bool(found), "detail": base if found else f"{base} was not found"})
        finally:
            connection.unbind()
        ok = all(check["ok"] for check in checks if check["name"] != "Group base") and bool(checks)
        latency = round((time.monotonic() - started) * 1000)
        core().audit("realm.test", realm_id, outcome="success" if ok else "failure", detail=f"{latency} ms", actor=caller["name"])
        return {"ok": ok, "latencyMs": latency, "message": "Connection succeeded" if ok else "Some checks failed", "checks": checks}

    @router.get("/realms/{realm_id}/groups")
    def search_groups(realm_id: str, request: Request, q: str = "", limit: int = 50):
        core().require_technology(request)
        item = realm_record(realm_id)
        if not item.get("groupBaseDn"):
            raise HTTPException(409, "Set the realm's group base DN to search groups")
        limit = max(1, min(int(limit), MAX_GROUP_RESULTS))
        name_attribute = item.get("groupNameAttribute") or "cn"
        term = q.strip()[:120]
        query = f"(&{item['groupFilter']}({name_attribute}=*{escape(term)}*))" if term else item["groupFilter"]
        try:
            connection = service_connection(item)
        except DirectoryUnavailable as error:
            raise HTTPException(503, str(error)) from None
        try:
            found = search(connection, item["groupBaseDn"], query, [name_attribute, "description"], limit=limit)
        finally:
            connection.unbind()
        imported = {normalize_dn(value.get("groupDn")): value for value in group_mappings() if value.get("realmId") == realm_id}
        output = []
        for entry in found[:limit]:
            mapping = imported.get(normalize_dn(entry.get("dn")))
            output.append({"dn": entry.get("dn"), "name": (values(entry, name_attribute) or [entry.get("dn")])[0],
                           "description": (values(entry, "description") or [""])[0],
                           "imported": bool(mapping), "mappingId": mapping.get("id") if mapping else None,
                           "teamId": mapping.get("teamId") if mapping else None, "roles": mapping_roles(mapping) if mapping else []})
        return {"groups": output, "truncated": len(found) >= limit}

    @router.post("/realms/{realm_id}/groups/import")
    def import_groups(realm_id: str, payload: ImportRequest, request: Request):
        caller = core().require_technology(request)
        realm_record(realm_id)
        created_team = None
        if payload.provisionTeam:
            provision = payload.provisionTeam
            checked_roles(core().safe(provision.id or provision.name.lower()), payload.roles)  # before the team exists
            response = core().create_team(core().TeamRequest(id=provision.id, name=provision.name, description=provision.description,
                                                             kind="delivery", namespaceScopes=provision.namespaceScopes), request)
            created_team = response
            team_id = response["id"]
        else:
            if not payload.teamId:
                raise HTTPException(422, "Choose a team or provision a new one")
            team_id = core().team_record(core().safe(payload.teamId))["id"]
        roles = checked_roles(team_id, payload.roles)
        with core().STATE_LOCK:
            items = [upsert_mapping(realm_id, group.dn, group.name, team_id, roles, caller["name"]) for group in payload.groups]
        core().audit("realm.groups.import", realm_id, detail=f"{len(items)} group(s) → {team_id} as {', '.join(roles)}", actor=caller["name"])
        return {"imported": items, "teamId": team_id, "provisionedTeam": created_team}

    @router.get("/realms/{realm_id}/users/{username}/access")
    def preview_access(realm_id: str, username: str, request: Request):
        """What a user would get at sign-in (no password needed): their groups and the teams they map to."""
        core().require_technology(request)
        item = realm_record(realm_id)
        try:
            connection = service_connection(item)
        except DirectoryUnavailable as error:
            raise HTTPException(503, str(error)) from None
        try:
            user = find_user(connection, item, username)
            if user is None:
                raise HTTPException(404, "No unique directory user matches that username")
            groups = user_groups(connection, item, user, directory_name(item, user, username))
        finally:
            connection.unbind()
        technology, team_roles, matched = grants_for(realm_id, groups)
        return {"dn": user["dn"], "groups": sorted(groups)[:500], "matchedMappings": matched,
                "technologyOwner": technology, "teams": [{"teamId": team, "roles": roles} for team, roles in sorted(team_roles.items())]}

    # ------------------------------------------------------- sign-in
    @router.get("/auth/realms")
    def sign_in_realms():
        """Public: the realms offered on the sign-in form (no directory details)."""
        found = [{"id": item["id"], "name": item.get("name") or item["id"]} for item in realms() if item.get("enabled", True)]
        return [*found, {"id": admin_account.REALM_ID, "name": "MINA Admin"}] if admin_account.exists() else found

    @router.post("/auth/login")
    def login(payload: LoginRequest, request: Request):
        client = client_address(request)
        wait = core().auth_retry_after(client)
        if wait:
            return JSONResponse(status_code=429, content={"detail": "Too many failed sign-in attempts from this address; retry later"},
                                headers={"Retry-After": str(max(1, int(wait) + 1))})
        username = payload.username.strip()
        realm = next((value for value in realms() if value.get("id") == payload.realm and value.get("enabled", True)), None)

        def refuse(reason: str, status: int = 401, detail: str = "Invalid username or password"):
            core().record_auth_failure(client, f"login\0{payload.realm}\0{username}\0{payload.password}")
            core().audit("auth.login", username[:200] or "(empty)", outcome="failure", detail=f"{payload.realm}: {reason}",
                         actor=username[:200] or "anonymous")
            raise HTTPException(status, detail)

        if payload.realm == admin_account.REALM_ID:
            found = admin_account.verify(username, payload.password)
            if not found:
                refuse("Admin sign-in rejected")
            return start_session({"realmId": admin_account.REALM_ID, "username": found["username"], "displayName": found.get("displayName"),
                                  "email": "", "userDn": "", "groupDns": []}, session_hours(), client)
        if realm is None:
            refuse("unknown or disabled realm")
        if not username or any(ord(character) < 32 for character in username):
            refuse("invalid username")
        if not payload.password:
            # LDAP treats a simple bind with an empty password as anonymous: it "succeeds" for any user.
            refuse("empty password")
        try:
            connection = service_connection(realm)
        except DirectoryUnavailable as error:
            LOG.warning("Realm %s unavailable during sign-in: %s", realm["id"], error)
            raise HTTPException(503, "The directory is unavailable; try again later or use an access key") from None
        try:
            user = find_user(connection, realm, username)
            if user is None:
                refuse("no unique directory user")
            try:
                connect(realm, user["dn"], payload.password).unbind()
            except InvalidCredentials:
                refuse("password rejected")
            except DirectoryUnavailable as error:
                LOG.warning("Realm %s unavailable while verifying a password: %s", realm["id"], error)
                raise HTTPException(503, "The directory is unavailable; try again later or use an access key") from None
            username = directory_name(realm, user, username)
            groups = user_groups(connection, realm, user, username)
        finally:
            connection.unbind()
        technology, team_roles, matched = grants_for(realm["id"], groups)
        if not technology and not team_roles:
            refuse("no imported group", 403, "Your directory groups are not imported to this Control Plane. Ask the Technology Team for access.")
        hours = int(realm.get("sessionHours") or session_hours())
        matched_dns = sorted({normalize_dn(value.get("groupDn")) for value in group_mappings() if value.get("id") in matched})
        display = (values(user, "displayName") or values(user, "cn") or [username])[0]
        return start_session({"realmId": realm["id"], "username": username, "displayName": display[:200],
                              "email": (values(user, "mail") or [""])[0][:200], "userDn": user["dn"], "groupDns": matched_dns}, hours, client)

    @router.post("/auth/logout")
    def logout(request: Request):
        caller = core().identity(request)
        session_id = caller.get("sessionId")
        if not session_id:
            raise HTTPException(400, "Access keys are not sessions; revoke the key to end its access")
        revoke_sessions(lambda value: value.get("id") == session_id, "signed out")
        core().audit("auth.logout", caller.get("name") or session_id, actor=caller.get("name") or "unknown",
                     team_id=caller.get("teamId") or access.TECHNOLOGY_TEAM_ID)
        return {"loggedOut": True}

    @router.get("/auth/me")
    def me(request: Request):
        return me_payload(core().identity(request))

    @router.get("/auth/sessions")
    def list_sessions(request: Request):
        core().require_technology(request)
        current = datetime.now(timezone.utc)
        output = []
        for value in reversed(sessions()):
            try:
                live = value.get("status") == "ACTIVE" and datetime.fromisoformat(value["expiresAt"]) > current
            except (KeyError, TypeError, ValueError):
                live = False
            if live:
                output.append({key: value.get(key) for key in ("id", "realmId", "username", "displayName", "createdAt", "expiresAt", "client")})
        return output

    @router.delete("/auth/sessions/{session_id}")
    def revoke_session(session_id: str, request: Request):
        caller = core().require_technology(request)
        if not revoke_sessions(lambda value: value.get("id") == session_id, f"revoked by {caller['name']}"):
            raise HTTPException(404, "Active session not found")
        core().audit("auth.session.revoke", session_id, actor=caller["name"])
        return {"revoked": True, "sessionId": session_id}


def me_payload(identity: dict[str, Any]) -> dict[str, Any]:
    teams = {team.get("id"): team for team in core().read_json(core().TEAMS_FILE, [])}
    team_ids = identity.get("teamIds") or ([identity["teamId"]] if identity.get("teamId") else [])
    return {"name": identity.get("name"), "displayName": identity.get("displayName") or identity.get("name"),
            "principalId": identity.get("principalId"), "authMethod": identity.get("authMethod") or
            ("service-account" if identity.get("serviceAccountId") else "token" if identity.get("tokenId") else "key"),
            "realmId": identity.get("realmId"), "teamId": identity.get("teamId"), "teamKind": identity.get("teamKind"),
            "roles": identity.get("roles") or [], "controlPlaneAccess": bool(identity.get("controlPlaneAccess")),
            "expiresAt": identity.get("expiresAt"),
            "teams": [{"id": team, "name": (teams.get(team) or {}).get("name") or team, "roles": access.team_roles(identity, team)}
                      for team in team_ids]}


def install(app: FastAPI, module: Any) -> None:
    global _CORE
    _CORE = module
    admin_account.bind(module)
    router = APIRouter(prefix="/api")
    register(router)
    admin_account.register(router)
    app.include_router(router)
    if resolve_session not in module.IDENTITY_RESOLVERS:
        module.IDENTITY_RESOLVERS.append(resolve_session)
