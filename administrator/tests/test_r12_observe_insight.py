"""Insight hub (/api/insight/*): executions, logs, dashboards, topology, endpoint checks and reports.

State lives in a temporary data folder; endpoint checks only contact servers
started on 127.0.0.1 by the test (and an address the module refuses to contact).
"""
import csv
import io
import json
import socket
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from administrator.app import (activity_metrics, failed_jobs, insight_logs, insight_reports, insight_topology, main,
                               observability_hub, ops_common, production, runtime_ops)

TECH = "technology-team"
TASKS = [{"id": "orders", "name": "Orders", "kind": "starter", "starter": True, "activityCount": 2,
          "activities": [{"id": "receive", "name": "Receive", "type": "jms"}, {"id": "send", "name": "Send", "type": "rest"}]}]

PROJECT_PY = '''
from .engine.models import EnvironmentProperty, Project, SharedResource

def build_project():
    return Project(id="p", name="P",
        properties={"dev": [EnvironmentProperty(key="DB_HOST", value="db.internal", data_type="string"),
                            EnvironmentProperty(key="DB_PASSWORD", value="", data_type="password")]},
        resources=[SharedResource(id="db", type="jdbc", name="Orders DB",
                                  config={"url": "jdbc:postgresql://${DB_HOST}:5432/orders", "password": "${DB_PASSWORD}"}),
                   SharedResource(id="vault", type="http", name="Vault", config={"url": "${VAULT_URL}"})],
        tasks=[])
'''


def now_iso(offset_seconds=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)).isoformat(timespec="microseconds")


def closed_port():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


class Listener:
    """A TCP server on 127.0.0.1 that accepts and closes connections."""

    def __init__(self):
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(16)
        self.port = self.server.getsockname()[1]
        self.running = True
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while self.running:
            try:
                connection, _ = self.server.accept()
            except OSError:
                return
            connection.close()

    def close(self):
        self.running = False
        self.server.close()


class InsightTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.temporary.name)
        main.DATA_DIR = root / "control"
        main.PACKAGES_DIR, main.STAGING_DIR, main.LOGS_DIR = main.DATA_DIR / "packages", main.DATA_DIR / "staging", main.DATA_DIR / "logs"
        for name, file in (("DEPLOYMENTS_FILE", "deployments.json"), ("PACKAGES_FILE", "packages.json"), ("MACHINES_FILE", "machines.json"),
                           ("SECRETS_FILE", "secrets.json"), ("AUDIT_FILE", "audit.json"), ("KEY_FILE", ".secret.key"),
                           ("CAPABILITIES_FILE", "capabilities.json"), ("RESOURCES_FILE", "resources.json"),
                           ("PRINCIPALS_FILE", "principals.json"), ("TEAMS_FILE", "teams.json"), ("TOKENS_FILE", "access-tokens.json"),
                           ("REVISIONS_FILE", "revisions.json"), ("TELEMETRY_FILE", "telemetry-history.json"),
                           ("ALERTS_FILE", "alerts.json"), ("PROCESS_STATES_FILE", "process-states.json")):
            setattr(main, name, main.DATA_DIR / file)
        for target, name, value in ((main, "API_KEY", "admin-test-key"), (main, "ALLOW_ADMIN_KEY_FOR_AGENTS", False),
                                    (main, "ALLOW_DELIVERY_TEAMS_ON_LOCALHOST", False)):
            patcher = patch.object(target, name, value); patcher.start(); self.addCleanup(patcher.stop)
        for mapping in (production.SETTINGS, runtime_ops.SETTINGS, observability_hub.SETTINGS):
            patcher = patch.dict(mapping, {"loops": False}); patcher.start(); self.addCleanup(patcher.stop)
        patcher = patch.dict(insight_topology.SETTINGS, {"timeoutSeconds": 2.0}); patcher.start(); self.addCleanup(patcher.stop)
        ops_common.clear_status()
        insight_logs.clear_cache()
        insight_topology.clear_cache()
        self.client_context = TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 50000),
                                         headers={"X-Admin-Key": "admin-test-key"})
        self.client = self.client_context.__enter__()

    def tearDown(self):
        self.client_context.__exit__(None, None, None)
        self.temporary.cleanup()

    # ------------------------------------------------------------------ helpers
    def ok(self, response, *codes):
        self.assertIn(response.status_code, codes or (200,), response.text)
        return response.json() if "json" in response.headers.get("content-type", "") else response

    def remote_plane(self):
        self.ok(self.client.post("/api/data-planes", json={"id": "remote", "name": "remote", "type": "agent",
                                                           "namespaces": ["orders"], "provisionRuntime": True}))

    def team(self):
        """A delivery team with an Application Manager and an Application Viewer key."""
        self.remote_plane()
        team = self.ok(self.client.post("/api/teams", json={"id": "payments", "name": "Payments",
                                                           "namespaceScopes": [{"dataPlaneId": "remote", "namespace": "orders"}],
                                                           "initialAccessKey": {"name": "ci", "roles": ["Application Manager"]}}))
        viewer = self.ok(self.client.post("/api/teams/payments/tokens", json={"name": "viewer", "principalId": "vic",
                                                                              "roles": ["Application Viewer"]}))
        return {"X-Admin-Key": team["initialAccessKey"]["token"]}, {"X-Admin-Key": viewer["token"]}

    def package(self, artifact, team=TECH, *, resources=None, profile=None, project_py=None):
        storage = Path(artifact) / "1.0.0" if team == TECH else Path(team) / artifact / "1.0.0"
        root = main.PACKAGES_DIR / storage
        (root / "environments").mkdir(parents=True, exist_ok=True)
        manifest = {"format": "mina-deployment", "formatVersion": 2, "artifact": artifact, "version": "1.0.0", "applicationName": artifact,
                    "target": "on-prem", "environments": ["dev"], "starterTaskIds": ["orders"], "taskInventory": TASKS}
        (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (root / "environments" / "dev.json").write_text(json.dumps(profile or []), encoding="utf-8")
        for resource in resources or []:
            path = root / "application" / "resources" / resource["type"] / f"{resource['id']}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(resource), encoding="utf-8")
        if project_py:
            (root / "application").mkdir(parents=True, exist_ok=True)
            (root / "application" / "project.py").write_text(project_py, encoding="utf-8")
        packages = main.read_json(main.PACKAGES_FILE, [])
        packages.append({**manifest, "packageId": f"{artifact}:1.0.0", "teamId": team, "storagePath": str(storage),
                         "receivedAt": now_iso(), "status": "VALIDATED"})
        main.write_json(main.PACKAGES_FILE, packages)

    def deployment(self, deployment_id, artifact, team=TECH, *, application=None, log_lines=None, plane="remote"):
        instances = []
        if log_lines is not None:
            log = main.LOGS_DIR / f"{deployment_id}.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
            instances.append({"id": f"{deployment_id}-1", "state": "RUNNING", "log": str(log)})
        item = {"id": deployment_id, "application": application or artifact, "environment": "dev", "packageId": f"{artifact}:1.0.0",
                "teamId": team, "dataPlaneId": plane, "machine": plane, "namespace": "orders", "state": "RUNNING",
                "instances": instances, "desiredInstances": 1, "createdAt": now_iso()}
        values = main.read_json(main.DEPLOYMENTS_FILE, [])
        values.append(item)
        main.write_json(main.DEPLOYMENTS_FILE, values)
        return item

    def timings(self, deployment_id, rows):
        path = main.metrics_path()
        activity_metrics.set_enabled(path, deployment_id, True, now_iso(-7200))
        with activity_metrics.database(path) as connection:
            connection.executemany(
                "INSERT INTO timings (deployment,time,instance,task,activity,name,type,operation,correlation,failed,duration) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [(deployment_id, time, "i-1", task, activity, activity.title(), "rest", "", correlation, failed, duration)
                 for time, task, activity, correlation, failed, duration in rows])

    def audit_actions(self):
        return [entry.get("action") for entry in main.read_json(main.AUDIT_FILE, [])]


