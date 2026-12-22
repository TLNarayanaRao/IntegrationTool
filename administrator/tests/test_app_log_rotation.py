"""Log file limits of deployed applications (size of one file in MB, files kept).

Covers validation, the Control Plane default, team/role access, audit and
revisions, the environment a started localhost worker gets, start-time
rotation for engines that do not rotate themselves, log views and search
across rotated files, deployment cleanup, the agent record and the agent side.
"""
import io
import json
import os
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from administrator.agent.main import PythonAgent
from administrator.app import insight_logs, log_files, main
from administrator.tests.test_control_plane_audit_runtime import ControlPlaneAuditBase

FAKE_ENGINE = r'''
# Stand-in for the exported engine. Mentioning MINA_LOG_MAX_FILES marks it as an
# engine that writes and rotates its own log file (see administrator/app/log_files.py).
import json, os, pathlib, sys, time
settings = {key: value for key, value in os.environ.items() if key.startswith('MINA_LOG_')}
with open(os.environ['MINA_LOG_FILE'], 'a', encoding='utf-8') as stream:
    stream.write(json.dumps({'level': 'INFO', 'message': 'engine started', 'settings': settings}) + '\n')
print('stray print from the application', flush=True)
heartbeat = pathlib.Path(os.environ['MINA_WORKER_HEARTBEAT_FILE'])
while True:
    heartbeat.write_text(str(time.time()))
    time.sleep(0.2)
'''


def engine_package(marker=True):
    manifest = {"format": "mina-deployment", "formatVersion": 2, "artifact": "ledger", "version": "1.0.0",
                "applicationName": "Ledger", "applicationId": "ledger", "target": "on-prem", "environments": ["dev"],
                "starterTaskIds": ["main"], "includedTaskIds": ["main"], "runtime": "python-async-standalone",
                "pythonSource": {"entrypoint": "application/main.py", "formatVersion": 2},
                "taskInventory": [{"id": "main", "name": "Main", "kind": "starter", "starter": True, "activityCount": 0, "activities": []}]}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        for path in ("application/__init__.py", "application/config.py", "application/core.py", "application/registry.py"):
            archive.writestr(path, "# Python application\n")
        archive.writestr("application/main.py", FAKE_ENGINE if marker else FAKE_ENGINE.replace("MINA_LOG_MAX_FILES", "the new log variables"))
        archive.writestr("environments/dev.json", "[]")
    return output.getvalue()


class ValidationTests(unittest.TestCase):
    def test_sizes_and_counts(self):
        self.assertEqual(log_files.validate(5, 10), {"maxFileSizeMb": 5, "maxFiles": 10})
        self.assertEqual(log_files.validate(0.5, 1), {"maxFileSizeMb": 0.5, "maxFiles": 1})
        self.assertEqual(log_files.validate(1024, 100.0), {"maxFileSizeMb": 1024, "maxFiles": 100})
        self.assertEqual(log_files.validate(2.345, 3)["maxFileSizeMb"], 2.35)
        for size in (0, -1, 0.05, 1025, float("nan"), float("inf"), "10", True, None):
            with self.subTest(size=size), self.assertRaisesRegex(ValueError, "Log file size"):
                log_files.validate(size, 5)
        for files in (0, 101, 2.5, "5", False, None):
            with self.subTest(files=files), self.assertRaisesRegex(ValueError, "Log files kept"):
                log_files.validate(10, files)
        self.assertIsNone(log_files.normalize({"maxFileSizeMb": 0, "maxFiles": 5}))
        self.assertEqual(log_files.max_bytes({"maxFileSizeMb": 2, "maxFiles": 3}), 2 * 1024 * 1024)

    def test_engine_environment(self):
        environment = log_files.engine_environment(Path("logs/a-1.log"), {"maxFileSizeMb": 1.5, "maxFiles": 4})
        self.assertEqual(environment["MINA_LOG_MAX_BYTES"], str(int(1.5 * 1024 * 1024)))
        self.assertEqual((environment["MINA_LOG_MAX_FILES"], environment["MINA_LOG_BACKUP_COUNT"], environment["MINA_LOG_CONSOLE"]),
                         ("4", "3", "0"))
        self.assertTrue(Path(environment["MINA_LOG_FILE"]).is_absolute())
        self.assertEqual(log_files.console_path(Path("x/abcd1234-2.log")).name, "abcd1234-2.stdout")


class FileTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)

    def test_tail_reads_rotated_files_oldest_first_within_the_budget(self):
        log = self.root / "w-1.log"
        log.with_name("w-1.log.3").write_bytes("".join(f"three {n}\n" for n in range(3)).encode())
        log.with_name("w-1.log.2").write_bytes(b"two 0\ntwo 1\n")
        log.with_name("w-1.log.1").write_bytes(b"one 0\none 1")  # no final newline
        log.write_bytes(b"now 0\nnow 1\n")
        log.with_name("w-1.log.x").write_text("not rotated\n")
        log.with_name("w-1.log.rotating").write_text("in flight\n")
        self.assertEqual(log_files.tail_lines(log, 1 << 20),
                         ["three 0", "three 1", "three 2", "two 0", "two 1", "one 0", "one 1", "now 0", "now 1"])
        # A small budget starts at a line boundary inside an older file.
        self.assertEqual(log_files.tail_lines(log, len("now 0\nnow 1\n") + len("one 1") + 2), ["one 1", "now 0", "now 1"])
        self.assertEqual([path.name for path in log_files.family(log)], ["w-1.log", "w-1.log.1", "w-1.log.2", "w-1.log.3"])

    def test_rotation_at_start_shifts_prunes_and_truncates(self):
        log = self.root / "w-1.log"
        log.write_bytes(b"x" * 3000)
        log.with_name("w-1.log.1").write_bytes(b"older")
        log.with_name("w-1.log.7").write_bytes(b"beyond the new limit")
        log_files.rotate_at_start(log, 1024, 3)
        self.assertFalse(log.exists())
        self.assertEqual(log.with_name("w-1.log.1").read_bytes(), b"x" * 3000)
        self.assertEqual(log.with_name("w-1.log.2").read_bytes(), b"older")
        self.assertFalse(log.with_name("w-1.log.7").exists())
        log.write_bytes(b"small")
        log_files.rotate_at_start(log, 1024, 3)
        self.assertEqual(log.read_bytes(), b"small")
        log.write_bytes(b"y" * 3000)
        log_files.rotate_at_start(log, 1024, 1)  # one file: rotated files go, the oversized log starts again
        self.assertEqual(log_files.family(log), [])

    @unittest.skipUnless(os.name == "nt", "rename-while-open is a Windows restriction")
    def test_control_plane_reader_does_not_block_rotation_on_windows(self):
        log = self.root / "w-1.log"
        log.write_bytes(b"line\n")
        with log_files.open_shared(log) as stream:
            os.replace(log, log.with_name("w-1.log.1"))  # what the engine does while the console reads
            self.assertEqual(stream.read(), b"line\n")
        with self.assertRaises(FileNotFoundError):
            log_files.open_shared(log)

    def test_instance_files_match_only_this_deployments_workers(self):
        names = ["abcd1234-1.log", "abcd1234-1.log.1", "abcd1234-1.log.12", "abcd1234-1.stdout", "abcd1234-1.stdout.1",
                 "abcd1234-2.heartbeat", "abcd1234-1.log.rotating", "abcd1234-x.log", "abcd12345-1.log", "other-1.log"]
        for name in names:
            (self.root / name).write_text("x")
        self.assertEqual(sorted(path.name for path in log_files.instance_files(self.root, "abcd1234")), sorted(names[:7]))


