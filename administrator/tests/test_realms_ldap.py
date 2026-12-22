"""Directory realms: LDAP sign-in, imported groups mapped to delivery teams, and team-scoped access.

An in-process directory (ldap3 MOCK_SYNC) stands in for Active Directory through
realms.CONNECTION_FACTORY; the Control Plane code under test is unchanged.
"""
import json
import unittest
from datetime import datetime, timedelta, timezone

from ldap3 import MOCK_SYNC, OFFLINE_AD_2012_R2, Connection, Server

from administrator.app import main, realms
from administrator.tests import test_administrator as base

BASE_DN = "dc=example,dc=test"
PEOPLE, GROUPS = f"ou=people,{BASE_DN}", f"ou=groups,{BASE_DN}"
SERVICE_DN = f"cn=svc-mina,{BASE_DN}"
SERVICE_PASSWORD = "fixture-service-pw"
FIXTURE_PASSWORD = "fixture-user-pw"


def group_dn(name):
    return f"cn={name},{GROUPS}"


class Directory:
    """A tiny Active Directory: users with sAMAccountName/memberOf and groups with member."""

    def __init__(self):
        self.server = Server("ldaps://dc.example.test", get_info=OFFLINE_AD_2012_R2)
        self.admin = Connection(self.server, user=SERVICE_DN, password=SERVICE_PASSWORD, client_strategy=MOCK_SYNC)
        self.admin.strategy.add_entry(SERVICE_DN, {"objectClass": "person", "userPassword": SERVICE_PASSWORD, "cn": "svc-mina"})
        for container in (BASE_DN, PEOPLE, GROUPS):
            self.admin.strategy.add_entry(container, {"objectClass": "organizationalUnit"})
        self.groups = {}
        self.bound_users = []

    def add_group(self, name):
        self.groups[name] = []
        self.admin.strategy.add_entry(group_dn(name), {"objectClass": "group", "cn": name, "member": [], "description": f"{name} group"})

    def add_user(self, username, groups, password=FIXTURE_PASSWORD):
        dn = f"cn={username},{PEOPLE}"
        self.admin.strategy.add_entry(dn, {"objectClass": ["top", "person", "user"], "sAMAccountName": username, "cn": username,
                                           "displayName": f"{username.title()} Example", "userPassword": password,
                                           "memberOf": [group_dn(name) for name in groups]})
        for name in groups:
            self.groups[name].append(dn)
            self.set_members(name)
        return dn

    def set_members(self, name):
        dn = group_dn(name)
        entry = self.server.dit[dn]
        entry["member"] = [value.encode() for value in self.groups[name]]

    def remove_from_group(self, username, name):
        dn = f"cn={username},{PEOPLE}"
        self.groups[name] = [value for value in self.groups[name] if value != dn]
        self.set_members(name)
        entry = self.server.dit[dn]
        entry["memberOf"] = [value for value in entry.get("memberOf", []) if value.decode() != group_dn(name)]

    def factory(self, realm, url, user, password):
        connection = Connection(self.server, user=user, password=password, client_strategy=MOCK_SYNC)
        if user and not password:
            raise AssertionError("realms must never attempt an empty-password bind")
        if not connection.bind():
            raise realms.InvalidCredentials()
        if user and user != SERVICE_DN:
            self.bound_users.append(user)
        return connection


