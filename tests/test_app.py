import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402


class ServerTestCase(unittest.TestCase):
    max_bytes = 1024

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = app.FileStore(Path(self.tmp.name), ttl_hours=0)
        app.RequestHandler.store = self.store
        app.RequestHandler.max_bytes = self.max_bytes
        self.httpd = app.ThreadingHTTPServer(("127.0.0.1", 0), app.RequestHandler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, dict(resp.getheaders()), data
        finally:
            conn.close()

    def upload(self, name, data):
        return self.request(
            "POST",
            "/api/upload?name=" + quote(name),
            body=data,
            headers={"Content-Type": "application/octet-stream"},
        )

    def list_files(self):
        status, _, data = self.request("GET", "/api/files")
        self.assertEqual(status, 200)
        return json.loads(data)["files"]


class UploadFlowTests(ServerTestCase):
    def test_upload_list_download_delete(self):
        content = "你好，局域网！".encode("utf-8")
        status, _, data = self.upload("中文 文件.txt", content)
        self.assertEqual(status, 201)
        item = json.loads(data)
        self.assertEqual(item["name"], "中文 文件.txt")
        self.assertEqual(item["size"], len(content))
        self.assertEqual(item["download_url"], "/files/" + item["id"])

        files = self.list_files()
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["id"], item["id"])

        status, headers, body = self.request("GET", item["download_url"])
        self.assertEqual(status, 200)
        self.assertEqual(body, content)
        disposition = headers.get("Content-Disposition", "")
        self.assertIn("attachment;", disposition)
        self.assertIn("filename*=UTF-8''" + quote("中文 文件.txt"), disposition)

        status, _, _ = self.request("DELETE", "/api/files/" + item["id"])
        self.assertEqual(status, 200)
        self.assertEqual(self.list_files(), [])

        status, _, _ = self.request("GET", item["download_url"])
        self.assertEqual(status, 404)

    def test_duplicate_names_get_suffix(self):
        _, _, first = self.upload("notes.txt", b"one")
        _, _, second = self.upload("notes.txt", b"two")
        self.assertEqual(json.loads(first)["name"], "notes.txt")
        self.assertEqual(json.loads(second)["name"], "notes (1).txt")

    def test_upload_too_large_is_rejected_and_no_leftover(self):
        status, _, _ = self.upload("big.bin", b"x" * (self.max_bytes + 1))
        self.assertEqual(status, 413)
        self.assertEqual(self.list_files(), [])
        leftovers = [p.name for p in self.store.dir.iterdir() if p.name != "index.json"]
        self.assertEqual(leftovers, [])

    def test_filename_is_sanitized(self):
        _, _, data = self.upload("..\\..\\evil/../bad:name?.txt", b"x")
        self.assertEqual(json.loads(data)["name"], "bad_name_.txt")

    def test_invalid_id_is_rejected(self):
        status, _, _ = self.request("GET", "/files/not-valid-id")
        self.assertEqual(status, 404)
        status, _, _ = self.request("DELETE", "/api/files/not-valid-id")
        self.assertEqual(status, 400)
        status, _, _ = self.request("GET", "/files/../../app.py")
        self.assertEqual(status, 404)

    def test_static_assets_and_index(self):
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("局域网文件传输".encode("utf-8"), body)

        status, headers, _ = self.request("GET", "/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers.get("Content-Type", ""))

        status, _, _ = self.request("GET", "/../app.py")
        self.assertEqual(status, 404)

    def test_ttl_cleanup_removes_expired_files(self):
        self.store.ttl_seconds = 1
        _, _, data = self.upload("old.txt", b"old")
        item = json.loads(data)
        target = self.store.dir / item["id"]
        self.assertTrue(target.exists())
        with self.store.lock:
            self.store.items[item["id"]]["uploaded_ts"] = time.time() - 10
        self.assertEqual(self.store.list(), [])
        self.assertFalse(target.exists())

    def test_head_request_returns_headers_without_body(self):
        _, _, data = self.upload("head.txt", b"abc")
        item = json.loads(data)
        status, headers, body = self.request("HEAD", item["download_url"])
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Length"), "3")
        self.assertEqual(body, b"")

    def test_info_api(self):
        status, _, data = self.request("GET", "/api/info")
        self.assertEqual(status, 200)
        info = json.loads(data)
        self.assertEqual(info["max_bytes"], self.max_bytes)
        self.assertIn("http://127.0.0.1:{}".format(self.port), info["urls"])


if __name__ == "__main__":
    unittest.main()