class LogTests(InsightTestCase):
    def test_search_filters_redacts_exports_and_respects_teams(self):
        lines = [json.dumps({"time": now_iso(-30), "level": "INFO", "kind": "activity", "taskId": "orders", "correlationId": "order-1",
                             "message": "Order received"}),
                 json.dumps({"time": now_iso(-20), "level": "ERROR", "kind": "activity", "taskId": "orders", "correlationId": "order-1",
                             "message": "Partner rejected", "password": "s3cr3t-value", "headers": {"Authorization": "Bearer abcdef123456"}}),
                 f"{now_iso(-10)} WARNING connecting to https://bob:hunter2@partner.example/api token=tok-777",
                 "  File \"engine.py\", line 3, in run"]
        self.deployment("dep-a", "orders", log_lines=lines)
        main.save_remote_logs("dep-a", [{"instanceId": "remote-1", "lines": [json.dumps({"time": now_iso(-5), "level": "INFO",
                                                                                         "message": "remote heartbeat ok"})]}])
        result = self.ok(self.client.get("/api/insight/logs"))
        self.assertEqual(result["total"], 5)
        self.assertEqual({source["kind"] for source in result["sources"]}, {"worker-log", "agent-tail"})
        self.assertEqual(result["entries"][0]["message"], "remote heartbeat ok")  # newest first
        text = json.dumps(result)
        for secret in ("s3cr3t-value", "abcdef123456", "hunter2", "tok-777"):
            self.assertNotIn(secret, text)
        traceback = next(entry for entry in result["entries"] if "engine.py" in entry["raw"])
        self.assertTrue(traceback["inferredTime"])
        self.assertEqual(traceback["level"], "WARNING")
        errors = self.ok(self.client.get("/api/insight/logs?level=ERROR"))
        self.assertEqual([entry["message"] for entry in errors["entries"]], ["Partner rejected"])
        warnings = self.ok(self.client.get("/api/insight/logs?level=WARNING"))
        self.assertEqual(warnings["total"], 3)
        correlated = self.ok(self.client.get("/api/insight/logs?correlationId=order-1"))
        self.assertEqual(correlated["total"], 2)
        texts = self.ok(self.client.get("/api/insight/logs?q=PARTNER"))
        self.assertEqual(texts["total"], 2)
        since = self.ok(self.client.get("/api/insight/logs", params={"since": now_iso(-15)}))
        self.assertEqual(since["total"], 3)  # the warning, its traceback line (inherits the time) and the remote line
        self.assertEqual(self.client.get("/api/insight/logs?level=LOUD").status_code, 422)
        newest = self.ok(self.client.get("/api/insight/logs?limit=1"))
        self.assertEqual((newest["total"], newest["truncated"], newest["entries"][0]["message"]), (5, True, "remote heartbeat ok"))
        exported = self.client.get("/api/insight/logs/export?format=ndjson&level=INFO")
        self.assertEqual(exported.status_code, 200)
        rows = [json.loads(line) for line in exported.text.splitlines()]
        self.assertEqual(len(rows), 5)
        self.assertLessEqual(rows[0]["time"], rows[-1]["time"])  # oldest first in downloads
        self.assertNotIn("s3cr3t-value", exported.text)
        self.assertIn("insight.logs.export", self.audit_actions())
        manager, _ = self.team()
        self.assertEqual(self.ok(self.client.get("/api/insight/logs", headers=manager))["total"], 0)
        self.assertEqual(self.client.get("/api/insight/logs?deploymentId=dep-a", headers=manager).status_code, 404)

    def test_redaction_helpers(self):
        self.assertEqual(insight_logs.redact_text('{"apiKey": "k-123", "user": "a"}'), '{"apiKey": "***", "user": "a"}')
        self.assertEqual(insight_logs.redact_text("ldap://cn:pw@host"), "ldap://***@host")
        self.assertEqual(insight_logs.redact_value({"Client_Secret": "x", "list": [{"token": "y"}], "tokens": 3}),
                         {"Client_Secret": "***", "list": [{"token": "***"}], "tokens": "***"})
        self.assertEqual(insight_logs.redact_text("processed 5 tokens"), "processed 5 tokens")


