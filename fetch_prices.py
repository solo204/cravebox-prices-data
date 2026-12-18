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
    """Return up to 10 products for an ingredient (Kroger response shape)."""
    r = requests.get(
        f"{BASE_URL}/products",
        headers={"Authorization": f"Bearer {token}"},
        params={
            "filter.term": ingredient_name,
            "filter.locationId": store_id,
            "filter.limit": 10,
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


# ── Main ──────────────────────────────────────────────────────────────────────

def load_baseline():
    """Bundled BLS/USDA reference prices, used for the sanity band."""
    with open("baseline_prices.json") as f:
        return {p["name"]: p for p in json.load(f)}


def write_report(path, store_name, total, counts, rejected, no_match, restored, unit_mismatch):
    report = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "store": store_name,
        "zip": STORE_ZIP,
        "totals": {"ingredients": total, **counts},
        "rejected": rejected,
        "noMatch": no_match,
        "restoredFromBaseline": restored,
        "noBaselineUnitMismatch": unit_mismatch,
    }
    with open(path, "w") as f:
        json.dump(report, f, indent=2)


def main():
    with open("prices_us.json") as f:
        ingredients = json.load(f)
    baseline = load_baseline()

    print(f"Loaded {len(ingredients)} ingredients")

    token = get_token()
    store_id, store_name = get_store(token)

    counts = {"accepted": 0, "rejected": 0, "no_match": 0, "error": 0}
    rejected, no_match, restored, unit_mismatch = [], [], [], []

    for i, ingredient in enumerate(ingredients):
        name = ingredient["name"]
        base = baseline.get(name)
        print(f"[{i+1}/{len(ingredients)}] {name}...", end=" ")

        # Keep the entry's current unit (the scan never switches units). The baseline is
        # only usable for the band check when it is priced in the same unit.
        unit = ingredient["priceUnit"]
        base_price = base["priceUsd"] if base and base["priceUnit"] == unit else None
        if base and base_price is None:
            unit_mismatch.append({"name": name, "unit": unit, "baselineUnit": base["priceUnit"]})
        last_good = ingredient.get("lastGoodPriceUsd")

        # Self-heal: a stored price with no accepted history that is far outside the
        # baseline band (for example a bad value from an earlier run) goes back to baseline.
        if base_price is not None and last_good is None:
            ok, _, _ = guardrails.evaluate(ingredient["priceUsd"], base_price)
            if not ok:
                for field in ("priceUsd", "priceUnit", "source", "updatedAt", "densityGPerCup"):
                    ingredient[field] = base.get(field)
                restored.append({"name": name, "restoredPriceUsd": base["priceUsd"]})

        try:
            products = search_products(token, store_id, name)
            match, rejections = guardrails.select_candidate(name, products, unit, base_price, last_good)
            status = guardrails.classify(match, rejections)

            if status == "accepted":
                ingredient["priceUsd"] = match["price"]
                ingredient["priceUnit"] = match["unit"]
                ingredient["source"] = "kroger"
                ingredient["updatedAt"] = int(time.time() * 1000)
                ingredient["lastGoodPriceUsd"] = match["price"]
                ingredient["confidence"] = match["confidence"]
                ingredient["packageGrams"] = match["packageGrams"]
                ingredient["packageCount"] = match["packageCount"]
                ingredient["productName"] = match["description"]
                ingredient["sizeText"] = match["size"]
                ingredient["store"] = store_name
                print(f"${match['price']:.2f}/{match['unit']} [{match['confidence']}] ({match['description'][:40]})")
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

    write_report("rejected.json", store_name, len(ingredients), counts, rejected, no_match, restored, unit_mismatch)

    print(f"\nDone: {counts['accepted']} accepted, {counts['rejected']} rejected, "
          f"{counts['no_match']} no match, {counts['error']} errors, {len(restored)} restored from baseline")

    if guardrails.should_fail(counts["rejected"], len(ingredients), MAX_REJECT_SHARE):
        print(f"FAILED: more than {MAX_REJECT_SHARE:.0%} of ingredients were rejected. "
              f"prices_us.json was not written. See rejected.json.")
        sys.exit(1)

    with open("prices_us.json", "w") as f:
        json.dump(ingredients, f, indent=2)


if __name__ == "__main__":
    main()
