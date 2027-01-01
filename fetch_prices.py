"""
Fetch real retail prices from Kroger API for all ingredients in prices_us.json.
Uses client_credentials OAuth2 flow (no user login required).

Prices come from one California store (a Ralphs by default) so the numbers are
California prices. Every candidate price goes through guardrails.py before it
is accepted; anything rejected is written to rejected.json instead.

Environment (all optional except the Kroger credentials):
  KROGER_ZIP         ZIP code to search near          (default 90012, Los Angeles)
  KROGER_CHAIN       Kroger banner to search          (default RALPHS)
  MAX_REJECT_SHARE   fail the run, without writing prices, when more than this
                     share of ingredients is rejected (default 0.30)
"""

import json
import os
import sys
import time
import requests
from base64 import b64encode
from datetime import datetime, timezone

import guardrails
import product_pick

CLIENT_ID = os.environ["KROGER_CLIENT_ID"]
CLIENT_SECRET = os.environ["KROGER_CLIENT_SECRET"]
BASE_URL = "https://api.kroger.com/v1"

STORE_ZIP = os.environ.get("KROGER_ZIP") or "90012"
STORE_CHAIN = os.environ.get("KROGER_CHAIN") or "RALPHS"
MAX_REJECT_SHARE = float(os.environ.get("MAX_REJECT_SHARE") or 0.30)

# ── Auth ──────────────────────────────────────────────────────────────────────

def get_token():
    creds = b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
    r = requests.post(
        f"{BASE_URL}/connect/oauth2/token",
        headers={
            "Authorization": f"Basic {creds}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data="grant_type=client_credentials&scope=product.compact",
    )
    r.raise_for_status()
    return r.json()["access_token"]


# ── Store lookup (required for price data) ────────────────────────────────────

def get_store(token):
    """Find a store of the configured banner near the configured ZIP."""
    r = requests.get(
        f"{BASE_URL}/locations",
        headers={"Authorization": f"Bearer {token}"},
        params={
            "filter.zipCode.near": STORE_ZIP,
            "filter.limit": 1,
            "filter.chain": STORE_CHAIN,
        },
    )
    r.raise_for_status()
    locations = r.json().get("data", [])
    if not locations:
        # Fail loudly: silently falling back to another region would publish the wrong prices.
        raise RuntimeError(f"No {STORE_CHAIN} stores found near {STORE_ZIP}")
    store_id = locations[0]["locationId"]
    store_name = locations[0].get("name", store_id)
    print(f"Using store: {store_name} ({store_id}) near {STORE_ZIP}")
    return store_id, store_name


# ── Price lookup ──────────────────────────────────────────────────────────────

def search_products(token, store_id, ingredient_name):
    """Return up to 30 products for an ingredient (Kroger response shape)."""
    r = requests.get(
        f"{BASE_URL}/products",
        headers={"Authorization": f"Bearer {token}"},
        params={
            "filter.term": ingredient_name,
            "filter.locationId": store_id,
            "filter.limit": 30,
            "filter.fulfillment": "ais",   # in-store
        },
    )
    if r.status_code == 429:
        print(f"  Rate limited — sleeping 60s")
        time.sleep(60)
        return search_products(token, store_id, ingredient_name)
    if r.status_code != 200:
        return []
    return r.json().get("data", [])


def get_product(token, store_id, product_id):
    """One product by id at the store (the saved product from the last scan), or None."""
    r = requests.get(
        f"{BASE_URL}/products/{product_id}",
        headers={"Authorization": f"Bearer {token}"},
        params={"filter.locationId": store_id},
    )
    if r.status_code == 429:
        print("  Rate limited — sleeping 60s")
        time.sleep(60)
        return get_product(token, store_id, product_id)
    if r.status_code != 200:
        return None
    data = r.json().get("data")
    if isinstance(data, list):
        data = data[0] if data else None
    return data if isinstance(data, dict) else None


# ── Main ──────────────────────────────────────────────────────────────────────

def load_baseline():
    """Bundled BLS/USDA reference prices, used for the sanity band."""
    with open("baseline_prices.json") as f:
        return {p["name"]: p for p in json.load(f)}


def load_aliases():
    """Optional search-term overrides (kroger_aliases.json)."""
    try:
        with open("kroger_aliases.json") as f:
            return {k: v for k, v in json.load(f).items() if not k.startswith("_")}
    except FileNotFoundError:
        return {}


def load_new_targets(existing_names):
    """Targets from exotic_targets.json that are not in prices_us.json yet. Kroger gets the
    first try; one that finds nothing is not added (the Apify step handles it later)."""
    try:
        with open("exotic_targets.json") as f:
            targets = json.load(f)["targets"]
    except FileNotFoundError:
        return []
    return [t for t in targets if not t.get("replaces") and t["name"] not in existing_names]


def slug(name):
    return "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-") + "-us"


