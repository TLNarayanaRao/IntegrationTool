"""R19 Control Plane features: known errors, announcements and access reviews."""
import csv
import io
import unittest
from datetime import timedelta
from unittest.mock import patch

from administrator.app import access_reviews, announcements, failed_jobs, main, prod_common as pc, realms
from administrator.tests.test_r18_operations_desk import URL, DeskTestCase


def job(number, message, fault="JDBC"):
    return {"id": f"job-{number:04d}", "taskId": "main", "failedAt": pc.stamp(), "mode": "task",
            "fault": {"message": message, "faultType": fault}}


class KnownErrorTests(DeskTestCase):
    def setUp(self):
        super().setUp()
        self.item = self.app()
        failed_jobs.ingest(self.item, [job(n, f"Connection to 10.0.0.{n} refused for order '{n}A'") for n in range(5)]
                           + [job(9, "Customer is missing", "VALIDATION")])

    def entry(self, headers=None, **extra):
        return self.client.post(f"{URL}/known-errors", headers=headers, json={
            "title": "Database is down", "messageContains": "refused for order", "fix": "Restart the database", **extra})

    def failures(self, headers=None):
        return self.ok(self.client.get(f"{URL}/failures", headers=headers))

    def test_failures_with_one_cause_are_one_row_and_get_the_recorded_fix(self):
        before = self.failures()
        self.assertEqual((before["openJobs"], before["kinds"], before["explained"]), (6, 2, 0))
        self.assertEqual(before["groups"][0]["count"], 5)
        self.assertEqual(before["groups"][0]["message"], "Connection to … refused for order …")
        self.ok(self.entry())
        after = self.failures()
        self.assertEqual(after["explained"], 5)
        self.assertEqual(after["groups"][0]["known"]["fix"], "Restart the database")
        self.assertIsNone(after["groups"][1]["known"])
        shown = self.ok(self.client.get(f"/api/runtime-ops/failed-jobs/{self.item['id']}/job-0001"))
        self.assertEqual(shown["knownError"]["title"], "Database is down")

    def test_the_most_specific_entry_wins_and_wrong_fault_types_do_not_match(self):
        self.ok(self.entry())
        self.ok(self.entry(title="Only validation", faultType="VALIDATION"))
        self.ok(self.entry(title="Orders database", application=self.item["application"]))
        self.assertEqual(self.failures()["groups"][0]["known"]["title"], "Orders database")

    def test_team_entries_stay_in_the_team_and_viewers_cannot_write(self):
        team, viewer = self.team(), self.viewer()
        shared, own = self.ok(self.entry()), self.ok(self.entry(team, title="Team note"))
        self.assertTrue(shared["shared"])
        self.assertFalse(own["shared"])
        self.assertEqual({value["title"]: value["canEdit"] for value in self.ok(self.client.get(f"{URL}/known-errors", headers=team))},
                         {"Database is down": False, "Team note": True})
        self.assertEqual(self.entry(viewer).status_code, 403)
        self.assertEqual(self.client.delete(f"{URL}/known-errors/{shared['id']}", headers=team).status_code, 403)
        self.assertEqual(self.failures(team)["openJobs"], 0)
        # A team's entry must not be applied to another team's job.
        self.ok(self.client.delete(f"{URL}/known-errors/{shared['id']}"))
        self.assertEqual(self.failures()["explained"], 0)

    def act(self, group, action, headers=None, **extra):
        return self.client.post(f"{URL}/failures/{group['id']}/{action}", headers=headers, json={"reason": "Database is back", **extra})

    def test_all_jobs_of_one_kind_are_replayed_or_closed_together(self):
        team, viewer = self.team(), self.viewer()
        group, other = self.failures()["groups"]
        failed_jobs.ingest(self.item, [job(50, "Connection to 10.0.0.50 refused for order '50A'")])  # after the page was read
        self.assertEqual(self.act(group, "resolve", viewer).status_code, 403)
        self.assertEqual(self.act(group, "resolve", team).status_code, 404, "another team does not see these jobs")
        self.assertEqual(self.act(group, "restart").status_code, 422)
        self.assertEqual(self.act(group, "resolve", reason="").status_code, 422)
        done = self.ok(self.act(group, "resolve", seenUntil=group["lastAt"]))
        self.assertEqual((done["jobs"], done["done"], done["remaining"]), (5, 5, 0))
        left = self.failures()
        self.assertEqual(sorted(row["count"] for row in left["groups"]), [1, 1])
        self.assertEqual(self.act(group, "resolve", seenUntil=group["lastAt"]).status_code, 404)
        self.assertEqual({row["status"] for row in failed_jobs.jobs(self.item["id"]) if row["id"] == "job-0009"}, {"NEW"})
        # Jobs without a stored input cannot be replayed: they stay open and the reason is given.
        replayed = self.ok(self.act(other, "replay"))
        self.assertEqual((replayed["done"], replayed["remaining"]), (0, 1))
        self.assertIn("edited payload", replayed["skipped"][0]["reason"])

    def test_a_kind_marked_do_not_replay_is_refused(self):
        failed_jobs.ingest(self.item, [{**job(60, "Payment sent twice"), "input": {"n": 1}, "inputEncoding": "json"}])
        find = lambda: next(row for row in self.failures()["groups"] if row["message"] == "Payment sent twice")
        self.ok(self.entry(title="Payment", messageContains="payment sent twice", replay="never"))
        self.assertEqual(self.act(find(), "replay").status_code, 409)
        entry = find()["known"]
        self.ok(self.client.delete(f"{URL}/known-errors/{entry['id']}"))
        refused = self.act(find(), "replay")  # the sample package cannot run single jobs
        self.assertEqual((refused.status_code, "Python archive" in refused.text), (409, True))
        with patch("administrator.app.runtime_commands.enqueue", return_value={"id": "c1", "createdAt": pc.stamp()}) as queued:
            self.assertEqual(self.ok(self.act(find(), "replay"))["done"], 1)
        self.assertEqual(queued.call_args.args[2], {"n": 1})

    def test_input_is_checked_and_changes_are_audited(self):
        self.assertEqual(self.entry(messageContains="    x   ").status_code, 422)
        self.assertEqual(self.entry(link="javascript:alert(1)").status_code, 422)
        value = self.ok(self.entry())
        body = {"title": "New title", "messageContains": "refused", "fix": "Call the DBA"}
        self.assertEqual(self.ok(self.client.put(f"{URL}/known-errors/{value['id']}", json=body))["title"], "New title")
        found = self.ok(self.client.get(f"{URL}/search?q=Call the DBA"))["results"]
        self.assertEqual([row["kind"] for row in found], ["known-error"])
        self.ok(self.client.delete(f"{URL}/known-errors/{value['id']}"))
        actions = {row["action"] for row in main.read_json(main.AUDIT_FILE, [])}
        self.assertLessEqual({"known-error.create", "known-error.update", "known-error.delete"}, actions)


