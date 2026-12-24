"""One Admin account, directory-only team sign-in, per-area team access, and the real LDAP connection code."""
import re
import socketserver
import threading
import unittest

from administrator.app import admin_account, main, realms, section_access
from administrator.tests import test_realms_ldap as directory_tests

ADMIN_PASSWORD = "fixture-admin-password"


def shared(name):
    return getattr(directory_tests.RealmTests, name)


class AccessTests(unittest.TestCase):
    setUp_base, tearDown, setUp = shared("setUp_base"), shared("tearDown"), shared("setUp")
    team, deploy_for, import_group = shared("team"), shared("deploy_for"), shared("import_group")
    login, session_headers = shared("login"), shared("session_headers")

    def admin(self):
        created = self.client.post("/api/auth/admin", json={"username": "platform.admin", "displayName": "Platform Admin", "password": ADMIN_PASSWORD})
        self.assertEqual(created.status_code, 200, created.text)
        signed = self.login("platform.admin", ADMIN_PASSWORD, admin_account.REALM_ID)
        self.assertEqual(signed.status_code, 200, signed.text)
        return {"X-Admin-Key": signed.json()["token"]}

    def levels(self, team, **sections):
        response = self.client.put(f"/api/teams/{team['id']}", json={"name": team["name"], "namespaceScopes": team["namespaceScopes"], "sections": sections})
        self.assertEqual(response.status_code, 200, response.text)

    # -------------------------------------------------------------- Admin
    def test_one_admin_manages_everything_and_a_second_is_refused(self):
        headers = self.admin()
        self.assertEqual(self.client.get("/api/teams", headers=headers).status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", headers=headers).json()["authMethod"], "admin")
        again = {"username": "second", "password": ADMIN_PASSWORD}
        self.assertEqual(self.client.post("/api/auth/admin", json=again).status_code, 409)
        self.assertEqual(self.client.post("/api/auth/admin", json=again, headers=headers).status_code, 403)
        stored = (main.DATA_DIR / admin_account.ADMIN_FILE).read_text()
        self.assertNotIn(ADMIN_PASSWORD, stored)
        self.assertNotIn("passwordHash", self.client.get("/api/auth/admin").text)
        self.assertEqual(self.login("platform.admin", "wrong-password", admin_account.REALM_ID).status_code, 401)
        self.assertEqual(self.login("someone", ADMIN_PASSWORD, admin_account.REALM_ID).status_code, 401)

    def test_short_password_and_reserved_realm_are_refused(self):
        self.assertEqual(self.client.post("/api/auth/admin", json={"username": "admin", "password": "short"}).status_code, 422)
        realm = {"id": "mina-admin", "name": "x", "serverUrls": ["ldaps://dc.example.test"], "userBaseDn": "dc=example,dc=test"}
        self.assertEqual(self.client.post("/api/realms", json=realm).status_code, 409)

    def test_directory_owners_lose_ownership_when_the_admin_exists(self):
        self.directory.add_user("olga", ["mina-admins"])
        self.import_group("mina-admins", "technology-team", ["Owner"])
        owner = self.session_headers("olga")
        self.assertEqual(self.client.get("/api/teams", headers=owner).status_code, 200)
        self.admin()
        self.assertEqual(self.client.get("/api/teams", headers=owner).status_code, 401)
        self.assertEqual(self.login("olga").status_code, 403)
        refused = self.client.post("/api/realms/corp/groups/import", json={"groups": [{"dn": "cn=unmapped,ou=groups,dc=example,dc=test"}],
                                                                          "teamId": "technology-team", "roles": ["Owner"]})
        self.assertEqual(refused.status_code, 409)

    def test_password_change_needs_the_current_one_and_owner_key_resets(self):
        headers = self.admin()
        changed = {"currentPassword": "not-the-password", "newPassword": "another-long-password"}
        self.assertEqual(self.client.put("/api/auth/admin/password", json=changed, headers=headers).status_code, 403)
        self.assertEqual(self.client.put("/api/auth/admin/password", json={**changed, "currentPassword": ADMIN_PASSWORD}, headers=headers).status_code, 200)
        self.assertEqual(self.client.get("/api/teams", headers=headers).status_code, 200)
        self.assertEqual(self.client.put("/api/auth/admin/password", json={"newPassword": "reset-with-owner-key"}).status_code, 200)
        self.assertEqual(self.client.get("/api/teams", headers=headers).status_code, 401)
        self.assertEqual(self.login("platform.admin", "reset-with-owner-key", admin_account.REALM_ID).status_code, 200)

    # --------------------------------------------------- team access keys
    def test_team_keys_can_be_turned_off_only_with_a_working_directory(self):
        team = self.team("a")
        key = {"x-control-plane-key": team["initialAccessKey"]["token"]}
        self.assertEqual(self.client.put("/api/auth/policy", json={"teamKeysEnabled": False}).status_code, 409)
        self.directory.add_user("dana", ["orders-devs"])
        self.import_group("orders-devs", "delivery-a", ["Application Manager"])
        working = realms.CONNECTION_FACTORY

        def down(*_):
            raise realms.DirectoryUnavailable("down")
        realms.CONNECTION_FACTORY = down
        self.assertEqual(self.client.put("/api/auth/policy", json={"teamKeysEnabled": False}).status_code, 409)
        realms.CONNECTION_FACTORY = working
        self.assertEqual(self.client.put("/api/auth/policy", json={"teamKeysEnabled": False}).status_code, 200)
        refused = self.client.get("/api/deployments", headers=key)
        self.assertEqual(refused.status_code, 401)
        self.assertIn("directory account", refused.json()["detail"])
        self.assertFalse(main.FAILED_AUTH)  # an old key in a script must not lock its address out
        self.assertEqual(self.client.post("/api/teams/delivery-a/tokens", json={"name": "CI"}).status_code, 409)
        self.assertEqual(self.client.get("/api/deployments", headers=self.session_headers("dana")).status_code, 200)
        self.assertEqual(self.client.put("/api/auth/policy", json={"teamKeysEnabled": True}).status_code, 200)
        self.assertEqual(self.client.get("/api/deployments", headers=key).status_code, 200)

    # -------------------------------------------------- areas per team
    def test_areas_are_enforced_by_the_server(self):
        team = self.team("a")
        key = {"x-control-plane-key": team["initialAccessKey"]["token"]}
        deployment = self.deploy_for(team)
        secrets_url = f"/api/deployments/{deployment['id']}/secrets"
        before = self.client.get("/api/session", headers=key).json()["sections"]
        self.assertEqual(set(before.values()), {"manage"})  # teams saved before areas existed keep their access
        self.levels(team, environments="none", runtimeOps="view", insight="none")
        refused = self.client.put(secrets_url, json={"values": {"DB_PASSWORD": "next"}}, headers=key)
        self.assertEqual((refused.status_code, "Environments & secrets" in refused.json()["detail"]), (403, True))
        self.assertEqual(self.client.get("/api/packages/orders/1.2.3/environments/dev", headers=key).status_code, 403)
        self.assertEqual(self.client.get("/api/insight/overview", headers=key).status_code, 403)
        self.assertEqual(self.client.get("/api/runtime-ops/overview", headers=key).status_code, 200)
        denied = self.client.post("/api/runtime-ops/commands", json={}, headers=key)
        self.assertEqual((denied.status_code, "view" in denied.json()["detail"]), (403, True))
        self.assertEqual(self.client.get("/api/deployments", headers=key).status_code, 200)
        self.levels(team, applications="none", environments="none")
        self.assertEqual(self.client.get("/api/deployments", headers=key).status_code, 403)
        self.assertEqual(self.client.get("/api/session", headers=key).status_code, 200)
        self.assertEqual(self.client.get("/api/operations/search?q=orders", headers=key).json()["results"], [])
        self.assertEqual(self.client.put(secrets_url, json={"values": {"DB_PASSWORD": "next"}}).status_code, 200)  # the Admin is not limited

    def test_levels_are_validated_and_kept_when_a_team_is_edited_without_them(self):
        team = self.team("a")
        body = {"name": team["name"], "namespaceScopes": team["namespaceScopes"]}
        self.assertEqual(self.client.put("/api/teams/delivery-a", json={**body, "sections": {"applications": "all"}}).status_code, 422)
        self.assertEqual(self.client.put("/api/teams/delivery-a", json={**body, "sections": {"audit": "view"}}).status_code, 422)
        self.levels(team, insight="none")
        saved = self.client.put("/api/teams/delivery-a", json={**body, "name": "Renamed"}).json()
        self.assertEqual((saved["name"], saved["sections"]), ("Renamed", {"insight": "none"}))

    def test_a_user_in_two_teams_reads_only_the_teams_that_open_the_area(self):
        first, second = self.team("a"), self.team("b")
        self.deploy_for(first)
        self.deploy_for(second)
        self.directory.add_user("mia", ["orders-devs", "billing-devs"])
        self.import_group("orders-devs", "delivery-a", ["Application Manager"])
        self.import_group("billing-devs", "delivery-b", ["Application Manager"])
        headers = self.session_headers("mia")
        self.assertEqual(len(self.client.get("/api/deployments", headers=headers).json()), 2)
        self.levels(first, applications="none", environments="none")
        self.assertEqual({item["teamId"] for item in self.client.get("/api/deployments", headers=headers).json()}, {"delivery-b"})
        self.assertEqual(self.client.get("/api/deployments", headers={**headers, "X-Mina-Team": "delivery-a"}).status_code, 403)

    def test_every_route_a_team_can_call_belongs_to_an_area(self):
        def walk(routes):
            for route in routes:
                if hasattr(route, "methods") and route.path.startswith("/api/"):
                    for method in route.methods - {"HEAD"}:
                        yield method, route.path
                elif hasattr(route, "original_router"):
                    yield from walk(route.original_router.routes)
        always = {re.sub(r"\{[^}]+\}", "x", path) for method, path in walk(main.app.routes)
                  if section_access.areas_for(method, re.sub(r"\{[^}]+\}", "x", path)) is None}
        for path in always:
            self.assertRegex(path, r"^/api/(session|health|auth/|deployment-targets|observability|operations/(search|announcements/active))")
        self.assertEqual(section_access.areas_for("GET", "/api/insight/logs\n"), ("insight",))
        self.assertEqual(section_access.areas_for("PUT", "/api/deployments/x/secrets/"), ("environments",))


class BindServer(socketserver.BaseRequestHandler):
    """Answers LDAP simple binds over a real socket: success for 'right', invalidCredentials otherwise."""

    def handle(self):
        while data := self.request.recv(4096):
            start = data.index(b"\x02\x01")  # message ID, then the operation
            if data[start + 3] != 0x60:  # not a bind request (unbind)
                return
            code = 0 if data.endswith(b"right") else 49
            self.request.sendall(bytes([0x30, 12, 2, 1, data[start + 2], 0x61, 7, 10, 1, code, 4, 0, 4, 0]))


class RealConnectionTests(unittest.TestCase):
    """The other LDAP tests replace default_connection; this one runs it, so 'cannot connect at all' is caught."""

    def test_default_connection_binds_over_a_real_socket(self):
        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), BindServer) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            url = f"ldap://127.0.0.1:{server.server_address[1]}"
            realms.default_connection({"timeoutSeconds": 5}, url, "cn=svc", "right").unbind()
            with self.assertRaises(realms.InvalidCredentials):
                realms.default_connection({"timeoutSeconds": 5}, url, "cn=svc", "wrong")
            server.shutdown()
        with self.assertRaisesRegex(realms.DirectoryUnavailable, "refused|did not answer|Directory error"):
            realms.default_connection({"timeoutSeconds": 2}, url, "cn=svc", "right")

    def test_names_with_commas_match_in_both_spellings(self):
        self.assertEqual(realms.normalize_dn(r"CN=Ops\, Night, OU=Groups"), realms.normalize_dn(r"cn=ops\2C Night,ou=groups"))
        self.assertEqual(realms.normalize_dn(realms.normalize_dn(r"cn=a\,b,dc=x")), realms.normalize_dn(r"cn=a\,b,dc=x"))


if __name__ == "__main__":
    unittest.main()
