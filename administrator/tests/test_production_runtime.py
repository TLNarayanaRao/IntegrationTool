"""End-to-end tests for the Control Plane production runtime (/api/production/*).

Network calls go only to stub servers bound to 127.0.0.1 inside the test.
"""
import hashlib
import hmac
import io
import json
import socketserver
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from administrator.app import (alert_rules, audit_ledger, cp_backup, main, notifications, production, promotions,
                               rollouts)


def package_bytes(version="1.2.3"):
    manifest = {
        "format": "mina-deployment", "formatVersion": 1,
        "artifact": "orders", "version": version, "applicationName": "Orders", "applicationId": "orders",
        "target": "on-prem", "environments": ["dev", "production"],
        "secretKeysByEnvironment": {"dev": ["DB_PASSWORD"], "production": ["DB_PASSWORD", "API_KEY"]},
        "starterTaskIds": ["main"], "includedTaskIds": ["main"],
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("application/project.json", json.dumps({"id": "orders", "properties": {"dev": [], "production": []}}))
        archive.writestr("application/tasks/main.json", json.dumps({"id": "main", "name": "Main", "kind": "starter", "activities": []}))
        archive.writestr("environments/dev.json", json.dumps([]))
        archive.writestr("environments/production.json", json.dumps([]))
    return output.getvalue()


class StubHttp:
    """Records POSTs; answers with queued status codes (default 200)."""

    def __init__(self):
        self.requests, self.codes = [], []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.requests.append({"path": self.path, "headers": {key.lower(): value for key, value in self.headers.items()}, "body": body})
                code = outer.codes.pop(0) if outer.codes else 200
                self.send_response(code)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class StubSmtp:
    def __init__(self):
        self.messages = []
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.wfile.write(b"220 stub ESMTP\r\n")
                while True:
                    line = self.rfile.readline()
                    if not line:
                        return
                    command = line.decode(errors="replace").strip().upper()
                    if command.startswith("EHLO"):
                        self.wfile.write(b"250-stub\r\n250 SIZE 1000000\r\n")
                    elif command == "DATA":
                        self.wfile.write(b"354 go ahead\r\n")
                        data = b""
                        while True:
                            chunk = self.rfile.readline()
                            if chunk in (b".\r\n", b".\n", b""):
                                break
                            data += chunk
                        outer.messages.append(data.decode(errors="replace"))
                        self.wfile.write(b"250 queued\r\n")
                    elif command.startswith("QUIT"):
                        self.wfile.write(b"221 bye\r\n")
                        return
                    else:
                        self.wfile.write(b"250 OK\r\n")

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_address[1]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class ProductionTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        main.DATA_DIR = root
        main.PACKAGES_DIR, main.STAGING_DIR, main.LOGS_DIR = root / "packages", root / "staging", root / "logs"
        main.DEPLOYMENTS_FILE, main.PACKAGES_FILE = root / "deployments.json", root / "packages.json"
        main.MACHINES_FILE, main.SECRETS_FILE = root / "machines.json", root / "secrets.json"
        main.AUDIT_FILE, main.KEY_FILE = root / "audit.json", root / ".secret.key"
        main.CAPABILITIES_FILE, main.RESOURCES_FILE, main.PRINCIPALS_FILE = root / "capabilities.json", root / "resources.json", root / "principals.json"
        main.TEAMS_FILE, main.TOKENS_FILE = root / "teams.json", root / "access-tokens.json"
        main.REVISIONS_FILE, main.TELEMETRY_FILE = root / "revisions.json", root / "telemetry-history.json"
        main.ALERTS_FILE, main.PROCESS_STATES_FILE = root / "alerts.json", root / "process-states.json"
        for target, name, value in ((main, "API_KEY", "admin-test-key"), (main, "ALLOW_ADMIN_KEY_FOR_AGENTS", False),
                                    (main, "ALLOW_DELIVERY_TEAMS_ON_LOCALHOST", False)):
            patcher = patch.object(target, name, value); patcher.start(); self.addCleanup(patcher.stop)
        for mapping, values in ((production.SETTINGS, {"loops": False}),
                                (notifications.SETTINGS, {"timeoutSeconds": 5.0, "attempts": 3, "backoffSeconds": 0.01})):
            patcher = patch.dict(mapping, values); patcher.start(); self.addCleanup(patcher.stop)
        main.RUNTIME_COMMAND = f'"{sys.executable}" -c "import time; time.sleep(60)"'
        self.client_context = TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 50000),
                                         headers={"X-Admin-Key": "admin-test-key"})
        self.client = self.client_context.__enter__()
        self.agent = None

    def tearDown(self):
        notifications.drain(10)
        for deployment in main.read_json(main.DEPLOYMENTS_FILE, []):
            main.terminate_instances(deployment, force=True)
        self.client_context.__exit__(None, None, None)
        self.temporary.cleanup()

    # ----------------------------------------------------------------- helpers
    def ok(self, response, *codes):
        self.assertIn(response.status_code, codes or (200,), response.text)
        return response.json()

    def upload(self, version="1.2.3", team=None, headers=None):
        query = f"?teamId={team}" if team else ""
        response = self.client.post("/api/packages" + query, headers=headers or {},
                                    files={"file": (f"orders-{version}.mpkg", package_bytes(version), "application/zip")})
        self.assertIn(response.status_code, (200, 409), response.text)

    def remote_plane(self, plane_id="remote"):
        body = self.ok(self.client.post("/api/data-planes", json={"id": plane_id, "name": plane_id, "type": "agent",
                                                                  "namespaces": ["orders"], "provisionRuntime": True}))
        self.agent = {"X-Control-Plane-Key": body["agentKey"]}
        self.ok(self.client.post(f"/api/data-planes/{plane_id}/heartbeat", headers=self.agent, json={}))
        return self.agent

    def deploy(self, version="1.2.3", environment="dev", team=None, headers=None):
        secrets = {"DB_PASSWORD": "p"} if environment == "dev" else {"DB_PASSWORD": "p", "API_KEY": "k"}
        body = {"packageId": f"orders:{version}", "environment": environment, "dataPlaneId": "remote", "namespace": "orders",
                "secrets": secrets, **({"teamId": team} if team else {})}
        item = self.ok(self.client.post("/api/deployments", json=body, headers=headers or {}))
        self.ok(self.client.post(f"/api/deployments/{item['id']}/start", headers=headers or {}))
        self.report(item["id"], "HEALTHY")
        return item

    def report(self, deployment_id, status):
        stored = main.read_json(main.DEPLOYMENTS_FILE, [])
        generation = next(value for value in stored if value["id"] == deployment_id)["runtimeGeneration"]
        self.ok(self.client.post(f"/api/data-planes/remote/agent/deployments/{deployment_id}/report", headers=self.agent, json={
            "state": "RUNNING", "runtimeGeneration": generation,
            "instances": [{"id": f"{deployment_id[:8]}-1", "state": "RUNNING"}],
            "health": {"status": status, "message": f"agent says {status}"}}))

    def stored(self, deployment_id):
        return next(value for value in main.read_json(main.DEPLOYMENTS_FILE, []) if value["id"] == deployment_id)

    def run_ticks(self, count=3):
        for _ in range(count):
            production.runner_tick()

    def window(self, **extra):
        start = datetime.now(timezone.utc) - timedelta(minutes=1)
        return self.ok(self.client.post("/api/production/maintenance-windows", json={
            "name": "Release freeze", "startsAt": start.isoformat(), "endsAt": (start + timedelta(hours=2)).isoformat(), **extra}))