class LoggingApiTests(ControlPlaneAuditBase):
    def setUp(self):
        super().setUp()
        insight_logs.clear_cache()

    def ok(self, response, code=200):
        self.assertEqual(response.status_code, code, response.text)
        return response.json()

    def test_deployment_limits_default_validation_audit_and_revision(self):
        item = self.deploy()
        view = self.ok(self.client.get(f"/api/deployments/{item['id']}/logging"))
        self.assertEqual((view["source"], view["effective"]), ("default", {"maxFileSizeMb": 10, "maxFiles": 5}))
        self.assertTrue(view["canEdit"] and view["canEditDefault"])
        self.assertIn("next starts", view["applies"])
        for body in ({"maxFileSizeMb": 0, "maxFiles": 5}, {"maxFileSizeMb": 5000, "maxFiles": 5}, {"maxFileSizeMb": 5, "maxFiles": 0},
                     {"maxFileSizeMb": 5, "maxFiles": 101}, {"maxFileSizeMb": 5, "maxFiles": 2.5}, {"maxFileSizeMb": "5", "maxFiles": 5}, {}):
            with self.subTest(body=body):
                self.ok(self.client.put(f"/api/deployments/{item['id']}/logging", json=body), 422)
        view = self.ok(self.client.put(f"/api/deployments/{item['id']}/logging", json={"maxFileSizeMb": 25, "maxFiles": 10}))
        self.assertEqual((view["source"], view["effective"]), ("deployment", {"maxFileSizeMb": 25, "maxFiles": 10}))
        self.assertEqual(self.stored(item["id"])["logging"], {"maxFileSizeMb": 25, "maxFiles": 10})
        audit = [entry for entry in main.read_json(main.AUDIT_FILE, []) if entry["action"] == "deployment.logging"]
        self.assertEqual(audit[-1]["detail"], "Control Plane default -> 25 MB x 10 files")
        revisions = self.ok(self.client.get(f"/api/revisions/deployment/{item['id']}"))
        self.assertEqual(revisions[0]["action"], "deployment.logging")
        # The Control Plane default changes deployments without their own limits only.
        other = self.client.post("/api/deployments", json={"packageId": "orders:1.2.3", "environment": "dev",
                                                           "secrets": {"DB_PASSWORD": "x"}}).json()
        self.ok(self.client.put("/api/app-logging/defaults", json={"maxFileSizeMb": 2.5, "maxFiles": 3}))
        self.assertEqual(self.ok(self.client.get("/api/app-logging/defaults"))["maxFileSizeMb"], 2.5)
        self.assertEqual(self.ok(self.client.get(f"/api/deployments/{other['id']}/logging"))["effective"], {"maxFileSizeMb": 2.5, "maxFiles": 3})
        self.assertEqual(self.ok(self.client.get(f"/api/deployments/{item['id']}/logging"))["effective"]["maxFiles"], 10)
        self.assertTrue(any(entry["action"] == "app-logging.defaults" for entry in main.read_json(main.AUDIT_FILE, [])))
        self.ok(self.client.put("/api/app-logging/defaults", json={"maxFileSizeMb": 0, "maxFiles": 3}), 422)
        view = self.ok(self.client.put(f"/api/deployments/{item['id']}/logging", json={"useDefault": True}))
        self.assertEqual((view["source"], view["effective"]["maxFileSizeMb"]), ("default", 2.5))
        self.assertNotIn("logging", self.stored(item["id"]))

    def test_team_and_role_access(self):
        self.ok(self.client.post("/api/data-planes", json={"id": "remote", "name": "remote", "type": "agent",
                                                           "namespaces": ["blue", "red", "gray"], "provisionRuntime": True}))
        teams = {}
        for team, role in (("blue", "Application Manager"), ("red", "Application Manager"), ("gray", "Application Viewer")):
            created = self.ok(self.client.post("/api/teams", json={"id": team, "name": team, "namespaceScopes": [{"dataPlaneId": "remote", "namespace": team}],
                                                                   "initialAccessKey": {"name": team, "roles": [role]}}))
            teams[team] = {"X-Admin-Key": created["initialAccessKey"]["token"]}
        deployments = {}
        for team in ("blue", "gray"):
            self.assertEqual(self.client.post(f"/api/packages?teamId={team}", files={"file": ("o.pympkg", engine_package(), "application/zip")}).status_code, 200)
            deployments[team] = self.ok(self.client.post("/api/deployments", json={"packageId": "ledger:1.0.0", "teamId": team, "environment": "dev",
                                                                                     "dataPlaneId": "remote", "namespace": team}))
        blue, gray = deployments["blue"]["id"], deployments["gray"]["id"]
        limits = {"maxFileSizeMb": 5, "maxFiles": 5}
        view = self.ok(self.client.get(f"/api/deployments/{blue}/logging", headers=teams["blue"]))
        self.assertEqual((view["canEdit"], view["canEditDefault"], view["enforcement"]["mode"]), (True, False, "agent"))
        self.ok(self.client.put(f"/api/deployments/{blue}/logging", headers=teams["blue"], json=limits))
        self.ok(self.client.get(f"/api/deployments/{blue}/logging", headers=teams["red"]), 404)  # another team's deployment
        self.ok(self.client.put(f"/api/deployments/{blue}/logging", headers=teams["red"], json=limits), 404)
        self.assertFalse(self.ok(self.client.get(f"/api/deployments/{gray}/logging", headers=teams["gray"]))["canEdit"])
        self.ok(self.client.put(f"/api/deployments/{gray}/logging", headers=teams["gray"], json=limits), 403)  # viewer
        self.ok(self.client.put("/api/app-logging/defaults", headers=teams["blue"], json=limits), 403)  # Technology Team only
        self.assertFalse(self.ok(self.client.get("/api/app-logging/defaults", headers=teams["blue"]))["canEdit"])
        self.assertNotIn("logging", self.stored(gray))

    def test_agent_record_carries_effective_limits(self):
        agent = self.remote_plane()
        self.ok(self.client.post("/api/packages", files={"file": ("o.pympkg", engine_package(), "application/zip")}))
        item = self.ok(self.client.post("/api/deployments", json={"packageId": "ledger:1.0.0", "environment": "dev",
                                                                  "dataPlaneId": "remote", "namespace": "orders"}))
        records = self.ok(self.client.get("/api/data-planes/remote/agent/deployments", headers={**agent, "X-Admin-Key": ""}))
        self.assertEqual(records[0]["runtimeLogging"], {"maxFileSizeMb": 10, "maxFiles": 5, "maxBytes": 10 * 1024 * 1024})
        self.ok(self.client.put(f"/api/deployments/{item['id']}/logging", json={"maxFileSizeMb": 1, "maxFiles": 2}))
        records = self.ok(self.client.get("/api/data-planes/remote/agent/deployments", headers={**agent, "X-Admin-Key": ""}))
        self.assertEqual(records[0]["runtimeLogging"]["maxBytes"], 1024 * 1024)

    def start_engine_deployment(self, marker=True):
        self.ok(self.client.post("/api/packages", files={"file": ("ledger.pympkg", engine_package(marker), "application/zip")}))
        item = self.ok(self.client.post("/api/deployments", json={"packageId": "ledger:1.0.0", "environment": "dev"}))
        self.ok(self.client.put(f"/api/deployments/{item['id']}/logging", json={"maxFileSizeMb": 2, "maxFiles": 3}))
        self.ok(self.client.post(f"/api/deployments/{item['id']}/start"))
        return self.stored(item["id"])

    def wait_for(self, condition, seconds=20):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.1)
        self.fail("condition not reached")

    def test_started_worker_gets_the_limits_and_console_output_is_kept_apart(self):
        stored = self.start_engine_deployment()
        instance = stored["instances"][0]
        log, console = Path(instance["log"]), Path(instance["consoleLog"])
        self.assertEqual(console.name, f"{instance['id']}.stdout")
        self.wait_for(lambda: log.is_file() and "engine started" in log.read_text(encoding="utf-8")
                      and console.is_file() and "stray print" in console.read_text(encoding="utf-8"))
        settings = json.loads(log.read_text(encoding="utf-8").splitlines()[0])["settings"]
        self.assertEqual(settings["MINA_LOG_FILE"], str(log.resolve()))
        self.assertEqual((settings["MINA_LOG_MAX_BYTES"], settings["MINA_LOG_MAX_FILES"], settings["MINA_LOG_BACKUP_COUNT"],
                          settings["MINA_LOG_CONSOLE"]), (str(2 * 1024 * 1024), "3", "2", "0"))
        self.assertNotIn("stray print", log.read_text(encoding="utf-8"))
        groups = {group["instanceId"]: group["lines"] for group in self.ok(self.client.get(f"/api/deployments/{stored['id']}/logs"))}
        self.assertIn("engine started", groups[instance["id"]][0])
        self.assertEqual(groups[f"{instance['id']} console"], ["stray print from the application"])
        view = self.ok(self.client.get(f"/api/deployments/{stored['id']}/logging"))
        self.assertEqual(view["enforcement"]["mode"], "engine")
        search = self.ok(self.client.get("/api/insight/logs", params={"q": "stray print"}))
        self.assertEqual({entry["instanceId"] for entry in search["entries"]}, {f"{instance['id']} console"})
        self.assertIn("worker-console", {source["kind"] for source in search["sources"]})

    def test_older_engine_keeps_stdout_as_the_log_rotated_at_start(self):
        main.LOGS_DIR.mkdir(parents=True, exist_ok=True)
        self.ok(self.client.post("/api/packages", files={"file": ("ledger.pympkg", engine_package(marker=False), "application/zip")}))
        item = self.ok(self.client.post("/api/deployments", json={"packageId": "ledger:1.0.0", "environment": "dev"}))
        self.ok(self.client.put(f"/api/deployments/{item['id']}/logging", json={"maxFileSizeMb": 1, "maxFiles": 3}))
        log = main.LOGS_DIR / f"{item['id'][:8]}-1.log"
        log.write_bytes(b"old line\n" * 150000)  # about 1.3 MB
        log.with_name(log.name + ".1").write_bytes(b"older\n")
        log.with_name(log.name + ".5").write_bytes(b"beyond the limit\n")
        stored = self.stored(item["id"])
        capture, environment, console = main.prepare_worker_logs(stored, log)
        self.assertEqual((capture, environment, console), (log, {}, None))
        self.assertEqual(log.with_name(log.name + ".1").stat().st_size, len(b"old line\n" * 150000))
        self.assertEqual(log.with_name(log.name + ".2").read_bytes(), b"older\n")
        self.assertFalse(log.with_name(log.name + ".5").exists())
        self.assertEqual(self.ok(self.client.get(f"/api/deployments/{item['id']}/logging"))["enforcement"]["mode"], "restart")

    def test_log_views_and_search_include_rotated_files_and_stay_in_the_logs_directory(self):
        item = self.deploy()
        self.ok(self.client.post(f"/api/deployments/{item['id']}/start"))
        stored = self.stored(item["id"])
        instance = stored["instances"][0]
        log = Path(instance["log"])
        log.with_name(log.name + ".2").write_text('{"level":"INFO","message":"oldest record","time":"2026-12-01T00:00:00Z"}\n')
        log.with_name(log.name + ".1").write_text('{"level":"WARNING","message":"middle record","time":"2026-12-01T00:00:01Z"}\n')
        with log.open("a", encoding="utf-8") as stream:
            stream.write('{"level":"ERROR","message":"newest record","time":"2026-12-01T00:00:02Z"}\n')
        lines = next(group["lines"] for group in self.ok(self.client.get(f"/api/deployments/{item['id']}/logs"))
                     if group["instanceId"] == instance["id"])
        order = [next(index for index, line in enumerate(lines) if text in line) for text in ("oldest", "middle", "newest")]
        self.assertEqual(order, sorted(order))
        found = self.ok(self.client.get("/api/insight/logs", params={"q": "record", "deploymentId": item["id"]}))
        self.assertEqual({entry["message"] for entry in found["entries"]}, {"oldest record", "middle record", "newest record"})
        # A log path outside LOGS_DIR recorded on an instance is never read.
        outside = Path(self.temporary.name) / "outside.log"
        outside.write_text("secret outside\n")
        records = main.read_json(main.DEPLOYMENTS_FILE, [])
        for entry in records:
            if entry["id"] == item["id"]:
                entry["instances"][0].update(log=str(outside), consoleLog=str(outside))
        main.write_json(main.DEPLOYMENTS_FILE, records)
        text = json.dumps(self.ok(self.client.get(f"/api/deployments/{item['id']}/logs")))
        self.assertNotIn("secret outside", text)
        insight_logs.clear_cache()
        self.assertEqual(self.ok(self.client.get("/api/insight/logs", params={"q": "secret outside"}))["total"], 0)
        for entry in records:
            if entry["id"] == item["id"]:
                entry["instances"][0].update(log=str(log), consoleLog=None)
        main.write_json(main.DEPLOYMENTS_FILE, records)

    def test_delete_removes_worker_logs_rotated_files_included(self):
        item = self.deploy()
        prefix = item["id"][:8]
        main.LOGS_DIR.mkdir(parents=True, exist_ok=True)
        names = [f"{prefix}-1.log", f"{prefix}-1.log.1", f"{prefix}-1.log.2", f"{prefix}-1.stdout", f"{prefix}-1.stdout.1", f"{prefix}-2.heartbeat"]
        for name in names + ["zzzzzzzz-1.log", "zzzzzzzz-1.log.1"]:
            (main.LOGS_DIR / name).write_text("x")
        self.ok(self.client.post(f"/api/deployments/{item['id']}/undeploy"))
        self.ok(self.client.delete(f"/api/deployments/{item['id']}"))
        self.assertEqual(sorted(path.name for path in main.LOGS_DIR.iterdir() if path.is_file()), ["zzzzzzzz-1.log", "zzzzzzzz-1.log.1"])


class AgentLogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)
        self.holder = PythonAgent.__new__(PythonAgent)
        self.holder._deployment_dir = lambda _deployment: self.root

    def test_agent_applies_limits_from_the_control_plane(self):
        log = self.root / "instance-1.log"
        log.write_bytes(b"z" * 5000)
        capture, environment = self.holder._prepare_logs(log, {"maxFileSizeMb": 0.1, "maxFiles": 2}, True)
        self.assertEqual(capture, self.root / "instance-1.stdout")
        self.assertEqual((environment["MINA_LOG_MAX_FILES"], environment["MINA_LOG_CONSOLE"]), ("2", "0"))
        self.assertEqual(environment["MINA_LOG_FILE"], str(log.resolve()))
        capture, environment = self.holder._prepare_logs(log, {"maxFileSizeMb": 0.1, "maxFiles": 2}, False)
        self.assertEqual((capture, environment), (log, {}))
        capture, environment = self.holder._prepare_logs(log, None, True)  # an older Control Plane sends no limits
        self.assertEqual((capture, environment), (log, {}))

    def test_agent_log_tail_spans_rotated_files_and_adds_console_output(self):
        (self.root / "instance-1.log.1").write_text("before rotation\n")
        (self.root / "instance-1.log").write_text("after rotation\n")
        (self.root / "instance-1.stdout").write_text("Traceback (most recent call last):\n")
        logs = PythonAgent._local_logs(self.holder, "deployment-1", 1)
        self.assertEqual(logs, [{"instanceId": "deployme-1", "lines": ["before rotation", "after rotation"]},
                                {"instanceId": "deployme-1 console", "lines": ["Traceback (most recent call last):"]}])


if __name__ == "__main__":
    unittest.main()
