import json
import unittest
from unittest.mock import patch

from audit_stock import gtin, instance_key, match_retail, trace_sales
from probe_product import new_probe
from read_yclients import InventoryError, inventory


class RetailTest(unittest.TestCase):
    @patch("read_yclients.time.sleep")
    @patch("read_yclients.http.client.HTTPSConnection")
    def test_selects_sale_stock_reads_short_pages_and_keeps_unknown(self, connect, _sleep):
        conn = connect.return_value
        response = conn.getresponse.return_value
        pages = [
            {"user_token": "temporary"}, [{"id": 3}], [{"id": 4, "for_sale": 0}, {"id": 5, "for_sale": 1}],
            [{"good_id": 1, "actual_amounts": [{"storage_id": 4, "amount": 42},
                                               {"storage_id": "5", "amount": 0}]}],
            [{"good_id": 2, "actual_amounts": []}], [],
        ]
        response.read.side_effect = [json.dumps({"success": True, "data": p}).encode() for p in pages]
        def reply():
            response.status = 201 if conn.request.call_count == 1 else 200
            return response
        conn.getresponse.side_effect = reply
        report = inventory("example", "user", "hidden")
        self.assertEqual(report["storage_id"], "5")
        self.assertEqual([r["amount"] for r in report["rows"]], [0, None])
        calls = conn.request.call_args_list
        self.assertEqual(calls[0].args, ("POST", "/api/v1/auth"))
        self.assertTrue(all(c.args[0] == "GET" and c.kwargs["body"] is None for c in calls[1:]))
        self.assertEqual(calls[-1].kwargs["headers"]["Authorization"], "Bearer example, User temporary")
        self.assertNotIn("temporary", json.dumps(report))
        self.assertNotIn("hidden", json.dumps(report))

    @patch("read_yclients.http.client.HTTPSConnection")
    def test_stop_on_interactive_login(self, connect):
        connect.return_value.getresponse.return_value.status = 200
        with self.assertRaisesRegex(InventoryError, "confirmation"):
            inventory("example", "user", "hidden")
        self.assertEqual(connect.return_value.request.call_count, 1)

    @patch("read_yclients.time.sleep")
    @patch("read_yclients.fetch")
    def test_refuse_ambiguous_stores_and_duplicate_pages(self, fetch, _sleep):
        start = [{"user_token": "temporary"}, [{"id": 1}]]
        sale = {"id": 2, "for_sale": 1}
        page = [{"good_id": 5}]
        for scenario in [[[sale, sale]], [[sale], page, page],
                         [[sale], [{"good_id": 8, "actual_amounts": [{"storage_id": 2}] * 2}]]]:
            fetch.side_effect = start + scenario
            with self.assertRaises(InventoryError):
                inventory("example", "user", "hidden")

    def test_check_digit_and_numeric_leading_zeroes(self):
        self.assertEqual(gtin("4006381333931"), "04006381333931")
        self.assertIsNone(gtin("4006381333932"))
        self.assertIsNone(gtin("12345"))
        self.assertEqual(instance_key("010400638133393121ABC\x1d91ABC"), ("04006381333931", "ABC"))
        self.assertIsNone(instance_key("010400638133393221ABC"))

    def test_serial_match_requires_unique_receipt_and_suppresses_mark(self):
        entry = {"document": 1, "uuid": "old", "mark": "010400638133393121ABC"}
        sold = dict(entry, document=2, uuid="new", mark=entry["mark"] + "\x1d91ABC")
        for receipts, reason in (([], "unlinked"), ([entry], "different"),
                                 ([entry, entry], "ambiguous")):
            [report] = trace_sales(receipts, [sold])
            self.assertEqual(report["reason"], reason)
            self.assertNotIn("ABC", json.dumps(report))

    def test_disabled_duplicate_blocks_comparison(self):
        card = {"uuid": "a", "barCodes": ["4006381333931"] * 2, "measureName": "шт", "quantity": -2}
        item = {"good_id": 1, "barcode": "04006381333931", "amount": 1,
                "unit_equals": 1, "unit_short_title": "шт", "service_unit_short_title": "шт"}
        self.assertEqual(next(match_retail([card], [item]))["delta"], 3)
        duplicate = dict(card, uuid="b", allowToSell=False)
        self.assertEqual(next(match_retail([card, duplicate], [item]))["reason"], "ambiguous")
        self.assertEqual(next(match_retail([card], [dict(item, amount=None)]))["reason"], "missing")
        self.assertEqual(next(match_retail([card], [dict(item, unit_equals=2)]))["reason"], "units")

    def test_probe_is_disabled_and_new(self):
        before = [{"name": "ordinary", "uuid": "previous"}]
        data = new_probe("one", before)
        self.assertEqual(data["key"], "uuidAsKey")
        [product] = data["products"]
        self.assertNotEqual(product["uuid"], "previous")
        self.assertIs(product["allowToSell"], False)
        self.assertEqual((product["barCodes"], product["quantity"]), ([], 0))
        with patch("probe_product.uuid.uuid4", return_value=product["uuid"]):
            with self.assertRaises(ValueError):
                new_probe("one", [product])
