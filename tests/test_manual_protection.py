import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import guardrails  # noqa: E402
import hmart_merge  # noqa: E402

DAY = 86400000
NOW = 1_800_000_000_000


class ManualProtectionTests(unittest.TestCase):
    def test_fresh_manual_is_protected(self):
        self.assertTrue(guardrails.manual_is_fresh({"source": "manual", "updatedAt": NOW - 10 * DAY}, NOW))

    def test_stale_manual_is_not(self):
        self.assertFalse(guardrails.manual_is_fresh({"source": "manual", "updatedAt": NOW - 90 * DAY}, NOW))

    def test_non_manual_is_not(self):
        self.assertFalse(guardrails.manual_is_fresh({"source": "kroger", "updatedAt": NOW}, NOW))
        self.assertFalse(guardrails.manual_is_fresh(None, NOW))

    def test_hmart_merge_keeps_fresh_manual(self):
        prices = [{"id": "kimchi-us", "name": "kimchi", "priceUnit": "each", "priceUsd": 9.99,
                   "source": "manual", "updatedAt": NOW - DAY}]
        items = [{"name": "kimchi", "status": "ok", "priceUnit": "each", "searchTerm": "kimchi",
                  "candidates": [{"productName": "Kimchi 26oz(737g)", "price": 5.0, "listPrice": 5.0, "available": True},
                                 {"productName": "Napa Kimchi 17.6oz(500g)", "price": 4.0, "listPrice": 4.0, "available": True}]}]
        report = hmart_merge.merge(items, prices, now_ms=NOW)
        self.assertEqual(prices[0]["priceUsd"], 9.99)
        self.assertEqual(report["keptManual"], ["kimchi"])


if __name__ == "__main__":
    unittest.main()