class AuditLedgerTests(ProductionTestCase):
    def test_every_audit_event_is_chained_verifiable_and_exportable(self):
        self.remote_plane()
        self.upload()
        ledger = self.ok(self.client.get("/api/production/audit-ledger?limit=1000"))
        actions = [entry["event"]["action"] for entry in ledger["entries"]]
        self.assertIn("package.upload", actions)
        self.assertIn("data-plane.register", actions)
        self.assertGreaterEqual(ledger["total"], 2)
        verified = self.ok(self.client.get("/api/production/audit-ledger/verify"))
        self.assertTrue(verified["valid"], verified)
        self.assertEqual(verified["entries"], ledger["total"])
        exported = self.client.get("/api/production/audit-ledger/export?format=csv")
        self.assertEqual(exported.status_code, 200)
        self.assertTrue(exported.text.startswith("seq,time,actor"))
        document = self.ok(self.client.get("/api/production/audit-ledger/export?format=json"))
        self.assertEqual(document["format"], "mina-audit-ledger")
        self.assertTrue(all(entry["hash"] for entry in document["entries"]))

    def test_tampering_and_deleting_lines_is_detected(self):
        self.remote_plane()
        self.upload()
        path = audit_ledger.ledger_file()
        lines = path.read_text(encoding="utf-8").splitlines()
        record = json.loads(lines[1])
        record["event"]["detail"] = "forged"
        lines[1] = json.dumps(record)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = self.ok(self.client.get("/api/production/audit-ledger/verify"))
        self.assertFalse(result["valid"])
        self.assertEqual(result["brokenAtSeq"], record["seq"])
        del lines[1]
        lines[0:0] = []
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertFalse(self.ok(self.client.get("/api/production/audit-ledger/verify"))["valid"])

    def test_retention_archives_old_entries_and_keeps_the_chain_valid(self):
        for index in range(12):
            main.audit("test.event", f"target-{index}")
        main.write_json(main.DATA_DIR / "production" / "audit-ledger-policy.json", {"maxEntries": 5, "maxAgeDays": 400, "archiveSegments": 2})
        result = audit_ledger.compact()
        self.assertGreaterEqual(result["removed"], 7)
        verified = audit_ledger.verify()
        self.assertTrue(verified["valid"], verified)
        self.assertEqual(verified["entries"], 5)
        self.assertEqual(verified["firstSeq"], verified["anchor"]["seq"] + 1)
        self.assertTrue(any(audit_ledger.archive_dir().glob("ledger-*.jsonl.gz")))
        main.audit("test.after", "x")
        self.assertTrue(audit_ledger.verify()["valid"])

    def test_ledger_is_technology_only(self):
        self.ok(self.client.post("/api/data-planes", json={"id": "remote", "name": "remote", "type": "agent",
                                                           "namespaces": ["orders"], "provisionRuntime": True}))
        team = self.ok(self.client.post("/api/teams", json={"id": "payments", "name": "Payments",
                                                           "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}],
                                                           "initialAccessKey": {"name": "ci", "roles": ["Application Manager"]}}))
        token = {"X-Admin-Key": team["initialAccessKey"]["token"]}
        self.assertEqual(self.client.get("/api/production/audit-ledger", headers=token).status_code, 403)
        self.assertEqual(self.client.post("/api/production/notification-channels", headers=token,
                                          json={"name": "x", "type": "slack", "url": "https://example.invalid/x"}).status_code, 403)