class AnnouncementTests(DeskTestCase):
    def create(self, **extra):
        return self.client.post(f"{URL}/announcements", json={"text": "Work on Saturday", **extra})

    def showing(self, headers=None):
        return [row["text"] for row in self.ok(self.client.get(f"{URL}/announcements/active", headers=headers))]

    def test_messages_reach_the_right_teams_at_the_right_time(self):
        self.remote_plane()
        team = self.team()
        self.ok(self.create())
        self.ok(self.create(text="Only delivery", teamIds=["delivery-a"], severity="critical"))
        self.ok(self.create(text="Only technology", teamIds=[main.TECHNOLOGY_TEAM_ID]))
        self.ok(self.create(text="Later", startsAt=pc.stamp(pc.utcnow() + timedelta(hours=2)), hours=1))
        self.assertEqual(self.showing(team), ["Only delivery", "Work on Saturday"])
        self.assertEqual(set(self.showing()), {"Only delivery", "Work on Saturday", "Only technology"})
        later = pc.utcnow() + timedelta(hours=2, minutes=30)
        with patch.object(announcements.pc, "utcnow", lambda: later):
            self.assertIn("Later", self.showing(team))
        later += timedelta(hours=30)
        with patch.object(announcements.pc, "utcnow", lambda: later):
            self.assertEqual(self.showing(team), [])

    def test_only_the_technology_team_writes_and_a_message_can_be_ended(self):
        self.remote_plane()
        team = self.team()
        value = self.ok(self.create())
        self.assertEqual(self.client.post(f"{URL}/announcements", headers=team, json={"text": "Hello"}).status_code, 403)
        self.assertEqual(self.client.get(f"{URL}/announcements", headers=team).status_code, 403)
        self.ok(self.client.post(f"{URL}/announcements/{value['id']}/end", json={}))
        self.assertEqual(self.showing(), [])
        self.assertEqual(self.client.post(f"{URL}/announcements/{value['id']}/end", json={}).status_code, 409)
        self.assertEqual(self.create(teamIds=["nobody"]).status_code, 422)
        self.assertEqual(self.create(startsAt="2020-01-01T00:00:00Z", hours=1).status_code, 422)


