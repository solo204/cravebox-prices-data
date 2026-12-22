import unittest
import sanity_gate as g


def e(name, price, unit="lb"):
    return {"name": name, "priceUsd": price, "priceUnit": unit}


def mk(prices):
    return {f"i{i}": e(f"i{i}", p) for i, p in enumerate(prices)}


class SanityGateTest(unittest.TestCase):
    def run_gate(self, old, new):
        return g.evaluate(old, new)[4]

    def test_identical_is_ok(self):
        old = mk([1.0] * 100)
        self.assertEqual(self.run_gate(old, dict(old)), [])

    def test_small_moves_ok(self):
        old = mk([10.0] * 100)
        new = mk([10.5] * 100)
        self.assertEqual(self.run_gate(old, new), [])

    def test_count_drop_holds(self):
        old = mk([1.0] * 100)
        new = dict(list(old.items())[:90])
        self.assertTrue(any("Entry count" in r for r in self.run_gate(old, new)))

    def test_single_extreme_holds(self):
        old = mk([1.0] * 100)
        new = dict(old)
        new["i5"] = e("i5", 3.0)
        self.assertTrue(any("2x" in r for r in self.run_gate(old, new)))

    def test_broad_shift_holds(self):
        old = mk([10.0] * 100)
        new = mk([11.5] * 100)
        self.assertTrue(any("Median" in r for r in self.run_gate(old, new)))

    def test_many_big_movers_hold(self):
        old = mk([10.0] * 100)
        new = mk([10.0] * 85 + [13.0] * 15)
        self.assertTrue(any("moved over 25%" in r for r in self.run_gate(old, new)))

    def test_unit_change_is_not_a_price_change(self):
        old = {"a": e("a", 5.0, "lb")}
        new = {"a": e("a", 50.0, "each")}
        changed, unit_changed, _, _, reasons = g.evaluate(old, new)
        self.assertEqual((len(changed), len(unit_changed), reasons), (0, 1, []))


class ProductSwitchTest(unittest.TestCase):
    def test_switch_detected_and_sorted(self):
        old = {"a": dict(e("a", 2.0), productName="Kroger A"), "b": dict(e("b", 2.0), productName="Kroger B")}
        new = {"a": dict(e("a", 6.0), productName="Brand A"), "b": dict(e("b", 2.1), productName="Brand B")}
        sw = g.product_switches(old, new)
        self.assertEqual([s[0] for s in sw], ["a", "b"])
        self.assertAlmostEqual(sw[0][5], 2.0)

    def test_same_product_is_not_a_switch(self):
        old = {"a": dict(e("a", 2.0), productName="Kroger A")}
        new = {"a": dict(e("a", 2.4), productName="kroger a ")}
        self.assertEqual(g.product_switches(old, new), [])


if __name__ == "__main__":
    unittest.main()
