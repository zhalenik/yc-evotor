"""Receive installation credentials for one Evotor application."""

import base64
import hmac
import json
import os
import sqlite3
import sys
from contextlib import closing
from http import HTTPStatus
from pathlib import Path

from cryptography.fernet import Fernet
from count_app import CountApp, PREFIX


MAX_BODY = 32 * 1024
CALLBACK = "/api/v1/user/token"


def db_path():
    return Path(os.environ.get("TOKEN_DB", "/data/installations.sqlite3"))


def token_cipher():
    return Fernet(os.environ["TOKEN_ENCRYPTION_KEY"].encode("ascii"))


def make_app():
    user = os.environ["WEBHOOK_USER"]
    password = os.environ["WEBHOOK_PASSWORD"]
    if not user or ":" in user or not password:
        raise ValueError("Invalid Basic Auth configuration")
    expected = base64.b64encode(f"{user}:{password}".encode())
    cipher = token_cipher()
    path = db_path()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS installations (
            user_id TEXT PRIMARY KEY, credential BLOB NOT NULL
        )""")
        # Fail at startup if an existing volume is mounted with the wrong key.
        row = db.execute("SELECT credential FROM installations LIMIT 1").fetchone()
        if row:
            cipher.decrypt(row[0])

    try:
        counts = CountApp(path.parent, cipher)
    except Exception:
        print("Count snapshot unavailable", file=sys.stderr, flush=True)
        counts = None

    def app(env, start_response):
        def finish(status, *headers):
            start_response(f"{status} {HTTPStatus(status).phrase}", [
                ("Content-Length", "0"), ("Cache-Control", "no-store"), *headers
            ])
            return [b""]

        method = env["REQUEST_METHOD"]
        if env["PATH_INFO"] == PREFIX.rstrip("/"):
            return finish(308, ("Location", PREFIX))
        if env["PATH_INFO"].startswith(PREFIX):
            return counts(env, start_response) if counts else finish(503)
        if env["PATH_INFO"] == "/healthz" and method == "GET":
            return finish(200)
        if env["PATH_INFO"] != CALLBACK:
            return finish(404)
        if method != "POST":
            return finish(405, ("Allow", "POST"))
        scheme, _, auth = env.get("HTTP_AUTHORIZATION", "").partition(" ")
        if scheme.lower() != "basic" or not hmac.compare_digest(auth.encode("latin-1"), expected):
            return finish(401, ("WWW-Authenticate", 'Basic realm="evotor"'))
        try:
            length = int(env.get("CONTENT_LENGTH") or "0")
            if length > MAX_BODY:
                return finish(413)
            if length <= 0:
                return finish(400)
            body = json.loads(env["wsgi.input"].read(length).decode("utf-8"))
            if not isinstance(body, dict):
                return finish(400)
            user_id, token = body.get("userId"), body.get("token")
            if not all(isinstance(s, str) and s and s.isascii()
                       and all(33 <= ord(c) <= 126 for c in s) for s in (user_id, token)):
                return finish(400)
        except (ValueError, RecursionError):
            return finish(400)
        try:
            with closing(sqlite3.connect(path, timeout=5)) as db, db:
                db.execute("""INSERT INTO installations (user_id, credential) VALUES (?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET credential = excluded.credential""",
                    (user_id, cipher.encrypt(token.encode())))
        except sqlite3.Error:
            print("Token storage unavailable", file=sys.stderr, flush=True)
            return finish(503)
        return finish(200)

    return app


if __name__ == "__main__":
    from waitress import serve

    os.umask(0o077)
    serve(make_app(), host="0.0.0.0", port=8080, max_request_body_size=MAX_BODY,
          max_request_header_size=16 * 1024, expose_tracebacks=False)
