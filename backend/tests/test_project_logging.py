import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.models import ProcessDefinition, Project
from app.project_logging import _handlers, append_project_logs, close_project_log_handlers, project_log_info, read_project_logs
from app.runtime import WorkflowRuntime


class ProjectLoggingTests(unittest.TestCase):
    def test_colliding_project_names_stay_isolated_after_lru_eviction_and_reopen(self):
        with tempfile.TemporaryDirectory() as root, patch("app.project_logging._MAX_HANDLERS", 2), \
                patch("app.project_logging._handlers", {}):
            try:
                def write(index):
                    name = ("Order Sync", "Order-Sync", "Order/Sync")[index % 3]
                    append_project_logs(f"id{index%3}", name, [
                        {"message":str(index), "projectId":"wrong", "project":"wrong"}], root)
                with ThreadPoolExecutor(max_workers=6) as pool:
                    list(pool.map(write, range(30)))
                close_project_log_handlers()
                files = set()
                for index in range(3):
                    identity = f"id{index}"
                    entries = read_project_logs(identity, "Order-Sync", configured_directory=root)
                    self.assertEqual({int(row["message"]) for row in entries}, set(range(index, 30, 3)))
                    self.assertTrue(all(row["projectId"] == identity for row in entries))
                    files.add(project_log_info(identity, "Order-Sync", root)["path"])
                self.assertEqual(len(files), 3)
            finally:
                close_project_log_handlers()

    def test_bounded_tail_handles_unicode_and_mixed_legacy_logs(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"Shared"/"Shared.log"
            path.parent.mkdir()
            legacy = [{"projectId":str(i%2), "message":str(i)} for i in range(100)]
            path.write_text("".join(json.dumps(row)+"\n" for row in legacy), encoding="utf8")
            try:
                text = "漢字"*50000 + "\u2028end"
                append_project_logs("1", "Shared", [{"message":text}], root)
                close_project_log_handlers("1")
                with patch("app.project_logging.json.loads", wraps=json.loads) as decode:
                    rows = read_project_logs("1", "Shared", 3, root)
                    self.assertEqual([row["message"] for row in rows], ["97", "99", text])
                    self.assertEqual(decode.call_count, 4)
                self.assertEqual(read_project_logs("0", "Shared", 1, root)[0]["message"], "98")
            finally:
                close_project_log_handlers("1")

    def test_single_batch_preserves_order_and_rotates_at_utf8_byte_limit(self):
        project_id = 'batch-log-test'
        messages = [f'{index} ' + '温' * 100 for index in range(8)]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            'MINA_PROJECT_LOG_MAX_BYTES': '1024', 'MINA_PROJECT_LOG_BACKUP_COUNT': '4',
        }):
            try:
                append_project_logs(project_id, 'Batch', [{'message': text} for text in messages], folder)
                path = Path(project_log_info(project_id, 'Batch', folder)['path'])
                files = list(path.parent.glob(path.name + '*'))
                self.assertGreater(len(files), 1)
                self.assertTrue(all(file.stat().st_size <= 1024 for file in files))
                entries = read_project_logs(project_id, 'Batch', configured_directory=folder)
                self.assertEqual([entry['message'] for entry in entries], messages)
            finally:
                close_project_log_handlers(project_id)

    def test_project_log_rolls_and_can_be_read_back(self):
        project_id = "rolling-log-test"
        with tempfile.TemporaryDirectory() as folder:
            os.environ["MINA_RUNTIME_LOG_DIR"] = folder
            os.environ["MINA_PROJECT_LOG_MAX_BYTES"] = "1024"
            os.environ["MINA_PROJECT_LOG_BACKUP_COUNT"] = "2"
            try:
                for index in range(30):
                    append_project_logs(project_id, "Rolling Log Test", [{"level": "INFO", "message": f"record-{index}-" + "x" * 120}])
                info = project_log_info(project_id, "Rolling Log Test")
                self.assertLessEqual(info["sizeBytes"], 1024)
                self.assertTrue(Path(info["path"] + ".1").exists())
                self.assertTrue(read_project_logs(project_id, "Rolling Log Test", limit=100))
            finally:
                for key in [key for key in _handlers if key[0] == project_id]:
                    _handlers.pop(key).close()
                os.environ.pop("MINA_RUNTIME_LOG_DIR", None)
                os.environ.pop("MINA_PROJECT_LOG_MAX_BYTES", None)
                os.environ.pop("MINA_PROJECT_LOG_BACKUP_COUNT", None)

    def test_environment_properties_seed_a_user_configurable_log_directory(self):
        project = Project.model_validate({"id": "property-log-test", "name": "Property Log Test"})
        for environment in ("local", "dev", "qa", "pre", "production"):
            values = {item.key: item.value for item in project.properties[environment]}
            self.assertIn("runtime.logDirectory", values)

    def test_configured_directory_is_used_per_environment(self):
        project_id = "environment-log-test"
        with tempfile.TemporaryDirectory() as folder:
            dev_root = str(Path(folder) / "dev-logs")
            local_root = str(Path(folder) / "local-logs")
            append_project_logs(project_id, "Environment Log Test", [{"level": "INFO", "message": "dev"}], dev_root)
            append_project_logs(project_id, "Environment Log Test", [{"level": "INFO", "message": "local"}], local_root)
            self.assertEqual(read_project_logs(project_id, "Environment Log Test", configured_directory=dev_root)[-1]["message"], "dev")
            self.assertEqual(read_project_logs(project_id, "Environment Log Test", configured_directory=local_root)[-1]["message"], "local")
            self.assertNotEqual(project_log_info(project_id, "Environment Log Test", dev_root)["path"], project_log_info(project_id, "Environment Log Test", local_root)["path"])
            for key in [key for key in _handlers if key[0] == project_id]:
                _handlers.pop(key).close()

    def test_run_uses_selected_environment_log_directory(self):
        project_id = "environment-runtime-log-test"
        with tempfile.TemporaryDirectory() as folder:
            project = Project.model_validate({
                "id": project_id, "name": "Environment Runtime Log Test", "active_environment": "dev", "active_task_id": "main",
                "properties": {"dev": [{"key": "runtime.logDirectory", "value": folder, "data_type": "string"}]},
                "tasks": [{"id": "main", "name": "Main", "kind": "starter", "activities": [
                    {"id": "start", "type": "start", "name": "Start", "position": {"x": 0, "y": 0}, "config": {}},
                    {"id": "end", "type": "end", "name": "End", "position": {"x": 100, "y": 0}, "config": {}},
                ], "transitions": [{"id": "edge", "source": "start", "target": "end", "type": "success"}]}],
            })
            with patch("app.main.get_project", return_value=project):
                response = TestClient(app).post(f"/api/projects/{project_id}/run", json={"environment": "dev", "task_id": "main", "input": {}})
            self.assertEqual(response.status_code, 200)
            expected = Path(folder) / "Environment-Runtime-Log-Test" / "Environment-Runtime-Log-Test.log"
            self.assertTrue(expected.exists())
            self.assertIn("Application Environment Runtime Log Test started", expected.read_text(encoding="utf-8"))
            for key in [key for key in _handlers if key[0] == project_id]:
                _handlers.pop(key).close()

    def test_runtime_emits_activity_lifecycle_and_transition_logs(self):
        process = ProcessDefinition.model_validate({
            "id": "task", "name": "Logging Task", "kind": "starter",
            "activities": [
                {"id": "start", "type": "start", "name": "Start", "position": {"x": 0, "y": 0}, "config": {}},
                {"id": "end", "type": "end", "name": "End", "position": {"x": 100, "y": 0}, "config": {}},
            ],
            "transitions": [{"id": "edge", "source": "start", "target": "end", "type": "success"}],
        })
        result = asyncio.run(WorkflowRuntime().run(process, {}))
        messages = [entry["message"] for entry in result.logs]
        self.assertTrue(any(message.startswith("Activity started:") for message in messages))
        self.assertTrue(any(message.startswith("Activity completed:") for message in messages))
        self.assertTrue(any(message.startswith("Transition selected:") for message in messages))


if __name__ == "__main__":
    unittest.main()
