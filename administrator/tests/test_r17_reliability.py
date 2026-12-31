"""R17 Control Plane features: health scorecards, dependency map and change impact,
on-call schedules with escalation, and status pages with shared read-only links.

State lives in a temporary directory; agents are simulated with HTTP calls to the
test client and notifications go to a stub HTTP server on 127.0.0.1 only.
"""
import io
import json
import threading
import time
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient

from administrator.app import (governance, impact_analysis, insight_topology, main, oncall, production, prod_common as pc,
                               reliability, scorecards, status_pages)
from administrator.tests import test_production_runtime as base

DB_URL = "postgresql://db.internal.test:5432/orders"


def app_package(artifact, version="1.0.0", url=DB_URL, extra_url=None):
    manifest = {"format": "mina-deployment", "formatVersion": 1, "artifact": artifact, "version": version,
                "applicationName": artifact.title(), "applicationId": artifact, "target": "on-prem",
                "environments": ["dev", "production"], "secretKeysByEnvironment": {"dev": [], "production": []},
                "starterTaskIds": ["main"], "includedTaskIds": ["main"]}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("application/project.json", json.dumps({"id": artifact, "properties": {"dev": [], "production": []}}))
        archive.writestr("application/tasks/main.json", json.dumps({"id": "main", "name": "Main", "kind": "starter", "activities": []}))
        archive.writestr("application/resources/database/shared-db.json",
                         json.dumps({"id": "shared-db", "type": "database", "name": "Orders DB", "config": {"url": url, "password": "never-shown"}}))
        if extra_url:
            archive.writestr("application/resources/http/partner.json",
                             json.dumps({"id": "partner", "type": "http", "name": "Partner API", "config": {"baseUrl": extra_url}}))
        archive.writestr("environments/dev.json", json.dumps([]))
        archive.writestr("environments/production.json", json.dumps([]))
    return output.getvalue()


class ReliabilityTestCase(unittest.TestCase):
    setUp_base = base.ProductionTestCase.setUp
    tearDown_base = base.ProductionTestCase.tearDown
    ok = base.ProductionTestCase.ok
    stored = base.ProductionTestCase.stored
    run_ticks = base.ProductionTestCase.run_ticks

    def setUp(self):
        self.setUp_base()
        insight_topology.clear_cache()
        status_pages._PUBLIC_CACHE.clear()
        for module, values in ((oncall._STATE, {"ran": 0.0}), (scorecards._STATE, {"recorded": 0.0}), (status_pages._STATE, {"sampled": 0.0}),
                               (status_pages.SETTINGS, {"public": True})):
            patcher = patch.dict(module, values)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.http = None

    def tearDown(self):
        self.tearDown_base()
        if self.http is not None:
            self.http.close()

    def plane(self, plane_id="remote", namespaces=("orders", "team-a")):
        body = self.ok(self.client.post("/api/data-planes", json={"id": plane_id, "name": plane_id, "type": "agent",
                                                                  "namespaces": list(namespaces), "provisionRuntime": True}))
        self.agent = {"X-Control-Plane-Key": body["agentKey"]}
        self.ok(self.client.post(f"/api/data-planes/{plane_id}/heartbeat", headers=self.agent, json={}))

    def team(self):
        response = self.client.post("/api/teams", json={"id": "delivery-a", "name": "Delivery A",
                                                        "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "team-a"}],
                                                        "initialAccessKey": {"name": "First key"}})
        self.assertEqual(response.status_code, 200, response.text)
        return {"X-Control-Plane-Key": response.json()["initialAccessKey"]["token"]}

    def upload(self, artifact, headers=None, **options):
        response = self.client.post("/api/packages", headers=headers or {},
                                    files={"file": (f"{artifact}.mpkg", app_package(artifact, **options), "application/zip")})
        self.assertIn(response.status_code, (200, 409), response.text)

    def deploy(self, artifact, environment="dev", namespace="orders", headers=None, health="HEALTHY"):
        item = self.ok(self.client.post("/api/deployments", headers=headers or {}, json={
            "packageId": f"{artifact}:1.0.0", "environment": environment, "dataPlaneId": "remote", "namespace": namespace, "secrets": {}}))
        self.ok(self.client.post(f"/api/deployments/{item['id']}/start", headers=headers or {}))
        self.report(item["id"], health)
        return item

    def report(self, deployment_id, status):
        generation = self.stored(deployment_id)["runtimeGeneration"]
        self.ok(self.client.post(f"/api/data-planes/remote/agent/deployments/{deployment_id}/report", headers=self.agent, json={
            "state": "RUNNING", "runtimeGeneration": generation, "instances": [{"id": f"{deployment_id[:8]}-1", "state": "RUNNING"}],
            "health": {"status": status, "message": f"agent says {status}"}}))

    def incident(self, deployment_id, severity="critical", minutes=20, rule="Errors"):
        started = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        value = {"id": pc.new_id(), "ruleId": "rule-1", "ruleName": rule, "metric": "error-rate", "severity": severity,
                 "targetId": deployment_id, "targetName": "orders", "scope": {"deploymentId": deployment_id, "dataPlaneId": "remote"},
                 "status": "FIRING", "startedAt": pc.stamp(started), "firingSince": started.isoformat(), "lastValue": 50, "threshold": 5,
                 "operator": ">="}
        incidents = pc.load("alert-incidents.json", [])
        pc.save("alert-incidents.json", incidents + [value])
        return value

    def endpoint_id(self, url=DB_URL):
        found = insight_topology._from_url(url, "database")[0]
        return insight_topology.endpoint_id(insight_topology.endpoint_key(found))