class AccessReviewTests(DeskTestCase):
    def start(self):
        return self.ok(self.client.post(f"{URL}/access-reviews", json={"name": "=Quarterly", "dueDays": 7}))

    def decide(self, review, item, decision, headers=None):
        return self.client.post(f"{URL}/access-reviews/{review['id']}/items/{item['id']}", headers=headers, json={"decision": decision, "note": "=note"})

    def test_a_review_removes_access_at_once_and_is_kept_unchanged(self):
        self.remote_plane()
        first, viewer = self.team(), self.viewer()
        with main.STATE_LOCK:
            realms.upsert_mapping("corp", "CN=Orders,DC=corp", "Orders", "delivery-a", ["Application Viewer"], "test")
        review = self.start()
        items = {item["name"].split(" (")[0]: item for item in review["items"]}
        self.assertEqual(set(items), {"First key", "Viewer", "Orders"})
        self.assertEqual(self.client.post(f"{URL}/access-reviews", json={"name": "Second"}).status_code, 409)
        self.assertEqual(self.client.post(f"{URL}/access-reviews/{review['id']}/complete", json={}).status_code, 409)
        self.ok(self.decide(review, items["First key"], "keep"))
        self.ok(self.decide(review, items["Viewer"], "remove"))
        self.ok(self.decide(review, items["Orders"], "remove"))
        self.ok(self.client.get("/api/deployments", headers=first))
        self.assertIn(self.client.get("/api/deployments", headers=viewer).status_code, (401, 403))
        self.assertEqual(realms.group_mappings(), [])
        self.assertEqual(self.decide(review, items["Viewer"], "keep").status_code, 409)
        done = self.ok(self.client.post(f"{URL}/access-reviews/{review['id']}/complete", json={}))
        self.assertEqual((done["kept"], done["removed"], done["waiting"]), (1, 2, 0))
        self.assertEqual(self.decide(review, items["First key"], "remove").status_code, 409)
        rows = list(csv.reader(io.StringIO(self.client.get(f"{URL}/access-reviews/{review['id']}/export").text.lstrip("\ufeff"))))
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(row[0] == "'=Quarterly" and row[-1] == "'=note" for row in rows[1:]))

    def test_access_removed_elsewhere_is_recorded_and_overdue_is_shown(self):
        self.remote_plane()
        self.team()
        review = self.start()
        item = review["items"][0]
        self.ok(self.client.post("/api/governance/credentials/revoke", json={"credentialId": item["id"]}))
        self.assertEqual(self.ok(self.decide(review, item, "remove"))["items"][0]["result"], "Already removed")
        later = pc.utcnow() + timedelta(days=8)
        with patch.object(access_reviews.pc, "utcnow", lambda: later):
            self.assertTrue(self.ok(self.client.get(f"{URL}/access-reviews"))["reviews"][0]["overdue"])

    def test_reviewers_cannot_remove_the_group_they_signed_in_with(self):
        technology = main.TECHNOLOGY_TEAM_ID
        item = {"id": "directory-group:g1", "kind": "directory-group", "teamId": technology}
        with patch.object(realms, "sessions", return_value=[{"id": "s1", "groupDns": ["cn=admins,dc=corp"]}]), \
                patch.object(realms, "group_mappings", return_value=[{"id": "g1", "groupDn": "CN=Admins,DC=corp"}]):
            self.assertTrue(access_reviews._own_access({"sessionId": "s1"}, item))
            self.assertFalse(access_reviews._own_access({"sessionId": "other"}, item))

    def test_delivery_teams_have_no_access_to_reviews(self):
        self.remote_plane()
        team = self.team()
        review = self.start()
        for method, path, body in (("GET", "", None), ("POST", "", {"name": "Mine"}), ("GET", f"/{review['id']}", None),
                                   ("GET", f"/{review['id']}/export", None), ("POST", f"/{review['id']}/complete", {})):
            self.assertEqual(self.client.request(method, f"{URL}/access-reviews{path}", headers=team, json=body).status_code, 403, path)
        self.assertEqual(self.decide(review, review["items"][0], "remove", team).status_code, 403)


if __name__ == "__main__":
    unittest.main()
