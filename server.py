#!/usr/bin/env python3
"""Serve one local browser terminal backed by a disposable Docker container."""

import base64
import fcntl
import json
import os
import pty
import queue
import secrets
import signal
import struct
import subprocess
import termios
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parent
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/xterm.js": ("node_modules/@xterm/xterm/lib/xterm.js", "text/javascript; charset=utf-8"),
    "/xterm.css": ("node_modules/@xterm/xterm/css/xterm.css", "text/css; charset=utf-8"),
    "/fit.js": ("node_modules/@xterm/addon-fit/lib/addon-fit.js", "text/javascript; charset=utf-8"),
}
MAX_BODY = 65536


class Terminal:
    def __init__(self):
        self.lock = threading.Lock()
        self.output = queue.Queue(maxsize=256)
        self.process = None
        self.master = None
        self.name = "browser-terminal-" + secrets.token_hex(12)
        self.finished = threading.Event()

    def start(self):
        with self.lock:
            if self.process is not None:
                return
            master, slave = pty.openpty()
            try:
                self.process = subprocess.Popen(
                    [
                        "docker", "run", "--rm", "-it", "--name", self.name,
                        "--network", "none", "--cap-drop", "ALL",
                        "--security-opt", "no-new-privileges",
                        "--read-only", "--tmpfs", "/tmp:rw,nosuid,size=64m",
                        "--memory", "256m", "--cpus", "1", "--pids-limit", "128",
                        "--user", "1000:1000", "--workdir", "/tmp",
                        "--env", "HOME=/tmp", "--env", "TERM=xterm-256color",
                        "alpine:3.23", "/bin/sh",
                    ],
                    stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                )
            except BaseException:
                os.close(master)
                raise
            finally:
                os.close(slave)
            self.master = master
            threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            while True:
                try:
                    data = os.read(self.master, 4096)
                except OSError:
                    break
                if not data:
                    break
                while not self.finished.is_set():
                    try:
                        self.output.put(data, timeout=0.5)
                        break
                    except queue.Full:
                        pass
        finally:
            self.finished.set()

    def write(self, data):
        with self.lock:
            if self.master is None or self.finished.is_set():
                raise RuntimeError("Terminal is not running")
            view = memoryview(data)
            while view:
                view = view[os.write(self.master, view):]

    def resize(self, cols, rows):
        if not (1 <= cols <= 500 and 1 <= rows <= 500):
            raise ValueError("Invalid terminal size")
        with self.lock:
            if self.master is None or self.finished.is_set():
                raise RuntimeError("Terminal is not running")
            fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            os.killpg(self.process.pid, signal.SIGWINCH)

    def close(self):
        self.finished.set()
        if self.process is None:
            return
        try:
            subprocess.run(
                ["docker", "rm", "-f", self.name],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.master is not None:
            os.close(self.master)
            self.master = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def send_data(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def json_response(self, status, value):
        self.send_data(status, json.dumps(value).encode(), "application/json")

    def valid_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def authorized(self):
        origin = f"http://127.0.0.1:{self.server.server_port}"
        return (
            self.valid_host()
            and self.headers.get("Origin") == origin
            and secrets.compare_digest(self.headers.get("X-Terminal-Token", ""), self.server.token)
        )

    def do_GET(self):
        if not self.valid_host():
            self.json_response(403, {"error": "Invalid host"})
            return
        path = urlsplit(self.path).path
        asset = ASSETS.get(path)
        if asset is None:
            self.send_error(404)
            return
        try:
            data = (ROOT / asset[0]).read_bytes()
        except OSError:
            self.send_error(404, "Asset not found; run npm install")
            return
        self.send_data(200, data, asset[1])

    def do_POST(self):
        if not self.authorized():
            self.json_response(403, {"error": "Unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= MAX_BODY:
                raise ValueError("Invalid request size")
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("Invalid request")
            path = urlsplit(self.path).path
            if path == "/api/start":
                self.server.terminal.start()
            elif path == "/api/output":
                try:
                    data = self.server.terminal.output.get(timeout=1)
                except queue.Empty:
                    data = b""
                self.json_response(200, {
                    "data": base64.b64encode(data).decode("ascii"),
                    "finished": self.server.terminal.finished.is_set() and self.server.terminal.output.empty(),
                })
                return
            elif path == "/api/input":
                data = body.get("data")
                if not isinstance(data, str):
                    raise ValueError("Invalid input")
                self.server.terminal.write(data.encode("utf-8"))
            elif path == "/api/resize":
                cols, rows = body.get("cols"), body.get("rows")
                if type(cols) is not int or type(rows) is not int:
                    raise ValueError("Invalid terminal size")
                self.server.terminal.resize(cols, rows)
            else:
                self.json_response(404, {"error": "Not found"})
                return
        except (ValueError, UnicodeError, json.JSONDecodeError):
            self.json_response(400, {"error": "Invalid request"})
            return
        except (OSError, RuntimeError) as error:
            self.json_response(503, {"error": str(error)})
            return
        self.json_response(200, {"ok": True})


def main():
    terminal = Terminal()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.token = secrets.token_urlsafe(32)
    server.terminal = terminal
    print(f"Open http://127.0.0.1:{server.server_port}/#{server.token}", flush=True)
    print("Press Ctrl+C to stop the server and remove the container.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        terminal.close()


if __name__ == "__main__":
    main()
