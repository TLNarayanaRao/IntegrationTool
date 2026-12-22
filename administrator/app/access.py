"""Central team-access rules shared by the core API and the feature modules.

Identities come from four sources: the owner key, delivery-team tokens,
service accounts and directory (LDAP realm) sessions. The first three belong
to exactly one team. A directory user may belong to several delivery teams
through several imported groups, with different roles in each team:

* ``teamIds`` lists every team the user may see and ``teamRoles`` maps each of
  them to the roles granted by the user's groups.
* ``teamId``/``roles`` hold the *active* team (chosen with the ``X-Mina-Team``
  header, the console's team switcher) so every check written for single-team
  identities keeps working unchanged.
* Reads (GET/HEAD) span all of the user's teams unless the console narrowed
  the view with the team switcher; changes are limited to the active team, so
  a role check against ``roles`` is always a check for the team being changed.

This module has no dependencies on ``main`` so every module can import it.
"""
from __future__ import annotations

from typing import Any

TECHNOLOGY_TEAM_ID = "technology-team"
READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
MANAGER, VIEWER, APPROVER = "Application Manager", "Application Viewer", "Release Approver"
DELIVERY_ROLES = (VIEWER, MANAGER, APPROVER)


def is_team_wide(identity: dict[str, Any] | None) -> bool:
    """Technology Team identities see every team's assets (the historical rule)."""
    return bool(identity) and identity.get("teamId") == TECHNOLOGY_TEAM_ID


def team_roles(identity: dict[str, Any], team_id: str) -> list[str]:
    roles = identity.get("teamRoles")
    if isinstance(roles, dict):
        return list(roles.get(team_id) or [])
    return list(identity.get("roles") or []) if team_id == identity.get("teamId") else []


def caller_teams(identity: dict[str, Any], method: str = "GET") -> set[str] | None:
    """Teams whose assets ``identity`` may use for a request with ``method``; None means every team."""
    if is_team_wide(identity):
        return None
    active = identity.get("teamId")
    if method.upper() not in READ_METHODS or identity.get("teamFilter"):
        return {active} if active else set()
    teams = identity.get("teamIds")
    if isinstance(teams, (list, tuple, set)) and teams:
        return {str(team) for team in teams}
    return {active} if active else set()


def can(identity: dict[str, Any], team_id: str, action: str = "read") -> bool:
    """``action``: read, write (Application Manager) or approve (Release Approver)."""
    if is_team_wide(identity):
        return True
    if team_id not in (identity.get("teamIds") or [identity.get("teamId")]):
        return False
    if action == "read":
        return True
    roles = team_roles(identity, team_id)
    return (MANAGER in roles) if action == "write" else (APPROVER in roles) if action == "approve" else False


def select_active_team(found: dict[str, Any], requested: str | None) -> dict[str, Any]:
    """Apply the console's team switcher (``X-Mina-Team``) to a multi-team identity."""
    teams = found.get("teamIds")
    if not requested or not isinstance(teams, list) or requested not in teams or is_team_wide(found):
        return found
    roles = team_roles(found, requested)
    return {**found, "teamId": requested, "roles": roles, "teamFilter": requested}
