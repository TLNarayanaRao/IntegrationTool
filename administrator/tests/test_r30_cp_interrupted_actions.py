"""r30: the Control Plane ends (kill, power loss, forced restart) in the middle of an automatic action.

* An application that operating hours were stopping was never started again: whose stop it was, was only
  stored after the stop, which waits for work in progress.
* The attempts of automatic recovery were stored after the restart, so one that never completed was
  repeated without a limit.
"""
import unittest
from datetime import timedelta
from unittest.mock import patch

from administrator.app import auto_recovery, main
from administrator.app import prod_common as pc
from administrator.tests import test_cp_operating_hours as office
from administrator.tests import test_r18_operations_desk as desk


class Killed(BaseException):
    """Stands for the end of the process: nothing after it runs."""


class ClosingInterrupted(office.HoursTestCase):
    def interrupted_closing(self, stopped):
        self.create()
        self.results("2027-01-04T12:00:00")
        real = main.lifecycle

        def lifecycle(deployment_id, action, request):
            if stopped:
                real(deployment_id, action, request)
            raise Killed

        with patch.object(main, "lifecycle", lifecycle), self.assertRaises(Killed):
            self.results("2027-01-04T18:00:10")

    def test_an_application_stopped_when_the_process_ended_starts_at_opening_time(self):
        self.interrupted_closing(stopped=True)
        self.assertEqual(self.state(), "STOPPED")
        self.assertEqual(self.results("2027-01-04T18:01:00"), [])
        self.assertEqual(self.results("2027-01-05T08:00:10"), ["STARTED"])
        self.assertEqual(self.state(), "RUNNING")

    def test_an_application_that_still_runs_is_stopped_by_the_next_check(self):
        self.interrupted_closing(stopped=False)
        self.assertEqual(self.results("2027-01-04T18:01:00"), ["STOPPED"])
        self.assertEqual(self.results("2027-01-05T08:00:10"), ["STARTED"])


class RecoveryInterrupted(desk.RecoveryTests):
    def test_an_interrupted_restart_counts_as_an_attempt(self):
        item = self.app()
        self.policy(item)
        with patch.object(main, "deployment_health", lambda value: {"status": "UNHEALTHY", "message": "down"}):
            self.results()
            calls = []

            def killed(*args, **kwargs):
                calls.append(1)
                raise Killed
            with patch.object(main, "lifecycle", killed):
                for _ in range(12):
                    self.clock += timedelta(seconds=20)
                    try:
                        auto_recovery.evaluate()
                    except Killed:
                        pass
        attempts = pc.load(auto_recovery.STATE_FILE, {})[item["id"]]["attempts"]
        self.assertEqual(len(attempts), len(calls))
        self.assertLess(len(calls), 12)


# Only the new test of the borrowed class: its own tests run in their module.
for _name in [name for name in dir(desk.RecoveryTests) if name.startswith("test_")]:
    setattr(RecoveryInterrupted, _name, None)

if __name__ == "__main__":
    unittest.main()