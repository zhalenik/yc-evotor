import io
import json
import os
import secrets
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

from count_app import CountApp, Problem, parse_code
from prepare_count import assemble, protect, reconciliation
from read_yclients import inventory

CODE = "04006381333931"
MARK = "01" + CODE + "21ABC123"


class CountTests(unittest.TestCase):
    def open_list(self):
        labels = ["difference", "difference", "difference", "name", "pack", "unpaired"]
        rows = [dict(id=str(i), category=g, codes=[CODE] if i == 1 else [])
                for i, g in enumerate(labels)]
        spec = dict(base="v", version="a" * 20, otherCodes=[], items=rows)
        (self.directory / "reconcile.enc").write_bytes(self.cipher.encrypt(json.dumps(spec).encode()))
        self.app = CountApp(self.directory, self.cipher)
        self.app.sessions["test"] = float("inf")
        self.cookie = "__Secure-stock=test"
        return dict(version=spec["version"], mode="resolve", group="")

    def test_bulk_scope_scan_protection_and_undo(self):
        ctx = self.open_list()
        self.request("save", id="0", extra="3", note="", **ctx)
        self.request("scan", id="1", raw=MARK, **ctx)
        self.request("save", id="3", extra="0", note="Сверить: упаковка", **ctx)
        self.request("save", id="4", extra="2", note="одна открыта", **ctx)
        self.request("reopen", id="4", rev=1, **ctx)
        self.request("save", id="2", wh=1, extra="1", note="", **ctx)
        plan = self.request("preview", **ctx)
        self.assertEqual(plan["zeros"], ["2", "5"])
        self.assertEqual(plan["pending"], ["3", "4"])
        self.assertEqual(plan["scanned"], ["1"])
        self.request("finish_list", 409, wh=1, stamp=plan["stamp"], **ctx)
        self.request("finish_list", 409, stamp=plan["stamp"], **dict(ctx, group="pack"))
        result = self.request("finish_list", stamp=plan["stamp"], finishScans=True, **ctx)
        self.assertEqual(result["changed"], 3)
        self.request("finish_list", 409, stamp=plan["stamp"], **ctx)
        current = {(r["id"], r["wh"]): r for r in result["rows"]}
        self.assertEqual(current["0", 0]["extra"], "3")
        self.assertEqual(current["1", 0]["marks"], 1)
        self.assertTrue(current["1", 0]["done"])
        self.assertEqual(current["2", 1]["extra"], "1")
        self.assertFalse(current["3", 0]["batch"])
        self.assertFalse(current["4", 0]["done"])
        self.assertTrue(current["5", 0]["batch"])
        self.request("reopen", id="2", rev=1, **ctx)
        self.request("save", id="2", rev=2, extra="7", note="", **ctx)
        after = self.request("preview", **ctx)
        self.assertEqual(after["revert"], ["1", "5"])
        undo = self.request("undo_batch", stamp=after["stamp"], **ctx)
        self.assertEqual(undo["changed"], 2)
        self.assertFalse(any(r["batch"] for r in undo["rows"]))
        self.assertEqual(sum(r["marks"] for r in undo["rows"]), 1)
        self.assertEqual(next(r["extra"] for r in undo["rows"] if r["id"]=="2" and r["wh"]==0), "7")
        self.assertEqual(self.request("preview", **ctx)["zeros"], ["5"])
        self.request("scan", 409, id="1", wh=1, raw=MARK, **ctx)

    def test_batch_does_not_cover_other_groups_or_concurrent_edits(self):
        ctx = self.open_list()
        ctx["group"] = "difference"
        plan = self.request("preview", **ctx)
        self.request("scan", id="1", raw=MARK, **ctx)
        self.request("finish_list", 409, stamp=plan["stamp"], **ctx)
        self.assertEqual(len(self.request("state", **ctx)), 1)
        plan = self.request("preview", **ctx)
        out = self.request("finish_list", stamp=plan["stamp"], finishScans=False, **ctx)
        self.assertEqual({r["id"] for r in out["rows"] if r["done"]}, {"0", "2"})
        self.assertEqual(len(out["rows"]), 3)
        self.request("preview", 400, **dict(ctx, group="invalid"))
        self.request("finish_list", 400, mode="full", group="")

    def test_pair_decisions_are_independent_of_stock(self):
        ctx = self.open_list()
        self.request("match", id="3", answer="same", **ctx)
        self.request("match", 409, id="3", answer="different", wh=1, **ctx)
        self.request("match", id="4", answer="unsure", **ctx)
        self.request("match", 400, id="0", answer="same", **ctx)
        self.request("match", 400, id="3", answer="both", **ctx)
        self.assertEqual(self.request("state", **ctx), [])
        self.request("match", id="3", answer="different", wh=1, rev=1, **ctx)
        plan = self.request("preview", **ctx)
        self.request("finish_list", stamp=plan["stamp"], **ctx)
        self.open_list()
        self.assertEqual(self.request("matches", **ctx),
                         {"3": {"answer": "different", "rev": 2}, "4": {"answer": "unsure", "rev": 1}})
        self.assertEqual(self.request("preview", wh=1, **ctx)["size"], 6)
        self.assertEqual(len(self.request("preview", wh=1, **ctx)["zeros"]), 6)
        self.assertEqual(self.request("state", mode="recheck"), [])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TEST_STORAGE_DIR"))
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.cipher = Fernet(Fernet.generate_key())
        password = secrets.token_urlsafe(24)
        self.sheet = dict(version="v", warehouses=["one", "two"], spot=["a"], items=[
            dict(id="a", codes=[CODE]), dict(id="b", codes=[])])
        (self.directory / "counts.enc").write_bytes(self.cipher.encrypt(protect(self.sheet, password)))
        self.app = CountApp(self.directory, self.cipher)
        self.cookie = ""
        self.request("login", password=password)

    def request(self, op, status=200, **args):
        body = json.dumps(dict(dict(op=op, mode="spot", wh=0, id="a", rev=0, version="v",
                                    event=secrets.token_hex(16)), **args)).encode()
        env = dict(PATH_INFO="/inventory/api", REQUEST_METHOD="POST", HTTP_COOKIE=self.cookie,
                   CONTENT_TYPE="application/json", HTTP_X_COUNT="1", CONTENT_LENGTH=str(len(body)))
        env["wsgi.input"] = io.BytesIO(body)

        def start(response, fields):
            self.assertEqual(int(response[:3]), status)
            for k, v in fields:
                if k == "Set-Cookie":
                    self.assertIn("HttpOnly; Secure; SameSite=Strict", v)
                    self.cookie = v.split(";")[0]
        return json.loads(b"".join(self.app(env, start)))

    def test_api_protection_and_no_provider_credentials(self):
        self.assertEqual(self.request("catalog"), dict(self.sheet, recheck=["a"]))
        self.request("logout")
        self.request("catalog", 401)
        self.request("login", 401, password="invalid")

    def test_serial_once_across_warehouses_and_restart(self):
        self.assertTrue(self.request("identify", raw=MARK)["marked"])
        self.assertFalse(self.request("identify", raw=CODE)["marked"])
        self.request("scan", raw=MARK + "\x1d93abcd")
        self.request("scan", 409, wh=1, raw=MARK + "93abcd")
        self.request("scan", 409, rev=1, raw=CODE)
        self.request("scan", rev=0, raw=MARK, mode="full")
        self.request("undo", rev=1)
        self.request("scan", wh=1, raw=MARK)
        self.app = CountApp(self.directory, self.cipher)
        with closing(sqlite3.connect(self.app.path)) as db:
            result = self.app.state(db, "v:spot", 1, "a")
            self.assertEqual(result[0]["marks"], 1)
        self.assertNotIn(b"ABC123", self.app.path.read_bytes())

    def test_literal_serial_with_separator_text(self):
        for serial in ("5<GS>6", "5(21)6"):
            raw = "01" + CODE + "21" + serial
            self.assertEqual(parse_code(raw), (CODE, serial))
            self.assertEqual(parse_code(raw + "<GS>93abcd"), (CODE, serial))

    def test_recheck_is_independent_and_survives_restart(self):
        self.request("save", extra="1", note="first")
        original = self.request("state")
        spec = {"version": "v", "items": ["a", "b"], "labels": {"b": "alternate"}}
        (self.directory / "recheck.enc").write_bytes(self.cipher.encrypt(json.dumps(spec).encode()))
        self.app = CountApp(self.directory, self.cipher)
        self.app.sessions["test"] = float("inf")
        self.cookie = "__Secure-stock=test"
        self.assertEqual(self.request("catalog")["recheck"], ["a", "b"])
        self.assertEqual(self.request("state", mode="recheck"), [])
        self.request("scan", mode="recheck", raw=MARK)
        self.request("scan", 409, mode="recheck", wh=1, raw=MARK + "\x1d93abcd")
        self.request("save", mode="recheck", id="b", extra="0", note="")
        rows = self.request("state", mode="recheck")
        self.assertEqual([(r["extra"], r["marks"]) for r in rows], [("0", 1), ("0", 0)])
        self.assertEqual(self.request("state"), original)
        self.assertEqual(self.request("state", mode="full"), [])

    def test_camera_preserves_special_serial_characters(self):
        self.assertEqual(parse_code("01" + CODE + "215(21)Z"), (CODE, "5(21)Z"))
        self.assertEqual(parse_code("(01)" + CODE + "(21)5AB!YZ"), (CODE, "5AB!YZ"))

    def test_isolated_reconciliation(self):
        yc = dict(storage_id="s", warehouses={"s": "one", "t": "two"}, at="now", rows=[
            dict(good_id=1, title="item", unit_equals=1, unit_short_title="шт",
                 service_unit_short_title="шт", stock=dict(s=1, t=0), barcode=CODE)])
        ev = dict(at="now", rows=[dict(uuid=k, name="unit", type="NORMAL", quantity=1,
                  allowToSell=True, measureName="шт", barCodes=[code]) for k, code in
                  [("a", CODE), ("b", CODE), ("c", "5901234123457")]])
        task = dict(group="difference", good_id=1, label="sample", hint="", cards=["a", "b"])
        with self.assertRaises(ValueError):
            reconciliation(self.sheet, yc, ev, [task, task])
        with self.assertRaises(ValueError):
            reconciliation(self.sheet, yc, ev, [dict(task, cards=["a"])])
        plan = reconciliation(self.sheet, yc, ev, [task])
        self.request("scan", raw=MARK)
        (self.directory / "reconcile.enc").write_bytes(self.cipher.encrypt(json.dumps(plan).encode()))
        self.app = CountApp(self.directory, self.cipher)
        self.app.sessions["test"] = float("inf")
        self.cookie = "__Secure-stock=test"
        data = self.request("catalog")["resolve"]
        self.assertNotIn("otherCodes", data)
        self.assertEqual(len(data["items"][0]["cards"]), 2)
        opts = dict(mode="resolve", version=plan["version"], id="y1")
        self.request("state", 409, mode="resolve")
        self.request("identify", 409, raw="5901234123457", **opts)
        self.request("scan", 409, raw="010590123412345721ABC123", confirm=True, **opts)
        self.request("save", 409, extra="0.5", note="", **opts)
        self.request("scan", raw=MARK, **opts)
        self.request("scan", 409, raw=MARK, wh=1, **opts)
        self.request("save", extra="0", note="", rev=1, **opts)
        self.request("save", extra="0", note="", wh=1, **opts)
        self.assertEqual(len(self.request("state", **opts)), 2)
        self.assertEqual(self.request("state")[0]["marks"], 1)
        self.assertEqual(self.request("state", mode="recheck"), [])
        self.assertEqual(self.request("state", mode="full"), [])

    def test_worker_headers(self):
        env = dict(PATH_INFO="/inventory/datamatrix-worker.js", REQUEST_METHOD="GET")
        headers = {}
        self.app(env, lambda status, fields: headers.update(fields))
        self.assertIn("wasm-unsafe-eval", headers["Content-Security-Policy"])
        self.assertIn("camera=(self)", headers["Permissions-Policy"])

    def test_zero_distinct_from_unchecked_and_stale_edits_blocked(self):
        self.assertEqual(self.request("state"), [])
        event = secrets.token_hex(16)
        self.request("save", extra="0", note="", event=event)
        self.assertTrue(self.request("save", extra="0", note="", event=event)["repeat"])
        self.request("save", 409, extra="2", note="")
        self.request("save", 400, id="b", extra="2", note="")
        self.request("reopen", rev=1)
        self.request("save", 409, extra="-1", note="", rev=2)
        self.request("save", 409, extra="1", note=MARK, rev=2)
        self.request("save", extra="0,5", note="opened", rev=2)
        self.assertEqual(self.request("state")[0]["extra"], "0.5")
        self.assertEqual(self.request("state", mode="full"), [])

    def test_code_profiles(self):
        for suffix in ["", "\x1d93abcd", "93abcd", "91abcd92" + "A" * 44]:
            self.assertEqual(parse_code("]d2" + MARK + suffix), (CODE, "ABC123"))
        for raw in ["", "4006381333932", MARK + "??", "01" + CODE + "21АЛЬФА1"]:
            with self.assertRaises(Problem):
                parse_code(raw)

    @patch("read_yclients.time.sleep")
    @patch("read_yclients.fetch")
    def test_warehouse_amounts_and_duplicate_cards(self, fetch, sleep):
        fetch.side_effect = [{"user_token": "temporary"}, [{"id": 1}],
                             [{"id": 2, "for_sale": 0, "title": "B"}, {"id": 3, "for_sale": 1, "title": "A"}],
                             [{"good_id": 1, "barcode": CODE, "title": "sample", "unit_equals": 1,
                               "actual_amounts": [{"storage_id": 2, "amount": 4}, {"storage_id": 3, "amount": 0}]}], []]
        yc = inventory("example", "user", "hidden", include_all=True)
        ev = dict(at="now", rows=[dict(uuid=k, name="example", barCodes=[CODE]) for k in ["a", "b"]])
        data = assemble(yc, ev, [dict(uuid="a", good_id=1, label="sample")])
        self.assertEqual(data["warehouses"], ["A", "B"])
        self.assertEqual(data["items"][0]["yc"], [0, 4])
        self.assertEqual(len(data["items"][0]["cards"]), 2)
        self.assertEqual(data["spot"], ["y1"])
