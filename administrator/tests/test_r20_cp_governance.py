"""Governance, audit ledger and directory realms: authorization, limits, imports and tamper evidence.

State lives in a temporary data folder; the directory is the in-process mock of test_realms_ldap.
"""
import csv
import io
import json
import unittest
from datetime import timedelta
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from administrator.app import access, audit_ledger, governance, insight_reports, main, promotions, realms
from administrator.app import prod_common as pc
from administrator.tests import test_administrator as base
from administrator.tests import test_realms_ldap as directory_tests
from administrator.tests.test_r12_observe_insight import TECH, InsightTestCase, now_iso


def quiet_client(**headers):
    """A client that reports an unhandled exception as HTTP 500, as a real caller would see it."""
    return TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 50001),
                      headers=headers or {"X-Admin-Key": "admin-test-key"}, raise_server_exceptions=False)


class GovernanceCase(InsightTestCase):
    def setUp(self):
        super().setUp()
        main.FAILED_AUTH.clear()
        self.addCleanup(main.FAILED_AUTH.clear)

    def record(self, deployment_id, *, environment="dev", team=TECH, state="STOPPED", secrets=(), **fields):
        item = self.deployment(deployment_id, "orders", team)
        values = main.read_json(main.DEPLOYMENTS_FILE, [])
        values[-1].update(environment=environment, state=state, requiredSecrets=list(secrets), **fields)
        main.write_json(main.DEPLOYMENTS_FILE, values)
        return {**item, "environment": environment}

    def account(self, **fields):
        created = self.ok(self.client.post("/api/governance/service-accounts", json={"name": "ci", **fields}))
        return created["account"], {"X-Admin-Key": created["token"]}


