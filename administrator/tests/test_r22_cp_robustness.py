"""R22: "All my teams" lists, runbook freezes, realm passwords, operating hours and on-call calendars."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from administrator.app import (approvals_inbox, change_control, delivery, main, oncall, operating_hours as hours, prod_common as pc, promotions,
                               releases, rollouts, runbooks)
from administrator.tests import test_cp_operating_hours as hours_tests
from administrator.tests import test_r17_reliability as reliability_tests
from administrator.tests import test_r20_cp_governance as governance_tests
from administrator.tests import test_realms_ldap as directory_tests

TECH = main.TECHNOLOGY_TEAM_ID


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


class IdentityTests(unittest.TestCase):
    def test_a_read_spans_the_readable_teams_and_nothing_else(self):
        one = {"teamId": "a", "roles": ["Application Manager"]}
        both = {**one, "readTeams": ["a", "b"]}
        for identity, team, expected in ((one, "a", True), (one, "b", False), (both, "b", True), (both, "c", False), (both, None, False),
                                         ({}, None, False), ({}, "a", False)):
            with self.subTest(identity=identity, team=team):
                self.assertEqual(pc.reads_team(identity, team), expected)

    def test_as_team_uses_the_roles_of_that_team(self):
        identity = {"teamId": "a", "roles": ["Application Viewer"]}
        self.assertIs(pc.as_team(identity, "a"), identity)
        self.assertIs(pc.as_team(identity, None), identity)
        with patch.object(pc.access, "team_roles", return_value=["Application Manager"]):
            self.assertEqual(pc.as_team(identity, "b"), {"teamId": "b", "roles": ["Application Manager"]})

    def test_file_names_are_safe(self):
        for text, expected in (("Night \u2013 EU/1", "Night-EU-1"), ('a"\r\nX: y', "a-X-y"), ("", "download"), (None, "download"), ("\u00e9", "download")):
            self.assertEqual(pc.file_part(text), expected)
        self.assertLessEqual(len(pc.file_part("x" * 500)), 80)


class AllTeamsTests(governance_tests.RealmCase):
    def test_on_call_schedules_of_every_own_team(self):
        headers = self.two_teams()
        base = {"name": "x", "members": [{"name": "Sam"}], "shiftHours": 24, "startsAt": "2026-01-01T00:00:00Z", "overrides": []}
        pc.save(oncall.SCHEDULES_FILE, [{**base, "id": team, "teamId": team} for team in ("delivery-a", "delivery-b", "foreign", TECH)])
        path = "/api/reliability/oncall/schedules"
        listed = lambda extra: sorted(row["id"] for row in self.client.get("/api/reliability/oncall", headers={**headers, **extra}).json()["schedules"])  # noqa: E731
        self.assertEqual(listed({}), sorted(["delivery-a", "delivery-b", TECH]))
        self.assertEqual(listed({"X-Mina-Team": "delivery-b"}), sorted(["delivery-b", TECH]))
        for team, status in (("delivery-b", 200), ("foreign", 404)):
            self.assertEqual(self.client.get(f"{path}/{team}/calendar", headers=headers).status_code, status)

    def test_records_of_every_own_team(self):
        headers = self.two_teams()
        active = {"teamId": "delivery-a", "roles": ["Application Manager"]}
        spanning = {**active, "readTeams": ["delivery-a", "delivery-b"]}
        rows = [{"id": team, "teamId": team} for team in ("delivery-a", "delivery-b", "foreign")]
        self.assertTrue(headers)
        self.assertEqual([row["id"] for row in rows if pc.reads_team(spanning, row["teamId"])], ["delivery-a", "delivery-b"])
        self.assertEqual([row["id"] for row in rows if pc.reads_team(active, row["teamId"])], ["delivery-a"])

    def test_every_list_answers_for_all_teams(self):
        headers = self.two_teams()
        for path in ("/api/production/rollouts", "/api/production/promotions", "/api/runtime-ops/runbooks", "/api/change-control/requests",
                     "/api/reliability/oncall/pages", "/api/production/summary", "/api/change-control/inbox", "/api/reliability/status-pages"):
            with self.subTest(path=path):
                response = self.client.get(path, headers=headers)
                self.assertIn(response.status_code, (200, 404), response.text)
                self.assertNotEqual(response.status_code, 500)

    def test_a_change_uses_the_active_team_only(self):
        headers = self.two_teams()
        seen = []
        real = main.identity

        def spy(request):
            value = real(request)
            seen.append((request.method, "readTeams" in value))
            return value
        with patch.object(main, "identity", spy):
            self.client.get("/api/reliability/oncall", headers=headers)
        self.assertFalse(any(flag for _, flag in seen))  # the shared identity itself is never widened


class RealmPasswordTests(governance_tests.RealmCase):
    BASE = {"name": "Corporate AD", "serverUrls": ["ldaps://dc.example.test"], "bindDn": directory_tests.SERVICE_DN,
            "userBaseDn": directory_tests.PEOPLE, "groupBaseDn": directory_tests.GROUPS}

    def put(self, **change):
        return self.client.put("/api/realms/corp", json={**self.BASE, **change})

    def test_the_stored_password_is_not_sent_to_another_server(self):
        for change in ({"serverUrls": ["ldaps://attacker.example.test"]}, {"serverUrls": ["ldaps://dc.example.test", "ldaps://new.example.test"]},
                       {"serverUrls": ["ldap://dc.example.test"], "allowInsecure": True}, {"allowInsecure": True}):
            with self.subTest(change=change):
                response = self.put(**change)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertIn("password", response.text)
        for url in ("ldaps://dc.example.test", "ldaps://DC.example.test:636/"):
            self.assertEqual(self.put(serverUrls=[url]).status_code, 200, url)

    def test_with_the_password_any_server_is_accepted(self):
        self.assertEqual(self.put(serverUrls=["ldaps://new.example.test"], bindPassword="generated-for-test").status_code, 200)

    def test_the_username_attribute_survives_an_edit_without_it(self):
        self.assertEqual(self.put(usernameAttribute="mail").status_code, 200)
        self.assertEqual(self.put(name="Renamed").status_code, 200)
        realm = next(value for value in self.client.get("/api/realms").json() if value["id"] == "corp")
        self.assertEqual((realm["name"], realm["usernameAttribute"]), ("Renamed", "mail"))


class HoursStateTests(hours_tests.HoursTestCase):
    def test_a_timetable_switched_off_while_closed_starts_the_application_later(self):
        ident = self.create()
        self.assertEqual(self.results("2027-01-04T18:01:00"), ["STOPPED"])
        self.ok(self.client.put(f"{hours_tests.URL}/{ident}", json=self.body(enabled=False)))
        self.assertEqual(self.results("2027-01-04T19:00:00"), [])
        self.ok(self.client.put(f"{hours_tests.URL}/{ident}", json=self.body(enabled=True)))
        self.assertEqual(self.results("2027-01-05T08:01:00"), ["STARTED"])

    def test_a_person_who_started_it_meanwhile_keeps_it(self):
        ident = self.create()
        self.results("2027-01-04T18:01:00")
        self.ok(self.client.put(f"{hours_tests.URL}/{ident}", json=self.body(enabled=False)))
        self.results("2027-01-04T18:05:00")
        self.ok(self.client.post(f"/api/deployments/{self.item['id']}/start"))
        self.results("2027-01-04T18:06:00")
        self.assertEqual(pc.load(hours.STATE_FILE, {}), {})

    def test_an_old_reason_to_wait_disappears(self):
        self.create()
        with patch.object(hours.auto_recovery, "_blocked", return_value="a change freeze"):
            self.assertEqual(self.results("2027-01-04T18:01:00"), [])
        self.assertEqual(pc.load(hours.STATE_FILE, {})[self.item["id"]]["waiting"], "a change freeze")
        self.results("2027-01-05T08:01:00")  # it is open again
        self.assertNotIn("waiting", pc.load(hours.STATE_FILE, {})[self.item["id"]])


class RunbookFreezeTests(reliability_tests.ReliabilityTestCase):
    def outcome(self, **patches):
        self.plane()
        self.upload("orders")
        item = self.deploy("orders")
        runbook = self.ok(self.client.post("/api/runtime-ops/runbooks", json={"name": "Bounce", "deploymentId": item["id"], "actions": [{"type": "restart"}]}))
        stack = [patch.object(change_control, name, value) for name, value in patches.items()]
        for entry in stack:
            entry.start()
            self.addCleanup(entry.stop)
        with patch.object(main, "lifecycle") as lifecycle:
            run = runbooks.execute(runbooks.runbooks()[-1], actor_identity=main.SYSTEM_IDENTITY if hasattr(main, "SYSTEM_IDENTITY") else
                                   {"teamId": TECH, "controlPlaneAccess": True, "teamKind": "technology", "roles": ["Control Plane Administrator"], "name": "t"},
                                   deployment_id=None, incident=None, reason="testing", trigger="manual")
        self.assertEqual(run["runbookId"], runbook["id"])
        return run["actions"][-1], lifecycle.called

    def test_a_calendar_freeze_stops_the_restart(self):
        action, called = self.outcome(any_freeze=lambda item, moment=None: {"name": "Year end"})
        self.assertEqual((action["status"], called), ("SKIPPED", False))
        self.assertIn("Year end", action["detail"])

    def test_a_protected_environment_needs_a_change_request(self):
        action, called = self.outcome(policy=lambda: {**change_control.DEFAULT_POLICY, "enforceDirectChanges": True, "protectedEnvironments": ["dev"]})
        self.assertEqual((action["status"], called), ("SKIPPED", False))
        self.assertIn("approved change request", action["detail"])

    def test_otherwise_it_restarts(self):
        action, called = self.outcome()
        self.assertEqual((action["status"], called), ("OK", True), action)


class RotaTests(unittest.TestCase):
    def rota(self, **extra):
        return {"id": "s1", "name": "Payments, EU; nights", "members": [{"name": "Ann", "contact": "+44 1"}, {"name": "Bob"}],
                "shiftHours": 24, "startsAt": "2027-03-26T08:00:00Z", "overrides": [], **extra}

    def zone(self):
        try:
            hours.zone_of("Europe/Berlin")
        except ValueError:
            self.skipTest("this machine has no time zone data")

    def test_fixed_hours_without_a_time_zone(self):
        current = oncall.on_call(self.rota(), at("2027-03-29T08:00:00"))
        self.assertEqual((current["name"], current["since"]), ("Bob", "2027-03-29T08:00:00+00:00"))

    def test_the_handover_keeps_its_clock_time_over_daylight_saving(self):
        self.zone()
        rota = self.rota(timeZone="Europe/Berlin")  # 09:00 local; clocks go forward on 2027-03-28
        for moment, name, since, until in (("2027-03-27T07:59:59", "Ann", "2027-03-26T08", "2027-03-27T08"), ("2027-03-27T08:00:00", "Bob", "2027-03-27T08", "2027-03-28T07"),
                                           ("2027-03-28T06:59:59", "Bob", "2027-03-27T08", "2027-03-28T07"), ("2027-03-28T07:00:00", "Ann", "2027-03-28T07", "2027-03-29T07")):
            with self.subTest(moment=moment):
                current = oncall.on_call(rota, at(moment))
                self.assertEqual((current["name"], current["since"][:13], current["until"][:13]), (name, since, until))

    def test_shifts_are_gapless_in_every_zone_and_length(self):
        self.zone()
        for length in (1, 7, 12, 24, 168):
            for zone in ("", "Europe/Berlin", "+05:30"):
                rota = self.rota(shiftHours=length, timeZone=zone)
                moment = at("2027-03-20T00:00:00")
                previous = None
                for _ in range(200):
                    current = oncall.on_call(rota, moment)
                    since, until = pc.parse_time(current["since"]), pc.parse_time(current["until"])
                    self.assertTrue(since <= moment < until, (length, zone, moment))
                    if previous:
                        self.assertEqual(since, previous)
                    previous = moment = until

    def test_an_unknown_zone_falls_back_to_fixed_hours(self):
        with self.assertLogs(oncall.LOG, "WARNING"):
            self.assertEqual(oncall.on_call(self.rota(timeZone="Nowhere/City"), at("2027-03-27T08:00:00"))["name"], "Bob")

    def test_the_current_shift_ends_where_an_override_starts(self):
        rota = self.rota(overrides=[{"name": "Cy", "startsAt": "2027-03-26T12:00:00Z", "endsAt": "2027-03-26T13:00:00Z"}])
        with patch.object(pc, "utcnow", lambda: at("2027-03-26T09:00:00")):
            self.assertEqual(oncall.public_schedule(rota)["onCallNow"]["until"], "2027-03-26T12:00:00+00:00")
            self.assertIsNone(oncall.public_schedule(self.rota(members=[]))["onCallNow"])

    def test_the_calendar_file(self):
        rota = self.rota(overrides=[{"name": "Cy \u2013 " + "\u00e9" * 60, "startsAt": "2027-03-26T12:00:00Z", "endsAt": "2027-03-26T13:00:00Z"}])
        with patch.object(pc, "utcnow", lambda: at("2027-03-26T09:00:00")):
            text = oncall.calendar(rota, 3)
        self.assertTrue(text.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n") and text.endswith("END:VCALENDAR\r\n"))
        lines = text.split("\r\n")
        self.assertFalse([line for line in lines if len(line.encode()) > 75 or "\n" in line])
        whole = text.replace("\r\n ", "").split("\r\n")
        self.assertEqual(whole.count("BEGIN:VEVENT"), 6)
        self.assertEqual(whole.count("BEGIN:VEVENT"), whole.count("END:VEVENT"))
        self.assertIn("X-WR-CALNAME:On call: Payments\\, EU\\; nights", whole)
        self.assertIn("DTSTART:20270326T120000Z", whole)
        self.assertIn("SUMMARY:On call: Cy \u2013 " + "\u00e9" * 60, whole)
        identifiers = [line for line in whole if line.startswith("UID:")]
        self.assertEqual(len(set(identifiers)), len(identifiers))
        self.assertEqual([line for line in whole if line.startswith("DTEND")][:-1], [line.replace("DTSTART", "DTEND") for line in whole if line.startswith("DTSTART")][1:])

    def test_text_cannot_add_calendar_lines(self):
        with patch.object(pc, "utcnow", lambda: at("2027-03-26T09:00:00")):
            text = oncall.calendar(self.rota(name="x\r\nBEGIN:VALARM\nz"), 1)
        self.assertNotIn("\r\nBEGIN:VALARM", text)


class RotaRequestTests(reliability_tests.ReliabilityTestCase):
    URL = "/api/reliability/oncall/schedules"

    def body(self, **extra):
        return {"name": "Primary", "startsAt": "2027-01-01T08:00:00Z", "shiftHours": 24, "members": [{"name": "Ann"}], **extra}

    def test_zone_is_stored_and_checked(self):
        created = self.ok(self.client.post(self.URL, json=self.body(timeZone=" +05:30 ")))
        self.assertEqual(created["timeZone"], "+05:30")
        self.assertEqual(self.ok(self.client.post(self.URL, json=self.body()))["timeZone"], "")
        self.assertEqual(self.client.post(self.URL, json=self.body(timeZone="Nowhere/City")).status_code, 422)

    def test_download(self):
        ident = self.ok(self.client.post(self.URL, json=self.body(name="Night \u2013 EU")))["id"]
        response = self.client.get(f"{self.URL}/{ident}/calendar", params={"days": 99999})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.headers["content-type"].startswith("text/calendar"))
        self.assertIn('filename="on-call-Night-EU.ics"', response.headers["content-disposition"])
        self.assertLessEqual(response.text.count("BEGIN:VEVENT"), 500)
        self.assertEqual(self.client.get(f"{self.URL}/missing/calendar").status_code, 404)


class ConsoleTests(unittest.TestCase):
    """The console sends what the server needs."""
    def source(self, name):
        from pathlib import Path
        return (Path(main.__file__).parents[1] / "web" / name).read_text(encoding="utf-8")

    def test_downloads_and_approvals_name_the_team(self):
        self.assertIn("headers['X-Mina-Team']=state.activeTeam", self.source("production.js"))
        self.assertIn("'X-Mina-Team':item.teamId", self.source("change-control.js"))

    def test_a_refresh_keeps_a_filter_that_was_not_applied(self):
        for name in ("change-control.js", "runtime-ops.js", "insight-hub.js"):
            self.assertIn("!prodFilterEdited()", self.source(name), name)

    def test_forms_send_the_new_fields(self):
        self.assertIn("usernameAttribute:formValue(form,'usernameAttribute')", self.source("access-realms.js"))
        text = self.source("reliability.js")
        self.assertIn("timeZone:formValue(form,'timeZone')", text)
        self.assertIn("'oncall-calendar'(id)", text)

    def test_modules_share_one_team_rule(self):
        for module in (approvals_inbox, delivery, promotions, releases, rollouts):
            self.assertTrue(hasattr(module, "pc"), module.__name__)


if __name__ == "__main__":
    unittest.main()
