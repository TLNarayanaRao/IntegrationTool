"""A non-ASCII Control Plane key must be refused with 401, not HTTP 500.

``hmac.compare_digest`` raises TypeError for non-ASCII ``str``. The admin key
comparison ran on the decoded header, so any unauthenticated caller could turn
a request into a server error that also bypassed the failed-credential count.
"""
import unittest

from administrator.app import main
from administrator.tests.test_control_plane_audit_runtime import ControlPlaneAuditBase


class NonAsciiCredentialTests(ControlPlaneAuditBase):
    def test_non_ascii_key_is_rejected_and_counted(self):
        main.FAILED_AUTH.clear()
        self.addCleanup(main.FAILED_AUTH.clear)
        response = self.client.get("/api/session", headers={"X-Admin-Key": "caf\u00e9-key".encode("utf-8")})
        self.assertEqual(response.status_code, 401, response.text)
        self.assertTrue(main.FAILED_AUTH)
        self.assertEqual(self.client.get("/api/session").status_code, 200)


if __name__ == "__main__":
    unittest.main()