class ServiceAccountTests(GovernanceCase):
    def test_environment_scopes_cover_every_deployment_of_a_bulk_request(self):
        self.record("dep-dev")
        self.record("dep-prod", environment="production")
        _, headers = self.account(environmentScopes={"dev": ["operate"]})
        direct = self.client.post("/api/deployments/bulk", headers=headers, json={"action": "stop", "deploymentIds": ["dep-prod"]})
        self.assertEqual(direct.status_code, 403, direct.text)
        # Fixed bug: only the first 500 raw ids are inspected, but the route removes duplicates before its limit of 500.
        padded = self.client.post("/api/deployments/bulk", headers=headers,
                                  json={"action": "stop", "deploymentIds": ["dep-dev"] * 500 + ["dep-prod"]})
        self.assertEqual(padded.status_code, 403, padded.text[:300])

    def test_bulk_is_allowed_when_every_environment_is_granted(self):
        self.record("dep-dev")
        self.record("dep-test", environment="test")
        _, headers = self.account(environmentScopes={"dev": ["operate"], "test": ["operate"]})
        response = self.client.post("/api/deployments/bulk", headers=headers,
                                    json={"action": "stop", "deploymentIds": ["dep-dev", "dep-test"]})
        self.assertEqual(response.status_code, 200, response.text)
        # Undeploying needs the deploy scope, which these environments do not grant.
        refused = self.client.post("/api/deployments/bulk", headers=headers, json={"action": "undeploy", "deploymentIds": ["dep-dev"]})
        self.assertEqual(refused.status_code, 403)

    def test_network_allow_list_matches_ipv4_mapped_addresses(self):
        identity = {"allowedNetworks": ["10.0.0.0/8"], "scopes": ["read"]}
        cases = (("10.1.2.3", True), ("192.168.1.1", False), (None, False), ("testclient", False),
                 ("::ffff:192.168.1.1", False),
                 # Fixed bug: a dual-stack listener reports IPv4 clients in this form; sandbox_access unwraps it, this does not.
                 ("::ffff:10.1.2.3", True))
        for address, allowed in cases:
            with self.subTest(address=address):
                reason = governance.authorize(identity, "GET", "/api/deployments", {}, address)
                self.assertEqual(reason is None, allowed, reason)

    def test_scope_table(self):
        cases = (("GET", "/api/production/backups/b1", {}, ["admin"], False), ("GET", "/api/deployments", {}, ["read"], False),
                 ("GET", "/api/governance/config/export", {}, ["admin"], False),
                 ("POST", "/api/deployments/preflight", {}, ["read"], False), ("POST", "/api/packages", {}, ["deploy"], False),
                 ("DELETE", "/api/packages/a/1", {}, ["deploy"], False), ("POST", "/api/deployments", {}, ["deploy"], True),
                 ("PUT", "/api/packages/a/1/environments/dev", {}, ["deploy"], True),
                 ("POST", "/api/deployments/bulk", {"action": "stop"}, ["operate"], True),
                 ("POST", "/api/deployments/bulk", {"action": "undeploy"}, ["deploy"], True),
                 ("PUT", "/api/deployments/d/secrets", {}, ["secrets"], True),
                 ("PUT", "/api/deployments/d/configuration", {"secrets": {"a": "b"}}, ["deploy", "secrets"], True),
                 ("PUT", "/api/deployments/d/configuration", {}, ["deploy"], True),
                 ("DELETE", "/api/deployments/d", {}, ["deploy"], True), ("POST", "/api/deployments/d/restart", {}, ["operate"], True),
                 ("POST", "/api/production/promotions/p/approve", {}, ["approve"], True),
                 ("POST", "/api/production/promotions/p/execute", {}, ["deploy"], True),
                 ("POST", "/api/governance/secrets/rotate", {"restart": True}, ["secrets", "operate"], True),
                 ("POST", "/api/governance/secrets/rotate", {}, ["secrets"], True),
                 ("POST", "/api/teams", {}, ["admin"], False), ("POST", "/api/something/new", {}, ["admin"], False))
        for method, path, body, scopes, bound in cases:
            with self.subTest(method=method, path=path, body=body):
                self.assertEqual(governance.classify(method, path, body), (scopes, bound))

    def test_read_only_account_cannot_change_anything_and_denials_are_audited(self):
        self.record("dep-dev")
        _, headers = self.account()
        self.assertEqual(self.client.get("/api/deployments", headers=headers).status_code, 200)
        for method, path in (("POST", "/api/deployments/dep-dev/stop"), ("DELETE", "/api/deployments/dep-dev"),
                             ("PUT", "/api/governance/settings"), ("POST", "/api/teams")):
            with self.subTest(path=path):
                self.assertEqual(self.client.request(method, path, headers=headers, json={}).status_code, 403)
        self.assertEqual(self.audit_actions().count("service-account.denied"), 4)

    def test_malformed_body_is_never_authorized(self):
        self.record("dep-dev")
        _, headers = self.account(scopes=["operate"])
        response = self.client.post("/api/deployments/bulk", headers={**headers, "Content-Type": "application/json"}, content=b"{not json")
        self.assertEqual(response.status_code, 400)

    def test_lifecycle_expiry_rotation_and_revocation(self):
        account, headers = self.account(expiresInDays=5)
        path = f"/api/governance/service-accounts/{account['id']}"
        self.assertNotIn("tokenHash", account)
        self.assertEqual(self.client.delete(path).status_code, 409)
        rotated = self.ok(self.client.post(f"{path}/rotate", json={}))
        self.assertEqual(self.client.get("/api/deployments", headers=headers).status_code, 401)
        fresh = {"X-Admin-Key": rotated["token"]}
        self.assertEqual(self.client.get("/api/deployments", headers=fresh).status_code, 200)
        stored = governance.accounts()
        stored[0]["expiresAt"] = now_iso(-1)
        pc.save(governance.ACCOUNTS_FILE, stored)
        self.assertEqual(self.client.get("/api/deployments", headers=fresh).status_code, 401)
        self.assertEqual(self.ok(self.client.get("/api/governance/service-accounts"))[0]["status"], "EXPIRED")
        self.ok(self.client.post(f"{path}/revoke"))
        self.assertEqual(self.client.post(f"{path}/revoke").status_code, 409)
        self.assertEqual(self.client.post(f"{path}/rotate", json={}).status_code, 409)
        self.ok(self.client.delete(path))
        self.assertEqual(self.client.post(f"{path}/revoke").status_code, 404)

    def test_invalid_account_requests(self):
        self.team()
        cases = ({"scopes": ["root"]}, {"scopes": ["admin"], "teamId": "payments"}, {"environmentScopes": {"dev": ["admin"]}},
                 {"environmentScopes": {"bad env": ["read"]}}, {"allowedNetworks": ["10.0.0.0/99"]}, {"username": "with space"},
                 {"expiresInDays": 0}, {"expiresInDays": 366}, {"name": ""})
        for fields in cases:
            with self.subTest(fields=fields):
                response = self.client.post("/api/governance/service-accounts", json={"name": "ci", **fields})
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.client.post("/api/governance/service-accounts", json={"name": "ci", "teamId": "none"}).status_code, 404)
        self.assertEqual(governance.accounts(), [])

    def test_a_blank_name_is_refused(self):
        # Fixed bug: min_length counts the spaces, then the name is stored stripped as "".
        response = self.client.post("/api/governance/service-accounts", json={"name": "   "})
        self.assertEqual(response.status_code, 422, response.text)

    def test_generated_usernames_stay_unique(self):
        names = [self.account(name="Nightly Build")[0]["username"] for _ in range(3)]
        self.assertEqual(names, ["nightly-build", "nightly-build-2", "nightly-build-3"])
        clash = self.client.post("/api/governance/service-accounts", json={"name": "x", "username": "NIGHTLY-build"})
        self.assertEqual(clash.status_code, 409)

    def test_delivery_teams_cannot_manage_governance(self):
        manager, viewer = self.team()
        for headers in (manager, viewer):
            for method, path in (("GET", "service-accounts"), ("GET", "credentials"), ("GET", "posture"), ("GET", "settings"),
                                 ("GET", "config/export"), ("PUT", "settings"), ("DELETE", "lockouts?address=1.2.3.4")):
                with self.subTest(path=path):
                    self.assertEqual(self.client.request(method, f"/api/governance/{path}", headers=headers,
                                                         **({"json": {}} if method == "PUT" else {})).status_code, 403)


