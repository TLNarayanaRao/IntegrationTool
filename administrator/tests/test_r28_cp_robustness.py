"""Round 28: one odd message must not take a page away from everybody, and parallel work must not lose anything."""
import threading
import unittest

from fastapi.testclient import TestClient

from administrator.app import main
from administrator.tests.test_r28_cp_permissions import PermissionCase

HALF = '"\\ud83d cut in the middle"'  # half an emoji: valid in JSON, impossible in UTF-8
JSON = {"content-type": "application/json"}


class HalfEmojiTests(PermissionCase):
    def report_half(self):
        generation = self.stored(self.item["id"])["runtimeGeneration"]
        return self.client.post(f"/api/data-planes/remote/agent/deployments/{self.item['id']}/report", headers={**self.agent, **JSON}, content=(
            '{"state":"FAILED","runtimeGeneration":"%s","message":%s,"instances":[],"health":{"status":"UNHEALTHY","message":%s}}'
            % (generation, HALF, HALF)))

    def test_every_page_still_answers_after_an_application_reported_half_an_emoji(self):
        self.assertEqual(self.report_half().status_code, 200)
        self.client.post("/api/access/principals", headers=JSON, content='{"name":%s}' % HALF)
        self.client.post("/api/alerts", headers=JSON, content='{"name":%s,"type":"failed-deployment"}' % HALF)
        broken = []
        for method, path, operation in self.routes():
            if method == "GET" and "/agent/" not in path:
                try:
                    status = self.call(method, path, operation, {}).status_code
                except UnicodeError:
                    status = 500
                if status >= 500:
                    broken.append(path)
        self.assertEqual(broken, [])
        shown = next(item for item in self.ok(self.client.get("/api/deployments")) if item["id"] == self.item["id"])
        self.assertIn("cut in the middle", str(shown))

    def test_an_action_on_a_name_with_half_an_emoji_is_in_the_audit_ledger(self):
        created = self.client.post("/api/access/principals", headers=JSON, content='{"name":%s}' % HALF).json()
        ledger = self.ok(self.client.get("/api/production/audit-ledger", params={"action": "access.principal.create"}))
        self.assertIn(created["id"], str(ledger))
        verified = self.ok(self.client.get("/api/production/audit-ledger/verify"))
        self.assertTrue(verified.get("valid", verified.get("ok")), verified)

    def test_normal_text_is_sent_as_before(self):
        response = main.ConsoleJSON({"name": "Größe \U0001F339"})
        self.assertEqual(response.body, '{"name":"Größe \U0001F339"}'.encode())

    def test_a_deeply_nested_body_is_refused_and_not_an_error_of_the_server(self):
        deep = '{"a":' + "[" * 3000 + "]" * 3000 + "}"
        for path in ("/api/deployments", "/api/deployments/bulk", "/api/production/rollouts", "/api/governance/secrets/rotate"):
            self.assertEqual(self.client.post(path, headers=JSON, content=deep).status_code, 400, path)


class ParallelWorkTests(PermissionCase):
    def test_parallel_changes_from_several_operators_are_all_kept(self):
        failures = []

        def work(worker):
            client = TestClient(main.app, base_url="http://localhost", headers=dict(self.client.headers), client=("127.0.0.1", 50000 + worker))
            for index in range(6):
                name = f"w{worker}-{index}"
                for path, body in (("/api/api-management/consumers", {"name": name}),
                                   ("/api/operations/logbook", {"text": f"note {name}"}),
                                   ("/api/production/slos", {"name": name, "deploymentId": self.item["id"], "objectivePercent": 99})):
                    response = client.post(path, json=body)
                    if response.status_code != 200:
                        failures.append((path, response.status_code, response.text[:100]))
                if client.get("/api/deployments").status_code != 200:
                    failures.append("list")
        threads = [threading.Thread(target=work, args=(number,)) for number in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual(failures, [])
        names = {f"w{worker}-{index}" for worker in range(8) for index in range(6)}
        self.assertLessEqual(names, {row["name"] for row in self.ok(self.client.get("/api/api-management/consumers"))})
        self.assertLessEqual(names, {row["name"] for row in self.ok(self.client.get("/api/production/slos"))})
        verified = self.ok(self.client.get("/api/production/audit-ledger/verify"))
        self.assertTrue(verified.get("valid", verified.get("ok")), verified)


if __name__ == "__main__":
    unittest.main()