class ExecutionTests(InsightTestCase):
    def setUp(self):
        super().setUp()
        self.package("orders")
        self.item = self.deployment("dep-a", "orders", log_lines=[
            json.dumps({"time": now_iso(-100), "level": "ERROR", "correlationId": "order-2", "message": "send failed"})])
        self.timings("dep-a", [(now_iso(-300), "orders", "receive", "order-1", 0, 4.0), (now_iso(-299), "orders", "send", "order-1", 0, 6.0),
                               (now_iso(-200), "orders", "receive", "order-2", 0, 5.0), (now_iso(-199), "orders", "send", "order-2", 1, 50.0)])
        failed_jobs.ingest(self.item, [
            {"id": "job-2", "taskId": "orders", "correlationId": "order-2", "failedAt": now_iso(-199), "fault": {"message": "E503"},
             "inputEncoding": "json", "input": {"order": 2, "password": "pw-123"}},
            {"id": "job-3", "taskId": "orders", "correlationId": "order-3", "failedAt": now_iso(-50), "fault": {"message": "Timeout"},
             "inputEncoding": "json", "input": {"order": 3}}])

    def test_search_merges_timing_and_failed_jobs(self):
        result = self.ok(self.client.get("/api/insight/executions"))
        self.assertEqual([row["correlationId"] for row in result["items"]], ["order-3", "order-2", "order-1"])
        self.assertEqual(result["total"], 3)
        by_id = {row["correlationId"]: row for row in result["items"]}
        self.assertEqual(by_id["order-3"]["source"], "failed-job")
        self.assertEqual(by_id["order-2"]["status"], "FAILED")
        self.assertEqual(by_id["order-2"]["failedJob"]["id"], "job-2")
        self.assertTrue(by_id["order-2"]["failedJob"]["replayable"])
        self.assertEqual(by_id["order-1"]["activityCount"], 2)
        failed = self.ok(self.client.get("/api/insight/executions?status=failed"))
        self.assertEqual({row["correlationId"] for row in failed["items"]}, {"order-2", "order-3"})
        succeeded = self.ok(self.client.get("/api/insight/executions?status=succeeded"))
        self.assertEqual([row["correlationId"] for row in succeeded["items"]], ["order-1"])
        prefix = self.ok(self.client.get("/api/insight/executions?correlationId=order-1"))
        self.assertEqual(prefix["total"], 1)
        paged = self.ok(self.client.get("/api/insight/executions?limit=1&offset=1"))
        self.assertEqual([row["correlationId"] for row in paged["items"]], ["order-2"])
        by_application = self.ok(self.client.get("/api/insight/executions?application=nothing"))
        self.assertEqual(by_application["total"], 0)
        self.assertEqual(self.client.get("/api/insight/executions?status=odd").status_code, 422)

    def test_detail_with_timeline_failed_job_logs_and_redacted_snapshot(self):
        detail = self.ok(self.client.get("/api/insight/executions/dep-a?correlationId=order-2"))
        self.assertEqual(detail["status"], "FAILED")
        self.assertEqual([event["activityId"] for event in detail["activities"]], ["receive", "send"])
        self.assertEqual(detail["failedJobs"][0]["id"], "job-2")
        self.assertNotIn("inputSnapshot", detail["failedJobs"][0])
        self.assertNotIn("sealedInput", json.dumps(detail))
        self.assertEqual(detail["logs"][0]["message"], "send failed")
        snapshot = self.ok(self.client.get("/api/insight/executions/dep-a?correlationId=order-2&includeInput=true"))
        self.assertEqual(snapshot["failedJobs"][0]["inputSnapshot"], {"order": 2, "password": "***"})
        self.assertIn("failed-job.view", self.audit_actions())
        self.assertEqual(self.client.get("/api/insight/executions/dep-a?correlationId=missing").status_code, 404)
        manager, _ = self.team()
        self.assertEqual(self.client.get("/api/insight/executions/dep-a?correlationId=order-2", headers=manager).status_code, 404)
        self.assertEqual(self.ok(self.client.get("/api/insight/executions", headers=manager))["total"], 0)