def write_report(path, store_name, total, counts, rejected, no_match, restored, unit_mismatch, new_added=None,
                 switched=None, stale=None, review=None):
    report = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "store": store_name,
        "zip": STORE_ZIP,
        "totals": {"ingredients": total, **counts},
        "rejected": rejected,
        "noMatch": no_match,
        "restoredFromBaseline": restored,
        "noBaselineUnitMismatch": unit_mismatch,
        "newTargetsAdded": new_added or [],
        "productChanges": switched or [],
        "keptStale": stale or [],
        "needsManualPrice": review or [],
    }
    with open(path, "w") as f:
        json.dump(report, f, indent=2)


def main():
    with open("prices_us.json") as f:
        ingredients = json.load(f)
    baseline = load_baseline()
    aliases = load_aliases()
    new_targets = load_new_targets({i["name"] for i in ingredients})
    existing_count = len(ingredients)
    new_added = []

    print(f"Loaded {len(ingredients)} ingredients")

    token = get_token()
    store_id, store_name = get_store(token)

    counts = {"accepted": 0, "rejected": 0, "no_match": 0, "error": 0, "kept_manual": 0, "kept_hmart": 0, "kept_stale": 0, "needs_review": 0}
    rejected, no_match, restored, unit_mismatch = [], [], [], []
    switched, stale, review = [], [], []

    # New targets are scanned after the existing entries; they join the file only if accepted.
    queue = [(i, False) for i in ingredients] + [
        ({"id": slug(t["name"]), "name": t["name"], "category": t["category"], "priceUsd": 0,
          "priceUnit": t["priceUnit"], "countryCode": "US", "city": None, "source": "kroger",
          "updatedAt": 0, "densityGPerCup": None}, True) for t in new_targets]

    for i, (ingredient, is_new) in enumerate(queue):
        name = ingredient["name"]
        base = baseline.get(name)
        print(f"[{i+1}/{len(queue)}] {name}...", end=" ")

        # Keep the entry's current unit (the scan never switches units). The baseline is
        # only usable for the band check when it is priced in the same unit.
        if not is_new and guardrails.manual_is_fresh(ingredient, int(time.time() * 1000)):
            print("kept (fresh manual price)")
            counts["kept_manual"] += 1
            continue

        # H Mart entries are written only by hmart_merge.py. They have no Kroger productId, so this
        # scan could never find the saved product and would replace it after MISS_LIMIT scans.
        if not is_new and ingredient.get("source") == "hmart":
            print("kept (H Mart price)")
            counts["kept_hmart"] += 1
            if "missCount" in ingredient:
                ingredient["missCount"] = 0
            continue

        unit = ingredient["priceUnit"]
        base_price = base["priceUsd"] if base and base["priceUnit"] == unit else None
        if base and base_price is None:
            unit_mismatch.append({"name": name, "unit": unit, "baselineUnit": base["priceUnit"]})
        last_good = ingredient.get("lastGoodPriceUsd")

        # Self-heal: a stored price with no accepted history that is far outside the
        # baseline band (for example a bad value from an earlier run) goes back to baseline.
        if base_price is not None and last_good is None and not is_new:
            ok, _, _ = guardrails.evaluate(ingredient["priceUsd"], base_price)
            if not ok:
                for field in ("priceUsd", "priceUnit", "source", "updatedAt", "densityGPerCup"):
                    ingredient[field] = base.get(field)
                restored.append({"name": name, "restoredPriceUsd": base["priceUsd"]})

        try:
            term = aliases.get(name, name)
            products = search_products(token, store_id, term)
            saved = None
            if not is_new and (ingredient.get("productId") or ingredient.get("productName")):
                saved = {"productId": ingredient.get("productId"),
                         "productName": ingredient.get("productName"),
                         "sizeText": ingredient.get("sizeText")}
            decision = product_pick.resolve_product(
                term, products, unit, base_price, last_good, saved,
                direct_fetch=lambda pid: get_product(token, store_id, pid),
                miss_count=ingredient.get("missCount", 0),
                last_price=None if is_new else ingredient.get("priceUsd"))
            match, rejections, how = decision["match"], decision["rejections"], decision["how"]
            status = "accepted" if decision["action"] == "accept" else decision["action"]
            if saved and decision["missCount"] != ingredient.get("missCount", 0):
                ingredient["missCount"] = decision["missCount"]

            if status == "keep_stale":
                print(f"saved product not found (miss {decision['missCount']}), keeping ${ingredient['priceUsd']}")
                stale.append({"name": name, "product": ingredient.get("productName"), "misses": decision["missCount"]})
                counts["kept_stale"] += 1
                time.sleep(0.5)
                continue

            if status == "needs_review":
                print(f"candidate '{match['description'][:40]}' ${match['price']:.2f} needs a person to decide "
                      f"(unclear name or over {product_pick.REPLACE_MAX_RATIO}x the old price); not written")
                review.append({"name": name, "oldProduct": ingredient.get("productName"),
                               "oldSize": ingredient.get("sizeText"), "oldPrice": ingredient["priceUsd"],
                               "candidateProduct": match["description"], "candidateSize": match["size"],
                               "candidatePrice": match["price"], "unit": match["unit"]})
                counts["needs_review"] += 1
                time.sleep(0.5)
                continue

            if status == "accepted":
                if is_new and match["confidence"] == "high":
                    match["confidence"] = "medium"   # no baseline to check a new item against
                if saved and (how.startswith("replaced") or match.get("sizeChanged")):
                    switched.append({"name": name, "kind": "replaced" if how.startswith("replaced") else "size_changed",
                                     "fromProduct": saved["productName"], "fromSize": saved["sizeText"],
                                     "fromPrice": ingredient["priceUsd"],
                                     "toProduct": match["description"], "toSize": match["size"],
                                     "toPrice": match["price"]})
                ingredient["priceUsd"] = match["price"]
                ingredient["priceUnit"] = match["unit"]
                ingredient["source"] = "kroger"
                ingredient["updatedAt"] = int(time.time() * 1000)
                ingredient["lastGoodPriceUsd"] = match["price"]
                ingredient["confidence"] = match["confidence"]
                ingredient["packageGrams"] = match["packageGrams"]
                ingredient["packageCount"] = match["packageCount"]
                ingredient["productName"] = match["description"]
                ingredient["productId"] = match.get("productId")
                if "missCount" in ingredient:
                    ingredient["missCount"] = 0
                ingredient["sizeText"] = match["size"]
                ingredient["store"] = store_name
                if is_new:
                    ingredients.append(ingredient)
                    new_added.append(name)
                print(f"${match['price']:.2f}/{match['unit']} [{match['confidence']}] {how} ({match['description'][:40]})")
            elif status == "rejected":
                print(f"REJECTED ({rejections[-1]['reason']})")
                rejected.append({"name": name, "reference": base_price, "lastGood": last_good,
                                 "unit": unit, "candidates": rejections})
            else:
                print("no match")
                no_match.append(name)
            counts[status] += 1
        except Exception as e:
            print(f"error: {e}")
            counts["error"] += 1

        # Polite delay — stay well under 1600/day limit
        time.sleep(0.5)

    write_report("rejected.json", store_name, len(queue), counts, rejected, no_match, restored, unit_mismatch, new_added,
                 switched, stale, review)

    print(f"\nDone: {counts['accepted']} accepted, {counts['rejected']} rejected, "
          f"{counts['no_match']} no match, {counts['error']} errors, {len(restored)} restored from baseline, "
          f"{counts['kept_hmart']} kept (H Mart), "
          f"{counts['kept_stale']} kept (saved product missing), {counts['needs_review']} need a manual price, "
          f"{len(switched)} product/size changes")

    if guardrails.should_fail(counts["rejected"], existing_count, MAX_REJECT_SHARE):
        print(f"FAILED: more than {MAX_REJECT_SHARE:.0%} of ingredients were rejected. "
              f"prices_us.json was not written. See rejected.json.")
        sys.exit(1)

    with open("prices_us.json", "w") as f:
        json.dump(ingredients, f, indent=2)


if __name__ == "__main__":
    main()
