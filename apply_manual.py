"""
Apply hand-entered prices from manual_prices.json to prices_us.json.

Only items with a price, a size, a store and a date are applied. Everything is checked the same
way as scraped prices (size must parse, price must be sane). Manual entries get source "manual"
and the date you entered, so the app's stale-price rule (over 60 days = low confidence, over
180 days = not used) applies to them too.

Usage:  python apply_manual.py            preview only
        python apply_manual.py --write    update prices_us.json
"""
import json
import re
import sys
from datetime import datetime, timezone

import guardrails


def validate(item):
    """Returns (norm or None, error or None). Blank items are skipped with error 'blank'."""
    if item.get("priceUsd") in (None, ""):
        return None, "blank"
    try:
        price = float(item["priceUsd"])
    except (TypeError, ValueError):
        return None, "priceUsd is not a number"
    if not (guardrails.ABS_MIN < price < guardrails.ABS_MAX):
        return None, "price out of range"
    if not item.get("sizeText"):
        return None, "sizeText missing"
    if not item.get("store"):
        return None, "store missing"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", item.get("date") or ""):
        return None, "date must look like 2026-12-19"
    norm, err = guardrails.normalize_price(price, item["sizeText"], item["priceUnit"])
    if err:
        return None, "sizeText could not be read (use e.g. '8 oz' or '1 lb')"
    if item["priceUnit"] == "each" and not norm["packageGrams"] and not norm["packageCount"]:
        return None, "sizeText could not be read (use e.g. '8 oz' or '1 lb')"
    return norm, None


def apply(items, prices):
    by_name = {e["name"]: e for e in prices}
    report = {"applied": [], "skippedBlank": 0, "rejected": []}
    for item in items:
        norm, err = validate(item)
        if err == "blank":
            report["skippedBlank"] += 1
            continue
        if err:
            report["rejected"].append({"name": item["name"], "error": err})
            continue
        when = datetime.strptime(item["date"], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        fields = {
            "priceUsd": norm["price"], "priceUnit": norm["unit"], "source": "manual",
            "updatedAt": int(when.timestamp() * 1000), "lastGoodPriceUsd": norm["price"],
            "confidence": "medium", "packageGrams": norm["packageGrams"], "packageCount": norm["packageCount"],
            "productName": item["name"], "sizeText": item["sizeText"], "store": item["store"],
        }
        entry = by_name.get(item["name"])
        old = f"{entry['priceUsd']} {entry['priceUnit']} ({entry['source']})" if entry else "none"
        if entry:
            entry.update(fields)
        else:
            new_id = re.sub(r"[^a-z0-9]+", "-", item["name"].lower()).strip("-") + "-us"
            if any(e["id"] == new_id for e in prices):
                new_id = new_id.replace("-us", "-manual-us")
            entry = {"id": new_id, "name": item["name"], "category": item.get("category") or "pantry",
                     "countryCode": "US", "city": None, "densityGPerCup": None, **fields}
            prices.append(entry)
            by_name[item["name"]] = entry
        report["applied"].append({"name": item["name"], "was": old, "now": f"{norm['price']} {norm['unit']}"})
    return report


def main(argv):
    with open("manual_prices.json") as f:
        items = json.load(f)["items"]
    with open("prices_us.json") as f:
        prices = json.load(f)
    report = apply(items, prices)
    print(json.dumps(report, indent=2))
    if "--write" in argv and report["applied"]:
        with open("prices_us.json", "w") as f:
            json.dump(prices, f, indent=2)
        print("prices_us.json written")
    return 1 if report["rejected"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
