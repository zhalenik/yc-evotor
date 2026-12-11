"""Read-only local CLI. Print counters or save a private inventory snapshot."""

import argparse
import http.client
import json
import os
import sqlite3
import ssl
import time
from contextlib import closing
from datetime import datetime, timezone
from urllib.parse import quote, urlencode

from receiver import db_path, token_cipher


MEDIA = "application/vnd.evotor.v2+json"


def load_token(user_id):
    uri = db_path().resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        if user_id:
            rows = db.execute("SELECT credential FROM installations WHERE user_id = ?", (user_id,)).fetchall()
        else:
            rows = db.execute("SELECT credential FROM installations LIMIT 2").fetchall()
    if not rows:
        raise SystemExit("No matching installation token received.")
    if len(rows) != 1:
        raise SystemExit("Multiple installations. Select one with --user-id.")
    return token_cipher().decrypt(rows[0][0]).decode("ascii")


class Cloud:
    def __init__(self, token):
        self.headers = {"Authorization": f"Bearer {token}", "Accept": MEDIA, "Content-Type": MEDIA}
        self.context = ssl.create_default_context()
        if ca_file := os.environ.get("EVOTOR_CA_FILE"):
            self.context.load_verify_locations(cafile=ca_file)

    def page(self, path, params):
        target = path + ("?" + urlencode(params) if params else "")
        with closing(http.client.HTTPSConnection("api.evotor.ru", timeout=30, context=self.context)) as conn:
            conn.request("GET", target, headers=self.headers)
            response = conn.getresponse()
            if response.status != 200:
                reset = response.getheader("X-RateLimit-Reset", "")
                wait = f"; retry in {reset}s" if response.status == 429 and reset.isdigit() else ""
                raise SystemExit(f"GET {path}: HTTP {response.status}{wait}")
            data = json.load(response)
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise SystemExit(f"GET {path}: unexpected collection format")
        return data

    def items(self, path, **params):
        seen = set()
        while True:
            data = self.page(path, params)
            yield from data["items"]
            cursor = data.get("paging", {}).get("next_cursor")
            if not cursor:
                return
            if cursor in seen:
                raise SystemExit(f"GET {path}: repeated pagination cursor")
            seen.add(cursor)
            params = {"cursor": cursor}


def select_fields(rows, fields):
    return [{key: row[key] for key in fields if key in row} for row in rows]


def run(cloud):
    stores = select_fields(cloud.items("/stores"), ("id", "name"))
    devices = select_fields(cloud.items("/devices"), ("id", "name", "store_id"))
    report = {"observed_at": datetime.now(timezone.utc).isoformat(), "stores": stores, "devices": devices}
    counts = {"stores": len(stores), "devices": len(devices), "catalogs": []}
    since = int((time.time() - 86400) * 1000)
    for store in stores:
        base = "/stores/" + quote(store["id"], safe="")
        store["groups"] = select_fields(cloud.items(base + "/product-groups"), ("id", "name", "parent_id"))
        products = select_fields(cloud.items(base + "/products"),
                                 ("id", "name", "type", "parent_id", "price", "cost_price", "quantity"))
        store["products"] = products
        sales = sum(1 for _ in cloud.items(base + "/documents", since=since, type="SELL"))
        store["sales_last_24h"] = sales
        counts["catalogs"].append({
            "groups": len(store["groups"]), "products": len(products), "sales_last_24h": sales,
            **{f"with_{field}": sum(p.get(field) is not None for p in products)
               for field in ("price", "cost_price", "quantity")},
        })
    return report, counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-id")
    parser.add_argument("--output", help="New private JSON file for the inventory snapshot")
    args = parser.parse_args()
    os.umask(0o077)
    report, counts = run(Cloud(load_token(args.user_id)))
    if args.output:
        with open(args.output, "x", encoding="utf-8") as file:
            json.dump(report, file, ensure_ascii=False, indent=2)
    print(json.dumps(counts))
