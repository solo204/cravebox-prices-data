"""
Product choice for the Kroger price scan: keep the same product every run, and when a
product has to be replaced, pick the cheapest standard one (not whatever Kroger lists first).

Pure functions (no network), tested in tests/test_product_pick.py.

Order of events for one ingredient (see resolve_product):
  1. The saved product (productId or name) is still sold at the store -> use it, in the
     same size when that size still exists. Price changes are then real shelf changes.
  2. The saved product is missing -> keep the last price. After MISS_LIMIT misses in a row
     the product is treated as gone and replaced (step 3).
  3. Replacement / first pick -> drop premium and flavored products, then take the Kroger
     store brand when it is close to the cheapest unit price, else the cheapest unit price.
     The smallest regular package of the chosen product is used.
"""
import re

import guardrails as g

MISS_LIMIT = 3             # consecutive scans without the saved product before it is replaced
REPLACE_MAX_RATIO = 1.5    # a replacement priced above this multiple of the old price needs a manual decision
STORE_BRAND_SLACK = 1.25   # store brand wins when within 25% of the cheapest unit price

# Premium lines: the budget estimate prices the standard product (never organic, grass-fed, ...).
PREMIUM_PHRASES = ("organic", "simple truth", "private selection", "grass fed", "cage free",
                   "free range", "wagyu", "gourmet", "artisan", "premium")
# Flavored variants of a plain ingredient (strawberry yogurt is not yogurt).
FLAVOR_WORDS = {"strawberry", "blueberry", "raspberry", "peach", "cherry", "banana", "mango",
                "honey", "maple", "cinnamon", "caramel", "chocolate", "vanilla"}


# Never an ingredient: pet food, bath and cleaning products, dye. Skipped unless the ingredient name has the word.
NON_FOOD_WORDS = {"dog", "cat", "pet", "puppy", "kitten", "litter", "bath", "soak", "soap", "dye", "epsom",
                  "shampoo", "conditioner", "lotion", "detergent", "candle", "foaming", "cleaner", "freshener",
                  "diaper", "wipes", "vitamin", "supplement", "capsule", "toothpaste"}
# Prepared or snack products that merely contain the ingredient word (rosemary crisps, pecan pound cake).
PREPARED_WORDS = {"crisps", "cereal", "bar", "bars", "soup", "cake", "cakes", "candy", "creamer", "pancake",
                  "waffle", "cookie", "cookies", "cracker", "crackers", "snack", "snacks", "pickles", "pickle",
                  "bites", "puffs", "gummies", "gummy", "cupcake", "brownie", "muffin", "pudding", "mints"}
NON_FOOD_CATEGORIES = {"health & beauty", "personal care", "pet care", "pets", "household", "baby", "baby & child",
                       "cleaning products", "floral", "apparel", "home", "general merchandise", "automotive",
                       "beauty", "health", "kitchen & dining", "toys"}

# Words that may sit around the ingredient name without changing what the product is.
# A replacement whose name has any other extra word is not auto-accepted (see is_clean).
CLEAN_EXTRAS = {
    "fresh", "whole", "raw", "ground", "light", "dark", "plain", "regular", "original", "pure", "natural",
    "unsalted", "salted", "sea", "roasted", "dry", "dried", "frozen", "canned", "sliced", "chopped", "shredded",
    "diced", "minced", "halves", "pieces", "spears", "cut", "baby", "large", "small", "medium", "extra", "firm",
    "soft", "low", "fat", "free", "sodium", "reduced", "lean", "boneless", "skinless", "bone", "skin", "thin",
    "thick", "imitation", "clear", "shaker", "bottle", "jar", "can", "bag", "tub", "pack", "package", "container",
    "tray", "box", "pouch", "bunch", "loaf", "bulk", "value", "family", "size", "count", "refrigerated", "kosher",
    "and", "in", "on", "of", "the", "a", "grade", "all", "purpose", "unbleached", "enriched", "white", "red",
    "yellow", "green", "black", "brown", "pure", "vegetable", "table",
    # unit words (sizes are digits, which the tokenizer drops)
    "oz", "ounce", "ounces", "lb", "lbs", "pound", "pounds", "fl", "ct", "g", "kg", "ml", "l", "liter", "gallon", "qt",
}


def _plain(text):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z]+", " ", (text or "").lower())).strip()


def is_premium(query, description, brand=""):
    q = " " + _plain(query) + " "
    t = " " + _plain(f"{brand} {description}") + " "
    return any((" " + p + " ") in t and (" " + p + " ") not in q for p in PREMIUM_PHRASES)