class SecretTests(GovernanceCase):
    def setUp(self):
        super().setUp()
        self.manager, self.viewer = self.team()
        self.record("mine", team="payments", secrets=["DB_PASSWORD"])
        self.record("theirs", secrets=["DB_PASSWORD"])

    def rotate(self, value, ids=("mine",), headers=None, **fields):
        return self.client.post("/api/governance/secrets/rotate", headers=headers or {}, json={
            "key": "DB_PASSWORD", "value": value, "deploymentIds": list(ids), **fields})

    def test_rotation_only_touches_the_callers_team(self):
        result = self.ok(self.rotate("one", ("mine", "theirs"), self.manager))["results"]
        self.assertEqual([row["updated"] for row in result], [True, False])
        self.assertEqual(main.deployment_secret_values("theirs"), {})
        self.assertEqual(self.rotate("two", headers=self.viewer).status_code, 403)
        self.assertEqual(main.deployment_secret_values("mine"), {"DB_PASSWORD": "one"})

    def test_history_is_bounded_ordered_and_never_shows_values(self):
        self.ok(self.client.put("/api/governance/settings", json={"secretVersionsKept": 3}))
        for value in ("v-aaa", "v-bbb", "v-bbb", "v-ccc", "v-ddd"):
            self.ok(self.rotate(value))
        response = self.client.get("/api/governance/secrets/mine/DB_PASSWORD/versions", headers=self.viewer)
        versions = self.ok(response)["versions"]
        self.assertEqual([row["version"] for row in versions], [4, 3, 2])
        self.assertEqual([row["current"] for row in versions], [True, False, False])
        self.assertNotIn("v-ddd", response.text)
        self.assertNotIn("cipher", response.text)

    def test_rollback_restores_the_value_as_a_new_version(self):
        self.ok(self.rotate("first"))
        self.ok(self.rotate("second"))
        path = "/api/governance/secrets/mine/DB_PASSWORD/rollback"
        self.assertEqual(self.client.post(path, json={"version": 2}).status_code, 409)
        self.assertEqual(self.client.post(path, json={"version": 9}).status_code, 404)
        self.assertEqual(self.client.post(path, json={"version": 1}, headers=self.viewer).status_code, 403)
        self.assertEqual(self.ok(self.client.post(path, json={"version": 1}, headers=self.manager))["currentVersion"], 3)
        self.assertEqual(main.deployment_secret_values("mine")["DB_PASSWORD"], "first")

    def test_other_teams_versions_answer_404(self):
        self.ok(self.rotate("x", ("theirs",)))
        for suffix, method in (("versions", "GET"), ("rollback", "POST")):
            response = self.client.request(method, f"/api/governance/secrets/theirs/DB_PASSWORD/{suffix}", headers=self.manager,
                                           **({"json": {"version": 1}} if method == "POST" else {}))
            self.assertEqual(response.status_code, 404)
        listed = self.client.get("/api/governance/secrets", headers=self.manager).json()["secrets"]
        self.assertEqual({row["deploymentId"] for group in listed for row in group["deployments"]}, {"mine"})

    def test_a_freeze_of_one_deployment_also_stops_secret_rotation(self):
        self.ok(self.client.post("/api/production/maintenance-windows", json={
            "name": "Quarter end", "startsAt": now_iso(-60), "endsAt": now_iso(3600), "deploymentIds": ["mine"], "freezeChanges": True}))
        single = self.client.put("/api/deployments/mine/secrets", headers=self.manager, json={"values": {"DB_PASSWORD": "a"}})
        self.assertEqual(single.status_code, 423, single.text)
        # Fixed bug: maintenance.freeze_target maps rotation to unscoped freezes only, so the same change passes here.
        self.rotate("b", headers=self.manager)
        self.assertEqual(main.deployment_secret_values("mine"), {})

    def test_a_scoped_freeze_covers_rotations_of_its_deployments_only(self):
        window = self.ok(self.client.post("/api/production/maintenance-windows", json={
            "name": "Quarter end", "startsAt": now_iso(-60), "endsAt": now_iso(3600), "deploymentIds": ["mine"], "freezeChanges": True}))
        self.ok(self.rotate("a", ("theirs",)))  # not frozen
        refused = self.rotate("b", ("theirs", "mine"))
        self.assertEqual((refused.status_code, refused.json()["maintenanceWindowId"]), (423, window["id"]))
        self.assertEqual(main.deployment_secret_values("theirs"), {"DB_PASSWORD": "a"})
        override = {"X-MINA-Freeze-Override": "leaked password"}
        self.assertEqual(self.rotate("c", headers={**self.manager, **override}).status_code, 423)
        self.ok(self.rotate("d", headers={"X-Admin-Key": "admin-test-key", **override}))
        self.assertEqual(main.deployment_secret_values("mine"), {"DB_PASSWORD": "d"})
        self.assertIn("freeze.override", self.audit_actions())
        padded = json.dumps({"key": "DB_PASSWORD", "value": "e", "deploymentIds": ["mine"]}) + " " * (5 * 1024 * 1024)
        large = self.client.post("/api/governance/secrets/rotate", content=padded, headers={"Content-Type": "application/json"})
        self.assertEqual(large.status_code, 413)
        self.assertEqual(main.deployment_secret_values("mine"), {"DB_PASSWORD": "d"})

    def test_equal_values_share_a_fingerprint(self):
        self.ok(self.rotate("same", ("mine", "theirs")))
        group, = self.ok(self.client.get("/api/governance/secrets"))["secrets"]
        self.assertEqual((group["distinctValues"], group["missing"], group["rotationDue"]), (1, 0, 0))
        self.ok(self.rotate("other", ("theirs",)))
        group, = self.ok(self.client.get("/api/governance/secrets"))["secrets"]
        self.assertEqual(group["distinctValues"], 2)


