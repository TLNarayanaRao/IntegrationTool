"""On-call schedules, escalation policies and runbooks need a name that is more than spaces."""
import unittest

from administrator.tests import test_administrator as base


class BlankNameTests(unittest.TestCase):
    setUp = base.AdministratorTests.setUp
    tearDown = base.AdministratorTests.tearDown

    SCHEDULE = {"startsAt": "2026-01-01T00:00:00Z", "shiftHours": 24, "members": [{"name": "First"}]}

    def path(self, ending):
        """The served path, whatever prefix the router is mounted under."""
        found = {route for route in self.client.get("/openapi.json").json()["paths"] if route.endswith(ending)}
        self.assertEqual(len(found), 1, found)
        return found.pop()

    def check(self, path, body):
        for blank in ("   ", "\t\n "):
            with self.subTest(name=blank):
                refused = self.client.post(path, json={**body, "name": blank})
                self.assertEqual(refused.status_code, 422, refused.text)
        created = self.client.post(path, json={**body, "name": "  Orders  "})
        self.assertLess(created.status_code, 300, created.text)
        self.assertEqual(created.json()["name"], "Orders")
        own = f"{path}/{created.json()['id']}"
        refused = self.client.put(own, json={**body, "name": "    "})
        self.assertEqual(refused.status_code, 422, refused.text)
        self.assertLess(self.client.put(own, json={**body, "name": "Renamed"}).status_code, 300)
        return created.json()

    def test_schedules_and_policies(self):
        schedule = self.check(self.path("/oncall/schedules"), self.SCHEDULE)
        self.check(self.path("/oncall/policies"),
                   {"levels": [{"afterMinutes": 0, "targets": [{"type": "schedule", "id": schedule["id"]}]}]})

    def test_runbooks(self):
        self.check(self.path("/runbooks"), {"steps": ["Look at the log"]})


if __name__ == "__main__":
    unittest.main()