def is_flavored(query, description):
    want = {g._norm(w) for w in g._tokens(query)}
    have = {g._norm(w) for w in g._tokens(description)}
    return any(w in have and w not in want for w in FLAVOR_WORDS)


def is_non_ingredient(query, description, categories=()):
    """True for products that are not the ingredient: pet or bath products, prepared snacks, non-food departments."""
    q = {g._norm(w) for w in g._tokens(query)}
    d = {g._norm(w) for w in g._tokens(description)}
    banned = {g._norm(w) for w in NON_FOOD_WORDS | PREPARED_WORDS}
    if any(w in d and w not in q for w in banned):
        return True
    if "ice cream" in _plain(description) and "ice cream" not in _plain(query):
        return True
    return any((c or "").strip().lower() in NON_FOOD_CATEGORIES for c in (categories or ()))


def is_clean(query, description, brand=""):
    """True when the product name is the ingredient plus harmless words only (brand, size, fresh, whole, ...).
    Anything else, for example 'chive and onion cream cheese spread' for 'chives', is left for a person."""
    q = {g._norm(w) for w in g._tokens(query)}
    brand_words = {g._norm(w) for w in g._tokens(brand)} | {"kroger"}
    extras = {g._norm(w) for w in g._tokens(description)} - q - brand_words
    return not (extras - {g._norm(w) for w in CLEAN_EXTRAS})


def is_store_brand(description, brand=""):
    return "kroger" in _plain(brand) or _plain(description).startswith("kroger")


def _is_saved(product, saved):
    if not saved:
        return False
    pid, name = product.get("productId"), (product.get("description") or "").strip().lower()
    if saved.get("productId") and pid:
        return saved["productId"] == pid
    return bool(saved.get("productName")) and name == saved["productName"].strip().lower()


def _size_key(m):
    gr, c = m["packageGrams"], m["packageCount"]
    return (gr if gr else float("inf"), c if c else float("inf"), m["price"])


def _passing_items(product, price_unit, baseline, last_good, rejections):
    desc = product.get("description", "")
    passing = []
    for item in product.get("items", []):
        regular = (item.get("price") or {}).get("regular")
        if not regular or regular <= 0:
            continue
        size = item.get("size", "")
        norm, err = g.normalize_price(regular, size, price_unit)
        if err:
            rejections.append({"reason": err, "description": desc, "size": size})
            continue
        ok, confidence, reason = g.evaluate(norm["price"], baseline, last_good, norm["approx"])
        if ok:
            passing.append({"price": norm["price"], "unit": norm["unit"],
                            "packageGrams": norm["packageGrams"], "packageCount": norm["packageCount"],
                            "confidence": confidence, "description": desc, "size": size,
                            "productId": product.get("productId"), "brand": product.get("brand", "")})
        else:
            rejections.append({"reason": reason, "description": desc, "size": size,
                               "candidatePrice": norm["price"], "unit": norm["unit"]})
    return passing


def _smallest(passing):
    full = [m for m in passing if not (m["packageGrams"] and m["packageGrams"] < g.MIN_PACKAGE_G)]
    return min(full or passing, key=_size_key)


def _same_size_or_smallest(passing, saved):
    want = (saved.get("sizeText") or "").strip().lower()
    for m in passing:
        if want and m["size"].strip().lower() == want:
            return dict(m, sizeChanged=False)
    return dict(_smallest(passing), sizeChanged=bool(want))


def _unit_price(m):
    if m["unit"] == "lb":
        return m["price"]
    if m["packageGrams"]:
        return m["price"] / m["packageGrams"]
    if m["packageCount"]:
        return m["price"] / m["packageCount"]
    return m["price"]


