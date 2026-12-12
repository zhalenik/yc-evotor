import base64
import http.client
import json
import os
import secrets
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from waitress import create_server

from read_cloud import Cloud, load_token
from receiver import CALLBACK, MAX_BODY, make_app


class CallbackTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TEST_STORAGE_DIR"))
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "tokens.sqlite3"
        password = secrets.token_urlsafe()
        env = patch.dict(os.environ, {
            "WEBHOOK_USER": "test", "WEBHOOK_PASSWORD": password, "TOKEN_DB": str(self.db),
            "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        })
        env.start()
        self.addCleanup(env.stop)
        self.auth = "Basic " + base64.b64encode(f"test:{password}".encode()).decode()
        self.server = create_server(make_app(), host="127.0.0.1", port=0, max_request_body_size=MAX_BODY)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.task_dispatcher.shutdown()
        self.server.close()
        self.thread.join(timeout=3)

    def post(self, payload, auth=None):
        with closing(http.client.HTTPConnection("127.0.0.1", self.server.effective_port, timeout=5)) as conn:
            conn.request("POST", CALLBACK, payload, {"Authorization": auth or "", "Content-Type": "application/json"})
            response = conn.getresponse()
            return response.status, response.read()

    def test_delivery_retry_rotation_and_tenant_isolation(self):
        original, rotated = secrets.token_hex(32), secrets.token_hex(32)
        for user, token in [("one", original), ("one", original), ("two", original), ("one", rotated)]:
            self.assertEqual(self.post(json.dumps({"userId": user, "token": token}), self.auth), (200, b""))
            self.assertEqual(load_token(user), token)
        make_app()  # Reopen the same persistent database.
        self.assertEqual(load_token("one"), rotated)
        self.assertEqual(load_token("two"), original)
        with self.assertRaises(SystemExit):
            load_token(None)
        self.assertNotIn(rotated.encode(), self.db.read_bytes())

    def test_health_and_callback_routes(self):
        with closing(http.client.HTTPConnection("127.0.0.1", self.server.effective_port, timeout=5)) as conn:
            conn.request("GET", "/healthz")
            health = conn.getresponse()
            self.assertEqual((health.status, health.read()), (200, b""))
            conn.request("GET", CALLBACK)
            route = conn.getresponse()
            self.assertEqual((route.status, route.getheader("Allow"), route.read()), (405, "POST", b""))

    def test_rejects_bad_requests(self):
        payload = json.dumps({"userId": "one", "token": secrets.token_hex()})
        for header in (None, "Basic invalid", "Bearer invalid"):
            self.assertEqual(self.post(payload, header), (401, b""))
        for body in ("{", "{}", "[]", '{"userId":"x","token":42}', '{"userId":"x","token":"a\\nb"}'):
            self.assertEqual(self.post(body, self.auth), (400, b""))
        self.assertEqual(self.post(b"x" * (MAX_BODY + 1), self.auth)[0], 413)
        with self.assertRaises(SystemExit):
            load_token(None)

    def test_failed_storage_is_not_acknowledged(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DROP TABLE installations")
        payload = json.dumps({"userId": "one", "token": secrets.token_hex()})
        self.assertEqual(self.post(payload, self.auth), (503, b""))


class PaginationTest(unittest.TestCase):
    def test_cursor_replaces_initial_filters(self):
        cloud = Cloud("synthetic")
        pages = [{"items": [1], "paging": {"next_cursor": "next+"}}, {"items": [2], "paging": {}}]
        with patch.object(cloud, "page", side_effect=pages) as fetch:
            self.assertEqual(list(cloud.items("/stores", since=1)), [1, 2])
            self.assertEqual(fetch.call_args_list[1].args, ("/stores", {"cursor": "next+"}))