class QuotaTests(GovernanceCase):
    def test_package_quota_cannot_be_skipped_with_overwrite(self):
        self.ok(self.client.put(f"/api/governance/quotas/{TECH}", json={"maxPackages": 1}))

        def upload(version, **query):
            return self.client.post("/api/packages", params=query, files={
                "file": ("orders.mpkg", base.package_bytes(version=version), "application/zip")})
        self.ok(upload("1.0.0"))
        self.assertEqual(upload("1.0.1").status_code, 409)
        self.assertEqual(upload("1.0.0", overwrite="true").status_code, 200)  # a replacement adds nothing
        # Fixed bug: overwrite=true skips the quota even when the version is new.
        self.assertEqual(upload("1.0.2", overwrite="true").status_code, 409)

    def test_replacing_a_package_at_the_limit_works_for_every_true_spelling(self):
        self.ok(self.client.put(f"/api/governance/quotas/{TECH}", json={"maxPackages": 1}))
        files = lambda: {"file": ("orders.mpkg", base.package_bytes(), "application/zip")}  # noqa: E731
        self.ok(self.client.post("/api/packages", files=files()))
        for value in ("true", "True", "1"):
            with self.subTest(overwrite=value):
                # Fixed bug: only the literal "true" is recognised; FastAPI accepts the others as well.
                self.assertEqual(self.client.post("/api/packages", params={"overwrite": value}, files=files()).status_code, 200)

    def test_quota_guard_table(self):
        self.record("one", desiredInstances=2)
        self.record("gone", state="UNDEPLOYED", desiredInstances=9)
        one, gone = pc.deployment("one"), pc.deployment("gone")
        cases = (({"maxDeployments": 1}, None, 1, True), ({"maxDeployments": 1}, one, 5, False), ({"maxDeployments": 1}, gone, 1, True),
                 ({"maxDeployments": 2}, None, 1, False), ({"maxInstances": 3}, None, 1, False), ({"maxInstances": 3}, None, 2, True),
                 ({"maxInstances": 3}, one, 3, False), ({"maxInstances": 3}, one, 4, True),
                 ({"maxInstances": 1}, one, 1, False),  # shrinking is allowed above the limit
                 ({"maxInstances": 1}, one, 2, False), ({"maxPackages": 0}, None, 99, False), ({}, None, 99, False))
        for limits, item, instances, refused in cases:
            with self.subTest(limits=limits, item=item and item["id"], instances=instances):
                pc.save(governance.QUOTAS_FILE, {TECH: limits})
                try:
                    governance.quota_guard(TECH, item, instances)
                    outcome = False
                except HTTPException as error:
                    self.assertEqual(error.status_code, 409)
                    outcome = True
                self.assertEqual(outcome, refused)

    def test_clearing_and_validating_quotas(self):
        self.ok(self.client.put(f"/api/governance/quotas/{TECH}", json={"maxInstances": 0}))
        self.assertEqual(governance.quotas(), {TECH: {"maxInstances": 0}})
        self.ok(self.client.put(f"/api/governance/quotas/{TECH}", json={}))
        self.assertEqual(governance.quotas(), {})
        self.assertEqual(self.client.put("/api/governance/quotas/nobody", json={}).status_code, 404)
        self.assertEqual(self.client.put(f"/api/governance/quotas/{TECH}", json={"maxPackages": -1}).status_code, 422)


class ConfigurationTransferTests(GovernanceCase):
    def imported(self, dry_run=True, **sections):
        return quiet_client().post("/api/governance/config/import", json={
            "document": {"format": governance.EXPORT_FORMAT, "version": 1, "sections": sections}, "dryRun": dry_run})

    def test_malformed_sections_never_answer_500(self):
        # Fixed bug: import_plan iterates and hashes unchecked JSON; each of these raises AttributeError or TypeError.
        cases = ({"teams": 5}, {"teams": [{"id": ["x"]}]}, {"teams": [{"id": "a", "namespaceScopes": ["x"]}]},
                 {"teams": [{"id": "a", "namespaceScopes": [{"dataPlaneId": ["x"]}]}]}, {"principals": [{"id": ["x"]}]},
                 {"principals": [{"id": "p", "teamId": ["x"]}]}, {"resources": 7}, {"dataPlanes": True}, {"dataPlanes": [{"id": {}}]},
                 {"resources": [{"name": "r", "type": "ingress", "redactedFields": 3}]}, {"serviceAccounts": 1})
        failures = [sections for sections in cases if self.imported(**sections).status_code != 422]
        self.assertEqual(failures, [])

    def test_foreign_documents_are_refused(self):
        for document in ({}, {"format": "other", "version": 1, "sections": {}}, {"format": governance.EXPORT_FORMAT, "version": 2},
                         {"format": governance.EXPORT_FORMAT, "version": 1, "sections": []}):
            with self.subTest(document=document):
                self.assertEqual(self.client.post("/api/governance/config/import", json={"document": document}).status_code, 422)
        for raw in (b"[]", b"nope", b'{"document": 4}'):
            with self.subTest(raw=raw):
                self.assertEqual(self.client.post("/api/governance/config/import", content=raw).status_code, 422)

    def test_a_dry_run_changes_nothing_and_a_second_import_is_unchanged(self):
        self.team()
        self.ok(self.client.put("/api/governance/quotas/payments", json={"maxPackages": 4}))
        self.ok(self.client.post("/api/resources", json={"name": "Metrics", "type": "observability", "configuration": {"url": "http://m"}}))
        document = self.ok(self.client.get("/api/governance/config/export"))
        plan = self.ok(self.client.post("/api/governance/config/import", json={"document": document}))
        self.assertEqual((plan["totals"]["create"], plan["totals"]["update"]), (0, 0), plan)
        pc.save(governance.QUOTAS_FILE, {})
        plan = self.ok(self.client.post("/api/governance/config/import", json={"document": document}))
        self.assertEqual(plan["totals"]["update"], 1)
        self.assertEqual(governance.quotas(), {})
        applied = self.ok(self.client.post("/api/governance/config/import", json={"document": document, "dryRun": False}))
        self.assertEqual([row["result"] for row in applied["results"]], ["applied"])
        self.assertEqual(governance.quotas(), {"payments": {"maxPackages": 4}})

    def test_invalid_values_in_an_import_are_reported_per_item(self):
        result = self.ok(self.imported(False, quotas={TECH: {"maxPackages": -4}}, governanceSettings={"serviceAccountMaxDays": 0}))
        self.assertEqual({row["section"]: row["result"] for row in result["results"]}, {"quotas": "failed", "governanceSettings": "failed"})
        self.assertEqual(governance.quotas(), {})
        self.assertEqual(governance.settings(), governance.DEFAULT_SETTINGS)

    def test_export_holds_no_credentials(self):
        self.account()
        self.ok(self.client.post("/api/resources", json={"name": "Vault", "type": "secret-provider", "configuration": {
            "url": "https://vault", "token": "tok-123", "nested": [{"clientSecret": "cs-1", "region": "eu"}]}}))
        response = self.client.get("/api/governance/config/export")
        resource, = self.ok(response)["sections"]["resources"]
        self.assertEqual(resource["configuration"], {"url": "https://vault", "nested": [{"region": "eu"}]})
        self.assertEqual(sorted(resource["redactedFields"]), ["nested[0].clientSecret", "token"])
        self.assertNotIn("tokenHash", response.text)

    def test_export_drops_a_password_inside_a_connection_url(self):
        self.ok(self.client.post("/api/resources", json={"name": "Db", "type": "storage", "configuration": {
            "url": "postgresql://app:s3cret-pw@db.internal/orders"}}))
        # Fixed bug: redaction looks at key names only although the export states that it holds no secret values.
        self.assertNotIn("s3cret-pw", self.client.get("/api/governance/config/export").text)

    def test_every_masked_value_is_listed_for_re_entry(self):
        configuration = {"url": "amqps://app:p@ss@mq/orders", "jdbc": "jdbc:sqlserver://db;user=sa;password=hunter2",
                         "hosts": ["https://plain.example/a@b", "ftp://u:pw9@files"], "note": "plain text"}
        exported, removed = governance.redact(configuration)
        self.assertEqual(removed, ["url", "jdbc", "hosts[1]"])
        self.assertEqual(exported, {"url": "amqps://***@mq/orders", "jdbc": "jdbc:sqlserver://db;user=sa;password=***",
                                    "hosts": ["https://plain.example/a@b", "ftp://***@files"], "note": "plain text"})

    def test_settings_are_validated(self):
        for payload in ({"serviceAccountDefaultDays": 100, "serviceAccountMaxDays": 50}, {"secretVersionsKept": 0}, {"unusedCredentialDays": "x"}):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.put("/api/governance/settings", json=payload).status_code, 422)
        pc.save(governance.SETTINGS_FILE, {"secretVersionsKept": True, "unusedCredentialDays": 99999, "secretRotationDays": 5})
        self.assertEqual(governance.settings(), {**governance.DEFAULT_SETTINGS, "secretRotationDays": 5})