class ScorecardTests(ReliabilityTestCase):
    def test_score_drops_with_health_alerts_and_expiry_and_history_is_recorded(self):
        self.plane()
        self.upload("orders")
        item = self.deploy("orders")
        card = self.ok(self.client.get(f"/api/reliability/scorecards/{item['id']}"))
        self.assertEqual((card["score"], card["grade"], card["factors"]), (100, "A", []))
        self.report(item["id"], "UNHEALTHY")
        self.incident(item["id"], "critical")
        pc.save("expiry-items.json", [{"id": "c1", "name": "Orders TLS", "kind": "certificate", "deploymentId": item["id"],
                                       "expiresAt": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()}])
        pc.save(insight_topology.CHECKS_FILE, {self.endpoint_id(): {"last": {"status": "DOWN", "checkedAt": "x"}}})
        card = self.ok(self.client.get(f"/api/reliability/scorecards/{item['id']}"))
        areas = {factor["area"]: factor for factor in card["factors"]}
        self.assertEqual(set(areas), {"runtime", "alerts", "expiry", "endpoints"})
        self.assertEqual(card["score"], 100 - 35 - 20 - 20 - 15)
        self.assertEqual(card["grade"], "F")
        self.assertIn("db.internal.test", areas["endpoints"]["detail"])
        self.assertNotIn("never-shown", json.dumps(card))
        listing = self.ok(self.client.get("/api/reliability/scorecards?environment=dev"))
        self.assertEqual(listing["summary"]["needsAttention"], 1)
        self.assertEqual(listing["summary"]["grades"]["F"], 1)
        self.assertEqual(self.ok(self.client.get("/api/reliability/scorecards?grade=a"))["scorecards"], [])
        self.assertEqual(scorecards.record(), 1)
        self.assertEqual(scorecards.record(), 1)
        history = self.ok(self.client.get(f"/api/reliability/scorecards/{item['id']}"))["history"]
        self.assertEqual(len(history), 1)
        self.assertEqual((history[0]["min"], history[0]["samples"]), (10, 2))

    def test_stopped_deployments_are_not_scored_and_teams_see_their_own(self):
        self.plane()
        self.upload("orders")
        item = self.deploy("orders")
        self.ok(self.client.post(f"/api/deployments/{item['id']}/stop"))
        card = self.ok(self.client.get(f"/api/reliability/scorecards/{item['id']}"))
        self.assertIsNone(card["score"])
        self.assertEqual(card["grade"], "N/A")
        headers = self.team()
        self.assertEqual(self.client.get(f"/api/reliability/scorecards/{item['id']}", headers=headers).status_code, 404)
        self.assertEqual(self.ok(self.client.get("/api/reliability/scorecards", headers=headers))["scorecards"], [])

    def test_hooks_run_on_the_production_tick_and_are_throttled(self):
        for hook in reliability.TICK_HOOKS:
            self.assertIn(hook, production.TICK_HOOKS)
        self.plane()
        self.upload("orders")
        self.deploy("orders")
        self.ok(self.client.post("/api/reliability/status-pages", json={"name": "Dev", "environment": "dev"}))
        threads = threading.active_count()
        self.run_ticks(3)
        self.assertTrue(pc.load(scorecards.HISTORY_FILE, {}))
        samples = pc.load(status_pages.UPTIME_FILE, {})
        first = next(iter(next(iter(samples.values())).values()))
        self.assertEqual(list(first.values())[0][0], 1, "sampling is throttled to once per interval")
        self.assertLessEqual(threading.active_count(), threads, "the hooks start no threads")