class DashboardTests(InsightTestCase):
    def test_series_totals_and_task_breakdown(self):
        self.package("orders")
        self.deployment("dep-a", "orders")
        self.timings("dep-a", [(now_iso(-600), "orders", "receive", "c1", 0, 10.0), (now_iso(-590), "orders", "send", "c1", 0, 20.0),
                               (now_iso(-60), "orders", "receive", "c2", 1, 100.0), (now_iso(-30), "audit", "write", "c3", 0, 5.0)])
        board = self.ok(self.client.get("/api/insight/dashboard?window=1h"))
        self.assertEqual(board["totals"]["jobs"], 3)
        self.assertEqual(board["totals"]["failed"], 1)
        self.assertEqual(sum(point["jobs"] for point in board["series"]), 3)
        self.assertEqual(len(board["series"]), observability_hub.SERIES_POINTS)
        self.assertEqual(board["deployments"][0]["jobs"]["jobs"], 3)
        self.assertIsNone(board["tasks"])
        focused = self.ok(self.client.get("/api/insight/dashboard?window=1h&deploymentId=dep-a"))
        tasks = {row["taskId"]: row for row in focused["tasks"]}
        self.assertEqual(tasks["orders"]["jobs"], 2)
        self.assertEqual(tasks["orders"]["failed"], 1)
        self.assertEqual(tasks["audit"]["jobs"], 1)
        self.assertEqual(self.client.get("/api/insight/dashboard?window=2y").status_code, 422)
        overview = self.ok(self.client.get("/api/insight/overview"))
        self.assertEqual(overview["jobs24h"], 3)
        self.assertEqual(overview["metricsEnabled"], 1)


