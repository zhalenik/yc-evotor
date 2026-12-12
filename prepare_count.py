"""Build a private, frozen count sheet. Never embed account data in the image."""

import argparse
import getpass
import hashlib
import json
import os
import secrets
from collections import defaultdict
from pathlib import Path

from audit_stock import gtin


def assemble(yc, exchange, focus):
    warehouses = yc["warehouses"]
    if len(warehouses) != 2 or yc["storage_id"] not in warehouses:
        raise ValueError("Expected a retail warehouse and one secondary warehouse")
    order = [yc["storage_id"], *sorted(set(warehouses) - {yc["storage_id"]})]
    items = {}
    owners = defaultdict(set)
    for row in yc["rows"]:
        key = "y" + str(row["good_id"])
        if key in items:
            raise ValueError("Duplicate good")
        code = gtin(row.get("barcode"))
        codes = [code] if code else []
        if code:
            owners[code].add(key)
        items[key] = dict(id=key, name=row["title"], category=row.get("category") or "",
                          unit=row["unit_short_title"], factor=row["unit_equals"],
                          writeUnit=row["service_unit_short_title"],
                          yc=[row["stock"][k] for k in order], codes=codes,
                          cards=[], manual=False)
    cards = {}
    for card in exchange["rows"]:
        if card.get("group") or card.get("type") == "SERVICE":
            continue
        if card["uuid"] in cards:
            raise ValueError("Duplicate exchange UUID")
        cards[card["uuid"]] = card
    # Merge aliases for counting only. Never merge provider records.
    groups = []
    for uid, card in cards.items():
        codes = {c for raw in card.get("barCodes") or [] if (c := gtin(raw))}
        together = [g for g in groups if g[0] & codes]
        members = {uid}
        for group in together:
            codes.update(group[0])
            members.update(group[1])
            groups.remove(group)
        groups.append((codes, members))
    selected = {}
    for q in focus:
        if q["uuid"] not in cards or q["uuid"] in selected:
            raise ValueError("Missing or repeated focus item")
        selected[q["uuid"]] = q
    shortlist = []
    for codes, ids in groups:
        targets = {key for c in codes for key in owners[c]}
        chosen = [selected[k] for k in ids if k in selected]
        if len(chosen) > 1:
            raise ValueError("Two selected items have overlapping GTINs")
        manual = False
        if chosen:
            q = chosen[0]
            key = "y" + str(q["good_id"])
            if key not in items or (targets and targets != {key}):
                raise ValueError("Ambiguous focus match")
            manual = not targets
            if manual and items[key]["codes"]:
                raise ValueError("Incompatible codes")
            shortlist.append((focus.index(q), key))
        elif len(targets) == 1:
            key = next(iter(targets))
        else:
            key = "e" + min(ids)
            card = cards[min(ids)]
            items[key] = dict(id=key, name=card["name"], category="Эвотор",
                              unit=card.get("measureName") or "шт", factor=1,
                              writeUnit=card.get("measureName") or "шт",
                              yc=[None, None], codes=[], cards=[], manual=bool(targets))
        item = items[key]
        item["codes"] = sorted(set(item["codes"]) | codes)
        item["manual"] |= manual
        if chosen:
            item["label"] = q["label"]
        for uid in sorted(ids):
            card = cards[uid]
            item["cards"].append(dict(id=uid, name=card["name"], qty=card.get("quantity"),
                                      sell=card.get("allowToSell"), kind=card.get("type")))
    if not shortlist or len(set(k for i, k in shortlist)) != len(shortlist):
        raise ValueError("Expected a unique spot list")
    return dict(version=secrets.token_hex(10), at=yc["at"], evAt=exchange["at"],
                warehouses=[warehouses[k] for k in order],
                spot=[k for i, k in sorted(shortlist)], items=list(items.values()))


def reconciliation(base, yc, exchange, tasks, review=()):
    """Build a private queue from reviewed stable IDs, never from row positions."""
    order = [yc["storage_id"], *sorted(set(yc["warehouses"]) - {yc["storage_id"]})]
    if len(order) != 2 or [yc["warehouses"][k] for k in order] != base["warehouses"]:
        raise ValueError("Warehouse mismatch")
    y = {str(r["good_id"]): r for r in yc["rows"]}
    ev = {r["uuid"]: r for r in exchange["rows"]}
    if len(y) != len(yc["rows"]) or len(ev) != len(exchange["rows"]):
        raise ValueError("Repeated source ID")
    used = set()
    known = defaultdict(set)
    for k, row in y.items():
        if code := gtin(row.get("barcode")):
            known[code].add("y" + k)
    for uid, card in ev.items():
        for raw in card.get("barCodes") or []:
            if code := gtin(raw):
                known[code].add("e" + uid)
    items = []
    for task in tasks:
        group = task["group"]
        if group not in ("difference", "name", "pack", "unpaired"):
            raise ValueError("Unknown reconciliation group")
        uids = task["cards"]
        if not uids or len(set(uids)) != len(uids):
            raise ValueError("Expected distinct cards")
        row = y[str(task["good_id"])] if group != "unpaired" else None
        key = "y" + str(row["good_id"]) if row else "e" + min(uids)
        sources = {"e" + uid for uid in uids} | {key}
        if sources & used:
            raise ValueError("A source was counted twice")
        used.update(sources)
        if row and (row["unit_equals"], row["unit_short_title"], row["service_unit_short_title"]) != (1, "шт", "шт"):
            raise ValueError("Review warehouse units")
        amounts = [row["stock"][k] for k in order] if row else [None, None]
        cards = []
        for uid in uids:
            r = ev[uid]
            if r.get("group") or r["type"] == "SERVICE" or r.get("measureName") != "шт":
                raise ValueError("Expected an individual product")
            cards.append(dict(id=uid, name=r["name"], qty=r["quantity"],
                              sell=r["allowToSell"], kind=r["type"], article=r.get("articleNumber")))
        if group == "difference" and sum(amounts) == sum(r["qty"] for r in cards):
            raise ValueError("No current discrepancy")
        codes = sorted(code for code, owners in known.items() if owners & sources)
        if any(known[c] - sources for c in codes):
            raise ValueError("Review barcode shared outside this task")
        items.append(dict(id=key, label=task["label"], name=row["title"] if row else cards[0]["name"],
                          article=row.get("article") if row else None, category=group,
                          hint=task["hint"], manual=group != "difference", codes=codes,
                          cards=cards, unit="шт", factor=1, writeUnit="шт", yc=amounts))
    if not items:
        raise ValueError("Empty reconciliation")
    return dict(base=base["version"], version=secrets.token_hex(10), at=yc["at"], evAt=exchange["at"],
                items=items, review=list(review), otherCodes=sorted(k for k, ids in known.items() if not ids & used))


def protect(sheet, password):
    if len(password) < 14:
        raise ValueError("Use a strong private passphrase")
    salt = secrets.token_bytes(16)
    verifier = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
    return json.dumps(dict(sheet=sheet, salt=salt.hex(), verifier=verifier.hex()),
                      ensure_ascii=False, separators=(",", ":")).encode()


if __name__ == "__main__":
    from receiver import token_cipher
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("yc", "exchange", "focus", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    snapshot = assemble(*(json.loads(p.read_text(encoding="utf-8-sig"))
                          for p in (args.yc, args.exchange, args.focus)))
    encrypted = token_cipher().encrypt(protect(snapshot, getpass.getpass("New count passphrase: ")))
    os.umask(0o077)
    with args.output.open("xb") as f:
        f.write(encrypted)