class BlankNameTests(GovernanceCase):
    def test_an_update_cannot_blank_a_service_account(self):
        account, _ = self.account()
        response = self.client.put(f"/api/governance/service-accounts/{account['id']}", json={"name": "  "})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(governance.accounts()[0]["name"], "ci")

    def test_a_realm_and_a_report_schedule_need_a_name(self):
        realm = {"name": " ", "serverUrls": ["ldaps://dc.example.test"], "userBaseDn": directory_tests.PEOPLE}
        self.assertEqual(self.client.post("/api/realms", json={**realm, "id": "x"}).status_code, 422)
        self.assertEqual(self.client.post("/api/insight/report-schedules", json={"name": " "}).status_code, 422)


class CredentialTests(GovernanceCase):
    def test_team_tokens_are_revoked_once(self):
        manager, _ = self.team()
        token = next(row for row in self.ok(self.client.get("/api/governance/credentials"))["credentials"]
                     if row["kind"] == "team-token" and row["name"] == "ci")
        revoke = lambda: self.client.post("/api/governance/credentials/revoke", json={"credentialId": token["credentialId"]})  # noqa: E731
        self.ok(revoke())
        self.assertEqual(self.client.get("/api/deployments", headers=manager).status_code, 401)
        self.assertEqual(revoke().status_code, 409)
        for value, status in (("team-token:nope", 404), ("service-account:nope", 404), ("admin-key", 422), ("agent:remote", 422)):
            with self.subTest(credential=value):
                self.assertEqual(self.client.post("/api/governance/credentials/revoke", json={"credentialId": value}).status_code, status)

    def test_activity_counts_requests_and_denials_per_credential(self):
        manager, _ = self.team()
        for _ in range(3):
            self.client.get("/api/deployments", headers=manager)
        self.client.get("/api/teams", headers=manager)
        row = next(row for row in self.ok(self.client.get("/api/governance/credentials"))["credentials"]
                   if row["kind"] == "team-token" and row["name"] == "ci")
        self.assertEqual((row["requests"], row["denied"], row["addresses"]), (4, 1, ["127.0.0.1"]))

    def test_activity_is_bounded(self):
        with patch.object(governance, "MAX_ACTIVITY", 3):
            governance.activity_values().clear()
            for index in range(6):
                governance.record_activity({"tokenId": f"t{index}", "name": "n"}, True, f"10.0.0.{index}", "agent", 200)
            self.assertEqual(len(governance.activity_values()), 3)
            self.assertIn("team-token:t5", governance.activity_values())

    def test_lockout_is_listed_and_released(self):
        with patch.object(main, "FAILED_AUTH_LIMIT", 2):
            for index in range(2):
                main.record_auth_failure("10.9.9.9", f"guess-{index}")
            main.record_auth_failure("10.9.9.8", "guess")
            rows = self.ok(self.client.get("/api/governance/credentials"))["lockouts"]
            self.assertEqual([(row["address"], row["locked"]) for row in rows], [("10.9.9.9", True), ("10.9.9.8", False)])
            self.ok(self.client.delete("/api/governance/lockouts", params={"address": "10.9.9.9"}))
            self.assertEqual(main.auth_retry_after("10.9.9.9"), 0)
            self.assertEqual(self.client.delete("/api/governance/lockouts", params={"address": "10.9.9.9"}).status_code, 404)