class ImpactTests(ReliabilityTestCase):
    def shared(self):
        self.plane()
        self.upload("orders", extra_url="https://partner.example.test/api")
        self.upload("billing")
        orders = self.deploy("orders")
        billing = self.deploy("billing")
        return orders, billing

    def test_dependency_map_lists_shared_endpoints(self):
        orders, billing = self.shared()
        data = self.ok(self.client.get("/api/reliability/dependencies"))
        self.assertEqual(data["shared"], 1)
        db = next(value for value in data["endpoints"] if value["host"] == "db.internal.test")
        self.assertEqual({value["id"] for value in db["usedBy"]}, {orders["id"], billing["id"]})
        self.assertEqual(db["sharedBy"], 2)
        only = self.ok(self.client.get("/api/reliability/dependencies?sharedOnly=true"))
        self.assertEqual([value["host"] for value in only["endpoints"]], ["db.internal.test"])
        self.assertNotIn("never-shown", json.dumps(data))

    def test_impact_of_stopping_a_deployment_and_of_an_endpoint_outage(self):
        orders, billing = self.shared()
        self.incident(orders["id"], "critical")
        result = self.ok(self.client.post("/api/reliability/impact", json={"deploymentId": orders["id"], "action": "stop"}))
        self.assertEqual(result["kind"], "deployment")
        db = next(value for value in result["sharedEndpoints"] if "db.internal.test" in value["key"])
        self.assertEqual([value["id"] for value in db["alsoUsedBy"]], [billing["id"]])
        self.assertEqual(result["neighbours"][0]["id"], billing["id"])
        self.assertEqual(len(result["firingAlerts"]), 1)
        self.assertIn(result["risk"], {"MEDIUM", "HIGH"})
        outage = self.ok(self.client.post("/api/reliability/impact", json={"endpointId": self.endpoint_id()}))
        self.assertEqual(outage["action"], "outage")
        self.assertEqual({value["id"] for value in outage["targets"]}, {orders["id"], billing["id"]})
        release = self.ok(self.client.post("/api/reliability/impact", json={"packageId": "billing:2.0.0", "environment": "dev"}))
        self.assertEqual([value["id"] for value in release["targets"]], [billing["id"]])
        empty = self.ok(self.client.post("/api/reliability/impact", json={"packageId": "new-app:1.0.0", "environment": "production"}))
        self.assertEqual((empty["targets"], empty["risk"]), ([], "MEDIUM"))
        plane = self.ok(self.client.post("/api/reliability/impact", json={"dataPlaneId": "remote"}))
        self.assertEqual(len(plane["targets"]), 2)
        self.assertEqual(self.client.post("/api/reliability/impact", json={}).status_code, 422)
        self.assertEqual(self.client.post("/api/reliability/impact", json={"deploymentId": "nope"}).status_code, 404)

    def test_delivery_teams_see_other_teams_only_as_counts(self):
        orders, _ = self.shared()
        headers = self.team()
        self.upload("payments", headers=headers)
        mine = self.deploy("payments", namespace="team-a", headers=headers)
        data = self.ok(self.client.get("/api/reliability/dependencies", headers=headers))
        self.assertEqual(len(data["endpoints"]), 1)
        self.assertEqual([value["id"] for value in data["endpoints"][0]["usedBy"]], [mine["id"]])
        self.assertEqual(data["endpoints"][0]["otherTeamDeployments"], 2)
        self.assertNotIn("partner.example.test", json.dumps(data))
        result = self.ok(self.client.post("/api/reliability/impact", headers=headers, json={"deploymentId": mine["id"]}))
        self.assertEqual(result["sharedEndpoints"][0]["alsoUsedBy"], [])
        self.assertEqual(result["sharedEndpoints"][0]["otherTeamDeployments"], 2)
        self.assertEqual(result["neighbours"], [])
        self.assertEqual(result["hiddenNeighbours"], 2)
        self.assertNotIn(orders["id"], json.dumps(result))
        self.assertEqual(self.client.post("/api/reliability/impact", headers=headers, json={"deploymentId": orders["id"]}).status_code, 404)
        self.assertEqual(self.client.post("/api/reliability/impact", headers=headers, json={"dataPlaneId": "remote"}).status_code, 403)
        self.assertEqual(self.client.post("/api/reliability/impact", headers=headers,
                                          json={"packageId": "orders:1.0.0", "environment": "dev", "teamId": "technology-team"}).status_code, 403)

    def test_service_account_scopes_treat_dry_runs_as_read(self):
        self.assertEqual(governance.classify("POST", "/api/reliability/impact", {}), (["read"], False))
        self.assertEqual(governance.classify("POST", "/api/reliability/oncall/route", {}), (["read"], False))
        self.assertEqual(governance.classify("POST", "/api/reliability/status-pages", {}), (["admin"], False))


