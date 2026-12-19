"""
Merge an H Mart actor dataset into prices_us.json, using the same checks as the Kroger scan.

The Apify actor only collects the top search results per target. This script decides
which product (if any) is a real match and writes it in the same entry format as Kroger.

Usage:  python hmart_merge.py dataset.json [more.json ...] [--include-review] [--write]
  Without --write it only prints what it would change.
  --include-review also writes single-match results (after you have looked at them).

Rules:
  - Relevance: every word of the search term must appear in the product name
    (guardrails.relevance_ok, including the prepared-food exclusions).
  - Price used is H Mart's regular price (listPrice) when present, not the sale price.
  - Sold-out products are skipped.
  - Among matches the (lower) median price per gram wins, preferring packages up to 1 kg.
  - A single relevant product is never written automatically; it goes to "review".
  - The price must pass guardrails.evaluate against the previous accepted price.
  - New values are never written without a match: failures keep the old price.
"""
import json
import sys
import time

import guardrails

TYPICAL_MAX_GRAMS = 1000
# H Mart sells many ready-made variants. A product with one of these words is a different
# item unless the ingredient name has the word itself (e.g. "rice paper" must not match "rice paper sauce").
HMART_BANNED = ("sauce", "soup", "noodle", "vermicelli", "udon", "ramen", "tea", "snack", "chip",
                "candy", "cookie", "drink", "pickle", "kimchi", "dumpling", "oil")


def regular_price(c):
    price, listed = c.get("price"), c.get("listPrice")
    return listed if listed and price and listed >= price else price


def pick(term, unit, candidates, last_good=None):
    """Returns (match or None, reason). match has price, unit, packageGrams, confidence, productName, sizeText."""
    pool = []
    seen_relevant = False
    for c in candidates:
        name = c.get("productName", "")
        if c.get("available") is False or not guardrails.relevance_ok(term, name, HMART_BANNED):
            continue
        seen_relevant = True
        price = regular_price(c)
        if not price:
            continue
        norm, err = guardrails.normalize_price(price, name, unit)
        if err:
            continue
        ok, _, _ = guardrails.evaluate(norm["price"], None, last_good, False)
        if not ok:
            continue
        grams = norm["packageGrams"]
        pool.append({"price": norm["price"], "unit": norm["unit"], "packageGrams": grams,
                     "packageCount": norm["packageCount"], "productName": name,
                     "sizeText": name, "perGram": price / grams if grams else None})
    if not pool:
        return None, ("no_relevant_product" if not seen_relevant else "failed_checks")
    sized = [p for p in pool if p["perGram"]]
    typical = [p for p in sized if p["packageGrams"] <= TYPICAL_MAX_GRAMS] or sized
    if typical:
        typical.sort(key=lambda p: (p["perGram"], p["packageGrams"]))
        chosen = typical[(len(typical) - 1) // 2]
    else:
        pool.sort(key=lambda p: p["price"])
        chosen = pool[(len(pool) - 1) // 2]
    chosen["confidence"] = "medium" if len(pool) >= 2 else "low"
    return chosen, None


def merge(items, prices, now_ms=None, terms=None, skip=(), include_review=False):
    """Update `prices` (list of entries) in place. Returns a report dict.
    terms: optional {name: searchTerm} that overrides the term stored with each scraped item, so
    stored candidates can be re-judged with a better term without scraping again.
    skip: names never written (hand-checked wrong matches).
    include_review: also write single-match results (after a human has looked at them)."""
    now_ms = now_ms or int(time.time() * 1000)
    by_name = {e["name"]: e for e in prices}
    report = {"updated": [], "added": [], "review": [], "noMatch": [], "scrapeErrors": [], "keptManual": []}
    for item in items:
        name = item["name"]
        term = (terms or {}).get(name) or item.get("searchTerm") or name
        if item.get("status") != "ok":
            report["scrapeErrors"].append({"name": name, "status": item.get("status"), "error": item.get("error")})
            continue
        entry = by_name.get(name)
        if guardrails.manual_is_fresh(entry, now_ms):
            report["keptManual"].append(name)
            continue
        unit = (entry or {}).get("priceUnit") or item.get("priceUnit") or "each"
        last_good = (entry or {}).get("lastGoodPriceUsd")
        match, reason = pick(term, unit, item.get("candidates", []), last_good)
        if not match:
            report["noMatch"].append({"name": name, "reason": reason})
            continue
        if name in skip:
            report["noMatch"].append({"name": name, "reason": "skipped_by_hand"})
            continue
        if match["confidence"] == "low" and not include_review:
            # Only one relevant product: too easy to be the wrong item (a tea instead of a vegetable).
            # Listed for a human to check or enter by hand; never written automatically.
            report["review"].append({"name": name, "priceUsd": match["price"], "priceUnit": match["unit"],
                                     "productName": match["productName"]})
            continue
        fields = {
            "priceUsd": match["price"], "priceUnit": match["unit"], "source": "hmart",
            "updatedAt": now_ms, "lastGoodPriceUsd": match["price"], "confidence": match["confidence"],
            "packageGrams": match["packageGrams"], "packageCount": match["packageCount"],
            "productName": match["productName"], "sizeText": match["sizeText"],
            "store": "H Mart (default store)",
        }
        if entry:
            entry.update(fields)
            report["updated"].append({"name": name, **{k: fields[k] for k in ("priceUsd", "priceUnit", "productName")}})
        else:
            new_id = name.lower().replace(" ", "-") + "-us"
            if any(e["id"] == new_id for e in prices):   # ids must stay unique (the app upserts by id)
                new_id = new_id.replace("-us", "-hmart-us")
            entry = {"id": new_id, "name": name,
                     "category": item.get("category") or "pantry", "countryCode": "US",
                     "city": None, "densityGPerCup": None, **fields}
            prices.append(entry)
            by_name[name] = entry
            report["added"].append({"name": name, "priceUsd": match["price"], "productName": match["productName"]})
    return report


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    items = []
    for path in [a for a in argv if not a.startswith("--")]:
        with open(path) as f:
            items.extend(json.load(f))
    with open("prices_us.json") as f:
        prices = json.load(f)
    terms = {}
    try:
        with open("apify_targets.json") as f:
            terms = {t["name"]: t["searchTerm"] for t in json.load(f)["targets"]}
    except FileNotFoundError:
        pass
    try:
        with open("hmart_skip.json") as f:
            skip = set(json.load(f)["skip"])
    except FileNotFoundError:
        skip = set()
    report = merge(items, prices, terms=terms, skip=skip, include_review="--include-review" in argv)
    print(json.dumps(report, indent=2))
    if "--write" in argv:
        with open("prices_us.json", "w") as f:
            json.dump(prices, f, indent=2)
        print("prices_us.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
