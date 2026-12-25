"""Requests with unexpected value types and destinations DNS cannot carry."""
import unittest

from administrator.app import audit_forwarding, notifications
from administrator.tests.test_production_runtime import ProductionTestCase


class RequestRobustnessTests(ProductionTestCase):
    def test_an_alert_type_that_is_not_text_is_refused(self):
        for value in ({"type": []}, ["x"], 5, None):
            response = self.client.post("/api/alerts", json={"type": value})
            self.assertEqual(response.status_code, 400, response.text)

    def test_a_host_name_dns_cannot_carry_is_a_delivery_error(self):
        for host in ("a..b", "x" * 64 + ".example", "bad\ufffdname"):
            with self.subTest(host=host), self.assertRaises(notifications.DeliveryError) as caught:
                notifications.resolve_allowed(host, 443)
            self.assertFalse(caught.exception.retryable)

    def test_audit_forwarding_reports_the_bad_host_and_does_not_raise(self):
        saved = self.client.put("/api/operations/audit-forwarding", json={"type": "syslog", "host": "logs..example", "port": 6514})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.client.post("/api/alerts", json={"type": "offline-data-plane"})  # one event to send
        result = audit_forwarding.forward(force=True)
        self.assertEqual((result["sent"], result["error"]), (0, "The destination host name is not valid"))


if __name__ == "__main__":
    unittest.main()
