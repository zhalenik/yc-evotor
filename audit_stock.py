"""Read-only diagnostic joins. Serial numbers and complete marks are never exported."""

import re
from collections import defaultdict
from decimal import Decimal


def gtin(value):
    """Validate the original length and GS1 check digit before padding."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{8}|[0-9]{12,14}", value):
        return None
    if sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(reversed(value))) % 10:
        return None
    return value.zfill(14)


def instance_key(mark):
    """In-memory only. Require a GTIN and a delimited AI 21 (or end of string)."""
    if not isinstance(mark, str):
        return None
    found = re.fullmatch(r"(?:\]d2)?01([0-9]{14})21([^\x1d]{1,20})(?:\x1d.*)?", mark, re.S)
    if found and gtin(found[1]):
        return found[1], found[2]
    return None


def trace_sales(receipts, sales):
    """Join normalized receipt and sale entries in memory, returning no instance keys.

    Each input row has document, uuid and mark. Supply one row per instance,
    with only accepted receipts and closed sales in the same store.
    """
    locations = defaultdict(list)
    for row in receipts:
        key = instance_key(row.get("mark"))
        if key:
            locations[key].append((row["document"], row["uuid"]))
    for row in sales:
        key = instance_key(row.get("mark"))
        links = locations.get(key, [])
        if not links:
            reason = "unlinked"
        elif len(links) != 1:
            reason = "ambiguous"
        else:
            reason = "same" if links[0][1] == row["uuid"] else "different"
        yield {"sale": row["document"], "uuid": row["uuid"], "reason": reason,
               "gtin": key[0] if key else None, "receipts": tuple(links)}


def index(rows, code_field, id_field):
    by_code = defaultdict(set)
    by_id = {}
    codes = {}
    for row in rows:
        key = str(row[id_field])
        if key in by_id:
            raise ValueError("Duplicate record ID.")
        by_id[key] = row
        values = row.get(code_field)
        if not isinstance(values, list):
            values = [values]
        codes[key] = {code for value in values if (code := gtin(value))}
        for code in codes[key]:
            by_code[code].add(key)
    return by_id, codes, by_code


def match_retail(cards, items):
    """One result per card. Include disabled cards when checking ambiguity."""
    ev, aliases, ev_ids = index(cards, "barCodes", "uuid")
    yc, _, yc_ids = index(items, "barcode", "good_id")
    for key, card in ev.items():
        codes = aliases[key]
        targets = {v for code in codes for v in yc_ids[code]}
        conflicts = {v for code in codes for v in ev_ids[code]} - {key}
        row = dict(uuid=key, matches=sorted(targets), conflicts=sorted(conflicts), delta=None)
        if not codes:
            reason = "no_code"
        elif conflicts or len(targets) > 1:
            reason = "ambiguous"
        elif not targets:
            reason = "unmatched"
        else:
            item = yc[next(iter(targets))]
            if card.get("quantity") is None or item.get("amount") is None:
                reason = "missing"
            elif not (item.get("unit_equals") == 1 and
                      item.get("unit_short_title") == card.get("measureName") == "шт" and
                      item.get("service_unit_short_title") == "шт"):
                reason = "units"
            else:
                reason = "unique"
                row["delta"] = Decimal(str(item["amount"])) - Decimal(str(card["quantity"]))
        yield dict(row, reason=reason)
