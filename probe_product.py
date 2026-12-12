"""Prepare one disabled test product for a privately configured exchange client."""

import uuid


def new_probe(store_id, existing):
    key = str(uuid.uuid4())
    name = f"ТЕСТ ОБМЕНА {key[:8].upper()} НЕ ПРОДАВАТЬ"
    if not store_id or any(
        item["uuid"].casefold() == key or item.get("name", "").strip().casefold() == name.casefold()
        for item in existing
    ):
        raise ValueError("Missing store or conflicting test product")
    product = {
        "uuid": key, "name": name, "group": False, "parentUuid": "",
        "measureName": "шт", "type": "NORMAL", "tax": "NO_VAT",
        "allowToSell": False, "barCodes": [], "quantity": 0, "price": 1, "costPrice": 0,
    }
    return {"store": store_id, "products": [product], "key": "uuidAsKey"}