class RealmTests(unittest.TestCase):
    setUp_base = base.AdministratorTests.setUp
    tearDown = base.AdministratorTests.tearDown

    def setUp(self):
        self.setUp_base()
        self.directory = Directory()
        for name in ("orders-devs", "orders-viewers", "billing-devs", "mina-admins", "unmapped"):
            self.directory.add_group(name)
        previous = realms.CONNECTION_FACTORY
        realms.CONNECTION_FACTORY = self.directory.factory
        self.addCleanup(setattr, realms, "CONNECTION_FACTORY", previous)
        main.FAILED_AUTH.clear()
        self.addCleanup(main.FAILED_AUTH.clear)
        plane = self.client.post("/api/data-planes", json={"id": "shared-host", "name": "Shared Host", "type": "agent",
                                                           "host": "qa.example", "namespaces": ["team-a", "team-b"]})
        self.assertEqual(plane.status_code, 200, plane.text)
        for namespace in ("team-a", "team-b"):
            self.assertEqual(self.client.post("/api/capabilities", json={"name": f"Runtime {namespace}", "type": "integration-runtime",
                                                                        "dataPlaneId": "shared-host", "namespace": namespace}).status_code, 200)
        self.realm = self.client.post("/api/realms", json={
            "id": "corp", "name": "Corporate AD", "type": "active-directory", "serverUrls": ["ldaps://dc.example.test:636"],
            "bindDn": SERVICE_DN, "bindPassword": SERVICE_PASSWORD, "userBaseDn": PEOPLE, "groupBaseDn": GROUPS})
        self.assertEqual(self.realm.status_code, 200, self.realm.text)

    # ------------------------------------------------------------ helpers
    def team(self, letter, *, key=True):
        response = self.client.post("/api/teams", json={"id": f"delivery-{letter}", "name": f"Delivery {letter.upper()}",
                                                        "namespaceScopes": [{"dataPlaneId": "shared-host", "namespace": f"team-{letter}"}],
                                                        **({"initialAccessKey": {"name": "CI"}} if key else {})})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def deploy_for(self, team):
        headers = {"x-control-plane-key": team["initialAccessKey"]["token"]}
        uploaded = self.client.post("/api/packages", headers=headers, files={"file": ("orders.mpkg", base.package_bytes(), "application/zip")})
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        deployed = self.client.post("/api/deployments", headers=headers, json={
            "packageId": "orders:1.2.3", "environment": "dev", "dataPlaneId": "shared-host",
            "namespace": team["namespaceScopes"][0]["namespace"], "secrets": {"DB_PASSWORD": "fixture"}})
        self.assertEqual(deployed.status_code, 200, deployed.text)
        return deployed.json()

    def import_group(self, name, team_id, roles):
        response = self.client.post("/api/realms/corp/groups/import", json={"groups": [{"dn": group_dn(name), "name": name}],
                                                                           "teamId": team_id, "roles": roles})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["imported"][0]

    def login(self, username, password=FIXTURE_PASSWORD, realm="corp"):
        return self.client.post("/api/auth/login", json={"realm": realm, "username": username, "password": password},
                                headers={"X-Admin-Key": ""})

    def session_headers(self, username, **extra):
        response = self.login(username)
        self.assertEqual(response.status_code, 200, response.text)
        return {"X-Admin-Key": response.json()["token"], **extra}

    # -------------------------------------------------------------- tests
    def test_realm_secret_is_encrypted_and_plain_ldap_needs_tls(self):
        stored = (main.DATA_DIR / realms.REALMS_FILE).read_text()
        self.assertNotIn(SERVICE_PASSWORD, stored)
        listed = self.client.get("/api/realms").json()[0]
        self.assertNotIn("bindPasswordEncrypted", listed)
        self.assertTrue(listed["bindPasswordConfigured"])
        plain = {"name": "Plain", "serverUrls": ["ldap://dc.example.test"], "userBaseDn": PEOPLE}
        self.assertEqual(self.client.post("/api/realms", json=plain).status_code, 422)
        self.assertEqual(self.client.post("/api/realms", json={**plain, "startTls": True}).status_code, 200)
        self.assertEqual(self.client.post("/api/realms", json={**plain, "id": "bad", "userFilter": "(uid=x)"}).status_code, 422)
        tested = self.client.post("/api/realms/corp/test").json()
        self.assertTrue(tested["ok"], tested)
        # Only the Technology Team manages realms; the sign-in list is public and has no directory details.
        team = self.team("a")
        self.assertEqual(self.client.get("/api/realms", headers={"x-control-plane-key": team["initialAccessKey"]["token"]}).status_code, 403)
        public = self.client.get("/api/auth/realms", headers={"X-Admin-Key": ""})
        self.assertEqual(public.status_code, 200)
        self.assertEqual(public.json()[0], {"id": "corp", "name": "Corporate AD"})

    def test_group_search_and_import_with_team_provisioning(self):
        found = self.client.get("/api/realms/corp/groups", params={"q": "orders"}).json()
        self.assertEqual(sorted(item["name"] for item in found["groups"]), ["orders-devs", "orders-viewers"])
        # Search input is escaped: a filter fragment cannot widen the search.
        queries, original = [], realms.search
        realms.search = lambda connection, base_dn, query, *args, **kwargs: queries.append(query) or original(connection, base_dn, query, *args, **kwargs)
        try:
            self.client.get("/api/realms/corp/groups", params={"q": "*)(cn=*"})
        finally:
            realms.search = original
        self.assertEqual(queries, [r"(&(objectClass=group)(cn=*\2a\29\28cn=\2a*))"])
        imported = self.client.post("/api/realms/corp/groups/import", json={
            "groups": [{"dn": group_dn("orders-devs"), "name": "orders-devs"}], "roles": ["Application Manager"],
            "provisionTeam": {"id": "orders-team", "name": "Orders Delivery",
                              "namespaceScopes": [{"dataPlaneId": "shared-host", "namespace": "team-a"}]}})
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["teamId"], "orders-team")
        self.assertTrue(any(team["id"] == "orders-team" for team in self.client.get("/api/teams").json()))
        principals = self.client.get("/api/access/principals").json()
        mapping = next(item for item in principals if item.get("realmId") == "corp")
        self.assertEqual((mapping["teamId"], mapping["roles"]), ("orders-team", ["Application Manager"]))
        self.assertTrue(next(item for item in self.client.get("/api/realms/corp/groups", params={"q": "orders-devs"}).json()["groups"])["imported"])
        # Delivery groups cannot receive Owner; Technology groups receive only Owner.
        self.assertEqual(self.client.post("/api/realms/corp/groups/import", json={
            "groups": [{"dn": group_dn("unmapped")}], "teamId": "orders-team", "roles": ["Owner"]}).status_code, 422)
        self.assertEqual(self.client.delete(f"/api/access/principals/{mapping['id']}").status_code, 200)

    def test_login_success_failure_and_empty_password(self):
        team = self.team("a")
        self.import_group("orders-devs", team["id"], ["Application Manager"])
        self.directory.add_user("alice", ["orders-devs"])
        self.assertEqual(self.login("alice", "wrong").status_code, 401)
        self.assertEqual(self.login("nobody").status_code, 401)
        empty = self.login("alice", "")
        self.assertEqual(empty.status_code, 401)
        self.assertEqual(empty.json()["detail"], "Invalid username or password")
        self.assertEqual(self.login("alice", realm="missing").status_code, 401)
        ok = self.login("alice")
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.headers.get("Cache-Control"), "no-store")
        token = ok.json()["token"]
        self.assertTrue(token.startswith("mina-sess_"))
        self.assertNotIn(token, (main.DATA_DIR / realms.SESSIONS_FILE).read_text())
        me = self.client.get("/api/auth/me", headers={"X-Admin-Key": token}).json()
        self.assertEqual((me["name"], me["teamId"], me["roles"], me["authMethod"]), ("alice", "delivery-a", ["Application Manager"], "ldap"))
        self.assertEqual(me["displayName"], "Alice Example")
        events = main.read_json(main.AUDIT_FILE, [])
        self.assertTrue(any(event["action"] == "auth.login" and event["actor"] == "alice" and event["outcome"] == "success" for event in events))
        self.assertTrue(any(event["action"] == "auth.login" and event["outcome"] == "failure" and "empty password" in event["detail"] for event in events))
        # A user whose groups are not imported is refused with an explanation.
        self.directory.add_user("bob", ["unmapped"])
        self.assertEqual(self.login("bob").status_code, 403)

    def test_username_filter_injection_is_escaped(self):
        team = self.team("a")
        self.import_group("orders-devs", team["id"], ["Application Manager"])
        self.directory.add_user("alice", ["orders-devs"])
        for attempt in ("*", "al*", "alice)(sAMAccountName=*", "*)(|(cn=*"):
            self.assertEqual(self.login(attempt).status_code, 401, attempt)
        self.assertEqual(self.directory.bound_users, [])

    def test_session_user_sees_only_their_teams_deployments_and_viewer_is_read_only(self):
        team_a, team_b = self.team("a"), self.team("b")
        deployment_a, deployment_b = self.deploy_for(team_a), self.deploy_for(team_b)
        self.import_group("orders-viewers", team_a["id"], ["Application Viewer"])
        self.import_group("billing-devs", team_b["id"], ["Application Manager"])
        self.directory.add_user("victor", ["orders-viewers"])
        viewer = self.session_headers("victor")
        listed = self.client.get("/api/deployments", headers=viewer).json()
        self.assertEqual([item["id"] for item in listed], [deployment_a["id"]])
        self.assertEqual(self.client.get(f"/api/deployments/{deployment_b['id']}", headers=viewer).status_code, 404)
        self.assertEqual(self.client.get(f"/api/deployments/{deployment_a['id']}", headers=viewer).status_code, 200)
        self.assertEqual(self.client.post(f"/api/deployments/{deployment_a['id']}/stop", headers=viewer).status_code, 403)
        refused = self.client.post("/api/deployments", headers=viewer, json={"packageId": "orders:1.2.3", "environment": "dev",
                                                                             "dataPlaneId": "shared-host", "namespace": "team-a",
                                                                             "secrets": {"DB_PASSWORD": "x"}})
        self.assertEqual(refused.status_code, 403)
        # Technology governance stays closed to directory users of delivery teams.
        self.assertEqual(self.client.get("/api/teams", headers=viewer).status_code, 403)
        self.assertEqual(self.client.get("/api/realms", headers=viewer).status_code, 403)

    def test_multi_team_user_reads_all_teams_and_changes_only_the_active_team(self):
        team_a, team_b = self.team("a"), self.team("b")
        deployment_a, deployment_b = self.deploy_for(team_a), self.deploy_for(team_b)
        self.import_group("orders-viewers", team_a["id"], ["Application Viewer"])
        self.import_group("billing-devs", team_b["id"], ["Application Manager"])
        self.directory.add_user("maria", ["orders-viewers", "billing-devs"])
        headers = self.session_headers("maria")
        me = self.client.get("/api/auth/me", headers=headers).json()
        self.assertEqual(sorted(team["id"] for team in me["teams"]), ["delivery-a", "delivery-b"])
        self.assertEqual(me["teamId"], "delivery-b")  # default active team: where the user can manage
        listed = {item["id"] for item in self.client.get("/api/deployments", headers=headers).json()}
        self.assertEqual(listed, {deployment_a["id"], deployment_b["id"]})
        # Manager in B: may change B. Viewer in A: may not change A, whichever team is active.
        stop_b = self.client.post(f"/api/deployments/{deployment_b['id']}/stop", headers=headers)
        self.assertNotIn(stop_b.status_code, (403, 404), stop_b.text)
        self.assertIn(self.client.post(f"/api/deployments/{deployment_a['id']}/stop", headers=headers).status_code, (403, 404))
        switched = {**headers, "X-Mina-Team": "delivery-a"}
        self.assertEqual(self.client.get("/api/auth/me", headers=switched).json()["roles"], ["Application Viewer"])
        self.assertEqual([item["id"] for item in self.client.get("/api/deployments", headers=switched).json()], [deployment_a["id"]])
        self.assertEqual(self.client.post(f"/api/deployments/{deployment_a['id']}/stop", headers=switched).status_code, 403)
        # A team the user does not belong to is ignored, not granted.
        foreign = self.client.get("/api/auth/me", headers={**headers, "X-Mina-Team": "technology-team"}).json()
        self.assertEqual(foreign["teamId"], "delivery-b")

    def test_removed_group_loses_access_on_next_login_and_mapping_removal_is_immediate(self):
        team_a = self.team("a")
        mapping = self.import_group("orders-devs", team_a["id"], ["Application Manager"])
        self.directory.add_user("alice", ["orders-devs"])
        first = self.session_headers("alice")
        self.directory.remove_from_group("alice", "orders-devs")
        self.assertEqual(self.client.get("/api/auth/me", headers=first).status_code, 200)  # existing session until it ends
        self.assertEqual(self.login("alice").status_code, 403)  # membership is read again at sign-in
        self.directory.groups["orders-devs"].append(f"cn=alice,{PEOPLE}")
        self.directory.set_members("orders-devs")
        second = self.session_headers("alice")
        self.assertEqual(self.client.delete(f"/api/access/principals/{mapping['id']}").status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", headers=second).status_code, 401)

    def test_logout_and_expiry_end_the_session(self):
        team_a = self.team("a")
        self.import_group("orders-devs", team_a["id"], ["Application Manager"])
        self.directory.add_user("alice", ["orders-devs"])
        headers = self.session_headers("alice")
        self.assertEqual(self.client.post("/api/auth/logout", headers=headers).json(), {"loggedOut": True})
        self.assertEqual(self.client.get("/api/auth/me", headers=headers).status_code, 401)
        headers = self.session_headers("alice")
        stored = main.read_json(main.DATA_DIR / realms.SESSIONS_FILE, [])
        stored[-1]["expiresAt"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        main.write_json(main.DATA_DIR / realms.SESSIONS_FILE, stored)
        self.assertEqual(self.client.get("/api/auth/me", headers=headers).status_code, 401)
        # Revocation by the Technology Team.
        headers = self.session_headers("alice")
        session = self.client.get("/api/auth/sessions").json()[0]
        self.assertEqual(self.client.delete(f"/api/auth/sessions/{session['id']}").status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", headers=headers).status_code, 401)

    def test_technology_group_gets_owner_access_and_audit_names_the_person(self):
        self.import_group("mina-admins", "technology-team", ["Owner"])
        self.directory.add_user("olga", ["mina-admins"])
        headers = self.session_headers("olga")
        self.assertEqual(self.client.get("/api/teams", headers=headers).status_code, 200)
        created = self.client.post("/api/resources", headers=headers, json={"name": "Metrics", "type": "observability"})
        self.assertEqual(created.status_code, 200, created.text)
        event = next(event for event in reversed(main.read_json(main.AUDIT_FILE, [])) if event["action"] == "resource.create")
        self.assertEqual(event["actor"], "olga")

    def test_access_preview_and_failed_logins_are_throttled(self):
        team_a = self.team("a")
        self.import_group("orders-devs", team_a["id"], ["Application Manager"])
        self.directory.add_user("alice", ["orders-devs"])
        preview = self.client.get("/api/realms/corp/users/alice/access").json()
        self.assertEqual(preview["teams"], [{"teamId": "delivery-a", "roles": ["Application Manager"]}])
        original = main.FAILED_AUTH_LIMIT
        main.FAILED_AUTH_LIMIT = 3
        self.addCleanup(setattr, main, "FAILED_AUTH_LIMIT", original)
        for attempt in range(3):
            self.assertEqual(self.login("alice", f"wrong-{attempt}").status_code, 401)
        self.assertEqual(self.login("alice").status_code, 429)

    def test_realm_delete_removes_mappings_and_sessions(self):
        team_a = self.team("a")
        self.import_group("orders-devs", team_a["id"], ["Application Manager"])
        self.directory.add_user("alice", ["orders-devs"])
        headers = self.session_headers("alice")
        deleted = self.client.delete("/api/realms/corp").json()
        self.assertEqual((deleted["groupMappingsRemoved"], deleted["sessionsRevoked"]), (1, 1))
        self.assertEqual(self.client.get("/api/auth/me", headers=headers).status_code, 401)
        self.assertFalse(any(item.get("realmId") for item in self.client.get("/api/access/principals").json()))


class ConsoleSecurityHeaderTests(unittest.TestCase):
    setUp = base.AdministratorTests.setUp
    tearDown = base.AdministratorTests.tearDown

    def test_console_pages_carry_a_content_security_policy(self):
        response = self.client.get("/")
        if response.status_code == 404:
            self.skipTest("Console files are not available")
        policy = response.headers.get("Content-Security-Policy", "")
        self.assertIn("object-src 'none'", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertNotIn("Content-Security-Policy", self.client.get("/api/health").headers)


if __name__ == "__main__":
    unittest.main()
