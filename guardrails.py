"""
Guardrails for the weekly Kroger price scan.

Pure functions only: no network access and no environment variables, so they
can be unit tested offline (see tests/test_guardrails.py).

How a candidate price is judged:
  1. Relevance  - the product description must contain every meaningful word of
                  the ingredient name.
  2. Normalizing - the package price is converted to the entry's unit
                  (per lb, or per package for "each" / "dozen" items).
  3. Baseline band - the price must be within BAND_REJECT x of the bundled
                  BLS/USDA baseline (wide, because California runs above the
                  national averages). Beyond BAND_FLAG x it is accepted but
                  marked confidence "low".
  4. Change limit - the price must be within CHANGE_LIMIT x of the last
                  accepted price, when there is one.
"""
import re

ABS_MIN, ABS_MAX = 0.01, 500.0
MIN_PACKAGE_G = 25          # skip trial/travel sizes under about 1 oz
BAND_REJECT = 4.0
BAND_FLAG = 2.0
CHANGE_LIMIT = 3.0       # was 2.0; widened so the move to smallest-size packages is not rejected

G_PER_LB = 453.592
G_PER_OZ = 28.3495
_WEIGHT_G = {
    "lb": G_PER_LB, "lbs": G_PER_LB, "pound": G_PER_LB, "pounds": G_PER_LB,
    "oz": G_PER_OZ, "ounce": G_PER_OZ, "ounces": G_PER_OZ,
    "g": 1.0, "gram": 1.0, "grams": 1.0, "kg": 1000.0,
}
# Volume to millilitres. Converted to grams assuming water density, so results
# are marked approximate.
_VOLUME_ML = {"ml": 1.0, "l": 1000.0, "fl oz": 29.5735, "pt": 473.176, "qt": 946.353, "gal": 3785.41}
_STOPWORDS = {"a", "an", "and", "of", "the", "fresh", "raw"}
# Words that mark a prepared or different product. A product containing one is
# rejected unless the ingredient name itself contains that word.
_PREPARED_WORDS = {"lunchmeat", "deli", "salad", "kit", "parmesan", "sandwich", "pizza", "dinner", "entree", "meal",
                   "bun", "buns", "brioche", "burger"}
# Extra exclusions for specific ingredients (e.g. beef bacon is not bacon).
_QUERY_EXCLUDES = {"bacon": {"beef", "turkey"}}

# Rejection reasons that count against the "too many rejected" check.
GUARDRAIL_REASONS = {"outside_baseline_band", "change_limit", "out_of_absolute_range", "size_unparsed"}


# -- relevance ----------------------------------------------------------------

