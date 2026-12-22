"""Verify the API image scales uWSGI workers in an isolated container."""

import concurrent.futures
import json
import os
import socket
import subprocess
import tempfile
import time
import unittest
from urllib import request


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_until(predicate, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except (OSError, ValueError):
            pass
        time.sleep(0.2)
    raise AssertionError("Condition was not reached before timeout")


class UWSGIWorkersTest(unittest.TestCase):
    def test_api_workers_scale(self):
        self.assertEqual("1", os.environ.get("UWSGI_CHEAPER"))
        http_port, stats_port = free_port(), free_port()
        while stats_port == http_port:
            stats_port = free_port()
        app = os.path.join(os.path.dirname(__file__), "uwsgi_app.py")

        def active_workers():
            with socket.create_connection(("127.0.0.1", stats_port),
                                          timeout=2) as sock:
                chunks = []
                while chunk := sock.recv(65536):
                    chunks.append(chunk)
            stats = json.loads(b"".join(chunks))
            return sum(worker["pid"] > 0 for worker in stats["workers"])

        def fetch():
            with request.urlopen(f"http://127.0.0.1:{http_port}/slow",
                                 timeout=30) as response:
                return response.read()

        with tempfile.TemporaryFile() as logs:
            proc = subprocess.Popen(
                ["uwsgi", "--master", "--processes", "4", "--enable-threads",
                 "--http-socket", f"127.0.0.1:{http_port}",
                 "--stats", f"127.0.0.1:{stats_port}", "--wsgi-file", app,
                 "--need-app"], stdout=logs, stderr=subprocess.STDOUT)
            try:
                wait_until(lambda: active_workers() == 1)
                with concurrent.futures.ThreadPoolExecutor(max_workers=12) as executor:
                    futures = [executor.submit(fetch) for _ in range(24)]
                    wait_until(lambda: active_workers() > 1)
                    self.assertLessEqual(active_workers(), 4)
                    self.assertTrue(all(f.result() == b"ok" for f in futures))
                wait_until(lambda: active_workers() == 1, timeout=60)
            except Exception:
                logs.seek(0)
                print(logs.read().decode(errors="replace")[-8000:])
                raise
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


if __name__ == "__main__":
    unittest.main()
