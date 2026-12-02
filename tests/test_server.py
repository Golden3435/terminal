import base64
import http.client
import json
import queue
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import Mock

from server import Handler, Terminal


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.token = "secret"
        self.server.terminal = Mock()
        self.server.terminal.output = queue.Queue()
        self.server.terminal.finished = threading.Event()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host = f"127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        conn.request(method, path, body, headers or {})
        response = conn.getresponse()
        data = response.read()
        status = response.status
        conn.close()
        return status, data

    def auth(self):
        return {"Origin": f"http://{self.host}", "X-Terminal-Token": "secret"}

    def post(self, path, data, headers=None):
        return self.request("POST", path, json.dumps(data), headers or self.auth())

    def test_static_assets_and_host_validation(self):
        status, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Linux Terminal", data)
        status, _ = self.request("GET", "/", headers={"Host": "attacker.example"})
        self.assertEqual(status, 403)
        status, _ = self.request("GET", "/server.py")
        self.assertEqual(status, 404)

    def test_api_requires_token_and_same_origin(self):
        for headers in (
            {},
            {"Origin": f"http://{self.host}", "X-Terminal-Token": "wrong"},
            {"Origin": "http://attacker.example", "X-Terminal-Token": "secret"},
            {"Origin": f"http://{self.host}", "X-Terminal-Token": "secret", "Host": "evil.example"},
        ):
            status, _ = self.request("POST", "/api/start", "{}", headers)
            self.assertEqual(status, 403)
        self.server.terminal.start.assert_not_called()
        status, _ = self.post("/api/start", {})
        self.assertEqual(status, 200)
        self.server.terminal.start.assert_called_once()

    def test_input_resize_and_validation(self):
        status, _ = self.post("/api/input", {"data": "echo hi\n"})
        self.assertEqual(status, 200)
        self.server.terminal.write.assert_called_once_with(b"echo hi\n")
        status, _ = self.post("/api/resize", {"cols": 90, "rows": 30})
        self.assertEqual(status, 200)
        self.server.terminal.resize.assert_called_once_with(90, 30)
        for path, body in (
            ("/api/input", {"data": 1}),
            ("/api/resize", {"cols": True, "rows": 30}),
            ("/api/resize", {"cols": "90", "rows": 30}),
        ):
            status, _ = self.post(path, body)
            self.assertEqual(status, 400)
        status, _ = self.request("POST", "/api/input", b"x" * 65537, self.auth())
        self.assertEqual(status, 400)

    def test_output_preserves_bytes_and_reports_exit_after_drain(self):
        self.server.terminal.output.put(b"\xffhello")
        self.server.terminal.finished.set()
        status, data = self.post("/api/output", {})
        result = json.loads(data)
        self.assertEqual(status, 200)
        self.assertEqual(base64.b64decode(result["data"]), b"\xffhello")
        self.assertTrue(result["finished"])


class TerminalTests(unittest.TestCase):
    def test_resize_rejects_out_of_range(self):
        terminal = Terminal()
        for cols, rows in ((0, 30), (80, 0), (501, 30), (80, 501)):
            with self.assertRaises(ValueError):
                terminal.resize(cols, rows)

    def test_input_before_start(self):
        with self.assertRaises(RuntimeError):
            Terminal().write(b"data")


if __name__ == "__main__":
    unittest.main()
