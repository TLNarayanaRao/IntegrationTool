"""Odd but well-formed input is refused with a readable message, never with an internal error."""
import unittest

from fastapi import HTTPException

from administrator.app import notifications, prod_common


class InputLimits(unittest.TestCase):
    def test_times_that_leave_the_calendar_in_utc_are_refused(self):
        for value in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00"):
            self.assertIsNone(prod_common.parse_time(value))
            with self.assertRaises(HTTPException) as caught:
                prod_common.require_time(value, "since")
            self.assertEqual(caught.exception.status_code, 422)

    def test_malformed_webhook_addresses_are_refused(self):
        for value in ("http://[::1", "https://hooks.example.com:99999/x", "https://hooks.example.com:port/x"):
            with self.assertRaises(HTTPException) as caught:
                notifications.validate_url(value)
            self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(notifications.validate_url("https://hooks.example.com:8443/x"), "https://hooks.example.com:8443/x")


if __name__ == "__main__":
    unittest.main()
