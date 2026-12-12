import json
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

from read_exchange import ExchangeError, catalog_counts, check_exchange, load_profile


PROFILE = {
    "client_id": "sample", "token_path": "/login", "stores_path": "/stores",
    "devices_path": "/devices", "catalog_path": "/graphql/",
}


def catalog(*rows):
    return {"data": {"allProducts": {"edges": [{"node": {"data": row}} for row in rows]}}}


class ExchangeTest(unittest.TestCase):
    def test_profile_accepts_only_local_paths_and_client_id(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profile.json"
            path.write_text(json.dumps(PROFILE), encoding="utf-8-sig")
            self.assertEqual(load_profile(path), PROFILE)
            for change in ({"token_path": "//other/route"}, {"catalog_path": "/../route"},
                           {"password": "unwanted"}, {"devices_path": "/devices?extra=1"}):
                path.write_text(json.dumps(PROFILE | change), encoding="utf-8")
                with self.assertRaises(ExchangeError):
                    load_profile(path)

    @patch("read_exchange.http.client.HTTPSConnection")
    def test_read_only_per_store_and_no_credentials_in_report(self, connect):
        session = secrets.token_urlsafe()
        password = secrets.token_urlsafe() + "&+%="
        response = connect.return_value.getresponse.return_value
        response.status = 200
        response.read.side_effect = [json.dumps(value).encode() for value in [
            {"access_token": session}, [{"uuid": "north"}, {"uuid": "south"}],
            [{"uuid": "register"}],
            catalog({"uuid": "group", "group": True}, {"uuid": "item", "price": 0,
                    "quantity": 0, "costPrice": 1}, {"uuid": "service", "quantity": None}),
            catalog(),
        ]]
        report = check_exchange(PROFILE, "sample", password)
        self.assertEqual((report["stores"], report["devices"]), (2, 1))
        self.assertEqual(report["catalogs"][0], {
            "groups": 1, "products": 2, "with_price": 1, "with_cost_price": 1, "with_quantity": 1,
        })
        self.assertEqual(report["catalogs"][1]["products"], 0)
        calls = connect.return_value.request.call_args_list
        self.assertEqual([call.args for call in calls], [
            ("POST", "/login"), ("GET", "/stores"), ("GET", "/devices"),
            ("POST", "/graphql/"), ("POST", "/graphql/"),
        ])
        self.assertEqual(parse_qs(calls[0].kwargs["body"])["password"], [password])
        self.assertNotIn("Authorization", calls[0].kwargs["headers"])
        for call in calls[1:]:
            self.assertEqual(call.kwargs["headers"]["Authorization"], f"Bearer {session}")
        for call, store in zip(calls[3:], ["north", "south"]):
            payload = json.loads(call.kwargs["body"])
            self.assertTrue(payload["query"].strip().startswith("query "))
            self.assertEqual(payload["variables"], {"stores": [store]})
        for private in (session, password, "sample", "north", "register", "item"):
            self.assertNotIn(private, json.dumps(report))

    @patch("read_exchange.http.client.HTTPSConnection")
    def test_auth_failure_stops_without_reading_or_printing_response(self, connect):
        response = connect.return_value.getresponse.return_value
        response.status = 401
        with self.assertRaisesRegex(ExchangeError, "^Login: HTTP 401$"):
            check_exchange(PROFILE, "sample", secrets.token_urlsafe())
        response.read.assert_not_called()
        connect.assert_called_once()

    def test_partial_or_ambiguous_results_fail_closed(self):
        for data in (catalog() | {"errors": [{"message": "partial"}]}, {"data": None},
                     catalog({"uuid": "same"}, {"uuid": "same"}), catalog({})):
            with self.assertRaises(ExchangeError):
                catalog_counts(data)