def _norm(word):
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("oes", "ches", "shes", "xes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _tokens(text):
    return re.findall(r"[a-z]+", (text or "").lower())


def relevance_ok(query, description, extra_banned=()):
    """True if every meaningful word of the query appears in the description.
    extra_banned: more words that mark a different product (unless the query has them)."""
    want = [_norm(w) for w in _tokens(query) if w not in _STOPWORDS]
    have = {_norm(w) for w in _tokens(description)}
    if not want or not all(w in have for w in want):
        return False
    wanted = set(want)
    banned = set(_PREPARED_WORDS) | {_norm(w) for w in extra_banned}
    for key, extra in _QUERY_EXCLUDES.items():
        if key in wanted:
            banned |= extra
    return not ((have & banned) - wanted)


# -- sizes and units ----------------------------------------------------------

def parse_size(text):
    """Parse a Kroger size string. Returns {"grams", "count", "approx"} (None when unknown)."""
    t = (text or "").lower().replace("\u00d7", "x").strip()
    out = {"grams": None, "count": None, "approx": False}
    if not t:
        return out

    mult = 1.0
    m = re.search(r"(\d+)\s*x\s*(?=\d)", t)       # "3 x 0.25 oz"
    if m:
        mult = float(m.group(1))
        t = t[m.end():]
    else:
        m = re.match(r"(\d+)\s*(?:ct|count|pk|pack)\s*/\s*(?=\d)", t)   # "8 pk / 12 fl oz", "12 ct / 16 oz"
        if m:
            t = t[m.end():]
            w = re.match(r"(\d+(?:\.\d+)?)\s*(lbs?|oz|ounces?|g|grams?)\b", t)
            small_each = bool(w) and float(w.group(1)) * _WEIGHT_G[w.group(2)] <= 115   # up to ~4 oz
            if re.search(r"fl\.?\s*oz|\bml\b|\bl\b|\bgal\b|\bqt\b|\bpt\b", t) or small_each:
                mult = float(m.group(1))      # drinks, pudding cups, mini burrata: the size is per piece
            # bigger weights ("12 ct / 16 oz" rolls, "6 ct / 13 oz" muffins): the whole package

    m = re.search(r"(\d+(?:\.\d+)?)\s*(fl\.?\s*oz|ml|l|gal|qt|pt)\b", t)
    if m:
        unit = re.sub(r"\.|\s+", " ", m.group(2)).strip()
        unit = "fl oz" if unit.startswith("fl") else unit
        out["grams"] = float(m.group(1)) * _VOLUME_ML[unit] * mult
        out["approx"] = True
    else:
        m = re.search(r"(\d+(?:\.\d+)?)\s*(lbs?|pounds?|oz|ounces?|grams?|kg|g)\b", t)
        if m:
            out["grams"] = float(m.group(1)) * _WEIGHT_G[m.group(2)] * mult

    m = re.search(r"(\d+)\s*(?:ct|count|pk|pack|pieces?)\b", t)
    if m:
        out["count"] = int(m.group(1))
    elif "dozen" in t:
        out["count"] = 12
    elif re.search(r"\b(each|ea)\b", t):
        out["count"] = 1
    return out


def normalize_price(price, size_text, price_unit):
    """
    Convert a package price into the entry's unit.
    Returns (result, error). result has price, unit, packageGrams, packageCount, approx.
    """
    s = parse_size(size_text)
    unit = (price_unit or "").lower()
    grams = round(s["grams"]) if s["grams"] else None

    if unit in ("lb", "lbs"):
        if not s["grams"]:
            return None, "size_unparsed"
        per_lb = price / (s["grams"] / G_PER_LB)
        return {"price": round(per_lb, 2), "unit": "lb", "packageGrams": grams,
                "packageCount": s["count"], "approx": s["approx"]}, None

    if unit == "dozen" and s["count"] and s["count"] != 12:
        price = price * 12 / s["count"]
    return {"price": round(price, 2), "unit": unit, "packageGrams": grams,
            "packageCount": s["count"], "approx": s["approx"]}, None


# -- price checks -------------------------------------------------------------

def evaluate(price, baseline=None, last_good=None, approx=False):
    """Returns (accepted, confidence, reason)."""
    if not (ABS_MIN < price < ABS_MAX):
        return False, None, "out_of_absolute_range"
    confidence = "high"
    if baseline and baseline > 0:
        r = price / baseline
        if r > BAND_REJECT or r < 1 / BAND_REJECT:
            return False, None, "outside_baseline_band"
        if r > BAND_FLAG or r < 1 / BAND_FLAG:
            confidence = "low"
    if last_good and last_good > 0:
        r = price / last_good
        if r > CHANGE_LIMIT or r < 1 / CHANGE_LIMIT:
            return False, None, "change_limit"
    if approx and confidence == "high":
        confidence = "medium"
    return True, confidence, None


def select_candidate(query, products, price_unit, baseline=None, last_good=None):
    """
    Pick the first relevant product (search order) that passes every check. When that
    product comes in several sizes, take the smallest regular package (the standard
    size: a budget shopper buys the small container). Packages under MIN_PACKAGE_G are
    skipped as trial/travel sizes unless nothing bigger passes.

    Do NOT pick the smallest package across different products: that selects odd small
    items (a steak for "bison", pickled slices for "jalapeno").
    `products` uses Kroger's response shape:
      {"description": str, "items": [{"price": {"regular": float}, "size": str}]}
    Returns (match or None, list of rejection records).
    """
    rejections = []
    for product in products:
        desc = product.get("description", "")
        if not relevance_ok(query, desc):
            rejections.append({"reason": "not_relevant", "description": desc})
            continue
        passing = []
        for item in product.get("items", []):
            regular = (item.get("price") or {}).get("regular")
            if not regular or regular <= 0:
                continue
            size = item.get("size", "")
            norm, err = normalize_price(regular, size, price_unit)
            if err:
                rejections.append({"reason": err, "description": desc, "size": size})
                continue
            ok, confidence, reason = evaluate(norm["price"], baseline, last_good, norm["approx"])
            if ok:
                passing.append({
                    "price": norm["price"], "unit": norm["unit"],
                    "packageGrams": norm["packageGrams"], "packageCount": norm["packageCount"],
                    "confidence": confidence, "description": desc, "size": size,
                })
            else:
                rejections.append({"reason": reason, "description": desc, "size": size,
                                   "candidatePrice": norm["price"], "unit": norm["unit"]})
        if passing:
            def size_key(m):
                g, c = m["packageGrams"], m["packageCount"]
                return (g if g else float("inf"), c if c else float("inf"), m["price"])
            full = [m for m in passing if not (m["packageGrams"] and m["packageGrams"] < MIN_PACKAGE_G)]
            return min(full or passing, key=size_key), rejections
    return None, rejections


def classify(match, rejections):
    """accepted | rejected (a guardrail fired) | no_match (nothing relevant found)."""
    if match:
        return "accepted"
    if any(r["reason"] in GUARDRAIL_REASONS for r in rejections):
        return "rejected"
    return "no_match"


def should_fail(rejected_count, total, max_share):
    """True when too many ingredients were rejected for the run to be published."""
    return total > 0 and (rejected_count / total) > max_share


MANUAL_FRESH_DAYS = 60


def manual_is_fresh(entry, now_ms):
    """A hand-entered price younger than MANUAL_FRESH_DAYS is never overwritten by a scan."""
    if not entry or entry.get("source") != "manual":
        return False
    age_days = (now_ms - (entry.get("updatedAt") or 0)) / 86400000
    return age_days <= MANUAL_FRESH_DAYS