class OnCallTests(ReliabilityTestCase):
    def channel(self, name):
        if self.http is None:
            self.http = base.StubHttp()
        return self.ok(self.client.post("/api/production/notification-channels", json={
            "name": name, "type": "webhook", "url": f"{self.http.url}/{name}", "events": ["rollout"], "minSeverity": "critical"}))

    def schedule(self, members, **extra):
        start = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        return self.ok(self.client.post("/api/reliability/oncall/schedules", json={
            "name": "Primary", "startsAt": start, "shiftHours": 24, "members": members, **extra}))

    def test_rotation_overrides_and_timeline(self):
        alice, bob = self.channel("alice"), self.channel("bob")
        schedule = self.schedule([{"name": "Alice", "channelId": alice["id"]}, {"name": "Bob", "channelId": bob["id"], "contact": "+1 555"}])
        self.assertEqual(schedule["onCallNow"]["name"], "Alice")
        tomorrow = datetime.now(timezone.utc) + timedelta(hours=24)
        self.assertEqual(oncall.on_call(schedule, tomorrow)["name"], "Bob")
        self.assertEqual(oncall.on_call(schedule, tomorrow + timedelta(hours=24))["name"], "Alice")
        now = datetime.now(timezone.utc)
        updated = self.ok(self.client.put(f"/api/reliability/oncall/schedules/{schedule['id']}", json={
            "name": "Primary", "startsAt": schedule["startsAt"], "shiftHours": 24, "members": schedule["members"],
            "overrides": [{"name": "Carol", "startsAt": (now - timedelta(minutes=5)).isoformat(), "endsAt": (now + timedelta(hours=2)).isoformat()}]}))
        self.assertEqual((updated["onCallNow"]["name"], updated["onCallNow"]["override"]), ("Carol", True))
        shifts = self.ok(self.client.get(f"/api/reliability/oncall/schedules/{schedule['id']}/timeline?days=3"))["shifts"]
        self.assertEqual([value["name"] for value in shifts[:3]], ["Carol", "Alice", "Bob"])
        bad = self.client.post("/api/reliability/oncall/schedules", json={"name": "x", "startsAt": "tomorrow", "members": [{"name": "A"}]})
        self.assertEqual(bad.status_code, 422)
        unknown = self.client.post("/api/reliability/oncall/schedules", json={"name": "x", "startsAt": now.isoformat(),
                                                                               "members": [{"name": "A", "channelId": "nope"}]})
        self.assertEqual(unknown.status_code, 422)

    def test_escalation_pages_levels_until_acknowledged(self):
        self.plane()
        self.upload("orders")
        item = self.deploy("orders")
        alice, manager = self.channel("alice"), self.channel("manager")
        schedule = self.schedule([{"name": "Alice", "channelId": alice["id"]}])
        policy = self.ok(self.client.post("/api/reliability/oncall/policies", json={
            "name": "Critical dev", "severities": ["critical"], "environments": ["dev"],
            "levels": [{"afterMinutes": 0, "targets": [{"type": "schedule", "id": schedule["id"]}]},
                       {"afterMinutes": 10, "targets": [{"type": "channel", "id": manager["id"]}]},
                       {"afterMinutes": 60, "targets": [{"type": "channel", "id": manager["id"]}]}]}))
        self.assertEqual(self.client.post("/api/reliability/oncall/policies", json={
            "name": "Bad", "levels": [{"afterMinutes": 10, "targets": [{"type": "channel", "id": manager["id"]}]},
                                      {"afterMinutes": 0, "targets": [{"type": "channel", "id": manager["id"]}]}]}).status_code, 422)
        self.incident(item["id"], "warning", minutes=30)  # not matched: severity
        incident = self.incident(item["id"], "critical", minutes=20)
        route = self.ok(self.client.post("/api/reliability/oncall/route", json={"severity": "critical", "environment": "dev"}))
        self.assertEqual(route["policy"]["id"], policy["id"])
        self.assertEqual(route["levels"][0]["targets"][0]["onCall"], "Alice")
        summary = self.ok(self.client.post("/api/reliability/oncall/escalate"))
        self.assertEqual(summary["pages"], 2)  # levels 1 and 2 are due; level 3 after 60 minutes
        main_notifications = base.notifications
        main_notifications.drain(10)
        paths = sorted(request["path"] for request in self.http.requests)
        self.assertEqual(paths, ["/alice", "/manager"], "pages bypass the channels' event and severity filters")
        body = json.loads(self.http.requests[0]["body"])
        self.assertIn("PAGE L", json.dumps(body))
        self.assertEqual(self.ok(self.client.post("/api/reliability/oncall/escalate"))["pages"], 0, "each level pages once")
        pages = self.ok(self.client.get(f"/api/reliability/oncall/pages?incidentId={incident['id']}"))
        self.assertEqual(sorted(value["level"] for value in pages), [1, 2])
        self.assertEqual(pages[-1]["targets"][0]["onCall"], "Alice")
        # Acknowledged incidents stop escalating even when the next level comes due.
        self.ok(self.client.post(f"/api/production/alert-incidents/{incident['id']}/acknowledge", json={"comment": "on it"}))
        stored = pc.load("alert-incidents.json", [])
        for value in stored:
            if value["id"] == incident["id"]:
                value["firingSince"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        pc.save("alert-incidents.json", stored)
        self.assertEqual(self.ok(self.client.post("/api/reliability/oncall/escalate"))["pages"], 0)
        self.assertEqual(pc.load(oncall.STATE_FILE, {})[incident["id"]]["stopped"], "acknowledged")
        overview = self.ok(self.client.get("/api/reliability/oncall"))
        self.assertEqual(overview["policies"][0]["levelsNow"][0]["targets"][0]["onCall"], "Alice")
        self.assertEqual(self.client.delete(f"/api/reliability/oncall/schedules/{schedule['id']}").status_code, 409)
        self.ok(self.client.delete(f"/api/reliability/oncall/policies/{policy['id']}"))
        self.ok(self.client.delete(f"/api/reliability/oncall/schedules/{schedule['id']}"))

    def test_maintenance_windows_suppress_pages_and_repeat_is_bounded(self):
        self.plane()
        self.upload("orders")
        item = self.deploy("orders")
        alice = self.channel("alice")
        schedule = self.schedule([{"name": "Alice", "channelId": alice["id"]}])
        self.ok(self.client.post("/api/reliability/oncall/policies", json={
            "name": "All", "repeatLastLevelMinutes": 1, "levels": [{"afterMinutes": 0, "targets": [{"type": "schedule", "id": schedule["id"]}]}]}))
        start = datetime.now(timezone.utc) - timedelta(minutes=1)
        window = self.ok(self.client.post("/api/production/maintenance-windows", json={
            "name": "Patch", "startsAt": start.isoformat(), "endsAt": (start + timedelta(hours=1)).isoformat(), "suppressAlerts": True}))
        self.incident(item["id"])
        self.ok(self.client.post("/api/reliability/oncall/escalate"))
        page = self.ok(self.client.get("/api/reliability/oncall/pages"))[0]
        self.assertTrue(page["suppressed"])
        self.assertEqual(page["deliveryIds"], [])
        self.ok(self.client.post(f"/api/production/maintenance-windows/{window['id']}/cancel"))
        # Nobody was told during the window: the first page is sent when it ends, then the repeats start.
        self.assertEqual(self.ok(self.client.post("/api/reliability/oncall/escalate"))["pages"], 1)
        first = self.ok(self.client.get("/api/reliability/oncall/pages"))[0]
        self.assertEqual((first["repeat"], len(first["deliveryIds"])), (0, 1))
        state = pc.load(oncall.STATE_FILE, {})
        for value in state.values():
            value["lastPagedAt"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        pc.save(oncall.STATE_FILE, state)
        self.assertEqual(self.ok(self.client.post("/api/reliability/oncall/escalate"))["pages"], 1)
        self.assertEqual(self.ok(self.client.get("/api/reliability/oncall/pages"))[0]["repeat"], 1)

    def test_manual_page_and_permissions(self):
        self.plane()
        alice = self.channel("alice")
        schedule = self.schedule([{"name": "Alice", "channelId": alice["id"]}])
        page = self.ok(self.client.post(f"/api/reliability/oncall/schedules/{schedule['id']}/page", json={"message": "Please check orders"}))
        self.assertEqual(len(page["deliveryIds"]), 1)
        base.notifications.drain(10)
        self.assertEqual(self.http.requests[-1]["path"], "/alice")
        self.assertIn("oncall.page", [event["action"] for event in main.read_json(main.AUDIT_FILE, [])])
        headers = self.team()
        self.assertEqual(self.client.post("/api/reliability/oncall/schedules", headers=headers, json={
            "name": "x", "startsAt": datetime.now(timezone.utc).isoformat(), "members": [{"name": "A"}]}).status_code, 403)
        visible = self.ok(self.client.get("/api/reliability/oncall", headers=headers))
        self.assertEqual([value["id"] for value in visible["schedules"]], [schedule["id"]], "Technology schedules are visible to teams")
        self.assertNotIn("policies", visible)
        self.assertEqual(self.client.post(f"/api/reliability/oncall/schedules/{schedule['id']}/page", headers=headers,
                                          json={"message": "x"}).status_code, 404)


class StatusPageTests(ReliabilityTestCase):
    def page(self, **extra):
        return self.ok(self.client.post("/api/reliability/status-pages", json={
            "name": "Orders platform", "environment": "dev",
            "components": [{"name": "Order intake", "applications": ["orders"]}, {"name": "Billing", "applications": ["billing"]}], **extra}))

    def test_component_status_follows_deployments_and_notices(self):
        self.plane()
        self.upload("orders")
        self.upload("billing")
        orders = self.deploy("orders")
        billing = self.deploy("billing")
        page = self.page()
        view = self.ok(self.client.get(f"/api/reliability/status-pages/{page['id']}"))
        self.assertEqual([value["status"] for value in view["components"]], ["operational", "operational"])
        self.report(orders["id"], "DEGRADED")
        self.report(billing["id"], "UNHEALTHY")
        view = self.ok(self.client.get(f"/api/reliability/status-pages/{page['id']}"))
        self.assertEqual([value["status"] for value in view["components"]], ["degraded", "major-outage"])
        self.assertEqual(view["status"], "major-outage")
        self.report(billing["id"], "HEALTHY")
        notice = self.ok(self.client.post(f"/api/reliability/status-pages/{page['id']}/notices", json={
            "title": "Slow orders", "impact": "major", "components": ["Order intake"], "message": "Investigating"}))
        view = self.ok(self.client.get(f"/api/reliability/status-pages/{page['id']}"))
        self.assertEqual(view["components"][0]["status"], "partial-outage")
        self.ok(self.client.post(f"/api/reliability/status-pages/{page['id']}/notices/{notice['id']}/updates",
                                 json={"status": "resolved", "message": "Fixed"}))
        self.report(orders["id"], "HEALTHY")
        view = self.ok(self.client.get(f"/api/reliability/status-pages/{page['id']}"))
        self.assertEqual(view["status"], "operational")
        self.assertEqual(self.client.post(f"/api/reliability/status-pages/{page['id']}/notices/{notice['id']}/updates",
                                          json={"status": "monitoring"}).status_code, 409)
        self.assertEqual(self.client.post(f"/api/reliability/status-pages/{page['id']}/notices", json={
            "title": "x", "components": ["Nope"]}).status_code, 422)
        self.ok(self.client.post(f"/api/deployments/{billing['id']}/stop"))
        start = datetime.now(timezone.utc) - timedelta(minutes=1)
        self.ok(self.client.post("/api/production/maintenance-windows", json={
            "name": "Billing upgrade", "startsAt": start.isoformat(), "endsAt": (start + timedelta(hours=1)).isoformat(), "deploymentIds": [billing["id"]]}))
        view = self.ok(self.client.get(f"/api/reliability/status-pages/{page['id']}"))
        self.assertEqual(view["components"][1]["status"], "maintenance")
        self.assertEqual(status_pages.sample(), 2)
        listed = self.ok(self.client.get("/api/reliability/status-pages"))
        self.assertEqual(listed[0]["publicLink"], False)
        self.assertNotIn("publicTokenHash", json.dumps(listed))

    def test_shared_link_shows_only_public_fields_and_can_be_revoked(self):
        self.plane()
        self.upload("orders")
        orders = self.deploy("orders")
        page = self.page(description="<script>alert(1)</script>")
        self.ok(self.client.post(f"/api/reliability/status-pages/{page['id']}/notices", json={
            "title": "<img src=x onerror=alert(1)>", "impact": "minor", "message": "<b>hi</b>"}))
        shared = self.client.post(f"/api/reliability/status-pages/{page['id']}/public-link")
        self.assertEqual(shared.status_code, 200, shared.text)
        self.assertEqual(shared.headers["Cache-Control"], "no-store")
        path = shared.json()["path"]
        token = path.rsplit("/", 1)[1]
        self.assertGreaterEqual(len(token), 30)
        self.assertNotIn(token, json.dumps(pc.load(status_pages.PAGES_FILE, [])), "only a hash is stored")
        anonymous = TestClient(main.app, base_url="http://localhost")
        html_page = anonymous.get(path)
        self.assertEqual(html_page.status_code, 200)
        self.assertIn("default-src 'none'", html_page.headers["Content-Security-Policy"])
        self.assertEqual(html_page.headers["Referrer-Policy"], "no-referrer")
        self.assertNotIn("<script>", html_page.text)
        self.assertNotIn("<img", html_page.text)
        self.assertIn("&lt;img", html_page.text)
        data = anonymous.get(path + "/json").json()
        text = json.dumps(data)
        for secret in (orders["id"], "remote", "technology-team", "deploymentIds", "db.internal.test"):
            self.assertNotIn(secret, text)
        self.assertEqual(data["components"][0]["name"], "Order intake")
        self.assertEqual(len(data["components"][0]["days"]), 90)
        self.assertEqual(anonymous.get("/status/not-a-real-token").status_code, 404)
        self.assertEqual(anonymous.get("/api/reliability/status-pages").status_code, 401)
        rotated = self.ok(self.client.post(f"/api/reliability/status-pages/{page['id']}/public-link"))
        self.assertTrue(rotated["rotated"])
        self.assertEqual(anonymous.get(path).status_code, 404, "rotation invalidates the old link")
        with patch.dict(status_pages.SETTINGS, {"public": False}):
            status_pages._PUBLIC_CACHE.clear()
            self.assertEqual(anonymous.get(rotated["path"]).status_code, 404)
            self.assertEqual(self.client.post(f"/api/reliability/status-pages/{page['id']}/public-link").status_code, 409)
        self.ok(self.client.delete(f"/api/reliability/status-pages/{page['id']}/public-link"))
        self.assertEqual(anonymous.get(rotated["path"]).status_code, 404)
        actions = [event["action"] for event in main.read_json(main.AUDIT_FILE, [])]
        self.assertIn("status-page.share", actions)
        self.assertIn("status-page.unshare", actions)
        self.assertNotIn(token, json.dumps(main.read_json(main.AUDIT_FILE, [])))

    def test_team_pages_are_scoped_and_automatic_components(self):
        self.plane()
        self.upload("orders")
        self.deploy("orders")
        headers = self.team()
        self.upload("payments", headers=headers)
        self.deploy("payments", namespace="team-a", headers=headers)
        own = self.ok(self.client.post("/api/reliability/status-pages", headers=headers, json={
            "name": "Payments", "environment": "dev", "teamId": "technology-team"}))
        self.assertEqual(own["teamId"], "delivery-a")
        view = self.ok(self.client.get(f"/api/reliability/status-pages/{own['id']}", headers=headers))
        self.assertEqual([value["name"] for value in view["components"]], ["Payments"], "only the team's applications")
        tech = self.page()
        self.assertEqual(self.client.get(f"/api/reliability/status-pages/{tech['id']}", headers=headers).status_code, 404)
        self.assertEqual(self.client.delete(f"/api/reliability/status-pages/{tech['id']}", headers=headers).status_code, 404)
        self.assertEqual([value["id"] for value in self.ok(self.client.get("/api/reliability/status-pages", headers=headers))], [own["id"]])
        everything = self.ok(self.client.post("/api/reliability/status-pages", json={"name": "All dev", "environment": "dev"}))
        names = [value["name"] for value in self.ok(self.client.get(f"/api/reliability/status-pages/{everything['id']}"))["components"]]
        self.assertEqual(names, ["Orders", "Payments"])
        overview = self.ok(self.client.get("/api/reliability/overview"))
        self.assertEqual(overview["statusPages"]["count"], 3)
        self.assertEqual(self.ok(self.client.get("/api/reliability/overview", headers=headers))["statusPages"]["count"], 1)

    def test_impact_lists_status_components(self):
        self.plane()
        self.upload("orders")
        orders = self.deploy("orders")
        page = self.page()
        result = self.ok(self.client.post("/api/reliability/impact", json={"deploymentId": orders["id"], "action": "undeploy"}))
        self.assertEqual(result["statusComponents"], [{"pageId": page["id"], "page": "Orders platform", "component": "Order intake",
                                                       "status": "operational"}])


if __name__ == "__main__":
    unittest.main()
