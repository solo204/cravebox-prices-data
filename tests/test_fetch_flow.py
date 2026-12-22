"""End-to-end check of fetch_prices.main() with the Kroger calls faked (no network)."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("KROGER_CLIENT_ID", "x")
os.environ.setdefault("KROGER_CLIENT_SECRET", "x")
import fetch_prices as fp  # noqa: E402


def prod(pid, desc, brand, price, size):
    return {"productId": pid, "description": desc, "brand": brand,
            "items": [{"price": {"regular": price}, "size": size}]}


def entry(name, price, unit, pname, pid=None, size="10 oz", **extra):
    e = {"id": name + "-us", "name": name, "category": "pantry", "priceUsd": price, "priceUnit": unit,
         "countryCode": "US", "city": None, "source": "kroger", "updatedAt": 1, "densityGPerCup": None,
         "lastGoodPriceUsd": price, "confidence": "high", "packageGrams": 283, "packageCount": None,
         "productName": pname, "sizeText": size, "store": "Ralphs"}
    if pid:
        e["productId"] = pid
    e.update(extra)
    return e


class FetchFlowTest(unittest.TestCase):
    def run_main(self, ingredients, results, direct=None):
        with tempfile.TemporaryDirectory() as d:
            for fn, data in (("prices_us.json", ingredients), ("baseline_prices.json", [])):
                with open(os.path.join(d, fn), "w") as f:
                    json.dump(data, f)
            old = os.getcwd()
            os.chdir(d)
            try:
                with mock.patch.object(fp, "get_token", return_value="t"), \
                     mock.patch.object(fp, "get_store", return_value=("S1", "Test Store")), \
                     mock.patch.object(fp, "search_products", side_effect=lambda t, s, term: results[term]), \
                     mock.patch.object(fp, "get_product", side_effect=lambda t, s, pid: (direct or {}).get(pid)), \
                     mock.patch.object(fp.time, "sleep"):
                    fp.main()
                with open("prices_us.json") as f:
                    out = {e["name"]: e for e in json.load(f)}
                with open("rejected.json") as f:
                    report = json.load(f)
            finally:
                os.chdir(old)
        return out, report

    def test_store_brand_kept_when_name_brand_listed_first(self):
        ings = [entry("dijon mustard", 2.49, "each", "Kroger® Dijon Mustard", "K2", "12 oz")]
        res = {"dijon mustard": [prod("G1", "Grey Poupon Dijon Mustard", "Grey Poupon", 6.79, "12 oz"),
                                 prod("K2", "Kroger® Dijon Mustard", "Kroger", 2.59, "12 oz")]}
        out, rep = self.run_main(ings, res)
        self.assertEqual((out["dijon mustard"]["priceUsd"], out["dijon mustard"]["productId"]), (2.59, "K2"))
        self.assertEqual(rep["productChanges"], [])

    def test_first_miss_keeps_price_and_counts(self):
        ings = [entry("dijon mustard", 2.49, "each", "Kroger® Dijon Mustard", "K2", "12 oz")]
        res = {"dijon mustard": [prod("G1", "Grey Poupon Dijon Mustard", "Grey Poupon", 6.79, "12 oz")]}
        out, rep = self.run_main(ings, res)
        self.assertEqual((out["dijon mustard"]["priceUsd"], out["dijon mustard"]["missCount"]), (2.49, 1))
        self.assertEqual(rep["totals"]["kept_stale"], 1)

    def test_second_miss_replaces_and_reports_the_switch(self):
        ings = [entry("dijon mustard", 2.49, "each", "Kroger® Dijon Mustard", "K2", "12 oz", missCount=2)]
        res = {"dijon mustard": [prod("G1", "Grey Poupon Dijon Mustard", "Grey Poupon", 3.29, "12 oz")]}
        out, rep = self.run_main(ings, res)
        self.assertEqual((out["dijon mustard"]["priceUsd"], out["dijon mustard"]["productId"]), (3.29, "G1"))
        self.assertEqual(out["dijon mustard"]["missCount"], 0)
        self.assertEqual([c["kind"] for c in rep["productChanges"]], ["replaced"])

    def test_expensive_replacement_keeps_old_price_and_lists_it(self):
        ings = [entry("dijon mustard", 2.49, "each", "Kroger® Dijon Mustard", "K2", "12 oz", missCount=2)]
        res = {"dijon mustard": [prod("G1", "Grey Poupon Dijon Mustard", "Grey Poupon", 6.79, "12 oz")]}
        out, rep = self.run_main(ings, res)
        self.assertEqual((out["dijon mustard"]["priceUsd"], out["dijon mustard"]["productName"]),
                         (2.49, "Kroger® Dijon Mustard"))
        self.assertEqual(rep["totals"]["needs_review"], 1)
        self.assertEqual(rep["needsManualPrice"][0]["candidatePrice"], 6.79)

    def test_direct_lookup_rescues_product_missing_from_search(self):
        ings = [entry("dijon mustard", 2.49, "each", "Kroger® Dijon Mustard", "K2", "12 oz")]
        res = {"dijon mustard": [prod("G1", "Grey Poupon Dijon Mustard", "Grey Poupon", 6.79, "12 oz")]}
        direct = {"K2": prod("K2", "Kroger® Dijon Mustard", "Kroger", 2.69, "12 oz")}
        out, rep = self.run_main(ings, res, direct)
        self.assertEqual((out["dijon mustard"]["priceUsd"], out["dijon mustard"]["productId"]), (2.69, "K2"))

    def test_entry_without_id_is_matched_by_name_and_gets_an_id(self):
        ings = [entry("worcestershire sauce", 2.19, "each", "Kroger® Worcestershire Sauce")]
        res = {"worcestershire sauce": [prod("L1", "Lea & Perrins Worcestershire Sauce", "Lea & Perrins", 5.99, "10 oz"),
                                        prod("K1", "Kroger® Worcestershire Sauce", "Kroger", 2.29, "10 oz")]}
        out, rep = self.run_main(ings, res)
        self.assertEqual((out["worcestershire sauce"]["priceUsd"], out["worcestershire sauce"]["productId"]), (2.29, "K1"))
        self.assertNotIn("missCount", out["worcestershire sauce"])


if __name__ == "__main__":
    unittest.main()
