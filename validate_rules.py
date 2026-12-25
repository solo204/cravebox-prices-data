"""Checks price_rules.json before it is pushed (the app downloads it and applies it with the prices).

Mirrors the checks in the app's PriceRules.parse, plus two the app cannot do: duplicate keys, and that every synonym
target resolves to something in prices_us.json.

    python validate_rules.py                 # checks ./price_rules.json against ./prices_us.json
    python validate_rules.py rules.json prices.json

Exit code 0 = OK, 1 = errors. Run it before every push that touches price_rules.json or prices_us.json.
"""
import json
import math
import re
import sys

SCHEMA = 1
STR_MAPS = ["synonyms", "unit_aliases"]
STR_SETS = ["front_modifiers", "form_words", "generic_last_words", "meat_part_words", "leading_descriptors",
            "each_units", "whole_pack_skip_keys", "herb_coriander_units"]
NUM_MAPS = ["weight_units_to_g", "volume_units_to_cups", "default_weight_lb_per_each", "typical_each_grams",
            "cups_per_container", "units_per_package"]
CONSTANTS = ["max_line_cost_usd", "unpriced_line_usd", "generic_density_g_per_cup", "slices_per_loaf"]

# Synonym targets that did not resolve to a price when this check was written (they fall through to the recipe
# median today). Listed so only NEW unresolved targets fail; fix them with a price or a better target, then remove.
KNOWN_UNRESOLVED = {
    ("red wine vinegar", "red wine vinegar"), ("egg roll wrappers", "egg roll wrapper"),
    ("spring roll wrappers", "spring roll wrapper"), ("dumpling wrappers", "dumpling wrapper"),
    ("gyoza wrappers", "gyoza wrapper"), ("egg yolk for brushing", "egg yolk"), ("yemas", "egg yolk"),
    ("gema", "egg yolk"), ("parmesan cheese for garnish", "parmesan cheese"),
    ("queso parmesano finamente rallado", "parmesan cheese"), ("gr queso parmesano", "parmesan cheese"),
    ("marinara sauce for dipping", "marinara sauce"), ("leche condensada", "sweetened condensed milk"),
    ("leite condensado", "sweetened condensed milk"), ("vinagre blanco", "white vinegar"),
    ("pimiento rojo", "red bell pepper"), ("morrón asado o cocido", "red bell pepper"),
    ("stir fry veggies", "frozen mixed vegetables"), ("mixed veggies", "frozen mixed vegetables"),
    ("beef franks", "hot dogs"), ("chardonnay", "white wine"), ("chicken breast mince", "chicken mince"),
}


def _no_dupes(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError(f"duplicate key {k!r}")
        d[k] = v
    return d


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f, object_pairs_hook=_no_dupes)


def _num_ok(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0


def validate(rules, prices):
    """Returns a list of error strings (empty = OK)."""
    errs = []
    if not isinstance(rules, dict):
        return ["top level must be an object"]
    if rules.get("schema") != SCHEMA:
        errs.append(f"schema must be {SCHEMA}")
    if not isinstance(rules.get("version"), int) or isinstance(rules.get("version"), bool) or rules["version"] < 1:
        errs.append("version must be an integer >= 1")
    if not re.fullmatch(r"\d+(\.\d+)*", str(rules.get("min_app_version", "0"))):
        errs.append("min_app_version must look like 3.9.3")

    for k in STR_MAPS:
        m = rules.get(k)
        if not isinstance(m, dict) or not m:
            errs.append(f"{k}: must be a non-empty object"); continue
        for a, b in m.items():
            if not isinstance(b, str) or not b.strip() or not a.strip():
                errs.append(f"{k}: bad entry {a!r}")
            elif a != a.strip().lower():
                errs.append(f"{k}: key {a!r} must be trimmed lower case")
    for k in STR_SETS:
        a = rules.get(k)
        if not isinstance(a, list) or not a or not all(isinstance(x, str) and x.strip() for x in a):
            errs.append(f"{k}: must be a non-empty list of strings"); continue
        if len(set(a)) != len(a):
            errs.append(f"{k}: duplicate entries {sorted({x for x in a if a.count(x) > 1})[:5]}")
    for k in NUM_MAPS:
        m = rules.get(k)
        if not isinstance(m, dict) or not m:
            errs.append(f"{k}: must be a non-empty object"); continue
        bad = [a for a, v in m.items() if not _num_ok(v)]
        if bad:
            errs.append(f"{k}: non-positive or non-numeric values for {bad[:5]}")
    fw = rules.get("fillet_lb_per_each")   # optional: weight of one fillet, used for lines that say fillet/portion
    if fw is not None:
        if not isinstance(fw, dict) or not fw:
            errs.append("fillet_lb_per_each: must be a non-empty object when present")
        else:
            bad = [a for a, v in fw.items() if not _num_ok(v)]
            if bad:
                errs.append(f"fillet_lb_per_each: non-positive or non-numeric values for {bad[:5]}")
    upp = rules.get("units_per_package")
    if isinstance(upp, dict):
        bad = [a for a, v in upp.items() if _num_ok(v) and v != int(v)]
        if bad:
            errs.append(f"units_per_package: must be whole numbers: {bad[:5]}")
    d = rules.get("density_by_keyword")
    if not isinstance(d, list) or not d or not all(
            isinstance(p, list) and len(p) == 2 and isinstance(p[0], str) and _num_ok(p[1]) for p in d):
        errs.append("density_by_keyword: must be a list of [keyword, positive number]")
    c = rules.get("constants")
    if not isinstance(c, dict) or not all(_num_ok(c.get(k)) for k in CONSTANTS):
        errs.append(f"constants: need positive numbers for {CONSTANTS}")
    w, v = rules.get("weight_units_to_g"), rules.get("volume_units_to_cups")
    if isinstance(w, dict) and not {"g", "oz"} <= set(w):
        errs.append("weight_units_to_g: needs g and oz")
    if isinstance(v, dict) and not {"cup", "tsp"} <= set(v):
        errs.append("volume_units_to_cups: needs cup and tsp")
    if errs:
        return errs

    # Every synonym target must resolve: an exact price name, or a name containing it (the app's keyword search).
    names = [p["name"].lower() for p in prices]
    exact = set(names)
    new = [(a, b) for a, b in rules["synonyms"].items()
           if b.lower() not in exact and not any(b.lower() in n for n in names) and (a, b) not in KNOWN_UNRESOLVED]
    if new:
        errs.append(f"synonym targets with no matching price: {new[:10]}")
    return errs


def main(argv):
    rules_path = argv[1] if len(argv) > 1 else "price_rules.json"
    prices_path = argv[2] if len(argv) > 2 else "prices_us.json"
    try:
        rules, prices = load(rules_path), load(prices_path)
    except Exception as e:  # unreadable or duplicate keys
        print(f"FAIL: {e}")
        return 1
    errs = validate(rules, prices)
    for e in errs:
        print("ERROR:", e)
    if errs:
        return 1
    print(f"OK: price_rules.json v{rules['version']}, {len(rules['synonyms'])} synonyms, "
          f"{len(rules['units_per_package'])} pack sizes, checked against {len(prices)} prices")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
