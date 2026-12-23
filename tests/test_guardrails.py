"""Run with:  python -m unittest discover -s tests   (from the repo root)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import guardrails as g  # noqa: E402


def product(desc, price, size):
    return {"description": desc, "items": [{"price": {"regular": price}, "size": size}]}


class RelevanceTests(unittest.TestCase):
    def test_plural_and_case(self):
        self.assertTrue(g.relevance_ok("chicken breast", "Kroger Boneless Skinless Chicken Breasts"))
        self.assertTrue(g.relevance_ok("green onion", "Green Onions Bunch"))
        self.assertTrue(g.relevance_ok("tomato", "Roma Tomatoes"))

    def test_missing_word_rejected(self):
        self.assertFalse(g.relevance_ok("chicken breast", "Kroger Chicken Thighs"))
        self.assertFalse(g.relevance_ok("olive oil", "Stuffed Olives"))

    def test_empty_query(self):
        self.assertFalse(g.relevance_ok("", "anything"))


class PreparedFoodTests(unittest.TestCase):
    def test_prepared_products_rejected(self):
        self.assertFalse(g.relevance_ok("chicken breast", "Oscar Mayer Deli Fresh Rotisserie Seasoned Chicken Breast Lunchmeat"))
        self.assertFalse(g.relevance_ok("eggplant", "Ready to Cook Eggplant Parmesan"))
        self.assertFalse(g.relevance_ok("kale", "Chopped Kale Bagged Salad Kit"))
        self.assertFalse(g.relevance_ok("bacon", "Kroger Hickory Smoked Beef Bacon"))
        self.assertFalse(g.relevance_ok("sesame seeds", "St Pierre Sesame Seed Brioche Burger Buns"))

    def test_word_in_query_is_allowed(self):
        self.assertTrue(g.relevance_ok("hamburger buns", "Kroger Hamburger Buns 8 ct"))
        self.assertTrue(g.relevance_ok("parmesan", "Kroger Grated Parmesan Cheese"))
        self.assertTrue(g.relevance_ok("bacon", "Kroger Hickory Smoked Bacon"))
        self.assertTrue(g.relevance_ok("kale", "Organic Kale Bunch"))


class SizeTests(unittest.TestCase):
    def test_count_slash_weight_is_total_weight(self):
        self.assertAlmostEqual(g.parse_size("12 ct / 16 oz")["grams"], 453.592, places=0)
        self.assertAlmostEqual(g.parse_size("6 ct / 13 oz")["grams"], 368.544, places=0)

    def test_count_slash_small_weight_is_per_piece(self):
        self.assertAlmostEqual(g.parse_size("4 ct / 2 oz")["grams"], 4 * 56.699, delta=1)
        self.assertAlmostEqual(g.parse_size("6 ct / 4 oz")["grams"], 6 * 113.398, delta=1)

    def test_count_slash_volume_is_per_container(self):
        self.assertAlmostEqual(g.parse_size("8 pk / 12 fl oz")["grams"], 8 * 12 * 29.5735, delta=5)

    def test_weights(self):
        self.assertAlmostEqual(g.parse_size("16 oz")["grams"], 453.592, places=1)
        self.assertAlmostEqual(g.parse_size("1.5 lb")["grams"], 680.388, places=1)
        self.assertAlmostEqual(g.parse_size("500 g")["grams"], 500)

    def test_multipack(self):
        self.assertAlmostEqual(g.parse_size("3 x 0.25 oz")["grams"], 21.26, places=1)

    def test_volume_is_approximate(self):
        s = g.parse_size("32 fl oz")
        self.assertTrue(s["approx"])
        self.assertAlmostEqual(s["grams"], 946.35, places=1)
        self.assertTrue(g.parse_size("1 gal")["approx"])

    def test_counts(self):
        self.assertEqual(g.parse_size("12 ct")["count"], 12)
        self.assertEqual(g.parse_size("1 dozen")["count"], 12)
        self.assertEqual(g.parse_size("each")["count"], 1)

    def test_unknown(self):
        self.assertIsNone(g.parse_size("")["grams"])
        self.assertIsNone(g.parse_size(None)["grams"])


class NormalizeTests(unittest.TestCase):
    def test_per_lb(self):
        r, err = g.normalize_price(4.54, "16 oz", "lb")
        self.assertIsNone(err)
        self.assertAlmostEqual(r["price"], 4.54 / (453.592 / g.G_PER_LB), places=2)
        self.assertEqual(r["packageGrams"], 454)

    def test_lb_without_size_is_error(self):
        r, err = g.normalize_price(4.0, "", "lb")
        self.assertEqual(err, "size_unparsed")

    def test_each_keeps_package_price_and_grams(self):
        r, err = g.normalize_price(2.99, "15 oz", "each")
        self.assertEqual(r["price"], 2.99)
        self.assertEqual(r["packageGrams"], 425)

    def test_dozen_rescales_other_counts(self):
        r, _ = g.normalize_price(3.0, "18 ct", "dozen")
        self.assertEqual(r["price"], 2.0)


# Candidate products that reproduce the per-lb values the Dec 13 scan wrote.
# Baseline values are the bundled app prices at the time.
DEC13_OUTLIERS = [
    ("active dry yeast", product("Red Star Active Dry Yeast", 6.87, "0.75 oz"), 8.00),
    ("yogurt", product("Plain Yogurt", 5.79, "6 oz"), 1.50),
    ("peanut oil", product("Peanut Oil", 21.49, "16 oz"), 3.50),
    ("sesame seeds", product("Sesame Seeds", 3.53, "2.3 oz"), 5.00),
    ("watermelon", product("Seedless Watermelon", 4.80, "1 lb"), 0.50),
    ("kiwi", product("Fresh Kiwi", 7.10, "1 lb"), 1.50),
    ("couscous", product("Couscous", 8.80, "1 lb"), 1.50),
]


class Dec13RegressionTests(unittest.TestCase):
    def test_outliers_are_rejected(self):
        for name, prod, baseline in DEC13_OUTLIERS:
            with self.subTest(name=name):
                match, rej = g.select_candidate(name, [prod], "lb", baseline=baseline)
                self.assertIsNone(match)
                self.assertEqual(g.classify(match, rej), "rejected")
                self.assertEqual(rej[-1]["reason"], "outside_baseline_band")

    def test_plausible_moves_are_accepted(self):
        match, _ = g.select_candidate("chicken thigh", [product("Chicken Thighs", 1.11, "1 lb")], "lb", baseline=2.00)
        self.assertEqual(match["confidence"], "high")

    def test_wide_but_inside_band_is_flagged_low(self):
        match, _ = g.select_candidate("lobster", [product("Lobster Tail", 6.99, "1 lb")], "lb", baseline=18.00)
        self.assertEqual(match["confidence"], "low")


class ChangeLimitTests(unittest.TestCase):
    def test_big_jump_from_last_good_rejected(self):
        ok, _, reason = g.evaluate(6.50, baseline=3.0, last_good=2.00)
        self.assertFalse(ok)
        self.assertEqual(reason, "change_limit")

    def test_small_move_accepted(self):
        ok, conf, _ = g.evaluate(2.30, baseline=2.0, last_good=2.00)
        self.assertTrue(ok)
        self.assertEqual(conf, "high")

    def test_absolute_bounds(self):
        self.assertEqual(g.evaluate(0.0)[2], "out_of_absolute_range")
        self.assertEqual(g.evaluate(900.0)[2], "out_of_absolute_range")

    def test_no_baseline_no_history_accepts(self):
        self.assertTrue(g.evaluate(3.0)[0])


class SelectionTests(unittest.TestCase):
    def test_first_passing_product_wins(self):
        products = [
            product("Yeast Packets", 6.87, "0.75 oz"),             # rejected, too high
            product("Active Dry Yeast Jar", 4.50, "4 oz"),         # 18.00 per lb: 2.25x the baseline, accepted as low
        ]
        match, rej = g.select_candidate("yeast", products, "lb", baseline=8.00)
        self.assertEqual(match["description"], "Active Dry Yeast Jar")
        self.assertEqual(match["confidence"], "low")
        self.assertEqual(rej[0]["reason"], "outside_baseline_band")

    def test_irrelevant_products_are_no_match(self):
        match, rej = g.select_candidate("saffron", [product("Paprika", 3.0, "2 oz")], "lb", baseline=None)
        self.assertEqual(g.classify(match, rej), "no_match")


class FailThresholdTests(unittest.TestCase):
    def test_thresholds(self):
        self.assertFalse(g.should_fail(10, 100, 0.30))
        self.assertTrue(g.should_fail(31, 100, 0.30))
        self.assertFalse(g.should_fail(0, 0, 0.30))

class StandardSizeTests(unittest.TestCase):
    def multi(self, *sizes):
        return {"description": "Plain Oats", "items": [{"price": {"regular": p}, "size": z} for p, z in sizes]}

    def test_picks_smallest_regular_package(self):
        prod = self.multi((4.99, "42 oz"), (2.49, "18 oz"), (6.99, "64 oz"))
        match, _ = g.select_candidate("oats", [prod], "lb", baseline=2.00)
        self.assertEqual(match["size"], "18 oz")

    def test_skips_trial_sizes(self):
        prod = self.multi((0.99, "0.5 oz"), (2.49, "18 oz"))
        match, _ = g.select_candidate("oats", [prod], "lb", baseline=2.00)
        self.assertEqual(match["size"], "18 oz")

    def test_uses_trial_size_when_nothing_else_passes(self):
        match, _ = g.select_candidate("oats", [self.multi((0.10, "0.5 oz"))], "lb", baseline=2.00)
        self.assertEqual(match["size"], "0.5 oz")

    def test_first_relevant_product_wins_not_smallest_across_products(self):
        a = {"description": "Plain Oats", "items": [{"price": {"regular": 4.99}, "size": "42 oz"}]}
        b = {"description": "Plain Oats Canister", "items": [{"price": {"regular": 2.49}, "size": "18 oz"}]}
        match, _ = g.select_candidate("oats", [a, b], "lb", baseline=2.00)
        self.assertEqual(match["size"], "42 oz")


if __name__ == "__main__":
    unittest.main()
