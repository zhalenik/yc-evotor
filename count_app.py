"""Isolated physical counts. No external API or inventory update access."""

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from collections import deque
from contextlib import closing
from decimal import Decimal
from http import HTTPStatus
from http.cookies import SimpleCookie
from pathlib import Path

from audit_stock import gtin, instance_key

PREFIX = "/inventory/"
COOKIE = "__Secure-stock"
ASSETS = {
    "": ("index.html", "text/html"),
    "ui.js": ("ui.js", "text/javascript"),
    "camera.js": ("camera.js", "text/javascript"),
    "datamatrix-worker.js": ("datamatrix-worker.js", "text/javascript"),
    "zxing-reader.js": ("zxing-reader.js", "text/javascript"),
    "zxing-reader.wasm": ("zxing-reader.wasm", "application/wasm"),
    "zxing-license.txt": ("zxing-license.txt", "text/plain"),
    "NOTICE": ("NOTICE", "text/plain"),
    "style.css": ("style.css", "text/css"),
}
HEADERS = [("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
           ("Referrer-Policy", "no-referrer"),
           ("Permissions-Policy", "camera=(self), microphone=()"),
           ("Content-Security-Policy", "default-src 'self'; base-uri 'none'; worker-src 'self'; "
            "script-src 'self' 'wasm-unsafe-eval'; img-src 'self' blob:; media-src 'self' blob:; "
            "frame-ancestors 'none'; form-action 'self'; object-src 'none'")]


class Problem(Exception):
    pass


def parse_code(raw):
    if not isinstance(raw, str) or not 1 <= len(raw) <= 512:
        raise Problem("Отсканируйте код с упаковки.")
    raw = raw.strip(" \r\n\t")
    common = gtin(raw)
    if common:
        return common, None
    raw = re.sub(r"^\]d2", "", raw, flags=re.I)
    raw = re.sub(r"^\(01\)(\d{14})\(21\)", r"01\g<1>21", raw)
    # A printable separator in the six-character serial is literal data.
    raw = raw[:24] + raw[24:].replace("<GS>", "\x1d").replace("␝", "\x1d")
    # Keyboard-wedge mode may drop GS after a six-character cosmetics serial.
    if "\x1d" not in raw and re.fullmatch(r"01\d{14}21[!-~]{6}(?:93[!-~]{4}|91[!-~]{4}92[!-~]{44})", raw):
        raw = raw[:24]
    pair = instance_key(raw)
    if pair and re.fullmatch(r"[!-~]{6}", pair[1]):
        return pair
    raise Problem("Код не прочитан. Выберите английскую раскладку или внесите количество вручную.")


def result(start, status, value, extra=()):
    if isinstance(value, tuple):
        body, mime = value
    else:
        body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        mime = "application/json"
    content_type = mime if mime == "application/wasm" else mime + "; charset=utf-8"
    start(f"{status} {HTTPStatus(status).phrase}", HEADERS + [
        ("Content-Type", content_type), ("Content-Length", str(len(body))), *extra])
    return [body]


class CountApp:
    def __init__(self, directory, cipher):
        self.path = directory / "counts.sqlite3"
        self.sessions = {}
        self.attempts = deque()
        self.lock = threading.Lock()
        seed = directory / "counts.enc"
        self.ready = seed.is_file()
        if not self.ready:
            return
        data = json.loads(cipher.decrypt(seed.read_bytes()))
        self.verifier = bytes.fromhex(data["verifier"])
        self.salt = bytes.fromhex(data["salt"])
        self.sheet = data["sheet"]
        self.items = {r["id"]: r for r in self.sheet["items"]}
        # A recheck has its own counts and deduplication scope. An optional private
        # addendum can include related items without modifying the original list.
        self.sheet["recheck"] = list(self.sheet["spot"])
        extra = directory / "recheck.enc"
        if extra.is_file():
            spec = json.loads(cipher.decrypt(extra.read_bytes()))
            if spec["version"] == self.sheet["version"]:
                order = spec["items"]
                if (len(set(order)) != len(order) or not set(order) <= self.items.keys()
                        or not set(self.sheet["spot"]) <= set(order)):
                    raise ValueError("Invalid recheck items")
                self.sheet["recheck"] = order
                for key, label in spec.get("labels", {}).items():
                    if key not in order or not isinstance(label, str):
                        raise ValueError("Invalid recheck label")
                    item = self.items[key]
                    item["initialLabel"] = item.get("label") or item.get("name")
                    item["label"] = label
        self.codes = {}
        for item in self.items.values():
            for code in item["codes"]:
                self.codes.setdefault(code, []).append(item["id"])
        self.plan = None
        queue = directory / "reconcile.enc"
        if queue.is_file():
            spec = json.loads(cipher.decrypt(queue.read_bytes()))
            if spec["base"] == self.sheet["version"]:
                self.plan_items = {r["id"]: r for r in spec["items"]}
                if (not self.plan_items or len(self.plan_items) != len(spec["items"])
                        or not re.fullmatch("[0-9a-f]{20}", spec["version"])):
                    raise ValueError("Invalid reconciliation")
                self.plan_codes = {c: [] for c in spec.pop("otherCodes")}
                for row in self.plan_items.values():
                    for code in row["codes"]:
                        if code in self.plan_codes:
                            raise ValueError("Ambiguous reconciliation code")
                        self.plan_codes[code] = [row["id"]]
                self.plan = self.sheet["resolve"] = spec
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS counts (
                    run TEXT, wh INTEGER, item TEXT, extra TEXT, note TEXT,
                    done INTEGER, rev INTEGER, changed INTEGER, PRIMARY KEY (run,wh,item));
                CREATE TABLE IF NOT EXISTS scans (
                    seq INTEGER PRIMARY KEY, run TEXT, wh INTEGER, item TEXT,
                    tag BLOB, code TEXT, UNIQUE (run,tag));
                CREATE TABLE IF NOT EXISTS actions (
                    run TEXT, event TEXT, wh INTEGER, item TEXT, op TEXT, changed INTEGER,
                    PRIMARY KEY (run,event));
                CREATE TABLE IF NOT EXISTS matches (
                    run TEXT, item TEXT, answer TEXT, rev INTEGER, changed INTEGER,
                    PRIMARY KEY (run,item));
                CREATE TABLE IF NOT EXISTS batch_items (
                    run TEXT, wh INTEGER, scope TEXT, event TEXT, item TEXT, rev INTEGER,
                    reverted INTEGER DEFAULT 0, PRIMARY KEY(run,wh,item,rev));
            """)
            with db:
                db.execute("INSERT OR IGNORE INTO meta VALUES ('salt',?)", (secrets.token_bytes(32),))
                self.key = db.execute("SELECT value FROM meta WHERE name='salt'").fetchone()[0]

    def login(self, password):
        now = time.monotonic()
        with self.lock:
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 10:
                return None
            self.attempts.append(now)
            if not isinstance(password, str) or not 1 <= len(password) <= 256:
                return None
            actual = hashlib.scrypt(password.encode(), salt=self.salt, n=16384, r=8, p=1)
            if not hmac.compare_digest(self.verifier, actual):
                return None
            self.sessions = {k: v for k, v in self.sessions.items() if v > now}
            sid = secrets.token_urlsafe(32)
            self.sessions[sid] = now + 43200
            return sid

    def __call__(self, env, start):
        try:
            return self.handle(env, start)
        except Problem as exc:
            return result(start, 409, {"error": str(exc)})
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
            return result(start, 400, {"error": "Проверьте данные."})
        except (OSError, sqlite3.Error):
            return result(start, 503, {"error": "Проверьте сохранение, обновив страницу."})

    def handle(self, env, start):
        name = env["PATH_INFO"][len(PREFIX):]
        if env["REQUEST_METHOD"] == "GET" and name in ASSETS:
            filename, mime = ASSETS[name]
            body = (Path(__file__).parent / "mobile" / filename).read_bytes()
            return result(start, 200, (body, mime))
        if name != "api" or env["REQUEST_METHOD"] != "POST":
            return result(start, 404, {})
        if not self.ready:
            return result(start, 503, {"error": "Пересчёт ещё не открыт."})
        if (env.get("HTTP_X_COUNT") != "1" or env.get("CONTENT_TYPE") != "application/json"
                or env.get("HTTP_SEC_FETCH_SITE", "same-origin") != "same-origin"):
            return result(start, 403, {})
        n = int(env.get("CONTENT_LENGTH") or "0")
        if not 0 < n <= 8192:
            return result(start, 400, {})
        data = json.loads(env["wsgi.input"].read(n).decode())
        if not isinstance(data, dict):
            return result(start, 400, {})
        op = data["op"]
        attrs = "; HttpOnly; Secure; SameSite=Strict; Path=/inventory/; Max-Age="
        if op == "login":
            sid = self.login(data["password"])
            if not sid:
                return result(start, 401, {"error": "Проверьте пароль. После нескольких попыток подождите минуту."})
            return result(start, 200, {}, [("Set-Cookie", COOKIE + "=" + sid + attrs + "43200")])
        cookies = SimpleCookie()
        cookies.load(env.get("HTTP_COOKIE", ""))
        sid = cookies[COOKIE].value if COOKIE in cookies else ""
        if self.sessions.get(sid, 0) <= time.monotonic():
            return result(start, 401, {"error": "Войдите для продолжения."})
        if op == "logout":
            self.sessions.pop(sid, None)
            return result(start, 200, {}, [("Set-Cookie", COOKIE + "=" + attrs + "0")])
        if op == "catalog":
            return result(start, 200, self.sheet)
        mode = data["mode"]
        view = self.plan if mode == "resolve" else self.sheet
        if not view or mode not in ("spot", "recheck", "full", "resolve") or data["version"] != view["version"]:
            raise Problem("Перечень изменился. Обновите страницу.")
        run = view["version"] + ":" + mode
        with closing(sqlite3.connect(self.path, timeout=8)) as db, db:
            if op == "state":
                return result(start, 200, self.state(db, run))
            if op == "matches" and mode == "resolve":
                return result(start, 200, self.matches(db, run))
            db.execute("BEGIN IMMEDIATE")
            payload = self.action(db, run, mode, data)
        return result(start, 200, payload)

    def state(self, db, run, wh=None, item=None):
        sql = """SELECT c.wh,c.item,c.extra,c.note,c.done,c.rev,c.changed,
                     count(s.seq),group_concat(s.code),b.event
                 FROM counts c LEFT JOIN scans s
                 ON (s.run,s.wh,s.item)=(c.run,c.wh,c.item)
                 LEFT JOIN batch_items b ON (b.run,b.wh,b.item,b.rev)=(c.run,c.wh,c.item,c.rev)
                 WHERE c.run=? """
        args = [run]
        if item is not None:
            sql += " AND c.wh=? AND c.item=? "
            args.extend((wh, item))
        sql += " GROUP BY c.wh,c.item"
        return [dict(wh=w, id=k, extra=a, note=b, done=bool(d), rev=r, changed=t, marks=m,
                     scanned=(codes or "").split(",") if m else [], batch=bool(event))
                for w, k, a, b, d, r, t, m, codes, event in db.execute(sql, args)]

    @staticmethod
    def matches(db, run):
        return {key: dict(answer=answer, rev=rev) for key, answer, rev in db.execute(
            "SELECT item,answer,rev FROM matches WHERE run=?", (run,))}

    def match(self, db, run, data):
        key, answer = data["id"], data["answer"]
        if (self.plan_items.get(key, {}).get("category") not in ("name", "pack")
                or answer not in ("same", "different", "unsure")):
            raise ValueError()
        current = self.matches(db, run).get(key, {})
        rev = current.get("rev", 0)
        if data.get("rev") != rev:
            raise Problem("Ответ изменился. Обновите результаты.")
        db.execute("INSERT OR REPLACE INTO matches VALUES(?,?,?,?,?)",
                   (run, key, answer, rev + 1, int(time.time())))
        return self.matches(db, run)

    def finish_list(self, db, run, data):
        wh, group, op = data["wh"], data["group"], data["op"]
        ids = [k for k, p in self.plan_items.items() if not group or p["category"] == group]
        if not ids or not isinstance(group, str):
            raise ValueError()
        rows = {r["id"]: r for r in self.state(db, run) if r["wh"] == wh}
        # A reopened or manually edited row is never eligible for a bulk change.
        edited = {k for (k,) in db.execute(
            "SELECT DISTINCT item FROM actions WHERE run=? AND wh=? AND op IN ('save','reopen','undo')",
            (run, wh))}
        previous = db.execute("""SELECT b.event FROM batch_items b JOIN counts c
            ON (c.run,c.wh,c.item,c.rev)=(b.run,b.wh,b.item,b.rev)
            WHERE b.run=? AND b.wh=? AND b.scope=? AND b.reverted=0
            ORDER BY b.rowid DESC LIMIT 1""", (run, wh, group)).fetchone()
        last = previous[0] if previous else None
        revert = [k for k, in db.execute("""SELECT b.item FROM batch_items b JOIN counts c
            ON (c.run,c.wh,c.item,c.rev)=(b.run,b.wh,b.item,b.rev)
            WHERE b.run=? AND b.wh=? AND b.event=? AND b.reverted=0 ORDER BY b.item""",
            (run, wh, last))]
        zeros, scanned, pending = [], [], []
        for key in ids:
            row = rows.get(key)
            if row is None:
                zeros.append(key)
            elif row["done"]:
                if row["note"].startswith("Сверить:"):
                    pending.append(key)
            elif (key in edited or row["note"] or Decimal(row["extra"]) != 0
                  or not set(row["scanned"]) <= set(self.plan_items[key]["codes"])):
                pending.append(key)
            elif row["marks"]:
                scanned.append(key)
            else:
                # The only eligible empty existing record is a reverted bulk zero.
                zeros.append(key)
        version = [run, wh, group, last, [(k, rows.get(k, {}).get("rev", 0)) for k in ids]]
        stamp = hmac.new(self.key, json.dumps(version).encode(), "sha256").hexdigest()
        if op == "preview":
            return dict(stamp=stamp, zeros=zeros, scanned=scanned, pending=pending,
                        marks=sum(rows[k]["marks"] for k in scanned), revert=revert, size=len(ids))
        if data.get("stamp") != stamp:
            raise Problem("Список уже изменился. Откройте завершение заново.")
        now = int(time.time())
        if op == "undo_batch":
            if not revert:
                raise Problem("Нет заполнения для отмены.")
            # Only rows still at the original batch revision can be reopened.
            for key in revert:
                db.execute("UPDATE counts SET done=0,rev=rev+1,changed=? WHERE run=? AND wh=? AND item=?",
                           (now, run, wh, key))
            db.execute("UPDATE batch_items SET reverted=1 WHERE run=? AND wh=? AND event=?",
                       (run, wh, last))
            return dict(changed=len(revert), rows=self.state(db, run))
        chosen = zeros + (scanned if data.get("finishScans") is True else [])
        if not chosen:
            raise Problem("Нет позиций для заполнения.")
        event = secrets.token_hex(16)
        for key in chosen:
            rev = rows.get(key, {}).get("rev", 0) + 1
            db.execute("""INSERT INTO counts VALUES(?,?,?,'0','',1,?,?)
                ON CONFLICT(run,wh,item) DO UPDATE SET done=1,rev=excluded.rev,changed=excluded.changed""",
                (run, wh, key, rev, now))
            db.execute("INSERT INTO batch_items(run,wh,scope,event,item,rev) VALUES(?,?,?,?,?,?)",
                       (run, wh, group, event, key, rev))
        return dict(changed=len(chosen), rows=self.state(db, run))

    def action(self, db, run, mode, data):
        op, wh = data["op"], data["wh"]
        if type(wh) is not int or wh not in (0, 1):
            raise ValueError()
        if mode == "resolve" and op in ("preview", "finish_list", "undo_batch"):
            return self.finish_list(db, run, data)
        if mode == "resolve" and op == "match":
            return self.match(db, run, data)
        if op not in ("identify", "scan", "save", "undo", "reopen"):
            raise ValueError()
        key = data.get("id")
        if mode == "resolve":
            allowed, codes = self.plan_items, self.plan_codes
        else:
            allowed = self.items if mode == "full" else self.sheet[mode]
            codes = self.codes
        if op in ("identify", "scan"):
            code, serial = parse_code(data["raw"])
            candidates = [x for x in codes.get(code, []) if x in allowed]
            if mode == "resolve" and code in codes and not candidates:
                raise Problem("Этот код есть в каталоге вне списка сверки. Отложите упаковку.")
            if op == "identify":
                return {"candidates": candidates, "code": code, "marked": bool(serial)}
            if not serial or (candidates and key not in candidates):
                raise Problem("Сверьте название и объём с упаковкой.")
            if codes.get(code) and not candidates:
                raise Problem("Этот код относится к другой позиции. Отложите упаковку для проверки.")
            if not candidates and (not data.get("confirm") or key not in allowed):
                raise Problem("Код не связан с позицией. Сверьте упаковку вручную.")
        if key not in allowed:
            raise ValueError()
        event = data["event"]
        if not isinstance(event, str) or not re.fullmatch("[a-f0-9-]{32,40}", event):
            raise ValueError()
        token = (run, wh, key)
        if db.execute("SELECT 1 FROM actions WHERE run=? AND event=?", (run, event)).fetchone():
            return {"rows": self.state(db, *token), "repeat": True}
        current = db.execute("SELECT extra,note,done,rev FROM counts WHERE run=? AND wh=? AND item=?",
                             token).fetchone() or ("0", "", 0, 0)
        extra, note, done, rev = current
        if data.get("rev") != rev:
            raise Problem("Количество уже изменилось. Обновите список и проверьте результат.")
        if done and op != "reopen":
            raise Problem("Позиция уже готова. Для исправления откройте её заново.")
        now = int(time.time())
        if op == "scan":
            tag = hmac.digest(self.key, (code + serial).encode(), "sha256")
            previous = db.execute("SELECT wh,item FROM scans WHERE run=? AND tag=?", (run, tag)).fetchone()
            if previous:
                raise Problem("Уже учтено на складе «" + self.sheet["warehouses"][previous[0]] +
                              "». Повтор не добавлен.")
            db.execute("INSERT INTO scans(run,wh,item,tag,code) VALUES(?,?,?,?,?)", (*token, tag, code))
        elif op == "undo":
            rm = db.execute("""DELETE FROM scans WHERE seq=(SELECT max(seq) FROM scans
                              WHERE run=? AND wh=? AND item=?)""", token)
            if not rm.rowcount:
                raise Problem("Сканирований нет.")
        elif op == "save":
            extra = str(data["extra"]).strip().replace(",", ".")
            note = data["note"]
            if not re.fullmatch(r"\d{1,6}(?:\.\d{1,6})?", extra):
                raise Problem("Введите количество от нуля, до шести знаков после запятой.")
            if (not isinstance(note, str) or len(note) > 250 or
                    re.search(r"01\d{14}21|[\x00-\x08\x0b-\x1f]", note)):
                raise Problem("Комментарий до 250 символов. Не вставляйте код марки.")
            if mode == "resolve" and Decimal(extra) % 1:
                raise Problem("Укажите целые упаковки. Открытые опишите в примечании.")
            if Decimal(extra) < 0:
                raise ValueError()
            done = 1
        else:
            done = 0
        db.execute("INSERT OR REPLACE INTO counts VALUES(?,?,?,?,?,?,?,?)",
                   (*token, extra, note, done, rev + 1, now))
        db.execute("INSERT INTO actions VALUES(?,?,?,?,?,?)", (run, event, wh, key, op, now))
        return {"rows": self.state(db, *token)}