class LedgerTests(GovernanceCase):
    def fill(self, count, **fields):
        for index in range(count):
            audit_ledger.append({"time": now_iso(index), "action": "test.event", "actor": "ann", "target": f"t{index}",
                                 "outcome": "success", "teamId": TECH, "detail": "", **fields})

    def rewrite(self, change):
        lines = audit_ledger.ledger_file().read_text(encoding="utf-8").splitlines()
        audit_ledger.ledger_file().write_text("\n".join(change(lines)) + "\n", encoding="utf-8")

    def test_every_kind_of_tampering_is_found(self):
        self.fill(6)
        original = audit_ledger.ledger_file().read_bytes()
        self.assertTrue(audit_ledger.verify()["valid"])
        cases = {"edited": lambda rows: [row.replace('"ann"', '"bob"') if index == 2 else row for index, row in enumerate(rows)],
                 "removed": lambda rows: rows[:2] + rows[3:], "swapped": lambda rows: [rows[1], rows[0], *rows[2:]],
                 "truncated": lambda rows: rows[:-1], "garbage": lambda rows: [*rows, "{oops"], "emptied": lambda rows: []}
        for name, change in cases.items():
            with self.subTest(case=name):
                self.rewrite(change)
                self.assertFalse(audit_ledger.verify()["valid"])
                audit_ledger.ledger_file().write_bytes(original)
        self.assertTrue(audit_ledger.verify()["valid"])
        audit_ledger.ledger_file().unlink()
        self.assertFalse(audit_ledger.verify()["valid"])

    def test_compaction_keeps_a_verifiable_chain_and_bounded_archives(self):
        with patch.object(audit_ledger, "policy", return_value={"maxEntries": 5, "maxAgeDays": 400, "archiveSegments": 2}):
            for _ in range(4):
                self.fill(6)
                audit_ledger.compact()
                self.assertTrue(audit_ledger.verify()["valid"], audit_ledger.verify())
        self.assertEqual(len(list(audit_ledger.entries())), 5)
        self.assertEqual(len(list(audit_ledger.archive_dir().glob("*.gz"))), 2)

    def test_line_separators_in_audited_text_do_not_split_entries(self):
        self.fill(3, detail="a\u2028b\u0085c\nd")
        with patch.object(audit_ledger, "policy", return_value={"maxEntries": 1, "maxAgeDays": 400, "archiveSegments": 2}):
            audit_ledger.compact()
        self.assertTrue(audit_ledger.verify()["valid"])
        self.assertEqual(len(list(audit_ledger.entries())), 1)

    def test_a_damaged_oldest_line_does_not_break_the_policy_route(self):
        self.fill(6)
        self.rewrite(lambda rows: ["{damaged", *rows[1:]])
        # Fixed bug: compact() parses the first and last removed line without handling ValueError.
        with patch.object(audit_ledger, "policy", return_value={"maxEntries": 2, "maxAgeDays": 400, "archiveSegments": 2}):
            response = quiet_client().put("/api/production/audit-ledger/policy", json={"maxEntries": 1000, "maxAgeDays": 400})
        self.assertNotEqual(response.status_code, 500, response.text)

    def test_filters_and_pages(self):
        self.fill(5)
        self.fill(2, action="other.event", outcome="failure")
        get = lambda **query: self.ok(self.client.get("/api/production/audit-ledger", params=query))  # noqa: E731
        self.assertEqual(get(action="TEST.")["total"], 5)
        self.assertEqual(get(outcome="failure", action="other")["total"], 2)
        page = get(action="test.event", limit=2, offset=1)
        self.assertEqual([row["event"]["target"] for row in page["entries"]], ["t3", "t2"])
        self.assertEqual(get(action="test.event", limit=2, offset=99)["entries"], [])
        self.assertEqual(get(action="test.event", limit=0, offset=-4)["entries"][0]["event"]["target"], "t4")
        self.assertEqual(get(until="2001-01-01T00:00:00Z")["total"], 0)
        self.assertEqual(self.client.get("/api/production/audit-ledger", params={"since": "yesterday"}).status_code, 422)

    def test_csv_cells_cannot_start_a_formula(self):
        self.fill(1, detail="=HYPERLINK(1)", target=" +1")
        text = self.client.get("/api/production/audit-ledger/export", params={"format": "csv", "action": "test.event"}).text
        row = list(csv.DictReader(io.StringIO(text)))[0]
        self.assertEqual((row["detail"], row["target"]), ("'=HYPERLINK(1)", "' +1"))
        self.assertEqual(self.client.get("/api/production/audit-ledger/export", params={"format": "xml"}).status_code, 422)

    def test_only_the_technology_team_reads_the_ledger(self):
        manager, _ = self.team()
        for path in ("", "/verify", "/export", "/policy"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(f"/api/production/audit-ledger{path}", headers=manager).status_code, 403)


class RealmCase(unittest.TestCase):
    """Borrows the directory fixture without running the tests of RealmTests again."""
    setUp_base = base.AdministratorTests.setUp
    tearDown = base.AdministratorTests.tearDown
    setUp = directory_tests.RealmTests.setUp
    team = directory_tests.RealmTests.team
    deploy_for = directory_tests.RealmTests.deploy_for
    import_group = directory_tests.RealmTests.import_group
    login = directory_tests.RealmTests.login
    session_headers = directory_tests.RealmTests.session_headers

    def two_teams(self):
        first, second = self.team("a"), self.team("b")
        self.import_group("orders-devs", first["id"], ["Application Manager"])
        self.import_group("billing-devs", second["id"], ["Application Manager"])
        self.directory.add_user("maria", ["orders-devs", "billing-devs"])
        return self.session_headers("maria")