class NotificationTests(ProductionTestCase):
    def setUp(self):
        super().setUp()
        self.http = StubHttp()
        self.addCleanup(self.http.close)

    def test_signed_webhook_never_exposes_secrets_and_signature_verifies(self):
        channel = self.ok(self.client.post("/api/production/notification-channels", json={
            "name": "Ops webhook", "type": "webhook", "url": self.http.url + "/hook?token=s3cret", "signingSecret": "sign-me"}))
        listing = self.client.get("/api/production/notification-channels").text
        self.assertNotIn("s3cret", listing)
        self.assertNotIn("sign-me", listing)
        self.assertNotIn("secret\"", listing)
        self.ok(self.client.post(f"/api/production/notification-channels/{channel['id']}/test"))
        self.assertTrue(notifications.drain(10))
        request = self.http.requests[-1]
        self.assertEqual(request["path"], "/hook?token=s3cret")
        timestamp = request["headers"]["x-mina-timestamp"]
        expected = hmac.new(b"sign-me", timestamp.encode() + b"." + request["body"], hashlib.sha256).hexdigest()
        self.assertEqual(request["headers"]["x-mina-signature"], f"sha256={expected}")
        self.assertEqual(json.loads(request["body"])["kind"], "test")
        deliveries = self.ok(self.client.get("/api/production/notification-deliveries"))
        self.assertEqual(deliveries[0]["status"], "DELIVERED")
        self.assertNotIn("s3cret", json.dumps(deliveries))
        # Updating without a URL keeps the stored secret.
        self.ok(self.client.put(f"/api/production/notification-channels/{channel['id']}", json={"name": "Renamed", "type": "webhook"}))
        self.ok(self.client.post(f"/api/production/notification-channels/{channel['id']}/test"))
        self.assertTrue(notifications.drain(10))
        self.assertEqual(self.http.requests[-1]["path"], "/hook?token=s3cret")

    def test_server_errors_are_retried_with_backoff_and_client_errors_are_not(self):
        slack = self.ok(self.client.post("/api/production/notification-channels", json={"name": "Slack", "type": "slack", "url": self.http.url + "/slack"}))
        self.http.codes = [500, 503]
        self.ok(self.client.post(f"/api/production/notification-channels/{slack['id']}/test"))
        self.assertTrue(notifications.drain(10))
        delivery = self.ok(self.client.get("/api/production/notification-deliveries"))[0]
        self.assertEqual((delivery["status"], delivery["attempts"]), ("DELIVERED", 3))
        self.assertIn("text", json.loads(self.http.requests[-1]["body"]))
        self.http.codes = [404]
        self.ok(self.client.post(f"/api/production/notification-channels/{slack['id']}/test"))
        self.assertTrue(notifications.drain(10))
        delivery = self.ok(self.client.get("/api/production/notification-deliveries"))[0]
        self.assertEqual((delivery["status"], delivery["attempts"], delivery["error"]), ("FAILED", 1, "HTTP 404"))

    def test_teams_card_and_unreachable_endpoint_failures_are_bounded(self):
        teams = self.ok(self.client.post("/api/production/notification-channels", json={"name": "Teams", "type": "teams", "url": self.http.url + "/teams"}))
        self.ok(self.client.post(f"/api/production/notification-channels/{teams['id']}/test"))
        self.assertTrue(notifications.drain(10))
        self.assertEqual(json.loads(self.http.requests[-1]["body"])["@type"], "MessageCard")
        dead = self.ok(self.client.post("/api/production/notification-channels", json={"name": "Dead", "type": "webhook", "url": "http://127.0.0.1:9/x"}))
        self.ok(self.client.post(f"/api/production/notification-channels/{dead['id']}/test"))
        self.assertTrue(notifications.drain(20))
        delivery = next(value for value in self.ok(self.client.get("/api/production/notification-deliveries")) if value["channelId"] == dead["id"])
        self.assertEqual((delivery["status"], delivery["attempts"]), ("FAILED", 3))
        self.assertNotIn("127.0.0.1", delivery["error"])

    def test_link_local_metadata_targets_and_bad_schemes_are_rejected(self):
        for url in ("http://169.254.169.254/latest/meta-data", "file:///etc/passwd", "http://metadata.google.internal/x", "ftp://x/y"):
            response = self.client.post("/api/production/notification-channels", json={"name": "x", "type": "webhook", "url": url})
            self.assertEqual(response.status_code, 422, url)

    def test_email_channel_delivers_through_smtp_without_returning_the_password(self):
        smtp = StubSmtp()
        self.addCleanup(smtp.close)
        channel = self.ok(self.client.post("/api/production/notification-channels", json={
            "name": "Ops mail", "type": "email", "smtpHost": "127.0.0.1", "smtpPort": smtp.port, "smtpSecurity": "none",
            "smtpPassword": "mail-pass", "fromAddress": "mina@example.test", "toAddresses": ["ops@example.test"]}))
        self.assertNotIn("mail-pass", json.dumps(channel))
        self.assertTrue(channel["config"]["passwordConfigured"])
        self.ok(self.client.post(f"/api/production/notification-channels/{channel['id']}/test"))
        self.assertTrue(notifications.drain(10))
        self.assertEqual(self.ok(self.client.get("/api/production/notification-deliveries"))[0]["status"], "DELIVERED")
        self.assertIn("MINA test notification", smtp.messages[-1])
        self.assertIn("ops@example.test", smtp.messages[-1])
        bad = self.client.post("/api/production/notification-channels", json={
            "name": "x", "type": "email", "smtpHost": "h", "fromAddress": "a@b", "toAddresses": ["x@y\r\nBcc: z@w"]})
        self.assertEqual(bad.status_code, 422)


