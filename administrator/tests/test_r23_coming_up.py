"""R23 Control Plane: freezes, changes, expiry dates and handovers in one list, and as a calendar file."""
from datetime import timedelta

from administrator.app import change_requests, coming_up, prod_common as pc
from administrator.tests import test_r18_operations_desk as r18

URL = "/api/operations"


class ComingUpTests(r18.DeskTestCase):
    def at(self, **offset):
        return (pc.utcnow() + timedelta(**offset)).isoformat()

    def rows(self, headers=None, days=14):
        body = self.ok(self.client.get(f"{URL}/upcoming", params={"days": days}, headers=headers or {}))
        self.assertEqual(body["total"], len(body["items"]))
        return body["items"]

    def freeze(self, start, end, **extra):
        return self.ok(self.client.post("/api/change-control/freeze-calendar", json={
            "name": "Peak; season, 1", "kind": "dates", "startsAt": start, "endsAt": end, **extra}))

    def change(self, item, scheduled, **extra):
        body = {"id": pc.new_id(), "title": "Update orders", "status": "APPROVED", "teamId": item.get("teamId"), "scheduledFor": scheduled,
                "plan": [{"deploymentId": item["id"], "application": "orders", "environment": item["environment"]}], "actions": [{}], **extra}
        pc.save(change_requests.REQUESTS_FILE, [*change_requests.requests(), body])
        return body

    def test_everything_planned_is_listed_in_order(self):
        item = self.app()
        self.freeze(self.at(days=2), self.at(days=3), environments=[item["environment"]])
        self.window(startsAt=self.at(hours=-1), endsAt=self.at(hours=2))
        self.change(item, self.at(days=1))
        self.ok(self.client.post("/api/production/expiry", json={"name": "Partner certificate", "kind": "certificate", "expiresAt": self.at(days=5)}))
        self.ok(self.client.post("/api/production/expiry", json={"name": "Old", "kind": "certificate", "expiresAt": self.at(days=-2)}))
        self.ok(self.client.post("/api/production/expiry", json={"name": "Later", "kind": "certificate", "expiresAt": self.at(days=60)}))
        rows = self.rows()
        self.assertEqual([row["kind"] for row in rows], ["expiry", "maintenance", "change", "freeze", "expiry"])
        self.assertEqual([(row["overdue"], row["active"]) for row in rows[:3]], [(True, False), (False, True), (False, False)])
        self.assertEqual(rows[2]["warning"], "")
        self.assertIn("Later", [row["title"] for row in self.rows(days=90)])
        self.assertEqual(self.ok(self.client.get(f"{URL}/upcoming", params={"days": 10 ** 9}))["days"], 90)

    def test_a_change_that_a_freeze_will_stop_says_so(self):
        item = self.app()
        self.freeze(self.at(days=2), self.at(days=4), environments=[item["environment"]])
        self.change(item, self.at(days=3), title="waits")
        self.change(item, self.at(days=3), title="expires", notAfter=self.at(days=3, hours=2))
        self.change(item, self.at(days=5), title="fine", notAfter=self.at(days=6))
        self.change(item, self.at(days=5), title="open", status="PENDING_APPROVAL")
        self.change(item, self.at(days=5), title="done", status="COMPLETED")
        warnings = {row["title"]: row["warning"] for row in self.rows() if row["kind"] == "change"}
        self.assertEqual(set(warnings), {"waits", "expires", "fine", "open"})
        self.assertIn("waits until the freeze ends", warnings["waits"])
        self.assertIn("will expire", warnings["expires"])
        self.assertEqual(warnings["fine"], "")
        self.assertIn("Not approved", warnings["open"])

    def test_on_call_handovers_are_listed_once_per_change_of_person(self):
        def schedule(name, *members):
            self.ok(self.client.post("/api/reliability/oncall/schedules", json={
                "name": name, "startsAt": self.at(hours=-1), "shiftHours": 24, "members": [{"name": value} for value in members]}))
        schedule("Primary", "Ann", "Bo")
        schedule("Alone", "Cy")
        rows = [row for row in self.rows(days=3) if row["kind"] == "oncall"]
        self.assertEqual([row["title"] for row in rows], ["Bo takes over from Ann", "Ann takes over from Bo", "Bo takes over from Ann"])

    def test_a_team_sees_only_what_concerns_it(self):
        item = self.app()
        team = self.team()
        self.change(item, self.at(days=1), title="other team")
        self.change({**item, "teamId": "delivery-a"}, self.at(days=1), title="own")
        self.window(startsAt=self.at(days=1), endsAt=self.at(days=2), deploymentIds=[item["id"]])
        self.freeze(self.at(days=2), self.at(days=3))
        self.ok(self.client.post("/api/production/expiry", json={"name": "Partner certificate", "kind": "certificate", "expiresAt": self.at(days=5)}))
        self.assertEqual([(row["kind"], row["title"]) for row in self.rows(team)], [("change", "own"), ("freeze", "Peak; season, 1")])
        def areas(**sections):
            self.ok(self.client.put("/api/teams/delivery-a", json={
                "name": "Delivery A", "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "team-a"}], "sections": sections}))
        areas(changeControl="none")
        self.assertEqual(self.rows(team), [])
        areas(operationsDesk="none")
        self.assertEqual(self.client.get(f"{URL}/upcoming", headers=team).status_code, 403)
        self.assertEqual(self.client.get(f"{URL}/upcoming.ics", headers=team).status_code, 403)

    def test_the_calendar_file_follows_the_standard(self):
        self.app()
        self.freeze(self.at(days=2), self.at(days=3), reason="Line one\nBEGIN:VEVENT " + "\u00e9" * 120)
        self.ok(self.client.post("/api/production/expiry", json={"name": "Old", "kind": "certificate", "expiresAt": self.at(days=-2)}))
        response = self.client.get(f"{URL}/upcoming.ics")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/calendar", response.headers["content-type"])
        lines = response.content.decode("utf-8").split("\r\n")
        self.assertTrue(all(len(line.encode()) <= 75 and "\n" not in line for line in lines))
        text = "\r\n".join(lines).replace("\r\n ", "")
        self.assertEqual(text.count("\r\nBEGIN:VEVENT"), 1, "text from a field cannot start an event")
        self.assertIn("SUMMARY:Change freeze: Peak\\; season\\, 1", text)
        self.assertRegex(text, r"DTSTART:\d{8}T\d{6}Z\r\nDTEND:\d{8}T\d{6}Z")
        self.assertNotIn("Old", text)

    def test_a_long_word_without_an_end_is_folded(self):
        self.assertTrue(all(len(part.encode()) <= 75 for part in coming_up._fold("X:" + "\U0001f600" * 100).split("\r\n")))