def select_product(query, products, price_unit, baseline=None, last_good=None, saved=None):
    """Returns (match or None, rejections, how). how is one of:
    None / "new"        first pick (no saved product)
    "same"              the saved product (same size when it still exists)
    "same_rejected"     the saved product is sold but its price failed a guardrail
    "replaced"          the saved product was not found; match is the replacement candidate
    "replaced_filtered" the saved product is premium or flavored; match is the replacement"""
    rejections, cands = [], []
    saved_filtered = saved_rejected = False
    for product in products:
        desc, brand = product.get("description", ""), product.get("brand", "")
        mine = _is_saved(product, saved)
        if not g.relevance_ok(query, desc):
            rejections.append({"reason": "not_relevant", "description": desc})
            continue
        if is_premium(query, desc, brand):
            rejections.append({"reason": "premium", "description": desc})
            saved_filtered = saved_filtered or mine
            continue
        if is_flavored(query, desc):
            rejections.append({"reason": "flavored", "description": desc})
            saved_filtered = saved_filtered or mine
            continue
        if is_non_ingredient(query, desc, product.get("categories")):
            rejections.append({"reason": "not_ingredient", "description": desc})
            saved_filtered = saved_filtered or mine
            continue
        before = len(rejections)
        passing = _passing_items(product, price_unit, baseline, last_good, rejections)
        if not passing:
            if mine and any(r["reason"] in g.GUARDRAIL_REASONS for r in rejections[before:]):
                saved_rejected = True
            continue
        cands.append({"mine": mine, "passing": passing, "description": desc, "brand": brand})

    for c in cands:
        if c["mine"]:
            return _same_size_or_smallest(c["passing"], saved), rejections, "same"
    if saved_rejected:
        return None, rejections, "same_rejected"

    how = None
    if saved:
        how = "replaced_filtered" if saved_filtered else "replaced"
    elif cands:
        how = "new"
    if not cands:
        return None, rejections, how

    smalls = [dict(_smallest(c["passing"]), storeBrand=is_store_brand(c["description"], c["brand"]),
                   clean=is_clean(query, c["description"], c["brand"]))
              for c in cands]
    if any(m["clean"] for m in smalls):
        smalls = [m for m in smalls if m["clean"]]   # only unreviewable names are left out when a clean one exists
    cheapest = min(_unit_price(m) for m in smalls)
    stores = [m for m in smalls if m["storeBrand"] and _unit_price(m) <= cheapest * STORE_BRAND_SLACK]
    pick = min(stores or smalls, key=_unit_price)
    return pick, rejections, how


def select_saved(product, saved, price_unit, baseline=None, last_good=None):
    """The saved product fetched directly by id. Returns (match or None, rejections)."""
    rejections = []
    passing = _passing_items(product, price_unit, baseline, last_good, rejections)
    if not passing:
        return None, rejections
    return _same_size_or_smallest(passing, saved), rejections


def resolve_product(query, products, price_unit, baseline=None, last_good=None, saved=None,
                    direct_fetch=None, miss_count=0, last_price=None):
    """Decide what to do with one ingredient. Returns a dict:
      action     accept | keep_stale | needs_review | rejected | no_match
                 (needs_review: a replacement or new pick exists but its name is not clean, or it costs
                 over REPLACE_MAX_RATIO x the old price, so the old price is kept and a person decides)
      match      the chosen package (accept only)
      how        same | new | replaced | replaced_filtered
      rejections guardrail and filter records
      missCount  value to store on the entry (0 after any accept)"""
    match, rej, how = select_product(query, products, price_unit, baseline, last_good, saved)

    if how == "replaced" and saved and saved.get("productId") and direct_fetch:
        direct = direct_fetch(saved["productId"])
        if direct:
            m2, rej2 = select_saved(direct, saved, price_unit, baseline, last_good)
            rej = rej + rej2
            if m2:
                return {"action": "accept", "match": m2, "how": "same", "rejections": rej, "missCount": 0}
            if any(r["reason"] in g.GUARDRAIL_REASONS for r in rej2):
                return {"action": "rejected", "match": None, "how": "same_rejected",
                        "rejections": rej, "missCount": 0}

    if how == "same":
        return {"action": "accept", "match": match, "how": "same", "rejections": rej, "missCount": 0}
    if how == "same_rejected":
        return {"action": "rejected", "match": None, "how": how, "rejections": rej, "missCount": 0}
    if how == "replaced":
        misses = miss_count + 1
        if misses < MISS_LIMIT:
            return {"action": "keep_stale", "match": None, "how": how, "rejections": rej, "missCount": misses}
        if not match:
            return {"action": g.classify(None, rej), "match": None, "how": how,
                    "rejections": rej, "missCount": misses}
    if match and how in (None, "new", "replaced", "replaced_filtered") and not match.get("clean", True):
        return {"action": "needs_review", "match": match, "how": how or "new", "rejections": rej,
                "missCount": miss_count + 1 if how == "replaced" else miss_count}
    if match and how in ("replaced", "replaced_filtered") and last_price and \
            match["price"] > last_price * REPLACE_MAX_RATIO:
        return {"action": "needs_review", "match": match, "how": how, "rejections": rej,
                "missCount": miss_count + 1 if how == "replaced" else miss_count}
    if match:
        return {"action": "accept", "match": match, "how": how or "new", "rejections": rej, "missCount": 0}
    return {"action": g.classify(None, rej), "match": None, "how": how, "rejections": rej,
            "missCount": miss_count}
