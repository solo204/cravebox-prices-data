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
