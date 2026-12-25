"""Odd project and request values get a readable answer, never an internal error."""
import io
import unittest
import zipfile

from fastapi import HTTPException

from backend.app.main import build_deployment_archive, mapper_suite
from backend.app.models import Project


class OddInput(unittest.TestCase):
    def test_mapping_suite_refuses_a_config_that_is_not_an_object(self):
        for config in (["x"], "x", 5):
            with self.assertRaises(HTTPException) as caught:
                mapper_suite({"config": config, "cases": []})
            self.assertEqual(caught.exception.status_code, 400)

    def test_numeric_package_name_and_version_can_be_exported(self):
        project = Project.model_validate({
            "id": "odd", "name": "Odd", "properties": {"local": []}, "active_environment": "local", "packaging": {"artifact_name": 2026, "version": 2},
            "tasks": [{"id": "main", "name": "Main", "kind": "starter", "activities": [
                {"id": "Start", "name": "Start", "type": "start", "config": {}},
                {"id": "End", "name": "End", "type": "end", "config": {}}],
                "transitions": [{"id": "t", "source": "Start", "target": "End"}]}]})
        result = build_deployment_archive(project, "on-prem", ["local"], None, "python-engine", None)
        data = next(item for item in (result if isinstance(result, tuple) else (result,)) if isinstance(item, (bytes, io.BytesIO)))
        with zipfile.ZipFile(io.BytesIO(data) if isinstance(data, bytes) else data) as archive:
            self.assertTrue(archive.namelist())


if __name__ == "__main__":
    unittest.main()