class AlertRuleTests(ProductionTestCase):
    def setUp(self):
        super().setUp()
        self.http = StubHttp()
        self.addCleanup(self.http.close)
        self.channel = self.ok(self.client.post("/api/production/notification-channels", json={"name": "Hook", "type": "webhook", "url": self.http.url + "/a"}))

    def alerts(self):
        notifications.drain(10)
        return [json.loads(item["body"]) for item in self.http.requests if json.loads(item["body"]).get("kind") == "alert"]

    def test_firing_is_deduplicated_then_resolved_and_maintenance_suppresses(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        rule = self.ok(self.client.post("/api/production/alert-rules", json={
            "name": "Unhealthy", "metric": "deployment-unhealthy", "severity": "critical", "channelIds": [self.channel["id"]]}))
        self.assertEqual(rule["operator"], ">=")
        self.ok(self.client.post("/api/production/alert-rules/evaluate"))
        self.assertEqual(self.alerts(), [])
        self.report(item["id"], "UNHEALTHY")
        self.ok(self.client.post("/api/production/alert-rules/evaluate"))
        self.ok(self.client.post("/api/production/alert-rules/evaluate"))
        firing = self.alerts()
        self.assertEqual([value["alert"]["phase"] for value in firing], ["firing"])
        self.assertEqual(firing[0]["severity"], "critical")
        incidents = self.ok(self.client.get("/api/production/alert-incidents?status=FIRING"))
        self.assertEqual(len(incidents), 1)
        self.report(item["id"], "HEALTHY")
        self.ok(self.client.post("/api/production/alert-rules/evaluate"))
        self.assertEqual([value["alert"]["phase"] for value in self.alerts()], ["firing", "resolved"])
        self.assertEqual(self.ok(self.client.get("/api/production/alert-incidents"))[0]["status"], "RESOLVED")
        # A maintenance window records the incident but sends nothing.
        self.window(suppressAlerts=True, deploymentIds=[item["id"]])
        self.report(item["id"], "UNHEALTHY")
        self.ok(self.client.post("/api/production/alert-rules/evaluate"))
        self.assertEqual(len(self.alerts()), 2)
        incident = self.ok(self.client.get("/api/production/alert-incidents?status=FIRING"))[0]
        self.assertTrue(incident["silenced"])
        self.assertTrue(incident["notifications"][0]["suppressed"])

    def test_pending_period_repeat_acknowledge_and_escalation(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        escalation = self.ok(self.client.post("/api/production/notification-channels", json={"name": "Pager", "type": "webhook", "url": self.http.url + "/pager"}))
        rule = self.ok(self.client.post("/api/production/alert-rules", json={
            "name": "Unhealthy", "metric": "deployment-unhealthy", "forSeconds": 60, "repeatSeconds": 60, "escalateAfterSeconds": 120,
            "channelIds": [self.channel["id"]], "escalationChannelIds": [escalation["id"]]}))
        self.report(item["id"], "UNHEALTHY")
        alert_rules.evaluate()
        state = main.read_json(main.DATA_DIR / "production" / alert_rules.STATE_FILE, {})
        self.assertEqual(next(iter(state.values()))["state"], "PENDING")
        self.assertEqual(self.alerts(), [])
        later = datetime.now(timezone.utc) + timedelta(seconds=61)
        with patch.object(alert_rules.pc, "utcnow", return_value=later):
            alert_rules.evaluate()
        self.assertEqual([value["alert"]["phase"] for value in self.alerts()], ["firing"])
        with patch.object(alert_rules.pc, "utcnow", return_value=later + timedelta(seconds=61)):
            alert_rules.evaluate()
        self.assertEqual([value["alert"]["phase"] for value in self.alerts()], ["firing", "repeat"])
        with patch.object(alert_rules.pc, "utcnow", return_value=later + timedelta(seconds=125)):
            alert_rules.evaluate()
        phases = [value["alert"]["phase"] for value in self.alerts()]
        self.assertEqual(phases.count("escalation"), 2)  # escalation channel + primary channel
        self.assertTrue(any(request["path"] == "/pager" for request in self.http.requests))
        incident = self.ok(self.client.get("/api/production/alert-incidents?status=FIRING"))[0]
        self.ok(self.client.post(f"/api/production/alert-incidents/{incident['id']}/acknowledge", json={"comment": "on it"}))
        count = len(self.alerts())
        with patch.object(alert_rules.pc, "utcnow", return_value=later + timedelta(seconds=400)):
            alert_rules.evaluate()
        self.assertEqual(len(self.alerts()), count)
        self.assertEqual(self.ok(self.client.get("/api/production/alert-rules"))[0]["firing"], 1)
        self.ok(self.client.delete(f"/api/production/alert-rules/{rule['id']}"))
        alert_rules.evaluate()
        self.assertEqual(self.ok(self.client.get("/api/production/alert-incidents"))[0]["status"], "RESOLVED")

    def test_agent_offline_and_certificate_expiry_rules(self):
        self.remote_plane()
        machines = main.read_json(main.MACHINES_FILE, [])
        for machine in machines:
            if machine["id"] == "remote":
                machine["lastHeartbeat"] = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        main.write_json(main.MACHINES_FILE, machines)
        self.ok(self.client.post("/api/production/alert-rules", json={"name": "Offline", "metric": "agent-offline", "channelIds": [self.channel["id"]]}))
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import Encoding
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, "partner.example.test")])
        now = datetime.now(timezone.utc)
        certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                       .serial_number(7).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=5))
                       .sign(key, hashes.SHA256()))
        tracked = self.ok(self.client.post("/api/production/expiry", json={
            "name": "Partner TLS", "certificatePem": certificate.public_bytes(Encoding.PEM).decode()}))
        self.assertEqual(tracked["status"], "EXPIRING")
        self.assertIn("partner.example.test", tracked["subject"])
        self.assertNotIn("certificatePem", json.dumps(main.read_json(main.DATA_DIR / "production" / "expiry-items.json", [])))
        self.ok(self.client.post("/api/production/alert-rules", json={"name": "Certs", "metric": "certificate-expiry", "channelIds": [self.channel["id"]]}))
        alert_rules.evaluate()
        titles = sorted(value["alert"]["metric"] for value in self.alerts())
        self.assertEqual(titles, ["agent-offline", "certificate-expiry"])
        self.assertEqual(self.client.post("/api/production/expiry", json={"name": "x", "certificatePem": "nope"}).status_code, 422)