class RealmGovernanceTests(RealmCase):
    def test_sign_in_name_does_not_depend_on_the_typed_case(self):
        team = self.team("a")
        self.import_group("orders-devs", team["id"], ["Application Manager"])
        self.directory.add_user("alice", ["orders-devs"])
        identities = []
        for typed in ("alice", "ALICE", " Alice "):
            response = self.login(typed)
            self.assertEqual(response.status_code, 200, response.text)
            identities.append((response.json()["identity"]["principalId"], response.json()["identity"]["name"]))
        # Fixed bug: one directory person gets several identities, so four-eyes checks see two people.
        self.assertEqual(set(identities), {("ldap:corp:alice", "alice")})

    def test_a_mail_address_signs_in_as_the_same_person(self):
        realm = {"usernameAttribute": "sAMAccountName"}
        user = {"attributes": {"sAMAccountName": ["alice"]}}
        with patch.object(realms, "values", lambda entry, name: entry["attributes"].get(name, [])):
            self.assertEqual(realms.directory_name(realm, user, "alice@corp.test"), "alice")
            self.assertEqual(realms.directory_name({"usernameAttribute": "uid"}, user, "typed"), "typed")

    def test_records_made_with_another_spelling_still_name_the_same_person(self):
        now = {"principalId": "ldap:corp:alice", "name": "alice"}
        for stored, same in (({"principalId": "ldap:corp:ALICE", "name": "ALICE"}, True), (dict(now), True),
                             ({"principalId": "ldap:corp:bob", "name": "bob"}, False), ({"principalId": "ldap:other:alice", "name": "alice"}, False)):
            with self.subTest(stored=stored):
                self.assertEqual(promotions.same_person(now, stored), same)
        token = {"principalId": "payments-automation", "name": "ci"}  # tokens of a team share the id
        self.assertFalse(promotions.same_person(token, {**token, "name": "CI"}))

    def test_a_refused_group_import_does_not_leave_a_team_behind(self):
        response = self.client.post("/api/realms/corp/groups/import", json={
            "groups": [{"dn": directory_tests.group_dn("orders-devs")}], "roles": ["Owner"],
            "provisionTeam": {"id": "orphan", "name": "Orphan", "namespaceScopes": [{"dataPlaneId": "shared-host", "namespace": "team-a"}]}})
        self.assertEqual(response.status_code, 422)
        # Fixed bug: the team is created before the roles are checked; the corrected retry then answers 409.
        self.assertNotIn("orphan", [team["id"] for team in self.client.get("/api/teams").json()])

    def test_quota_list_shows_every_team_of_a_directory_user(self):
        headers = self.two_teams()
        teams = lambda extra: [row["teamId"] for row in self.client.get("/api/governance/quotas", headers={**headers, **extra}).json()]  # noqa: E731
        self.assertEqual(teams({"X-Mina-Team": "delivery-b"}), ["delivery-b"])
        # Fixed bug: reads span all of the user's teams (access.py), but this list uses only the active one.
        self.assertEqual(sorted(teams({})), ["delivery-a", "delivery-b"])

    def test_report_schedules_are_listed_for_every_team_of_a_directory_user(self):
        headers = self.two_teams()
        for team in ("delivery-a", "delivery-b"):
            created = self.client.post("/api/insight/report-schedules", headers={**headers, "X-Mina-Team": team}, json={"name": team})
            self.assertEqual(created.status_code, 200, created.text)
        # Fixed bug: _schedule_visible compares the active team only.
        self.assertEqual(sorted(row["name"] for row in self.client.get("/api/insight/report-schedules", headers=headers).json()),
                         ["delivery-a", "delivery-b"])

    def test_reports_of_every_own_team_are_listed_and_counted(self):
        headers = self.two_teams()
        reports = [{"id": team, "teamId": team, "technology": team == TECH, "generatedAt": now_iso()} for team in ("delivery-a", "delivery-b", "foreign", TECH)]
        with patch.object(insight_reports, "stored_reports", return_value=reports):
            for extra, expected in (({}, ["delivery-b", "delivery-a"]), ({"X-Mina-Team": "delivery-b"}, ["delivery-b"])):
                with self.subTest(extra=extra):
                    listed = self.client.get("/api/insight/reports", headers={**headers, **extra}).json()
                    self.assertEqual([row["id"] for row in listed], expected)
                    self.assertEqual(self.client.get("/api/insight/overview", headers={**headers, **extra}).json()["reports"], len(expected))

    def test_a_schedule_is_changed_only_from_its_own_active_team(self):
        headers = self.two_teams()
        path = "/api/insight/report-schedules"
        made = self.client.post(path, headers={**headers, "X-Mina-Team": "delivery-b"}, json={"name": "b"}).json()
        for method, suffix, body in (("PUT", "", {"name": "x"}), ("POST", "/run", None), ("DELETE", "", None)):
            with self.subTest(method=method):
                refused = self.client.request(method, f"{path}/{made['id']}{suffix}", headers={**headers, "X-Mina-Team": "delivery-a"}, json=body)
                self.assertEqual(refused.status_code, 404)
        self.assertEqual(self.client.put(f"{path}/{made['id']}", headers={**headers, "X-Mina-Team": "delivery-b"}, json={"name": "  "}).status_code, 422)
        self.assertEqual(self.client.delete(f"{path}/{made['id']}", headers={**headers, "X-Mina-Team": "delivery-b"}).status_code, 200)

    def test_api_consumers_are_listed_for_every_team_of_a_directory_user(self):
        headers = self.two_teams()
        for team in ("delivery-a", "delivery-b"):
            for kind, extra in (("consumers", {}), ("plans", {"ratePerMinute": 5})):
                created = self.client.post(f"/api/api-management/{kind}", headers={**headers, "X-Mina-Team": team}, json={"name": team, **extra})
                self.assertEqual(created.status_code, 200, created.text)
        for kind in ("consumers", "plans"):
            with self.subTest(kind=kind):
                # Fixed bug: list_consumers and list_plans use the active team only.
                self.assertEqual(sorted(row["name"] for row in self.client.get(f"/api/api-management/{kind}", headers=headers).json()),
                                 ["delivery-a", "delivery-b"])

    def test_group_search_reports_truncation_only_when_something_was_left_out(self):
        search = lambda limit: self.client.get("/api/realms/corp/groups", params={"limit": limit}).json()  # noqa: E731
        self.assertEqual((len(search(5)["groups"]), len(search(50)["groups"])), (5, 5))
        self.assertFalse(search(50)["truncated"])
        self.assertTrue(search(4)["truncated"])

    def test_disabling_a_realm_ends_its_sessions(self):
        headers = self.two_teams()
        payload = {"name": "Corporate AD", "serverUrls": ["ldaps://dc.example.test"], "bindDn": directory_tests.SERVICE_DN,
                   "userBaseDn": directory_tests.PEOPLE, "groupBaseDn": directory_tests.GROUPS, "enabled": False}
        self.assertEqual(self.client.put("/api/realms/corp", json=payload).status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", headers=headers).status_code, 401)
        self.assertEqual(self.login("maria").status_code, 401)
        self.assertEqual(self.client.put("/api/realms/corp", json={**payload, "enabled": True}).status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", headers=headers).status_code, 401)  # revoked, not paused
        self.assertEqual(self.login("maria").status_code, 200)  # the stored bind password was kept

    def test_a_new_bind_dn_needs_its_own_password(self):
        payload = {"name": "Corporate AD", "serverUrls": ["ldaps://dc.example.test"], "bindDn": "cn=other,dc=example,dc=test",
                   "userBaseDn": directory_tests.PEOPLE}
        self.assertEqual(self.client.put("/api/realms/corp", json=payload).status_code, 422)

    def test_realm_validation_table(self):
        good = {"name": "Second", "serverUrls": ["ldaps://dc2.example.test"], "userBaseDn": directory_tests.PEOPLE}
        for change in ({"serverUrls": ["http://dc"]}, {"serverUrls": []}, {"usernameAttribute": "uid)(x"}, {"userFilter": "uid={username}"},
                       {"groupFilter": "((cn=x)"}, {"caFile": "Z:/none.pem"}, {"timeoutSeconds": 0}, {"sessionHours": 999},
                       {"bindDn": "cn=a"}, {"type": "kerberos"}):
            with self.subTest(change=change):
                self.assertEqual(self.client.post("/api/realms", json={**good, **change}).status_code, 422)
        self.assertEqual(self.client.post("/api/realms", json={**good, "id": "corp"}).status_code, 409)

    def test_equal_dns_have_one_spelling(self):
        same = ("CN=Smith\\, Ann,OU=People", "cn=Smith\\2C Ann, ou=people", "cn = smith\\2c Ann,OU=PEOPLE")
        self.assertEqual(len({realms.normalize_dn(value) for value in same}), 1)
        self.assertNotEqual(realms.normalize_dn("cn=a,ou=b"), realms.normalize_dn("cn=a\\,ou=b"))
        self.assertEqual(realms.mapping_id("corp", same[0]), realms.mapping_id("corp", same[1]))

    def test_unavailable_directory_answers_503_without_details(self):
        def broken(realm, url, user, password):
            raise OSError("10.0.0.5 secret-host refused")
        with patch.object(realms, "CONNECTION_FACTORY", broken):
            response = self.login("alice")
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("secret-host", response.text)
            self.assertEqual(self.client.get("/api/realms/corp/groups").status_code, 503)
            self.assertFalse(self.client.post("/api/realms/corp/test").json()["ok"])


class AccessHelperTests(unittest.TestCase):
    IDENTITY = {"teamId": "a", "teamIds": ["a", "b"], "teamRoles": {"a": [access.MANAGER], "b": [access.VIEWER]}, "roles": [access.MANAGER]}

    def test_reads_span_teams_and_changes_use_the_active_team(self):
        self.assertEqual(access.caller_teams(self.IDENTITY, "GET"), {"a", "b"})
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            with self.subTest(method=method):
                self.assertEqual(access.caller_teams(self.IDENTITY, method), {"a"})

    def test_write_needs_the_manager_role_in_that_team(self):
        for team, action, allowed in (("a", "write", True), ("b", "write", False), ("b", "read", True), ("c", "read", False)):
            with self.subTest(team=team, action=action):
                self.assertEqual(access.can(self.IDENTITY, team, action), allowed)

    def test_switching_to_a_foreign_team_is_ignored(self):
        self.assertEqual(access.select_active_team(dict(self.IDENTITY), "technology-team")["teamId"], "a")
        self.assertEqual(access.select_active_team(dict(self.IDENTITY), "b")["roles"], [access.VIEWER])


class TimeHelperTests(unittest.TestCase):
    def test_parse_time_refuses_what_it_cannot_place(self):
        for value in (None, "", 5, "x", "2026-01-01T00:00:00", "0001-01-01T00:00:00+05:00", "9999-12-31T23:59:59-05:00"):
            with self.subTest(value=value):
                self.assertIsNone(pc.parse_time(value))
        self.assertEqual(pc.parse_time("2026-01-01T05:30:00+05:30"), pc.parse_time("2026-01-01T00:00:00Z"))

    def test_percentile_uses_the_nearest_rank(self):
        values = [float(value) for value in range(1, 21)]
        for fraction, expected in ((.5, 10), (.95, 19), (.99, 20), (0, 1), (1, 20)):
            with self.subTest(fraction=fraction):
                self.assertEqual(pc.percentile(values, fraction), expected)
                self.assertEqual(pc.rank(20, fraction), expected)
        self.assertIsNone(pc.percentile([], .5))

    def test_age_is_never_negative(self):
        self.assertEqual(pc.age_seconds((pc.utcnow() + timedelta(hours=1)).isoformat()), 0.0)
        self.assertEqual(json.loads(json.dumps(pc.bounded([1, 2, 3], 2))), [2, 3])


if __name__ == "__main__":
    unittest.main()