class TopologyTests(InsightTestCase):
    def setUp(self):
        super().setUp()
        self.listener = Listener()
        self.addCleanup(self.listener.close)
        self.closed = closed_port()

    def seed(self, team=TECH):
        self.package("orders", team, profile=[{"key": "API_URL", "value": f"http://partner:pw@127.0.0.1:{self.listener.port}/v1?token=abc",
                                               "data_type": "string"}],
                     resources=[{"id": "api", "type": "http", "name": "Partner API", "config": {"url": "${API_URL}", "password": "x"}},
                                {"id": "ftp", "type": "sftp", "name": "Drop", "config": {"host": "127.0.0.1", "port": str(self.closed)}},
                                {"id": "meta", "type": "http", "name": "Metadata", "config": {"url": "http://169.254.169.254/latest"}},
                                {"id": "bus", "type": "kafka", "name": "Bus", "config": {"bootstrapServers": "k1.internal:9093,k2.internal"}}])
        self.package("billing", team, project_py=PROJECT_PY)
        self.deployment("dep-orders", "orders", team)
        self.deployment("dep-billing", "billing", team)

    def test_topology_is_derived_from_packages_without_credentials(self):
        self.seed()
        topology = self.ok(self.client.get("/api/insight/topology"))
        keys = {endpoint["key"] for endpoint in topology["endpoints"]}
        self.assertEqual(keys, {f"http://127.0.0.1:{self.listener.port}", f"sftp://127.0.0.1:{self.closed}", "http://169.254.169.254:80",
                                "tcp://k1.internal:9093", "tcp://k2.internal:9092", "postgresql://db.internal:5432"})
        text = json.dumps(topology)
        for secret in ("pw@", "token=abc", "partner:pw", "/v1"):
            self.assertNotIn(secret, text)
        billing = next(item for item in topology["deployments"] if item["id"] == "dep-billing")
        vault = next(resource for resource in billing["resources"] if resource["id"] == "vault")
        self.assertTrue(vault["setAtDeployTime"])
        self.assertEqual(billing["starters"][0]["kind"], "message")
        self.assertTrue(all(endpoint["status"] == "UNCHECKED" for endpoint in topology["endpoints"]))

    def test_checks_report_up_down_blocked_and_are_audited(self):
        self.seed()
        endpoints = {value["key"]: value["id"] for value in self.ok(self.client.get("/api/insight/endpoints"))["endpoints"]}
        wanted = [endpoints[f"http://127.0.0.1:{self.listener.port}"], endpoints[f"sftp://127.0.0.1:{self.closed}"],
                  endpoints["http://169.254.169.254:80"]]
        result = self.ok(self.client.post("/api/insight/endpoints/check", json={"endpointIds": wanted}))
        statuses = [result["results"][identifier]["status"] for identifier in wanted]
        self.assertEqual(statuses, ["UP", "DOWN", "BLOCKED"])
        self.assertIn("insight.endpoint.check", self.audit_actions())
        again = self.ok(self.client.post("/api/insight/endpoints/check", json={"endpointIds": wanted[:1]}))
        self.assertEqual(again["checked"], 0)  # checked moments ago: not contacted again
        self.assertEqual(again["skippedRecent"], 1)
        view = self.ok(self.client.get("/api/insight/endpoints"))
        up = next(value for value in view["endpoints"] if value["id"] == wanted[0])
        self.assertEqual(up["status"], "UP")
        self.assertEqual(len(up["history"]), 1)
        self.assertEqual(self.client.post("/api/insight/endpoints/check", json={"endpointIds": ["nope"]}).status_code, 404)

    def test_delivery_teams_check_only_their_endpoints_and_never_loopback(self):
        manager, viewer = self.team()
        self.seed(team="payments")
        endpoints = self.ok(self.client.get("/api/insight/endpoints", headers=manager))["endpoints"]
        self.assertEqual(len(endpoints), 6)
        identifier = next(value["id"] for value in endpoints if value["key"].startswith("http://127.0.0.1"))
        result = self.ok(self.client.post("/api/insight/endpoints/check", headers=manager, json={"endpointIds": [identifier]}))
        self.assertEqual(result["results"][identifier]["status"], "BLOCKED")
        self.assertEqual(self.client.post("/api/insight/endpoints/check", headers=viewer, json={"endpointIds": [identifier]}).status_code, 403)

    def test_endpoint_parsing(self):
        cases = {"jdbc:oracle:thin:@ora.internal:1522:ORCL": ("oracle", "ora.internal", 1522),
                 "jdbc:oracle:thin:@//ora.internal/svc": ("oracle", "ora.internal", 1521),
                 "jdbc:sqlserver://sql.internal;databaseName=x": ("sqlserver", "sql.internal", 1433),
                 "jdbc:mysql://user:pw@my.internal/db": ("mysql", "my.internal", 3306),
                 "amqps://mq.internal": ("amqps", "mq.internal", 5671)}
        for url, expected in cases.items():
            found, _ = insight_topology.endpoints_of({"type": "jdbc", "config": {"url": url}}, {})
            self.assertEqual([(value["scheme"], value["host"], value["port"]) for value in found], [expected], url)
        for resource_type, config, expected in (
                ("ems", {"serverUrl": "tcp://e1:7222,tcp://e2:7222"}, [("e1", 7222), ("e2", 7222)]),
                ("jms", {"serverUrl": "failover:(tcp://m1:61616,tcp://m2:61616)?randomize=false"}, [("m1", 61616), ("m2", 61616)]),
                ("amqp", {"hostPort": "q1:5671,q2"}, [("q1", 5671), ("q2", 5672)]),
                ("sap", {"applicationServerHost": "sap.example", "messageServerHost": "", "systemNumber": "01"}, [("sap.example", 3301)]),
                ("snowflake", {"account": "acme.eu-west-1"}, [("acme.eu-west-1.snowflakecomputing.com", 443)]),
                ("http", {"baseUrl": "https://api.example/login?next=https://other.example"}, [("api.example", 443)])):
            found, _ = insight_topology.endpoints_of({"type": resource_type, "config": config}, {})
            self.assertEqual([(row["host"], row["port"]) for row in found], expected)
        found, deploy_time = insight_topology.endpoints_of({"type": "smtp", "config": {"host": "%%SMTP_HOST%%"}}, {})
        self.assertEqual(found, [])
        self.assertTrue(deploy_time)
        found, _ = insight_topology.endpoints_of({"type": "smtp", "config": {"host": "%%SMTP_HOST%%"}}, {"SMTP_HOST": "mail.internal"})
        self.assertEqual([(value["host"], value["port"]) for value in found], [("mail.internal", 25)])
        # The forms Studio writes: a property, the short form for a connection, and one that refers to another.
        properties = {"connections.api.host": "api.internal", "alias": "${properties.connections.api.host}", "circle": "${properties.circle}"}
        for reference in ("${properties.connections.api.host}", "${connections.api.host}", "${properties.alias}"):
            found, missing = insight_topology.endpoints_of({"type": "http", "config": {"baseUrl": f"https://{reference}/v1"}}, properties)
            self.assertEqual([(value["host"], value["port"]) for value in found], [("api.internal", 443)], reference)
            self.assertFalse(missing, reference)
        found, missing = insight_topology.endpoints_of({"type": "smtp", "config": {"host": "${properties.gone}"}}, properties)
        self.assertEqual((found, bool(missing)), ([], True))
        insight_topology.endpoints_of({"type": "smtp", "config": {"host": "${properties.circle}"}}, properties)
        model = insight_topology.parse_python_project("import os\nos.system('x')\n" + PROJECT_PY + "\nSharedResource(id=open('x'))\n")
        self.assertEqual([resource["id"] for resource in model["resources"]], ["db", "vault"])
        self.assertEqual(model["properties"]["dev"][0]["key"], "DB_HOST")
        self.assertEqual(insight_topology.parse_python_project("def broken(:"), {"resources": [], "properties": {}})


