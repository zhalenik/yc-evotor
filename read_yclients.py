"""Read the default retail warehouse via YCLIENTS user login (legacy partner API)."""

import argparse
import getpass
import http.client
import json
import math
import os
import re
import sys
import time
import warnings
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


class InventoryError(Exception):
    """Sanitized failure, without the provider response or authentication details."""


def identifier(value):
    if not re.fullmatch(r"[1-9][0-9]*", str(value)):
        raise InventoryError("Invalid resource ID.")
    return str(value)


def objects(value):
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise InventoryError("Expected a list of objects.")
    return value


def single(rows, stage):
    if len(rows) != 1:
        raise InventoryError(f"{stage}: expected one match, found {len(rows)}.")
    return rows[0]


def fetch(partner, path, *, session=None, credentials=None):
    if not re.fullmatch(r"[A-Za-z0-9._~-]+", partner):
        raise InventoryError("Invalid partner key format.")
    if credentials is not None:
        if path != "auth" or session is not None:
            raise InventoryError("Only user authentication may use POST.")
        payload = json.dumps(credentials).encode()
    else:
        if not session or not re.fullmatch(r"[A-Za-z0-9._~-]+", session):
            raise InventoryError("Missing or invalid user session.")
        payload = None
    headers = {
        "Accept": "application/vnd.yclients.v2+json",
        "Content-Type": "application/json",
        "Authorization": "Bearer " + partner + (", User " + session if session else ""),
    }
    try:
        with closing(http.client.HTTPSConnection("api.yclients.ru", timeout=40)) as conn:
            conn.request("GET" if payload is None else "POST", "/api/v1/" + path,
                         body=payload, headers=headers)
            response = conn.getresponse()
            if payload is not None and response.status == 200:
                raise InventoryError("Interactive confirmation required. No stock requested.")
            if response.status != (201 if payload is not None else 200):
                stage = "Login" if payload is not None else "Read"
                raise InventoryError(f"{stage}: HTTP {response.status}")
            envelope = json.load(response)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise InventoryError(f"Transport: {type(exc).__name__}") from None
    if not isinstance(envelope, dict) or envelope.get("success") is not True:
        raise InventoryError("API did not confirm success.")
    return envelope.get("data")


def inventory(partner, login, password, company_id=None, *, include_all=False):
    if not login or not password:
        raise InventoryError("Both login and password are required.")
    auth = fetch(partner, "auth", credentials={"login": login, "password": password})
    if not isinstance(auth, dict) or not isinstance(auth.get("user_token"), str):
        raise InventoryError("Login: no user token.")

    def get(path):
        return objects(fetch(partner, path, session=auth["user_token"]))

    companies = get("companies?my=1")
    if company_id is not None:
        selected = identifier(company_id)
        companies = [r for r in companies if identifier(r.get("id")) == selected]
    cid = identifier(single(companies, "Company").get("id"))
    warehouses = get(f"storages/{cid}")
    labels = {identifier(r.get("id")): r.get("title") for r in warehouses}
    if len(labels) != len(warehouses):
        raise InventoryError("Duplicate warehouse ID.")
    stores = [s for s in warehouses if str(s.get("for_sale")) in ("1", "True")]
    sid = identifier(single(stores, "Default retail warehouse").get("id"))
    goods = {}
    for page in range(1, 1002):
        batch = get(f"goods/{cid}?count=100&page={page}")
        if not batch:
            break
        for item in batch:
            gid = identifier(item.get("good_id"))
            if gid in goods:
                raise InventoryError("Repeated product ID. Inventory may have changed.")
            amounts = [v.get("amount") for v in objects(item.get("actual_amounts", []))
                       if identifier(v.get("storage_id")) == sid]
            value = single(amounts, "Amount") if amounts else None
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
                raise InventoryError("Invalid stock amount.")
            row = {k: item.get(k) for k in (
                "good_id", "title", "barcode", "article", "category", "unit_short_title",
                "service_unit_short_title", "unit_equals", "cost", "is_goods_mark_enabled",
            )}
            goods[gid] = dict(row, amount=value)
            if include_all:
                stock = dict.fromkeys(labels)
                seen = set()
                for entry in objects(item.get("actual_amounts", [])):
                    key = identifier(entry.get("storage_id"))
                    if key not in stock:
                        continue
                    if key in seen:
                        raise InventoryError("Duplicate warehouse quantity.")
                    seen.add(key)
                    qty = entry.get("amount")
                    if qty is not None and (type(qty) not in (int, float) or not math.isfinite(qty)):
                        raise InventoryError("Invalid warehouse quantity.")
                    stock[key] = qty
                goods[gid]["stock"] = stock
        time.sleep(0.25)
    else:
        raise InventoryError("Pagination limit reached. No partial export.")
    result = {"at": datetime.now(timezone.utc).isoformat(), "company_id": cid,
              "storage_id": sid, "rows": list(goods.values())}
    if include_all:
        result["warehouses"] = labels
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id")
    parser.add_argument("--all-warehouses", action="store_true")
    parser.add_argument("--output", type=Path, help="New private JSON file")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        raise InventoryError("Use a secure interactive terminal.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        report = inventory(getpass.getpass("Legacy partner token: "),
                           getpass.getpass("User login: "), getpass.getpass("Password: "),
                           args.company_id, include_all=args.all_warehouses)
    if args.output:
        os.umask(0o077)
        with args.output.open("x", encoding="utf-8") as file:
            json.dump(report, file, ensure_ascii=False)
    print(json.dumps({"goods": len(report["rows"]),
                      "missing_amounts": sum(r["amount"] is None for r in report["rows"])}))


if __name__ == "__main__":
    try:
        main()
    except InventoryError as exc:
        raise SystemExit(str(exc)) from None
    except (OSError, EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        raise SystemExit("Secure input or export unavailable.") from None