class ActivityDataTests(ProductionTestCase):
    def ingest(self, deployment_id, events):
        body = "\n".join(json.dumps(event) for event in events) + "\n"
        self.ok(self.client.post(f"/api/data-planes/remote/agent/deployments/{deployment_id}/activity-metrics", headers=self.agent,
                                 json={"source": "w-1:1:1", "instance": "w-1", "start": 0, "end": len(body.encode()), "events": events}))

    def test_slo_tracking_and_error_rate_alert_use_activity_timing(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        self.ok(self.client.put(f"/api/deployments/{item['id']}/activity-metrics", json={"enabled": True}))
        time.sleep(0.01)
        now = datetime.now(timezone.utc).isoformat()
        event = lambda correlation, activity, duration, level="INFO": {
            "kind": "activity", "activityId": activity, "durationMs": duration, "time": now, "correlationId": correlation,
            "taskId": "main", "level": level, "activityName": activity.title()}
        self.ingest(item["id"], [event("order-1", "parse", 100), event("order-1", "send", 50),
                                 event("order-2", "parse", 20, "ERROR"), event("order-3", "parse", 900)])
        slo = self.ok(self.client.post("/api/production/slos", json={"name": "Orders", "deploymentId": item["id"],
                                                                    "objectivePercent": 99, "latencyThresholdMs": 500}))
        hour = slo["windows"][0]
        self.assertEqual((hour["window"], hour["jobs"], hour["badJobs"]), ("1h", 3, 2))
        self.assertAlmostEqual(hour["successPercent"], 33.333, places=2)
        self.assertEqual(hour["p95Ms"], 900.0)
        self.assertGreater(hour["burnRate"], 1)
        self.assertEqual(slo["status"], "BREACHED")
        found = self.ok(self.client.get("/api/production/tracking/search?correlationId=order-"))
        self.assertEqual(found["count"], 3)
        failed = self.ok(self.client.get("/api/production/tracking/search?status=failed"))
        self.assertEqual([value["correlationId"] for value in failed["results"]], ["order-2"])
        timeline = self.ok(self.client.get(f"/api/production/tracking/{item['id']}/jobs/order-1"))
        self.assertEqual([value["activityId"] for value in timeline["activities"]], ["parse", "send"])
        self.assertEqual(timeline["status"], "SUCCEEDED")
        self.assertEqual(self.client.get("/api/production/tracking/search?correlationId=%25").json()["count"], 0)
        channel = self.ok(self.client.post("/api/production/notification-channels", json={"name": "x", "type": "webhook", "url": "http://127.0.0.1:9/x"}))
        self.ok(self.client.post("/api/production/alert-rules", json={"name": "Errors", "metric": "error-rate", "threshold": 10,
                                                                     "minEvents": 1, "channelIds": [channel["id"]]}))
        self.ok(self.client.post("/api/production/alert-rules", json={"name": "Burn", "metric": "slo-burn-rate", "threshold": 2}))
        alert_rules.evaluate()
        firing = {value["metric"]: value for value in self.ok(self.client.get("/api/production/alert-incidents?status=FIRING"))}
        self.assertEqual(firing["error-rate"]["lastValue"], 25.0)
        self.assertIn("slo-burn-rate", firing)


class RolloutTests(ProductionTestCase):
    def setUp(self):
        super().setUp()
        self.remote_plane()
        self.upload("1.2.3")
        self.upload("1.2.4")
        self.first, self.second = self.deploy(), self.deploy()

    def create(self, **extra):
        body = {"targetPackageId": "orders:1.2.4", "deploymentIds": [self.first["id"], self.second["id"]],
                "strategy": "canary", "bakeSeconds": 0, "healthTimeoutSeconds": 300, **extra}
        return self.ok(self.client.post("/api/production/rollouts", json=body))

    def rollout(self, rollout_id):
        return self.ok(self.client.get(f"/api/production/rollouts/{rollout_id}"))

    def test_canary_waves_wait_for_fresh_health_and_succeed(self):
        rollout = self.create()
        self.assertEqual([wave["deploymentIds"] for wave in rollout["waves"]], [[self.first["id"]], [self.second["id"]]])
        self.run_ticks()
        current = self.rollout(rollout["id"])
        self.assertEqual(current["waves"][0]["status"], "BAKING")
        self.assertEqual(self.stored(self.first["id"])["packageId"], "orders:1.2.4")
        self.assertEqual(self.stored(self.second["id"])["packageId"], "orders:1.2.3")
        health = [result for result in current["waves"][0]["gateResults"] if result["gate"] == "health"][0]
        self.assertIsNone(health["passed"])  # the pre-upgrade HEALTHY report does not count
        self.report(self.first["id"], "HEALTHY")
        self.run_ticks()
        self.assertEqual(self.rollout(rollout["id"])["waves"][1]["status"], "BAKING")
        self.report(self.second["id"], "HEALTHY")
        self.run_ticks()
        current = self.rollout(rollout["id"])
        self.assertEqual(current["status"], "SUCCEEDED", current["events"])
        self.assertEqual(self.stored(self.second["id"])["packageId"], "orders:1.2.4")
        actions = [entry["event"]["action"] for entry in self.ok(self.client.get("/api/production/audit-ledger?action=rollout"))["entries"]]
        self.assertIn("rollout.succeed", actions)

    def test_failed_health_gate_rolls_back_automatically(self):
        rollout = self.create()
        self.run_ticks()
        self.report(self.first["id"], "UNHEALTHY")
        self.run_ticks()
        current = self.rollout(rollout["id"])
        self.assertEqual(current["status"], "ROLLED_BACK", current["events"])
        self.assertEqual(current["waves"][0]["status"], "FAILED")
        self.assertEqual(current["waves"][1]["status"], "SKIPPED")
        self.assertEqual(self.stored(self.first["id"])["packageId"], "orders:1.2.3")
        self.assertEqual(self.stored(self.second["id"])["packageId"], "orders:1.2.3")
        self.assertEqual(current["deployments"][self.first["id"]]["status"], "ROLLED_BACK")

    def test_health_timeout_fails_and_manual_rollback_when_auto_rollback_is_off(self):
        rollout = self.create(healthTimeoutSeconds=0, autoRollback=False, strategy="all-at-once")
        self.run_ticks()
        current = self.rollout(rollout["id"])
        self.assertEqual(current["status"], "FAILED")
        self.assertEqual(self.stored(self.first["id"])["packageId"], "orders:1.2.4")
        self.ok(self.client.post(f"/api/production/rollouts/{rollout['id']}/rollback", json={"comment": "revert"}))
        self.run_ticks()
        self.assertEqual(self.rollout(rollout["id"])["status"], "ROLLED_BACK")
        self.assertEqual(self.stored(self.first["id"])["packageId"], "orders:1.2.3")

    def test_approval_between_waves_promote_and_abort(self):
        rollout = self.create(approvalBetweenWaves=True)
        self.run_ticks()
        self.report(self.first["id"], "HEALTHY")
        self.run_ticks()
        self.assertEqual(self.rollout(rollout["id"])["status"], "WAITING_APPROVAL")
        self.assertEqual(self.client.post(f"/api/production/rollouts/{rollout['id']}/promote").status_code, 200)
        self.assertEqual(self.client.post(f"/api/production/rollouts/{rollout['id']}/promote").status_code, 409)
        self.run_ticks()
        self.assertEqual(self.rollout(rollout["id"])["waves"][1]["status"], "BAKING")
        self.ok(self.client.post(f"/api/production/rollouts/{rollout['id']}/abort", json={"comment": "stop", "rollback": True}))
        self.run_ticks()
        self.assertEqual(self.rollout(rollout["id"])["status"], "ROLLED_BACK")
        self.assertEqual(self.stored(self.second["id"])["packageId"], "orders:1.2.3")

    def test_validation_rejects_conflicts(self):
        waves = self.client.post("/api/production/rollouts", json={"targetPackageId": "orders:1.2.4", "deploymentIds": [self.first["id"]],
                                                                   "waves": [[self.second["id"]]]})
        self.assertEqual(waves.status_code, 422)
        self.create()
        conflict = self.client.post("/api/production/rollouts", json={"targetPackageId": "orders:1.2.4", "deploymentIds": [self.first["id"]]})
        self.assertEqual(conflict.status_code, 409)
        self.assertIn("already in rollout", conflict.text)
        same = self.client.post("/api/production/rollouts", json={"targetPackageId": "orders:1.2.3", "deploymentIds": [self.first["id"]]})
        self.assertEqual(same.status_code, 409)

    def test_change_freeze_blocks_changes_and_rollout_waves_until_override(self):
        window = self.window(freezeChanges=True, suppressAlerts=False)
        blocked = self.client.post(f"/api/deployments/{self.first['id']}/restart")
        self.assertEqual(blocked.status_code, 423)
        self.assertEqual(blocked.json()["maintenanceWindowId"], window["id"])
        self.assertEqual(self.client.post("/api/production/rollouts", json={"targetPackageId": "orders:1.2.4",
                                                                            "deploymentIds": [self.first["id"]]}).status_code, 423)
        self.assertNotEqual(self.client.post(f"/api/deployments/{self.first['id']}/restart",
                                             headers={"X-MINA-Freeze-Override": "hotfix INC-42"}).status_code, 423)
        self.assertNotEqual(self.client.post(f"/api/deployments/{self.second['id']}/stop").status_code, 423)
        ledger = self.ok(self.client.get("/api/production/audit-ledger?action=freeze.override"))
        self.assertEqual(ledger["total"], 1)
        self.ok(self.client.post(f"/api/production/maintenance-windows/{window['id']}/cancel"))
        self.ok(self.client.post(f"/api/deployments/{self.second['id']}/start"))
        self.report(self.first["id"], "HEALTHY")
        self.report(self.second["id"], "HEALTHY")
        rollout = self.create()
        self.window(freezeChanges=True, suppressAlerts=False, deploymentIds=[self.first["id"]])
        self.run_ticks()
        current = self.rollout(rollout["id"])
        self.assertEqual(current["waves"][0]["status"], "DEPLOYING")
        self.assertIn("change freeze", current["events"][-1]["message"])
        self.assertEqual(self.stored(self.first["id"])["packageId"], "orders:1.2.3")


class PromotionTests(ProductionTestCase):
    def test_four_eyes_promotion_executes_a_rollout_and_records_history(self):
        self.remote_plane()
        team = self.ok(self.client.post("/api/teams", json={
            "id": "payments", "name": "Payments", "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}],
            "initialAccessKey": {"name": "release-bot", "principalId": "bob", "roles": ["Application Manager", "Release Approver"]}}))
        manager = {"X-Admin-Key": team["initialAccessKey"]["token"]}
        approver = {"X-Admin-Key": self.ok(self.client.post("/api/teams/payments/tokens", json={
            "name": "alice", "principalId": "alice", "roles": ["Release Approver"]}))["token"]}
        viewer = {"X-Admin-Key": self.ok(self.client.post("/api/teams/payments/tokens", json={
            "name": "viewer", "principalId": "vic", "roles": ["Application Viewer"]}))["token"]}
        self.ok(self.client.put("/api/production/promotion-pipeline", json={"stages": [
            {"name": "dev", "environment": "dev", "requiredApprovals": 0},
            {"name": "prod", "environment": "production", "requiredApprovals": 1,
             "rollout": {"strategy": "all-at-once", "bakeSeconds": 0}}]}))
        self.upload("1.2.3", headers=manager)
        self.upload("1.2.4", headers=manager)
        self.deploy("1.2.4", "dev", headers=manager)
        production_item = self.deploy("1.2.3", "production", headers=manager)
        promotion = self.ok(self.client.post("/api/production/promotions", headers=manager,
                                             json={"packageId": "orders:1.2.4", "toStage": "prod", "comment": "Q4 release"}))
        self.assertEqual(promotion["status"], "PENDING_APPROVAL")
        self.assertTrue(all(check["passed"] for check in promotion["checks"]), promotion["checks"])
        self.assertEqual(promotion["targetDeploymentIds"], [production_item["id"]])
        duplicate = self.client.post("/api/production/promotions", headers=manager, json={"packageId": "orders:1.2.4", "toStage": "prod"})
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(self.client.post(f"/api/production/promotions/{promotion['id']}/execute", headers=manager).status_code, 409)
        self.assertEqual(self.client.post(f"/api/production/promotions/{promotion['id']}/approve", headers=manager).status_code, 403)
        self.assertEqual(self.client.post(f"/api/production/promotions/{promotion['id']}/approve", headers=viewer).status_code, 403)
        approved = self.ok(self.client.post(f"/api/production/promotions/{promotion['id']}/approve", headers=approver,
                                            json={"comment": "CAB-17 approved"}))
        self.assertEqual(approved["status"], "APPROVED")
        self.assertEqual(approved["approvals"][0]["by"]["principalId"], "alice")
        executing = self.ok(self.client.post(f"/api/production/promotions/{promotion['id']}/execute", headers=manager))
        self.assertEqual(executing["status"], "EXECUTING")
        self.run_ticks()
        self.report(production_item["id"], "HEALTHY")
        self.run_ticks()
        final = self.ok(self.client.get(f"/api/production/promotions/{promotion['id']}", headers=manager))
        self.assertEqual(final["status"], "PROMOTED", final)
        self.assertEqual(self.stored(production_item["id"])["packageId"], "orders:1.2.4")
        self.assertEqual([entry["event"] for entry in final["history"]], ["requested", "approved", "executing", "promoted"])
        actions = {entry["event"]["action"] for entry in self.ok(self.client.get("/api/production/audit-ledger?action=promotion"))["entries"]}
        self.assertTrue({"promotion.request", "promotion.approve", "promotion.execute", "promotion.promoted"} <= actions)
        self.assertTrue(audit_ledger.verify()["valid"])

    def test_checks_block_promotion_without_a_healthy_source(self):
        self.remote_plane()
        self.upload("1.2.3")
        self.upload("1.2.4")
        self.deploy("1.2.3", "production")
        promotion = self.ok(self.client.post("/api/production/promotions", json={"packageId": "orders:1.2.4", "toStage": "production"}))
        checks = {check["check"]: check["passed"] for check in promotion["checks"]}
        self.assertFalse(checks["source-healthy"])
        self.assertTrue(checks["target-deployments"])
        self.assertEqual(self.client.post(f"/api/production/promotions/{promotion['id']}/approve").status_code, 403)  # self-approval
        self.ok(self.client.post(f"/api/production/promotions/{promotion['id']}/cancel"))
        self.assertEqual(self.client.delete(f"/api/production/promotions/{promotion['id']}").status_code, 405)


class OperationsTests(ProductionTestCase):
    def test_drift_reports_pending_configuration_and_reconciles_it(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        self.ok(self.client.put(f"/api/deployments/{item['id']}/configuration", json={"instances": 2, "redeploy": False}))
        drift = self.ok(self.client.get("/api/production/drift"))
        self.assertEqual(drift["deployments"][0]["findings"][0]["kind"], "configuration-pending")
        before = self.stored(item["id"])["runtimeGeneration"]
        result = self.ok(self.client.post(f"/api/production/drift/{item['id']}/reconcile"))
        self.assertEqual(result["action"], "redeploy")
        self.assertNotIn("configurationPending", self.stored(item["id"]))
        self.assertNotEqual(self.stored(item["id"])["runtimeGeneration"], before)

    def test_state_backup_round_trip_validates_and_snapshots_before_restore(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        created = self.ok(self.client.post("/api/production/backups"))
        listing = self.ok(self.client.get("/api/production/backups"))
        self.assertEqual(listing["backups"][0]["name"], created["name"])
        archive = self.client.get(f"/api/production/backups/{created['name']}").content
        with zipfile.ZipFile(io.BytesIO(archive)) as backup:
            names = set(backup.namelist())
        self.assertIn("deployments.json", names)
        self.assertIn("secrets.json", names)
        self.assertNotIn(".secret.key", names)
        self.assertIn("production/audit-ledger.jsonl", names)
        # Change state, then restore it.
        self.ok(self.client.post(f"/api/deployments/{item['id']}/stop"))
        self.ok(self.client.post(f"/api/deployments/{item['id']}/undeploy"))
        self.ok(self.client.delete(f"/api/deployments/{item['id']}"))
        dry = self.ok(self.client.post("/api/production/backups/restore", files={"file": ("b.zip", archive, "application/zip")}))
        self.assertTrue(dry["dryRun"])
        self.assertIn("deployments.json", dry["replaces"])
        self.assertFalse(any(value["id"] == item["id"] for value in main.read_json(main.DEPLOYMENTS_FILE, [])))
        result = self.ok(self.client.post("/api/production/backups/restore?dryRun=false", files={"file": ("b.zip", archive, "application/zip")}))
        self.assertTrue(result["safetySnapshot"].endswith("-pre-restore.zip"))
        self.assertTrue(any(value["id"] == item["id"] for value in main.read_json(main.DEPLOYMENTS_FILE, [])))
        self.assertTrue(audit_ledger.verify()["valid"])
        # Tampered and unsafe archives are rejected.
        tampered = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(archive)) as source, zipfile.ZipFile(tampered, "w") as target:
            for info in source.infolist():
                data = source.read(info.filename)
                target.writestr(info.filename, b"[]" if info.filename == "deployments.json" else data)
        response = self.client.post("/api/production/backups/restore", files={"file": ("t.zip", tampered.getvalue(), "application/zip")})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Checksum", response.text)
        unsafe = io.BytesIO()
        with zipfile.ZipFile(unsafe, "w") as target:
            target.writestr("../evil.json", b"{}")
            target.writestr(cp_backup.MANIFEST, json.dumps({"format": cp_backup.FORMAT, "version": 1,
                                                            "files": {"../evil.json": hashlib.sha256(b"{}").hexdigest()}}))
        response = self.client.post("/api/production/backups/restore?dryRun=false", files={"file": ("u.zip", unsafe.getvalue(), "application/zip")})
        self.assertEqual(response.status_code, 400)
        self.assertFalse((Path(self.temporary.name).parent / "evil.json").exists())

    def test_overview_summarizes_production_state_for_each_team(self):
        self.remote_plane()
        overview = self.ok(self.client.get("/api/production/overview"))
        self.assertIn("alerts", overview)
        self.assertEqual(overview["rollouts"]["active"], 0)
        self.assertEqual(self.client.get("/api/production/overview", headers={"X-Admin-Key": "wrong"}).status_code, 401)


if __name__ == "__main__":
    unittest.main()
