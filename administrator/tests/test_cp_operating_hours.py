"""Operating hours: timetable arithmetic, stopping and starting, and who may change what."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException

from administrator.app import auto_recovery, change_control, main, operating_hours as hours, prod_common as pc
from administrator.tests import test_r18_operations_desk as desk

URL = "/api/operations/hours"
WEEK = [0, 1, 2, 3, 4]


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def table(days=WEEK, opens="08:00", closes="18:00", zone="UTC", **extra):
    return {"days": days, "opens": opens, "closes": closes, "timeZone": zone, **extra}


class TimetableTests(unittest.TestCase):
    """2027-01-04 is a Monday."""

    def test_open_only_between_the_two_times_on_chosen_days(self):
        for moment, expected in (("2027-01-04T07:59:59", False), ("2027-01-04T08:00:00", True), ("2027-01-04T17:59:59", True),
                                 ("2027-01-04T18:00:00", False), ("2027-01-08T12:00:00", True), ("2027-01-09T12:00:00", False),
                                 ("2027-01-10T12:00:00", False)):
            with self.subTest(moment=moment):
                self.assertEqual(hours.is_open(table(), at(moment)), expected)

    def test_a_closing_time_before_the_opening_time_is_on_the_next_day(self):
        night = table(days=[4], opens="22:00", closes="06:00")
        for moment, expected in (("2027-01-08T21:59:00", False), ("2027-01-08T22:00:00", True), ("2027-01-09T05:59:00", True),
                                 ("2027-01-09T06:00:00", False), ("2027-01-08T03:00:00", False)):
            with self.subTest(moment=moment):
                self.assertEqual(hours.is_open(night, at(moment)), expected)

    def test_equal_times_mean_the_whole_day(self):
        day = table(days=[0], opens="00:00", closes="00:00")
        self.assertTrue(hours.is_open(day, at("2027-01-04T00:00:00")))
        self.assertTrue(hours.is_open(day, at("2027-01-04T23:59:59")))
        self.assertFalse(hours.is_open(day, at("2027-01-05T00:00:00")))
        self.assertEqual(hours.open_hours_per_week(day), 24)

    def test_touching_days_are_one_span_and_every_day_never_changes(self):
        self.assertEqual(hours.next_change(table(opens="00:00", closes="00:00"), at("2027-01-04T10:00:00")), at("2027-01-09T00:00:00"))
        self.assertIsNone(hours.next_change(table(days=list(range(7)), opens="00:00", closes="00:00"), at("2027-01-04T10:00:00")))

    def test_the_next_change_crosses_the_weekend(self):
        self.assertEqual(hours.next_change(table(), at("2027-01-08T12:00:00")), at("2027-01-08T18:00:00"))
        self.assertEqual(hours.next_change(table(), at("2027-01-08T18:00:00")), at("2027-01-11T08:00:00"))
        once = table(days=[0], opens="08:00", closes="09:00")
        self.assertEqual(hours.next_change(once, at("2027-01-04T09:00:00")), at("2027-01-11T08:00:00"))

    def test_offsets_shift_the_day_as_well_as_the_time(self):
        india = table(days=[0], opens="02:00", closes="04:00", zone="+05:30")
        self.assertTrue(hours.is_open(india, at("2027-01-03T20:30:00")))  # Monday 02:00 in India is still Sunday in UTC
        self.assertFalse(hours.is_open(india, at("2027-01-04T02:30:00")))
        west = table(days=[0], opens="20:00", closes="23:00", zone="-08:00")
        self.assertTrue(hours.is_open(west, at("2027-01-05T04:00:00")))

    def test_a_daylight_saving_change_keeps_the_wall_clock_times(self):
        try:
            hours.zone_of("Europe/Berlin")
        except ValueError:
            self.skipTest("this machine has no time zone data")
        berlin = table(days=list(range(7)), zone="Europe/Berlin")  # clocks go forward on 2027-03-28
        self.assertTrue(hours.is_open(berlin, at("2027-03-27T07:00:00")))
        self.assertFalse(hours.is_open(berlin, at("2027-03-27T06:30:00")))
        self.assertTrue(hours.is_open(berlin, at("2027-03-28T06:30:00")))
        self.assertFalse(hours.is_open(berlin, at("2027-03-28T16:30:00")))

    def test_time_zone_names(self):
        for name, minutes in (("UTC", 0), ("utc", 0), ("+05:30", 330), ("-03:30", -210), ("+14:00", 840)):
            with self.subTest(name=name):
                self.assertEqual(hours.zone_of(name).utcoffset(datetime(2027, 1, 1)), timedelta(minutes=minutes))
        for name in ("+15:00", "05:30", "+5:30", "Nowhere/City", "../../etc/passwd", "", "+05:60"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                hours.zone_of(name)

    def test_keep_running_opens_a_closed_time_and_then_ends(self):
        value = table(keepUntil="2027-01-04T20:00:00+00:00")
        self.assertTrue(hours.is_open(value, at("2027-01-04T19:59:00")))
        self.assertFalse(hours.is_open(value, at("2027-01-04T20:00:00")))
        self.assertEqual(hours.next_change(value, at("2027-01-04T12:00:00")), at("2027-01-04T20:00:00"))
        over = table(keepUntil="2027-01-05T10:00:00+00:00")  # ends inside the next opening
        self.assertEqual(hours.next_change(over, at("2027-01-04T19:00:00")), at("2027-01-05T18:00:00"))

    def test_open_hours_per_week(self):
        for value, expected in ((table(), 50), (table(opens="22:00", closes="06:30"), 42.5), (table(days=list(range(7)), opens="09:00", closes="09:00"), 168)):
            self.assertEqual(hours.open_hours_per_week(value), expected)

    def test_next_change_agrees_with_a_minute_by_minute_check(self):
        for value in (table(), table(days=[1, 6], opens="21:15", closes="05:45", zone="-08:00"), table(days=[2, 3], opens="00:00", closes="00:00", zone="+05:30")):
            moment = at("2027-01-05T03:07:00")
            expected = moment
            while hours.is_open(value, expected) == hours.is_open(value, moment):
                expected += timedelta(minutes=1)
            self.assertEqual(hours.next_change(value, moment), expected, value)


class HoursTestCase(desk.DeskTestCase):
    def setUp(self):
        super().setUp()
        self.clock, self.actions, self.broken, self.busy = at("2027-01-04T12:00:00"), [], {}, False
        real = main.lifecycle

        def lifecycle(deployment_id, action, request):
            self.actions.append((action, request.state.identity.get("name")))
            if self.broken.get(action):
                raise HTTPException(500, self.broken[action])
            return real(deployment_id, action, request)

        def rollout(item):
            if self.busy:
                raise HTTPException(409, "rollout")
        for target, name, value in ((main, "lifecycle", lifecycle), (main, "require_no_rollout", rollout), (pc, "utcnow", lambda: self.clock)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.item = self.app()

    def body(self, **extra):
        return {"name": "Office hours", "deploymentId": self.item["id"], "days": WEEK, "opens": "08:00", "closes": "18:00", "timeZone": "UTC", **extra}

    def create(self, **extra):
        value = self.ok(self.client.post(URL, json=self.body(**extra)))
        self.assertEqual(self.results(), [])  # nothing happens at once
        return value["id"]

    def results(self, moment=None):
        if moment:
            self.clock = at(moment)
        return [value["result"] for value in hours.evaluate()]

    def state(self):
        return pc.deployment(self.item["id"])["state"]


class StopAndStartTests(HoursTestCase):
    def test_stops_at_closing_time_and_starts_at_opening_time(self):
        self.create()
        self.assertEqual(self.results("2027-01-04T17:59:00"), [])
        self.assertEqual(self.results("2027-01-04T18:00:10"), ["STOPPED"])
        self.assertEqual(self.state(), "STOPPED")
        self.assertEqual(self.results("2027-01-04T23:00:00"), [])
        self.assertEqual(self.results("2027-01-05T08:00:10"), ["STARTED"])
        self.assertEqual(self.state(), "RUNNING")
        self.assertEqual([action for action, _ in self.actions], ["stop", "start"])
        self.assertEqual(self.sent, [])

    def test_a_timetable_made_outside_opening_hours_does_not_stop_at_once(self):
        self.clock = at("2027-01-04T20:00:00")
        self.create()
        self.assertEqual(self.results("2027-01-05T07:00:00"), [])
        self.assertEqual(self.results("2027-01-05T08:00:10"), [])
        self.assertEqual(self.results("2027-01-05T18:00:10"), ["STOPPED"])

    def test_editing_does_not_stop_at_once_either(self):
        ident = self.create()
        self.clock = at("2027-01-04T12:01:00")
        self.ok(self.client.put(f"{URL}/{ident}", json=self.body(closes="09:00")))
        self.assertEqual(self.results(), [])
        self.assertEqual(self.results("2027-01-05T09:00:10"), [])  # 08:00 passed unseen: it was running anyway
        self.assertEqual(self.state(), "RUNNING")

    def test_editing_while_closed_still_starts_what_was_stopped(self):
        ident = self.create()
        self.results("2027-01-04T18:01:00")
        self.ok(self.client.put(f"{URL}/{ident}", json=self.body(closes="22:00")))
        self.assertEqual(self.results("2027-01-04T18:02:00"), ["STARTED"])

    def test_what_a_person_stopped_stays_stopped(self):
        self.create()
        self.ok(self.client.post(f"/api/deployments/{self.item['id']}/stop"))
        self.assertEqual(self.results("2027-01-04T18:01:00"), [])
        self.assertEqual(self.results("2027-01-05T08:01:00"), [])
        self.assertEqual(self.state(), "STOPPED")

    def test_what_a_person_started_after_closing_runs_until_the_next_closing(self):
        self.create()
        self.results("2027-01-04T18:01:00")
        self.ok(self.client.post(f"/api/deployments/{self.item['id']}/start"))
        self.assertEqual(self.results("2027-01-04T18:02:00"), [])
        self.assertEqual(self.state(), "RUNNING")
        self.assertEqual(self.results("2027-01-05T08:01:00"), [])
        self.assertEqual(self.results("2027-01-05T18:01:00"), ["STOPPED"])

    def test_stopped_again_by_a_person_after_a_late_start_stays_stopped(self):
        self.create()
        self.results("2027-01-04T18:01:00")
        self.ok(self.client.post(f"/api/deployments/{self.item['id']}/start"))
        self.results("2027-01-04T18:02:00")
        self.ok(self.client.post(f"/api/deployments/{self.item['id']}/stop"))
        self.assertEqual(self.results("2027-01-05T08:01:00"), [])
        self.assertEqual(self.state(), "STOPPED")

    def test_closing_waits_for_a_freeze_and_opening_does_not(self):
        self.create()
        with patch.object(change_control, "any_freeze", return_value={"name": "Year end"}):
            self.assertEqual(self.results("2027-01-04T18:01:00"), [])
            self.assertIn("Year end", self.ok(self.client.get(URL))["applications"][0]["waiting"])
        self.assertEqual(self.results("2027-01-04T18:02:00"), ["STOPPED"])
        with patch.object(change_control, "any_freeze", return_value={"name": "Year end"}):
            self.assertEqual(self.results("2027-01-05T08:01:00"), ["STARTED"])

    def test_waits_while_another_operation_runs(self):
        self.create()
        self.busy = True
        self.assertEqual(self.results("2027-01-04T18:01:00"), [])
        self.busy = False
        self.assertEqual(self.results("2027-01-04T18:02:00"), ["STOPPED"])
        self.busy = True
        self.assertEqual(self.results("2027-01-05T08:01:00"), [])
        self.busy = False
        self.assertEqual(self.results("2027-01-05T08:02:00"), ["STARTED"])

    def test_a_failed_start_is_tried_three_times_and_reported(self):
        self.create()
        self.results("2027-01-04T18:01:00")
        self.broken["start"] = "no capacity"
        found = [self.results(f"2027-01-05T08:0{minute}:00") for minute in range(5)]
        self.assertEqual(found, [["START_FAILED"]] * 3 + [[], []])
        self.assertEqual([kind for kind, *_ in self.sent], ["alert"] * 3)
        self.assertIn("Gave up", hours.events()[-1]["detail"])

    def test_a_failed_start_that_then_works_is_not_reported_again(self):
        self.create()
        self.results("2027-01-04T18:01:00")
        self.broken["start"] = "no capacity"
        self.results("2027-01-05T08:00:00")
        self.broken.clear()
        self.assertEqual(self.results("2027-01-05T08:01:00"), ["STARTED"])
        self.assertEqual(self.results("2027-01-05T08:02:00"), [])

    def test_a_failed_stop_is_reported_once_and_does_not_start_later(self):
        self.create()
        self.broken["stop"] = "agent error"
        self.assertEqual(self.results("2027-01-04T18:01:00"), ["STOP_FAILED"])
        self.assertEqual(self.results("2027-01-04T18:02:00"), [])
        self.assertEqual(self.results("2027-01-05T08:01:00"), [])

    def test_keep_running_postpones_closing_and_brings_back_what_closed(self):
        ident = self.create()
        self.clock = at("2027-01-04T17:00:00")
        until = self.ok(self.client.post(f"{URL}/{ident}/keep", json={"hours": 4}))["keepUntil"]
        self.assertEqual(pc.parse_time(until), at("2027-01-04T21:00:00"))
        self.assertEqual(self.results("2027-01-04T20:59:00"), [])
        self.assertEqual(self.results("2027-01-04T21:00:10"), ["STOPPED"])
        self.ok(self.client.post(f"{URL}/{ident}/keep", json={"hours": 1}))
        self.assertEqual(self.results("2027-01-04T21:01:00"), ["STARTED"])
        self.ok(self.client.post(f"{URL}/{ident}/keep", json={"hours": 0}))
        self.assertEqual(self.results("2027-01-04T21:02:00"), ["STOPPED"])

    def test_a_disabled_or_deleted_timetable_does_nothing(self):
        ident = self.create()
        self.ok(self.client.put(f"{URL}/{ident}", json=self.body(enabled=False)))
        self.assertEqual(self.results("2027-01-04T18:01:00"), [])
        self.ok(self.client.put(f"{URL}/{ident}", json=self.body()))
        self.results()
        self.results("2027-01-05T09:00:00")
        self.assertEqual(self.results("2027-01-05T18:01:00"), ["STOPPED"])
        self.assertEqual(self.ok(self.client.delete(f"{URL}/{ident}"))["stillStopped"], 1)
        self.assertEqual(self.results("2027-01-06T08:01:00"), [])
        self.assertEqual(self.state(), "STOPPED")

    def test_the_own_timetable_wins_over_the_environment_and_can_opt_out(self):
        environment = self.item["environment"]
        self.ok(self.client.post(URL, json=self.body(deploymentId=None, environment=environment)))
        own = self.create(enabled=False)
        self.assertEqual(self.results("2027-01-04T18:01:00"), [])
        self.ok(self.client.delete(f"{URL}/{own}"))
        self.results("2027-01-05T09:00:00")
        self.assertEqual(self.results("2027-01-05T18:01:00"), ["STOPPED"])

    def test_no_more_than_the_limit_per_check_and_the_rest_next_time(self):
        self.create()
        with patch.object(hours, "MAX_ACTIONS_PER_TICK", 0):
            self.assertEqual(self.results("2027-01-04T18:01:00"), [])
        self.assertEqual(self.results("2027-01-04T18:02:00"), ["STOPPED"])

    def test_automatic_recovery_leaves_a_closed_application_alone(self):
        self.create()
        self.ok(self.client.post("/api/operations/recovery/policies", json={"name": "Up", "deploymentId": self.item["id"], "unhealthySeconds": 30}))
        self.results("2027-01-04T18:01:00")
        for minute in (5, 10):
            self.clock = at(f"2027-01-04T18:{minute:02}:00")
            self.assertEqual(auto_recovery.evaluate(), [])
        self.assertEqual(self.state(), "STOPPED")

    def test_actions_are_audited_under_the_person_who_saved_the_timetable(self):
        self.create()
        self.results("2027-01-04T18:01:00")
        rows = [value for value in main.read_json(main.AUDIT_FILE, []) if value["action"] == "operating-hours.stopped"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["actor"], self.actions[0][1])

    def test_an_environment_that_becomes_protected_is_left_alone(self):
        self.create()
        with patch.object(change_control, "protected", return_value=True):
            self.assertEqual(self.results("2027-01-04T18:01:00"), [])
            self.assertEqual(self.ok(self.client.get(URL))["applications"], [])
        self.assertEqual(self.state(), "RUNNING")

    def test_the_check_runs_from_the_production_tick(self):
        from administrator.app import production
        self.assertIn(hours.maybe_evaluate, production.TICK_HOOKS)
        self.assertEqual(self.ok(self.client.post("/api/operations/tick"))["hours"], 0)


class RequestTests(HoursTestCase):
    def test_refuses_what_makes_no_sense(self):
        for extra in ({"days": []}, {"days": [7]}, {"days": [-1]}, {"opens": "24:00"}, {"opens": "8:00"}, {"closes": "18:60"}, {"name": ""}, {"name": "  "},
                      {"timeZone": "Nowhere/City"}, {"timeZone": ""}, {"deploymentId": None}, {"environment": "dev"}, {"opens": None}):
            with self.subTest(extra=extra):
                self.assertEqual(self.client.post(URL, json=self.body(**extra)).status_code, 422)
        self.assertEqual(self.client.post(URL, json=self.body(deploymentId="missing")).status_code, 404)

    def test_one_timetable_per_scope(self):
        ident = self.create()
        self.assertEqual(self.client.post(URL, json=self.body()).status_code, 409)
        self.ok(self.client.put(f"{URL}/{ident}", json=self.body(name="Renamed")))
        self.assertEqual(self.ok(self.client.get(URL))["timetables"][0]["name"], "Renamed")

    def test_protected_environments_are_refused(self):
        response = self.client.post(URL, json=self.body(deploymentId=None, environment="Production"))
        self.assertEqual(response.status_code, 409)
        self.assertIn("protected", response.json()["detail"])

    def test_keep_accepts_up_to_three_days(self):
        ident = self.create()
        for value, status in ((-1, 422), (73, 422), (72, 200), (0, 200)):
            self.assertEqual(self.client.post(f"{URL}/{ident}/keep", json={"hours": value}).status_code, status, value)
        self.assertEqual(self.client.post(f"{URL}/missing/keep", json={"hours": 1}).status_code, 404)

    def test_the_list_shows_state_next_change_and_no_owner_identity(self):
        self.create()
        view = self.ok(self.client.get(URL))
        row = view["timetables"][0]
        self.assertTrue(row["openNow"])
        self.assertEqual(pc.parse_time(row["nextChange"]), at("2027-01-04T18:00:00"))
        self.assertEqual(row["openHoursPerWeek"], 50)
        self.assertIsInstance(row["owner"], (str, type(None)))
        self.assertEqual(view["applications"][0]["deploymentId"], self.item["id"])

    def test_a_delivery_team_sees_and_changes_only_its_own(self):
        ident = self.create()
        team = self.team()
        view = self.ok(self.client.get(URL, headers=team))
        self.assertEqual((view["timetables"], view["applications"], view["events"]), ([], [], []))
        self.assertEqual(self.client.put(f"{URL}/{ident}", json=self.body(), headers=team).status_code, 404)
        self.assertEqual(self.client.delete(f"{URL}/{ident}", headers=team).status_code, 404)
        self.assertEqual(self.client.post(f"{URL}/{ident}/keep", json={"hours": 1}, headers=team).status_code, 404)
        self.assertIn(self.client.post(URL, json=self.body(), headers=team).status_code, (403, 404))
        self.assertEqual(self.client.post(URL, json=self.body(deploymentId=None, environment="dev"), headers=team).status_code, 403)

    def test_changes_need_a_signed_in_caller(self):
        self.assertIn(self.client.post(URL, json=self.body(), headers={"X-Control-Plane-Key": "wrong"}).status_code, (401, 403))


del desk  # its test cases run in their own module
