"""Real H Mart responses captured on 2026-12-18 (kimchi, doenjang)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import hmart_merge as m  # noqa: E402


def c(name, price, listed=None, available=True):
    return {"productName": name, "price": price, "listPrice": listed or price, "available": available}


DOENJANG_RESULTS = [
    c("Gochujang Hot Pepper Paste 1.1lb(500g)", 4.99, 5.99),
    c("SunChang Soybean Paste Shellfish Anchovy Flavor 15.9oz(450g)", 5.99, 8.99),
    c("Sunchang Gochujang Brown Rice Hot Pepper Paste 1.1lb (500g)", 7.49, 7.49),
    c("Slim Tissue Smile Flying Dolphin 2ply 60sheets 6p", 9.99, 15.99),
    c("Sunchang 100% Brown Rice Red Pepper Paste Less Spicy 2.2lb(1kg)", 11.49, 13.99),
]
KIMCHI_RESULTS = [
    c("Sliced Cabbage Kimchi 26oz(737g)", 10.99, 10.99),
    c("Country Style Young Radish Kimchi 26oz(737g)", 7.99, 11.99),
    c("Vegan Kimchi 17.6oz(500g)", 4.49, 6.99),
    c("Whole Cabbage Kimchi (Poggi Kimchi) 17.6oz(500g)", 5.99, 8.99),
    c("County Style Sliced Cabbage Kimchi 4lb(1.81kg)", 19.99, 19.99),
]


class PickTests(unittest.TestCase):
    def test_doenjang_name_finds_nothing(self):
        match, reason = m.pick("doenjang", "each", DOENJANG_RESULTS)
        self.assertIsNone(match)
        self.assertEqual(reason, "no_relevant_product")

    def test_soybean_paste_term_finds_only_the_soybean_paste(self):
        match, _ = m.pick("soybean paste", "each", DOENJANG_RESULTS)
        self.assertIn("Soybean Paste", match["productName"])
        self.assertEqual(match["priceUsd"] if "priceUsd" in match else match["price"], 8.99)  # regular, not sale
        self.assertEqual(match["packageGrams"], 451)
        self.assertEqual(match["confidence"], "low")  # only one match

    def test_tissue_is_never_chosen(self):
        match, _ = m.pick("paste", "each", DOENJANG_RESULTS)
        self.assertNotIn("Tissue", match["productName"])

    def test_kimchi_prefers_typical_sizes_and_median(self):
        match, _ = m.pick("kimchi", "each", KIMCHI_RESULTS)
        self.assertLessEqual(match["packageGrams"], 1000)   # not the 4 lb tub
        self.assertEqual(match["confidence"], "medium")

    def test_sold_out_skipped(self):
        match, reason = m.pick("kimchi", "each", [c("Kimchi 26oz(737g)", 9.0, available=False)])
        self.assertIsNone(match)

    def test_jump_from_last_good_rejected(self):
        match, reason = m.pick("soybean paste", "each", DOENJANG_RESULTS, last_good=2.0)
        self.assertIsNone(match)
        self.assertEqual(reason, "failed_checks")


class MergeTests(unittest.TestCase):
    def test_updates_existing_and_keeps_old_on_failure(self):
        prices = [{"name": "kimchi", "priceUsd": 5.99, "priceUnit": "each", "source": "estimate", "category": "pantry"},
                  {"name": "doenjang", "priceUsd": 5.99, "priceUnit": "each", "source": "estimate", "category": "condiment"}]
        items = [{"name": "kimchi", "searchTerm": "kimchi", "status": "ok", "candidates": KIMCHI_RESULTS},
                 {"name": "doenjang", "searchTerm": "doenjang", "status": "ok", "candidates": DOENJANG_RESULTS},
                 {"name": "gochujang", "searchTerm": "gochujang", "status": "error", "error": "HTTP 429, retries used up", "candidates": []}]
        r = m.merge(items, prices, now_ms=1)
        self.assertEqual([x["name"] for x in r["updated"]], ["kimchi"])
        self.assertEqual(r["noMatch"][0]["name"], "doenjang")
        self.assertEqual(r["scrapeErrors"][0]["name"], "gochujang")
        self.assertEqual(prices[1]["priceUsd"], 5.99)           # unchanged
        self.assertEqual(prices[0]["source"], "hmart")
        self.assertEqual(prices[0]["store"], "H Mart (default store)")

    def test_new_entry_added_when_missing(self):
        prices = []
        items = [{"name": "kimchi", "searchTerm": "kimchi", "category": "pantry", "priceUnit": "each",
                  "status": "ok", "candidates": KIMCHI_RESULTS}]
        r = m.merge(items, prices, now_ms=1)
        self.assertEqual(len(r["added"]), 1)
        self.assertEqual(prices[0]["id"], "kimchi-us")


if __name__ == "__main__":
    unittest.main()


class FalsePositiveTests(unittest.TestCase):
    """Wrong products seen in the Dec 18 full run."""
    def test_rice_paper_is_not_rice_paper_sauce(self):
        m1, _ = m.pick("rice paper", "each", [c("Vietnam Rice Paper Sauce 8.47oz(240g)", 5.99)])
        self.assertIsNone(m1)
        m2, _ = m.pick("rice paper", "each", [c("Rice Paper (22cm) 12 OZ (340 G)", 3.99)])
        self.assertIsNotNone(m2)

    def test_mung_beans_are_not_vermicelli(self):
        r, _ = m.pick("mung beans", "each", [c("Mung Bean Vermicelli 17.6oz(500g)", 5.49)])
        self.assertIsNone(r)

    def test_kombu_is_not_soup(self):
        r, _ = m.pick("kombu", "each", [c("Kombu Dashi Udon Soup 6.08 fl.oz(180ml)", 4.49)])
        self.assertIsNone(r)

    def test_word_in_term_is_allowed(self):
        r, _ = m.pick("soy sauce", "each", [c("Premium Dark Soy Sauce 16.9 fl.oz(500ml)", 3.99)])
        self.assertIsNotNone(r)
        r, _ = m.pick("glass noodles", "each", [c("Glass Noodles 15.87oz(450g)", 3.49)])
        self.assertIsNotNone(r)


class TermOverrideTests(unittest.TestCase):
    def test_better_term_rejudges_stored_candidates(self):
        cands = [c("Red Pepper Powder 7.05oz(200g)", 6.99), c("Dpn Red Pepper Powder 2.2 Lb (1kg)", 34.99)]
        items = [{"name": "gochugaru", "searchTerm": "gochugaru", "status": "ok", "candidates": cands}]
        r = m.merge(items, [], now_ms=1)
        self.assertEqual(len(r["added"]), 0)
        r = m.merge(items, [], now_ms=1, terms={"gochugaru": "red pepper powder"})
        self.assertEqual(len(r["added"]), 1)


class SingleMatchTests(unittest.TestCase):
    def test_single_relevant_product_goes_to_review_not_prices(self):
        prices = [{"name": "bitter melon", "priceUsd": 2.99, "priceUnit": "each", "source": "estimate", "category": "produce"}]
        items = [{"name": "bitter melon", "searchTerm": "bitter melon", "status": "ok",
                  "candidates": [c("Roasted Bitter Melon 2.11 Oz (60g)", 7.99)]}]
        r = m.merge(items, prices, now_ms=1)
        self.assertEqual(r["review"][0]["name"], "bitter melon")
        self.assertEqual(r["updated"], [])
        self.assertEqual(prices[0]["priceUsd"], 2.99)   # unchanged


class SkipAndReviewFlagTests(unittest.TestCase):
    def test_skip_list_blocks_even_with_include_review(self):
        items = [{"name": "bitter melon", "searchTerm": "bitter melon", "status": "ok",
                  "candidates": [c("Roasted Bitter Melon 2.11 Oz (60g)", 7.99)]}]
        r = m.merge(items, [], now_ms=1, skip={"bitter melon"}, include_review=True)
        self.assertEqual(r["added"], [])

    def test_include_review_writes_single_match(self):
        items = [{"name": "wasabi paste", "searchTerm": "wasabi paste", "priceUnit": "each", "status": "ok",
                  "candidates": [c("Fresh Wasabi Paste 4.23oz(120g)", 8.99)]}]
        r = m.merge(items, [], now_ms=1, include_review=True)
        self.assertEqual(len(r["added"]), 1)


class UniqueIdTests(unittest.TestCase):
    def test_new_entry_id_does_not_collide(self):
        prices = [{"id": "rice-paper-us", "name": "rice paper wrappers", "priceUsd": 1, "priceUnit": "each", "source": "kroger"}]
        items = [{"name": "rice paper", "searchTerm": "rice paper", "category": "pantry", "status": "ok",
                  "candidates": [c("Rice Paper (22cm) 12 OZ (340 G)", 2.99), c("Rice Paper Round 8 Oz (227g)", 3.49)]}]
        m.merge(items, prices, now_ms=1)
        self.assertEqual(len({e["id"] for e in prices}), 2)
