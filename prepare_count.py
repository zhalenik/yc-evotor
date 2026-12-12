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
