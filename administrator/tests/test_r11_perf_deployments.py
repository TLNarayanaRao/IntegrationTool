"""Round 11 performance guard: GET /api/deployments at scale.

At 3,000 deployments the listing took ~310 ms: the state file was parsed twice
(reconcile, then inventory) and FastAPI's recursive jsonable_encoder walked
3 MB of plain JSON. It now takes ~70 ms. These tests count work instead of
timing it, and check that the response bytes are unchanged."""
import copy
import json
from unittest.mock import patch

from fastapi import routing
from fastapi.encoders import jsonable_encoder

from administrator.app import main
from administrator.tests.test_production_runtime import ProductionTestCase


class DeploymentListingTests(ProductionTestCase):
    def seed(self, count=200):
        self.remote_plane()
        self.upload()
        self.deploy()
        base = main.read_json(main.DEPLOYMENTS_FILE, [])[0]
        values = []
        for index in range(count):
            clone = copy.deepcopy(base)
            clone.update(id=f"dep-{index:04d}", application=f"app-{index}", state="STOPPED" if index % 3 == 1 else base["state"])
            values.append(clone)
        main.write_json(main.DEPLOYMENTS_FILE, values)
        return values

    def test_listing_parses_the_state_file_once_and_skips_the_generic_encoder(self):
        self.seed()
        original = main.read_json_file
        reads = []

        def counting(path, default):
            if path == main.DEPLOYMENTS_FILE:
                reads.append(path)
            return original(path, default)

        with patch.object(main, "read_json_file", side_effect=counting), \
                patch.object(routing, "serialize_response", wraps=routing.serialize_response) as serialize:
            response = self.client.get("/api/deployments")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()), 200)
        self.assertEqual(len(reads), 1)
        self.assertEqual(serialize.call_count, 0)

    def test_response_bytes_match_the_default_fastapi_encoding(self):
        self.seed(30)
        with patch.object(main, "now", return_value="2026-12-19T00:00:00.000000+00:00"):
            body = self.client.get("/api/deployments").content
            expected = [{**item, "health": main.deployment_health(item), "labels": []} for item in main.deployment_inventory()]
        default = json.dumps(jsonable_encoder(expected), ensure_ascii=False, allow_nan=False,
                             indent=None, separators=(",", ":")).encode("utf-8")
        self.assertEqual(body, default)

    def test_health_overview_and_agent_poll_skip_the_generic_encoder_with_identical_bytes(self):
        self.seed(20)
        with patch.object(main, "now", return_value="2026-12-19T00:00:00.000000+00:00"), \
                patch.object(routing, "serialize_response", wraps=routing.serialize_response) as serialize:
            health = self.client.get("/api/deployment-health")
            agent = self.client.get("/api/data-planes/remote/agent/deployments", headers=self.agent)
            self.assertEqual((health.status_code, agent.status_code), (200, 200), agent.text)
            self.assertEqual(serialize.call_count, 0)
            expected_agent = main.agent_deployment_record("remote")
        self.assertEqual(len(health.json()["deployments"]), 20)
        self.assertEqual(agent.content, json.dumps(jsonable_encoder(expected_agent), ensure_ascii=False, allow_nan=False,
                                                   indent=None, separators=(",", ":")).encode("utf-8"))
        self.assertEqual(len(agent.json()), 20)

    def test_payloads_json_cannot_encode_keep_the_framework_path(self):
        from datetime import datetime, timezone
        stamp = {"at": datetime(2026, 1, 1, tzinfo=timezone.utc)}
        self.assertIs(main.plain_json(stamp), stamp)
        nan = [float("nan")]
        self.assertIs(main.plain_json(nan), nan)

    def test_alert_listing_checks_health_only_for_unhealthy_application_rules(self):
        self.seed(20)
        with patch.object(main, "deployment_health", wraps=main.deployment_health) as health:
            self.assertEqual(self.client.get("/api/alerts").json(), [])
        self.assertEqual(health.call_count, 0)
        self.ok(self.client.post("/api/alerts", json={"type": "unhealthy-application", "threshold": 1, "name": "apps"}))
        with patch.object(main, "deployment_health", wraps=main.deployment_health) as health:
            alerts = self.client.get("/api/alerts").json()
        self.assertEqual(health.call_count, 20)
        self.assertEqual(alerts[0]["state"], "OK")

    def test_inventory_still_backfills_missing_team_ids(self):
        values = self.seed(3)
        values[0].pop("teamId", None)
        main.write_json(main.DEPLOYMENTS_FILE, values)
        listed = self.client.get("/api/deployments").json()
        self.assertTrue(all(item["teamId"] == main.TECHNOLOGY_TEAM_ID for item in listed))
        self.assertTrue(all(item.get("teamId") for item in main.read_json(main.DEPLOYMENTS_FILE, [])))
