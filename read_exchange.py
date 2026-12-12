"""Interactive, read-only exchange check. Only aggregate counts go to stdout."""

import argparse
import getpass
import http.client
import json
import re
import sys
import warnings
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode


PRODUCT_QUERY = """
query Inventory($stores: [String!]!) {
  allProducts(filter: {storeUuid: {in: $stores}}) {
    edges { node { data } }
  }
}
"""


class ExchangeError(Exception):
    """A diagnostic safe to print without provider data or credentials."""


def load_profile(path):
    profile = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(profile, dict) or set(profile) != {
        "client_id", "token_path", "stores_path", "devices_path", "catalog_path"
    }:
        raise ExchangeError("Invalid exchange profile fields.")
    for key, value in profile.items():
        pattern = r"[\w.-]+" if key == "client_id" else r"/[\w.-]+(?:/[\w.-]+)*/?"
        if not isinstance(value, str) or not re.fullmatch(pattern, value) or ".." in value:
            raise ExchangeError(f"Invalid exchange profile field: {key}")
    return profile


def request_json(stage, host, path, *, token=None, body=None):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json" if token else "application/x-www-form-urlencoded"
    try:
        with closing(http.client.HTTPSConnection(host, timeout=60)) as conn:
            conn.request("GET" if body is None else "POST", path, body=body, headers=headers)
            response = conn.getresponse()
            if response.status != 200:
                raise ExchangeError(f"{stage}: HTTP {response.status}")
            return json.load(response)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise ExchangeError(f"{stage}: {type(exc).__name__}") from None


def inventory_ids(rows, stage):
    if not isinstance(rows, list):
        raise ExchangeError(f"{stage}: expected a list.")
    ids = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("uuid"), str) or not row["uuid"]:
            raise ExchangeError(f"{stage}: missing UUID.")
        ids.append(row["uuid"])
    if len(set(ids)) != len(ids):
        raise ExchangeError(f"{stage}: duplicate UUID.")
    return ids


def catalog_counts(result):
    if not isinstance(result, dict) or result.get("errors"):
        raise ExchangeError("Catalog: invalid response or GraphQL errors.")
    try:
        edges = result["data"]["allProducts"]["edges"]
        if not isinstance(edges, list):
            raise ExchangeError("Catalog: expected a list of edges.")
        rows = [edge["node"]["data"] for edge in edges]
    except (KeyError, TypeError):
        raise ExchangeError("Catalog: unexpected GraphQL structure.") from None
    inventory_ids(rows, "Catalog")
    products = [row for row in rows if row.get("group") is not True]
    return {
        "groups": len(rows) - len(products),
        "products": len(products),
        "with_price": sum(row.get("price") is not None for row in products),
        "with_cost_price": sum(row.get("costPrice") is not None for row in products),
        "with_quantity": sum(row.get("quantity") is not None for row in products),
    }


def check_exchange(profile, username, password):
    if not username or not password:
        raise ExchangeError("Both exchange credentials are required.")
    form = urlencode({
        "client_id": profile["client_id"], "scope": "openid", "grant_type": "password",
        "username": username, "password": password,
    })
    auth = request_json("Login", "auth.easykassa.ru", profile["token_path"], body=form)
    token = auth.get("access_token") if isinstance(auth, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]+", token):
        raise ExchangeError("Login: missing or invalid access token.")

    stores = request_json("Stores", "exchange1c.easykassa.ru", profile["stores_path"], token=token)
    store_ids = inventory_ids(stores, "Stores")
    devices = request_json("Devices", "exchange1c.easykassa.ru", profile["devices_path"], token=token)
    device_ids = inventory_ids(devices, "Devices")
    catalogs = []
    for store_id in store_ids:
        body = json.dumps({"query": PRODUCT_QUERY, "variables": {"stores": [store_id]}})
        result = request_json("Catalog", "api.easykassa.ru", profile["catalog_path"],
                              token=token, body=body)
        catalogs.append(catalog_counts(result))
    return {"stores": len(store_ids), "devices": len(device_ids), "catalogs": catalogs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, default=Path("private/exchange.json"))
    args = parser.parse_args()
    try:
        profile = load_profile(args.profile)
    except (OSError, ValueError):
        raise SystemExit("Cannot read the exchange profile. Check the path and JSON format.") from None
    if not sys.stdin.isatty():
        raise SystemExit("An interactive terminal is required.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        username = getpass.getpass("Exchange login (hidden): ")
        password = getpass.getpass("Exchange password (hidden): ")
    print(json.dumps(check_exchange(profile, username, password)))


if __name__ == "__main__":
    try:
        main()
    except ExchangeError as exc:
        raise SystemExit(str(exc)) from None
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        raise SystemExit("Secure input unavailable or cancelled.") from None