class ReportTests(InsightTestCase):
    def setUp(self):
        super().setUp()
        self.package("orders")
        self.deployment("dep-a", "orders", application="=HYPERLINK(1)")
        self.timings("dep-a", [(now_iso(-600), "orders", "receive", "c1", 0, 10.0), (now_iso(-500), "orders", "receive", "c2", 1, 30.0)])
        self.ok(self.client.post("/api/production/slos", json={"name": "Orders", "deploymentId": "dep-a", "objectivePercent": 99.0}))

    def test_usage_report_json_and_csv(self):
        report = self.ok(self.client.get("/api/insight/reports/usage", params={"since": now_iso(-3600), "until": now_iso(60)}))
        row = report["deployments"][0]
        self.assertEqual((row["jobs"], row["failed"], row["successPercent"]), (2, 1, 50.0))
        self.assertEqual(row["slos"][0]["met"], False)
        self.assertEqual(report["totals"]["slosBreached"], 1)
        response = self.client.get("/api/insight/reports/usage", params={"since": now_iso(-3600), "until": now_iso(60), "format": "csv"})
        self.assertEqual(response.status_code, 200)
        rows = list(csv.reader(io.StringIO(response.text)))
        self.assertEqual(rows[1][0], "Application")
        self.assertEqual(rows[2][0], "'=HYPERLINK(1)")
        self.assertIn("insight.report.export", self.audit_actions())
        self.assertEqual(self.client.get("/api/insight/reports/usage", params={"since": now_iso(-200 * 86400)}).status_code, 422)

    def test_schedules_generate_store_and_respect_roles(self):
        manager, viewer = self.team()
        created = self.ok(self.client.post("/api/insight/report-schedules", json={"name": "Daily ops", "frequency": "daily", "hourUtc": 5}))
        self.assertIn("insight.report-schedule.create", self.audit_actions())
        self.assertEqual(self.client.post("/api/insight/report-schedules", headers=viewer, json={"name": "x"}).status_code, 403)
        self.assertEqual(self.client.post("/api/insight/report-schedules", headers=manager,
                                          json={"name": "x", "channelIds": ["c"]}).status_code, 403)
        self.assertEqual(self.ok(self.client.get("/api/insight/report-schedules", headers=manager)), [])
        due = datetime.fromisoformat(created["nextRunAt"]) + timedelta(minutes=1)
        self.assertEqual(insight_reports.tick(due), 1)
        self.assertEqual(insight_reports.tick(due), 0)  # moved to the next day
        stored = self.ok(self.client.get("/api/insight/reports"))
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["trigger"], "schedule")
        download = self.client.get(f"/api/insight/reports/{stored[0]['id']}/download")
        self.assertEqual(download.status_code, 200)
        self.assertIn("MINA usage and SLA report", download.text)
        self.assertEqual(self.client.get(f"/api/insight/reports/{stored[0]['id']}/download", headers=manager).status_code, 404)
        manual = self.ok(self.client.post(f"/api/insight/report-schedules/{created['id']}/run"))
        self.assertEqual(manual["trigger"], "manual")
        schedule = self.ok(self.client.get("/api/insight/report-schedules"))[0]
        self.assertEqual(schedule["lastStatus"], "GENERATED")
        own = self.ok(self.client.post("/api/insight/report-schedules", headers=manager, json={"name": "Team weekly", "frequency": "weekly"}))
        self.assertEqual([value["id"] for value in self.ok(self.client.get("/api/insight/report-schedules", headers=manager))], [own["id"]])
        self.ok(self.client.delete(f"/api/insight/report-schedules/{created['id']}"))
        self.assertIn("insight.report-schedule.delete", self.audit_actions())

    def test_next_run(self):
        base = datetime(2026, 12, 19, 10, 30, tzinfo=timezone.utc)  # a Saturday
        self.assertEqual(insight_reports.next_run({"hourUtc": 11}, base), datetime(2026, 12, 19, 11, tzinfo=timezone.utc))
        self.assertEqual(insight_reports.next_run({"hourUtc": 6}, base), datetime(2026, 12, 20, 6, tzinfo=timezone.utc))
        self.assertEqual(insight_reports.next_run({"hourUtc": 6, "frequency": "weekly", "weekday": 0}, base),
                         datetime(2026, 12, 21, 6, tzinfo=timezone.utc))


