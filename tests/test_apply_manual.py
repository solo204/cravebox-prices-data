import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import apply_manual as a  # noqa: E402


def item(**kw):
    base = {"name": "galangal", "priceUnit": "each", "priceUsd": 4.99, "sizeText": "3 oz",
            "store": "Vons", "date": "2026-12-19"}
    base.update(kw)
    return base


class ValidateTests(unittest.TestCase):
    def test_blank_is_skipped(self):
        self.assertEqual(a.validate(item(priceUsd=None))[1], "blank")

    def test_missing_fields_rejected(self):
        self.assertIn("size", a.validate(item(sizeText=""))[1])
        self.assertIn("store", a.validate(item(store=""))[1])
        self.assertIn("date", a.validate(item(date="12/19/2026"))[1])
        self.assertIn("number", a.validate(item(priceUsd="abc"))[1])
        self.assertIn("range", a.validate(item(priceUsd=0))[1])

    def test_unreadable_size_rejected(self):
        self.assertIn("sizeText", a.validate(item(sizeText="one jar"))[1])


class ApplyTests(unittest.TestCase):
    def test_updates_existing_and_marks_manual(self):
        prices = [{"id": "galangal-us", "name": "galangal", "priceUsd": 3.99, "priceUnit": "each", "source": "estimate"}]
        r = a.apply([item()], prices)
        self.assertEqual(r["applied"][0]["was"], "3.99 each (estimate)")
        self.assertEqual(prices[0]["source"], "manual")
        self.assertEqual(prices[0]["packageGrams"], 85)
        self.assertEqual(prices[0]["updatedAt"], 1797638400000)

    def test_lb_item_converted_to_per_pound(self):
        prices = []
        r = a.apply([item(name="thai chile", priceUnit="lb", priceUsd=3.0, sizeText="8 oz")], prices)
        self.assertEqual(prices[0]["priceUnit"], "lb")
        self.assertEqual(prices[0]["priceUsd"], 6.0)    # $3 for half a pound

    def test_new_entry_id_unique(self):
        prices = [{"id": "curry-leaves-us", "name": "something else", "priceUsd": 1, "priceUnit": "each", "source": "x"}]
        a.apply([item(name="curry leaves")], prices)
        self.assertEqual(len({e["id"] for e in prices}), 2)

    def test_blank_and_rejected_do_not_touch_prices(self):
        prices = [{"id": "galangal-us", "name": "galangal", "priceUsd": 3.99, "priceUnit": "each", "source": "estimate"}]
        r = a.apply([item(priceUsd=None), item(name="x", store="")], prices)
        self.assertEqual(r["skippedBlank"], 1)
        self.assertEqual(len(r["rejected"]), 1)
        self.assertEqual(prices[0]["priceUsd"], 3.99)


if __name__ == "__main__":
    unittest.main()
