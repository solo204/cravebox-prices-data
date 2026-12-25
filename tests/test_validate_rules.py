"""Run with:  python -m unittest discover -s tests   (from the repo root)."""
import copy
import json
import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
import validate_rules as v  # noqa: E402

RULES = v.load(os.path.join(ROOT, "price_rules.json"))
PRICES = v.load(os.path.join(ROOT, "prices_us.json"))


def broken(fn):
    r = copy.deepcopy(RULES)
    fn(r)
    return v.validate(r, PRICES)


class RealFilesTests(unittest.TestCase):
    def test_pushed_file_is_valid(self):
        self.assertEqual(v.validate(RULES, PRICES), [])


class MutationTests(unittest.TestCase):
    def test_wrong_schema(self):
        self.assertTrue(broken(lambda r: r.update(schema=2)))

    def test_missing_section(self):
        self.assertTrue(broken(lambda r: r.pop("each_units")))

    def test_empty_synonyms(self):
        self.assertTrue(broken(lambda r: r.update(synonyms={})))

    def test_fillet_weights_optional_but_checked(self):
        self.assertEqual(broken(lambda r: r.pop("fillet_lb_per_each", None)), [])
        self.assertTrue(broken(lambda r: r.update(fillet_lb_per_each={"cod": 0})))
        self.assertTrue(broken(lambda r: r.update(fillet_lb_per_each={})))

    def test_zero_and_negative_numbers(self):
        self.assertTrue(broken(lambda r: r["weight_units_to_g"].update(g=0)))
        self.assertTrue(broken(lambda r: r["cups_per_container"].update(can=-1)))

    def test_pack_size_must_be_whole(self):
        self.assertTrue(broken(lambda r: r["units_per_package"].update({"fish cake": 4.5})))

    def test_missing_core_units(self):
        self.assertTrue(broken(lambda r: r["volume_units_to_cups"].pop("cup")))

    def test_duplicate_set_entry(self):
        self.assertTrue(broken(lambda r: r["form_words"].append(r["form_words"][0])))

    def test_density_shape(self):
        self.assertTrue(broken(lambda r: r["density_by_keyword"].append(["flour"])))

    def test_bad_constant(self):
        self.assertTrue(broken(lambda r: r["constants"].update(max_line_cost_usd=0)))

    def test_bad_min_app_version(self):
        self.assertTrue(broken(lambda r: r.update(min_app_version="newest")))

    def test_synonym_key_must_be_lower_case(self):
        self.assertTrue(broken(lambda r: r["synonyms"].update({"Fish Cake": "fish cake"})))

    def test_new_unresolved_synonym_target_fails(self):
        errs = broken(lambda r: r["synonyms"].update({"zzz sauce": "zzz sauce target"}))
        self.assertTrue(any("no matching price" in e for e in errs))

    def test_duplicate_json_key_rejected(self):
        p = os.path.join(os.path.dirname(__file__), "_dupe_rules.json")
        try:
            with open(p, "w") as f:
                f.write('{"a": 1, "a": 2}')
            with self.assertRaises(ValueError):
                v.load(p)
        finally:
            os.remove(p)


if __name__ == "__main__":
    unittest.main()
