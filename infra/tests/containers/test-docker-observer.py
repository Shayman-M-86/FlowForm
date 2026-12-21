#!/usr/bin/env python3
"""Exercise the real Caddy boundary against a fake Docker Unix socket.

Usage: python3 test-docker-observer.py /path/to/caddy
No real Docker daemon is accessed, including in the rejected-write tests.
"""

import http.client
import http.server
from pathlib import Path
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time


class UnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


class DockerStub(http.server.BaseHTTPRequestHandler):
    calls = []

    def do_GET(self):
        self.calls.append((self.command, self.path))
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"[]")

    def do_HEAD(self):
        self.calls.append((self.command, self.path))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_args):
        pass


def main():
    config = Path(__file__).resolve().parents[2] / (
        "containers/runtime/proxmox/hybrid/services/docker-observer/Caddyfile"
    )
    container_id = "a" * 64
    with tempfile.TemporaryDirectory(prefix="ff-observer-") as directory:
        directory = Path(directory)
        upstream = directory / "docker.sock"
        observer = directory / "observer.sock"
        candidate = directory / "Caddyfile"
        candidate.write_text(
            config.read_text()
            .replace("/run/docker-observer/docker.sock", str(observer))
            .replace("/var/run/docker.sock", str(upstream))
        )
        server = UnixServer(str(upstream), DockerStub)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        process = subprocess.Popen(
            [sys.argv[1], "run", "--config", str(candidate), "--adapter", "caddyfile"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(100):
                if observer.exists():
                    break
                if process.poll() is not None:
                    raise RuntimeError("Caddy exited before opening the socket")
                time.sleep(0.02)
            else:
                raise RuntimeError("Caddy socket was not created")

            def request(method, path, expected, headers=None):
                count = len(DockerStub.calls)
                connection = http.client.HTTPConnection("localhost", timeout=3)
                connection.sock = socket.socket(socket.AF_UNIX)
                connection.sock.settimeout(3)
                connection.sock.connect(str(observer))
                connection.request(method, path, headers=headers or {})
                response = connection.getresponse()
                response.read()
                connection.close()
                assert response.status == expected, (method, path, response.status)
                assert len(DockerStub.calls) == count + (expected == 200), (method, path)

            for path in ["/_ping", "/version", "/containers/json", "/networks",
                         f"/containers/{container_id}/json",
                         f"/containers/{container_id}/logs?follow=1&stdout=1",
                         f"/networks/{container_id}"]:
                request("GET", path, 200)
                request("GET", "/v1.44" + path, 200)
            request("HEAD", "/_ping", 200)
            for method in ["POST", "PUT", "DELETE", "PATCH", "CONNECT", "OPTIONS"]:
                request(method, "/v1.44/containers/json", 403)
            for path in ["/containers/create", "/info", "/events", "/images/json",
                         f"/containers/{container_id}/archive?path=/",
                         f"/containers/{container_id}/export",
                         f"/containers/{container_id}/attach/ws",
                         "/containers/json/../create", "/containers/json%2f..%2fcreate"]:
                request("GET", path, 403)
            request("GET", "/containers/json", 403,
                    {"Connection": "Upgrade", "Upgrade": "websocket"})
            print("Docker observer: allowed reads pass; writes, file access, and upgrades are blocked")
        finally:
            process.terminate()
            process.wait(timeout=5)
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
