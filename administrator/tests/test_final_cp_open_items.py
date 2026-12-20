"""Final Control Plane review (19 December 2026): open performance items.

* Every agent heartbeat rewrote (and fsynced) the whole ``machines.json``.
* The agent package zip was rebuilt (and deflated) on every download.
"""
import asyncio
import time
from unittest.mock import patch

from administrator.app import main
from administrator.tests.test_production_runtime import ProductionTestCase


def machine(plane_id):
    return next(value for value in main.read_json(main.MACHINES_FILE, []) if value["id"] == plane_id)


def on_disk(plane_id):
    import json
    return next(value for value in json.loads(main.MACHINES_FILE.read_text(encoding="utf-8")) if value["id"] == plane_id)


class HeartbeatPersistenceTests(ProductionTestCase):
    def setUp(self):
        super().setUp()
        main.HEARTBEAT_STATE.clear()
        self.addCleanup(main.HEARTBEAT_STATE.clear)

    def beat(self, **payload):
        self.ok(self.client.post("/api/data-planes/remote/heartbeat", headers=self.agent, json=payload))

    def machine_writes(self):
        original = main.write_json
        writes = []

        def counting(path, value):
            if path == main.MACHINES_FILE:
                writes.append(path)
            return original(path, value)
        return writes, patch.object(main, "write_json", side_effect=counting)

    def test_routine_heartbeats_do_not_rewrite_the_inventory(self):
        self.remote_plane()
        writes, patcher = self.machine_writes()
        with patcher:
            for value in range(20):
                self.beat(cpuPercent=value, telemetry={"system": {"cpuPercent": value}, "execution": {}})
        self.assertEqual(writes, [], "unchanged liveness and telemetry are kept in memory between writes")
        # Readers see the latest heartbeat at once.
        self.assertEqual(machine("remote")["cpuPercent"], 19)
        self.assertEqual(self.ok(self.client.get("/api/data-planes/remote"))["telemetry"]["system"]["cpuPercent"], 19)

    def test_meaningful_changes_and_the_persist_interval_still_write(self):
        self.remote_plane()
        writes, patcher = self.machine_writes()
        with patcher:
            self.beat(agentVersion="2.0.0")  # version change: written at once
            self.assertEqual(len(writes), 1)
            self.assertEqual(on_disk("remote")["agentVersion"], "2.0.0")
            self.beat(cpuPercent=1)
            self.assertEqual(len(writes), 1)
            main.HEARTBEAT_STATE["persisted"]["remote"] -= main.HEARTBEAT_PERSIST_SECONDS + 1
            self.beat(cpuPercent=2)
            self.assertEqual(len(writes), 2, "liveness is written at least every HEARTBEAT_PERSIST_SECONDS")
            self.assertEqual(on_disk("remote")["cpuPercent"], 2)

    def test_an_offline_plane_coming_back_is_written_and_offline_detection_uses_the_latest_beat(self):
        self.remote_plane()
        self.beat(cpuPercent=5)
        # The file holds an old heartbeat; the in-memory one is recent: the plane stays online.
        self.assertEqual(self.ok(self.client.get("/api/data-planes/remote"))["status"], "ONLINE")
        machines = main.read_json(main.MACHINES_FILE, [])
        machine_entry = next(value for value in machines if value["id"] == "remote")
        machine_entry.update(status="OFFLINE")
        main.write_json(main.MACHINES_FILE, machines)
        self.assertEqual(on_disk("remote")["status"], "OFFLINE")
        self.beat(cpuPercent=6)
        self.assertEqual(on_disk("remote")["status"], "ONLINE")

    def test_shutdown_and_backups_flush_pending_heartbeats(self):
        self.remote_plane()
        self.beat(cpuPercent=42)
        self.assertNotEqual(on_disk("remote").get("cpuPercent"), 42)
        with patch.object(main.app.state, "activity_metrics_task", None), patch.object(main.app.state, "deployment_health_task", None):
            asyncio.run(main.stop_monitoring())  # the shutdown hook (the test client owns the real loop tasks)
        self.assertEqual(on_disk("remote")["cpuPercent"], 42, "nothing is lost on shutdown")
        self.beat(cpuPercent=43)
        main.flush_heartbeats()
        self.assertEqual(on_disk("remote")["cpuPercent"], 43)

    def test_a_new_data_folder_never_sees_heartbeats_of_the_previous_one(self):
        self.remote_plane()
        self.beat(cpuPercent=77)
        other = main.MACHINES_FILE.with_name("other-machines.json")
        main.write_json(other, [{"id": "remote", "status": "REGISTERED"}])
        with patch.object(main, "MACHINES_FILE", other):
            self.assertNotIn("cpuPercent", main.read_json(other, [])[0])


class AgentPackageCacheTests(ProductionTestCase):
    def setUp(self):
        super().setUp()
        main.AGENT_PACKAGE_CACHE.clear()
        self.addCleanup(main.AGENT_PACKAGE_CACHE.clear)

    def download(self, item):
        response = self.client.get(f"/api/data-planes/remote/agent/deployments/{item['id']}/package", headers=self.agent)
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def test_the_zip_is_built_once_and_rebuilt_when_the_package_changes(self):
        self.remote_plane()
        self.upload()
        item = self.deploy()
        with patch.object(main, "build_agent_package_archive", wraps=main.build_agent_package_archive) as build:
            first, second = self.download(item), self.download(item)
            self.assertEqual(build.call_count, 1)
            self.assertEqual(first.content, second.content)
            self.assertEqual(first.headers["x-mina-package-sha256"], second.headers["x-mina-package-sha256"])
            root = main.deployment_package_path(main.read_json(main.DEPLOYMENTS_FILE, [])[0])
            changed = next(path for path in sorted(root.rglob("*")) if path.is_file() and path.name != "deployment-state.json")
            time.sleep(0.01)
            changed.write_bytes(changed.read_bytes() + b"\n# changed\n")
            third = self.download(item)
            self.assertEqual(build.call_count, 2, "a changed input file rebuilds the archive")
            self.assertNotEqual(third.headers["x-mina-package-sha256"], first.headers["x-mina-package-sha256"])
            (root / "extra.txt").write_text("new file", encoding="utf-8")
            self.download(item)
            self.assertEqual(build.call_count, 3, "an added input file rebuilds the archive")

    def test_the_cache_is_bounded(self):
        for index in range(main.AGENT_PACKAGE_CACHE_ENTRIES + 3):
            main.remember_agent_package(f"root-{index}", ("fingerprint",), b"x", "sha")
        self.assertEqual(len(main.AGENT_PACKAGE_CACHE), main.AGENT_PACKAGE_CACHE_ENTRIES)
