"""Run with:  python -m unittest discover -s tests   (from the repo root)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import product_pick as pp  # noqa: E402


def prod(pid, desc, brand, *items):
    return {"productId": pid, "description": desc, "brand": brand,
            "items": [{"price": {"regular": p}, "size": s} for p, s in items]}


KROGER_WS = prod("K1", "Kroger® Worcestershire Sauce", "Kroger", (2.19, "10 oz"))
BRAND_WS = prod("L1", "Lea & Perrins Worcestershire Sauce", "Lea & Perrins", (5.99, "10 oz"))
SAVED_WS = {"productId": "K1", "productName": "Kroger® Worcestershire Sauce", "sizeText": "10 oz"}


class FilterTests(unittest.TestCase):
    def test_premium_detected(self):
        self.assertTrue(pp.is_premium("curry paste", "Thai Style Red Curry Paste", "Private Selection"))
        self.assertTrue(pp.is_premium("milk", "Whole Milk", "Simple Truth Organic"))
        self.assertTrue(pp.is_premium("eggs", "Cage-Free Large Eggs", "Kroger"))
        self.assertFalse(pp.is_premium("milk", "Kroger Whole Milk", "Kroger"))

    def test_premium_allowed_when_asked_for(self):
        self.assertFalse(pp.is_premium("organic milk", "Organic Whole Milk", "Kroger"))

    def test_flavored_detected(self):
        self.assertTrue(pp.is_flavored("yogurt", "Original Smooth Style Strawberry Low Fat Yogurt"))
        self.assertFalse(pp.is_flavored("yogurt", "Plain Low Fat Yogurt"))
        self.assertFalse(pp.is_flavored("cherry tomatoes", "Cherry Tomatoes"))

    def test_store_brand(self):
        self.assertTrue(pp.is_store_brand("Kroger® Dijon Mustard", "Kroger"))
        self.assertFalse(pp.is_store_brand("Grey Poupon Dijon Mustard", "Grey Poupon"))


class FirstPickTests(unittest.TestCase):
    def test_store_brand_close_to_cheapest_wins(self):
        m, _, how = pp.select_product("worcestershire sauce", [BRAND_WS, KROGER_WS], "each", baseline=2.5)
        self.assertEqual((m["description"], how), ("Kroger® Worcestershire Sauce", "new"))

    def test_name_brand_listed_first_does_not_win(self):
        m, _, _ = pp.select_product("dijon mustard", [
            prod("G1", "Grey Poupon Dijon Mustard", "Grey Poupon", (6.79, "12 oz")),
            prod("K2", "Kroger® Dijon Mustard", "Kroger", (2.49, "12 oz"))], "each", baseline=3.0)
        self.assertEqual(m["productId"], "K2")

    def test_much_cheaper_name_brand_beats_pricey_store_brand(self):
        m, _, _ = pp.select_product("mustard", [
            prod("K3", "Kroger Mustard", "Kroger", (3.99, "12 oz")),
            prod("F1", "French's Mustard", "French's", (1.99, "12 oz"))], "each", baseline=2.5)
        self.assertEqual(m["productId"], "F1")

    def test_premium_and_flavored_skipped(self):
        m, rej, _ = pp.select_product("yogurt", [
            prod("Y1", "Yoplait Strawberry Yogurt Tub", "Yoplait", (2.00, "32 oz")),
            prod("Y2", "Simple Truth Organic Plain Yogurt", "Simple Truth", (4.00, "32 oz")),
            prod("Y3", "Kroger Plain Yogurt", "Kroger", (2.50, "32 oz"))], "lb", baseline=2.0)
        self.assertEqual(m["productId"], "Y3")
        self.assertEqual({r["reason"] for r in rej if r["reason"] != "not_relevant"}, {"flavored", "premium"})

    def test_smallest_package_of_chosen_product(self):
        p = prod("K4", "Kroger Dijon Mustard", "Kroger", (3.99, "24 oz"), (2.49, "12 oz"))
        m, _, _ = pp.select_product("dijon mustard", [p], "each", baseline=3.0)
        self.assertEqual(m["size"], "12 oz")

    def test_nothing_acceptable(self):
        m, _, how = pp.select_product("saffron", [prod("P", "Paprika", "X", (3, "2 oz"))], "lb")
        self.assertEqual((m, how), (None, None))


class StickyTests(unittest.TestCase):
    def test_keeps_saved_product_even_if_another_is_cheaper_or_first(self):
        cheaper = prod("C1", "Cheap Worcestershire Sauce", "Cheap", (0.99, "10 oz"))
        m, _, how = pp.select_product("worcestershire sauce", [cheaper, BRAND_WS, KROGER_WS], "each",
                                      baseline=2.5, saved=SAVED_WS)
        self.assertEqual((m["productId"], how), ("K1", "same"))

    def test_sticky_by_name_when_no_id_saved(self):
        saved = {"productName": "Kroger® Worcestershire Sauce", "sizeText": "10 oz"}
        m, _, how = pp.select_product("worcestershire sauce", [BRAND_WS, KROGER_WS], "each",
                                      baseline=2.5, saved=saved)
        self.assertEqual((m["description"], how), ("Kroger® Worcestershire Sauce", "same"))

    def test_same_size_is_kept(self):
        p = prod("K5", "Kroger Dijon Mustard", "Kroger", (3.99, "24 oz"), (2.49, "12 oz"))
        saved = {"productId": "K5", "productName": "Kroger Dijon Mustard", "sizeText": "24 oz"}
        m, _, _ = pp.select_product("dijon mustard", [p], "each", baseline=3.0, saved=saved)
        self.assertEqual((m["size"], m["sizeChanged"]), ("24 oz", False))

    def test_size_gone_falls_back_to_smallest_and_flags_it(self):
        p = prod("K5", "Kroger Dijon Mustard", "Kroger", (3.99, "24 oz"), (2.49, "12 oz"))
        saved = {"productId": "K5", "productName": "Kroger Dijon Mustard", "sizeText": "32 oz"}
        m, _, _ = pp.select_product("dijon mustard", [p], "each", baseline=3.0, saved=saved)
        self.assertEqual((m["size"], m["sizeChanged"]), ("12 oz", True))

    def test_saved_product_with_extreme_price_is_rejected_not_replaced(self):
        bad = prod("K1", "Kroger® Worcestershire Sauce", "Kroger", (30.0, "10 oz"))
        m, rej, how = pp.select_product("worcestershire sauce", [bad, BRAND_WS], "each",
                                        baseline=2.5, last_good=2.19, saved=SAVED_WS)
        self.assertEqual((m, how), (None, "same_rejected"))

    def test_saved_premium_product_is_replaced_at_once(self):
        saved = {"productId": "P9", "productName": "Private Selection Red Curry Paste", "sizeText": "4.5 oz"}
        old = prod("P9", "Private Selection Red Curry Paste", "Private Selection", (4.69, "4.5 oz"))
        new = prod("T1", "Thai Kitchen Red Curry Paste", "Thai Kitchen", (3.49, "4 oz"))
        d = pp.resolve_product("red curry paste", [old, new], "each", baseline=4.0, saved=saved, last_price=4.69)
        self.assertEqual((d["action"], d["how"], d["match"]["productId"]), ("accept", "replaced_filtered", "T1"))


class ResolveTests(unittest.TestCase):
    def test_first_miss_keeps_price(self):
        d = pp.resolve_product("worcestershire sauce", [BRAND_WS], "each", baseline=2.5, saved=SAVED_WS)
        self.assertEqual((d["action"], d["missCount"]), ("keep_stale", 1))

    def test_second_miss_still_keeps_price(self):
        d = pp.resolve_product("worcestershire sauce", [BRAND_WS], "each", baseline=2.5,
                               saved=SAVED_WS, miss_count=1)
        self.assertEqual((d["action"], d["missCount"]), ("keep_stale", 2))

    def test_third_miss_replaces(self):
        d = pp.resolve_product("worcestershire sauce", [BRAND_WS], "each", baseline=2.5,
                               saved=SAVED_WS, miss_count=2, last_price=2.19 * 3)
        self.assertEqual((d["action"], d["how"], d["match"]["productId"]), ("accept", "replaced", "L1"))

    def test_third_miss_with_no_candidates_is_no_match(self):
        d = pp.resolve_product("worcestershire sauce", [], "each", baseline=2.5, saved=SAVED_WS, miss_count=2)
        self.assertEqual(d["action"], "no_match")

    def test_expensive_replacement_needs_a_manual_decision(self):
        d = pp.resolve_product("worcestershire sauce", [BRAND_WS], "each", baseline=2.5,
                               saved=SAVED_WS, miss_count=2, last_price=2.19)
        self.assertEqual((d["action"], d["match"]["productId"]), ("needs_review", "L1"))

    def test_replacement_within_ratio_is_accepted(self):
        near = prod("N1", "Heinz Worcestershire Sauce", "Heinz", (3.19, "10 oz"))
        d = pp.resolve_product("worcestershire sauce", [near], "each", baseline=2.5,
                               saved=SAVED_WS, miss_count=2, last_price=2.19)
        self.assertEqual(d["action"], "accept")

    def test_premium_saved_product_with_expensive_replacement_needs_review(self):
        saved = {"productId": "P9", "productName": "Private Selection Red Curry Paste", "sizeText": "4.5 oz"}
        old = prod("P9", "Private Selection Red Curry Paste", "Private Selection", (4.69, "4.5 oz"))
        new = prod("T1", "Thai Kitchen Red Curry Paste", "Thai Kitchen", (8.99, "4 oz"))
        d = pp.resolve_product("red curry paste", [old, new], "each", baseline=6.0, saved=saved, last_price=4.69)
        self.assertEqual(d["action"], "needs_review")

    def test_direct_lookup_finds_saved_product_outside_search_results(self):
        calls = []

        def fetch(pid):
            calls.append(pid)
            return KROGER_WS
        d = pp.resolve_product("worcestershire sauce", [BRAND_WS], "each", baseline=2.5,
                               saved=SAVED_WS, direct_fetch=fetch)
        self.assertEqual((d["action"], d["how"], d["match"]["productId"], calls), ("accept", "same", "K1", ["K1"]))

    def test_direct_lookup_not_used_when_search_has_it(self):
        def fetch(pid):
            raise AssertionError("should not be called")
        d = pp.resolve_product("worcestershire sauce", [KROGER_WS], "each", baseline=2.5,
                               saved=SAVED_WS, direct_fetch=fetch)
        self.assertEqual(d["how"], "same")

    def test_direct_lookup_extreme_price_is_rejected(self):
        bad = prod("K1", "Kroger® Worcestershire Sauce", "Kroger", (30.0, "10 oz"))
        d = pp.resolve_product("worcestershire sauce", [BRAND_WS], "each", baseline=2.5, last_good=2.19,
                               saved=SAVED_WS, direct_fetch=lambda pid: bad)
        self.assertEqual((d["action"], d["how"]), ("rejected", "same_rejected"))

    def test_direct_lookup_out_of_stock_counts_as_miss(self):
        nostock = {"productId": "K1", "description": "Kroger® Worcestershire Sauce", "items": [{"size": "10 oz"}]}
        d = pp.resolve_product("worcestershire sauce", [BRAND_WS], "each", baseline=2.5,
                               saved=SAVED_WS, direct_fetch=lambda pid: nostock)
        self.assertEqual((d["action"], d["missCount"]), ("keep_stale", 1))

    def test_new_item_without_saved_product(self):
        d = pp.resolve_product("worcestershire sauce", [BRAND_WS, KROGER_WS], "each", baseline=2.5)
        self.assertEqual((d["action"], d["how"], d["match"]["productId"]), ("accept", "new", "K1"))


# Real swaps from the 2026-12-22 review PR. Junk must never be written; sensible store-brand swaps must pass.
JUNK = [
    ("rosemary", "34 Degrees Rosemary Crisps", "34 Degrees"),
    ("coconut oil", "Primal Elements Foot Soak Coconut Oil Epsom Salt", "Primal Elements"),
    ("almond butter", "Dr Teal's Foaming Bath with Pure Epsom Salt Shea Butter & Almond Oil", "Dr Teal's"),
    ("lamb", "Beneful Kitchen Creations With Beef, Chicken, or Lamb Wet Dog Food Variety Pack", "Beneful"),
    ("pecans", "Bimbo Panqué con Nuez Plain Pound Cake with Pecans", "Bimbo"),
    ("celery", "Kroger® Condensed Cream of Celery Soup", "Kroger"),
    ("blueberry", "Kroger® Fruit and Grain Blueberry Cereal Bars", "Kroger"),
    ("sage", "Rit® All-Purpose Liquid Dye - Sage", "Rit"),
    ("mint", "LIFE SAVERS MINT ORANGE MINT PEG PACK", "Life Savers"),
    ("dill", "Mt. Olive Kosher Baby Dill Pickles", "Mt. Olive"),
    ("lemongrass", "Seventh Generation Clementine Zest Lemongrass Dish Liquid Soap", "Seventh Generation"),
    ("mochi", "Cravings By Chrissy Teigen Buttermilk Mochi Pancake & Waffle Mix", "Cravings"),
    ("fish sauce", "Louisiana Fish Fry Products Cocktail Sauce", "Louisiana"),
]
UNCLEAR = [
    ("chives", "Kroger® Chive and Onion Cream Cheese Spread", "Kroger"),
    ("miso", "Red Shell Foods Miso Dressing Ginger", "Red Shell Foods"),
]
GOOD = [
    ("italian seasoning", "Kroger® Italian Seasoning Shaker", "Kroger"),
    ("corn syrup", "Kroger® Light Corn Syrup", "Kroger"),
    ("chicken wings", "Kroger® Raw Frozen Bone In Skin On Chicken Wings", "Kroger"),
    ("red lentils", "Kroger® Red Lentils", "Kroger"),
    ("pine nuts", "Kroger® Whole Pine Nuts", "Kroger"),
    ("walnuts", "Kroger® Halves and Pieces Walnuts", "Kroger"),
    ("arugula", "Kroger® Baby Arugula", "Kroger"),
    ("pumpkin seeds", "Kroger® Salted Pumpkin Seeds", "Kroger"),
    ("vegetable broth", "Kroger® Fat Free Vegetable Broth", "Kroger"),
    ("tofu", "House Foods Extra Firm Tofu", "House Foods"),
    ("yogurt", "Mountain High™ Plain Yogurt Tub", "Mountain High"),
    ("vanilla extract", "Kroger® Clear Imitation Vanilla Extract", "Kroger"),
    ("ground turkey", "Kroger® 85/15 Fresh Ground Turkey Tray", "Kroger"),
]


class ReviewPrRegressionTests(unittest.TestCase):
    def test_junk_is_never_auto_accepted(self):
        for query, desc, brand in JUNK:
            with self.subTest(query=query):
                d = pp.resolve_product(query, [prod("J", desc, brand, (2.0, "8 oz"))], "each", baseline=2.0)
                self.assertNotEqual(d["action"], "accept", desc)
                saved = {"productId": "OLD", "productName": "Simple Truth Organic " + query, "sizeText": "1 oz"}
                d = pp.resolve_product(query, [prod("J", desc, brand, (2.0, "8 oz"))], "each", baseline=2.0,
                                       saved=saved, miss_count=2, last_price=2.0)
                self.assertNotEqual(d["action"], "accept", desc)

    def test_obvious_junk_is_filtered_out_entirely(self):
        for query, desc, _ in JUNK:
            if query in ("mint", "fish sauce"):
                continue   # not filtered by word; the clean-name rule holds them for a person
            with self.subTest(query=query):
                self.assertTrue(pp.is_non_ingredient(query, desc), desc)

    def test_unclear_names_are_held_for_a_person(self):
        for query, desc, brand in UNCLEAR:
            with self.subTest(query=query):
                self.assertFalse(pp.is_clean(query, desc, brand))
                saved = {"productId": "OLD", "productName": "Simple Truth Organic " + query, "sizeText": "1 oz"}
                d = pp.resolve_product(query, [prod("U", desc, brand, (2.0, "8 oz"))], "each", baseline=2.0,
                                       saved=saved, miss_count=2, last_price=2.0)
                self.assertEqual(d["action"], "needs_review")

    def test_good_store_brand_swaps_pass(self):
        for query, desc, brand in GOOD:
            with self.subTest(query=query):
                self.assertFalse(pp.is_non_ingredient(query, desc), desc)
                self.assertTrue(pp.is_clean(query, desc, brand), desc)

    def test_clean_candidate_beats_unclear_one(self):
        unclear = prod("U", "Kroger Chive and Onion Cream Cheese Spread", "Kroger", (1.0, "8 oz"))
        clean = prod("C", "Kroger® Fresh Chives", "Kroger", (2.0, "0.5 oz"))
        m, _, _ = pp.select_product("chives", [unclear, clean], "each", baseline=2.0)
        self.assertEqual(m["productId"], "C")

    def test_only_unclear_candidate_is_marked_not_clean(self):
        unclear = prod("U", "Kroger Chive and Onion Cream Cheese Spread", "Kroger", (1.0, "8 oz"))
        d = pp.resolve_product("chives", [unclear], "each", baseline=2.0)
        self.assertEqual(d["action"], "needs_review")

    def test_non_food_department_is_skipped(self):
        p = prod("D", "Kroger Lemongrass", "Kroger", (2.0, "1 oz"))
        p["categories"] = ["Health & Beauty"]
        m, rej, _ = pp.select_product("lemongrass", [p], "each", baseline=2.0)
        self.assertIsNone(m)
        self.assertIn("not_ingredient", {r["reason"] for r in rej})

    def test_word_in_the_ingredient_name_is_allowed(self):
        self.assertFalse(pp.is_non_ingredient("pancake mix", "Kroger Original Pancake Mix"))
        self.assertFalse(pp.is_non_ingredient("cream of celery soup", "Kroger Cream of Celery Soup"))


if __name__ == "__main__":
    unittest.main()
