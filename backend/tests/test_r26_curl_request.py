"""The activity that "HTTP Request from cURL" adds sends the same bytes as the command, in Studio and in the export.

The mappings are the ones frontend/tests/r26-curl.test.mjs expects from curlCommand.ts.
"""
import asyncio
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app.http_transport import close_clients
from app.models import Project
from app.raw_python import engine_python_files
from app.runtime import WorkflowRuntime

seen = []


class Recorder(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        seen.append((self.command, self.path, {key.lower(): value for key, value in self.headers.items()}, raw))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    do_GET = do_PUT = do_POST


# JSON with unusual spacing, a repeated key, an exact number, text that looks like a mapping, and emoji.
JSON_BODY = '{ "v" : "${amount}", "n":1.10, "n":12345678901234567890.5, "t":"🌹❤️👩‍👩‍👧" }'


def constant(text):
    return "__mina_constant__:" + json.dumps(text, ensure_ascii=False)


def mappings(method, body, media):
    root = "RestInputRequest."
    return {
        root + "Config.requestURI": '"/a"', root + "Config.Method": json.dumps(method), root + "Config.QueryString": '"b=1&c=x%26y"',
        root + "Config.RequestBody": constant(body), root + "Config.bodyFormat": '"text"',
        root + "Headers.accept": '"application/json"', root + "Headers.content-type": json.dumps(media),
        root + "CustomHeaders.0": "{}", root + "CustomHeaders.0.name": '"X-Trace"', root + "CustomHeaders.0.value": '"t"',
    }


class CurlRequestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
        cls.worker = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        close_clients()
        cls.server.shutdown()
        cls.server.server_close()
        cls.worker.join()

    def project(self, input_mappings):
        return Project.model_validate({
            "id": "curl-flow", "name": "Curl Flow", "active_task_id": "main",
            "resources": [{"id": "client", "name": "Client", "type": "http", "config": {
                "connectorMode": "client", "baseUrl": f"http://127.0.0.1:{self.server.server_port}", "authentication": "None",
                "verifyTls": True, "tlsEnabled": False}}],
            "tasks": [{"id": "main", "name": "Main", "kind": "starter", "activities": [
                {"id": "start", "name": "Start", "type": "start"},
                {"id": "send", "name": "Send", "type": "rest", "config": {
                    "operation": "invoke", "resourceId": "client", "requestModel": "tree", "responseMode": "envelope",
                    "inputMappings": input_mappings}},
                {"id": "end", "name": "End", "type": "end"},
            ], "transitions": [{"id": "a", "source": "start", "target": "send"}, {"id": "b", "source": "send", "target": "end"}]}],
        })

    def check(self, request, method, body, media):
        sent_method, path, headers, raw = request
        self.assertEqual((sent_method, path), (method, "/a?b=1&c=x%26y"))
        self.assertEqual(raw.decode("utf-8"), body)
        self.assertEqual(headers["content-type"].split(";")[0], media)
        self.assertEqual((headers["accept"], headers["x-trace"]), ("application/json", "t"))

    CASES = [("POST", JSON_BODY, "application/json"), ("PUT", "a=1&b=x+y%26z", "application/x-www-form-urlencoded"),
             ("POST", "<o>höhe 🌹</o>", "application/xml"), ("POST", "line 1\nline 2\n", "text/plain")]

    def test_studio_sends_the_body_unchanged(self):
        for case in self.CASES:
            with self.subTest(case=case):
                seen.clear()
                project = self.project(mappings(*case))
                result = asyncio.run(WorkflowRuntime().run(project.tasks[0], {}, {"client": project.resources[0]}, {}, project=project))
                self.assertEqual(result.status, "completed", result.logs)
                self.assertEqual(len(seen), 1)
                self.check(seen[0], *case)

    def test_the_export_sends_the_body_unchanged(self):
        seen.clear()
        case = self.CASES[0]
        project = self.project(mappings(*case))
        with tempfile.TemporaryDirectory() as folder:
            for name, data in engine_python_files(project.model_dump(), {"local": []}).items():
                path = Path(folder) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            run = subprocess.run([sys.executable, "-m", "application.main", "--task", "main", "--input", "{}"], cwd=folder,
                                 capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(len(seen), 1)
        self.check(seen[0], *case)


if __name__ == "__main__":
    unittest.main()