class ProfileDescriptorTests(unittest.TestCase):
    def test_an_updated_profile_keeps_json_and_boolean_values_readable_for_the_worker(self):
        import json, tempfile
        from pathlib import Path
        from unittest.mock import patch
        from administrator.app import main
        values = [{"key": "limits", "value": {"max": 5}, "data_type": "json"}, {"key": "on", "value": True, "data_type": "boolean"},
                  {"key": "name", "value": "it's", "data_type": "string"}, {"key": "none", "value": None, "data_type": "string"}]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            files = {"cloud": root / "deployment/cloud/configmap.yaml", "on-prem": root / "deployment/on-prem/environment.properties"}
            for path in (*files.values(), root / "environments/qa.json", root / "manifest.json"):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("kind: ConfigMap\ndata:\n  old: \"1\"\n" if path.suffix == ".yaml" else "{}", encoding="utf-8")
            with patch.object(main, "stored_package_path", return_value=root):
                for target in files:
                    main.update_stored_profile({"target": target}, "qa", values)
            self.assertEqual(files["on-prem"].read_text(encoding="utf-8").splitlines(), ['limits={"max": 5}', "on=true", "name=it's", "none="])
            lines = files["cloud"].read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[2:], ["  limits: " + json.dumps('{"max": 5}'), '  on: "true"', '  name: "it\'s"', '  none: ""'])

if __name__ == "__main__":
    unittest.main()
