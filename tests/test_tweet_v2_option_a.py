"""Option A forecast: standalone "Normal" is dropped from the card and from the forecast tweet text;
"Quieter than normal" / "Busier than normal" / "Closed" are kept."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "operations" / "tweet_v2"))

import tweet_copy as tc  # noqa: E402

D = "2026-10-28"
PARKS = ("MK", "EP", "HS", "AK")
S = {p: [10.0, 20.0] for p in PARKS}

class OptionA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import pandas  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("pandas not installed")
        import cards
        cls.c = cards

    def line2(self, fc, status=None):
        return tc.forecast_text(self.c.meta(D, fc, S, status, "x")).split("\n")[1]

    def row(self, html, park):
        m = re.search(rf'<div class="r[^"]*" data-park="{park}">(.*?)(?=<div class="r[^"]*" data-park=|<div class="scale")', html, re.S)
        self.assertIsNotNone(m, park)
        return m.group(1)

    # (a)
    def test_a_normal_sentences_dropped(self):
        for fc in ({"MK": 15.0, "EP": 15.0, "HS": 15.0, "AK": 25.0},
                   {"MK": 25.0, "EP": 5.0, "HS": 25.0, "AK": 15.0},
                   {"MK": 15.0, "EP": 5.0, "HS": 15.0, "AK": 15.0}):
            l2 = self.line2(fc)
            self.assertNotIn("Other parks normal", l2)
            self.assertNotRegex(l2, r"(?<!than) normal\.")
            self.assertTrue(l2.endswith("than normal."), l2)
        l2 = self.line2({"MK": 15.0, "EP": 15.0, "HS": None, "AK": 15.0}, {"HS": "closed"})
        self.assertNotIn("normal", l2)

    # (b)
    def test_b_quieter_kept(self):
        self.assertEqual(self.line2({"MK": 15.0, "EP": 5.0, "HS": 15.0, "AK": 15.0}), "EPCOT quieter than normal.")

    # (c)
    def test_c_busier_and_closed_kept(self):
        self.assertEqual(self.line2({"MK": 15.0, "EP": 15.0, "HS": 15.0, "AK": 25.0}), "Animal Kingdom busier than normal.")
        self.assertEqual(self.line2({"MK": 15.0, "EP": 15.0, "HS": None, "AK": 15.0}, {"HS": "closed"}),
                         "Hollywood Studios closed.")
        self.assertEqual(self.line2({"MK": 25.0, "EP": 5.0, "HS": None, "AK": 15.0}, {"HS": "closed"}),
                         "Magic Kingdom busier than normal. EPCOT quieter than normal. Hollywood Studios closed.")

    # (d)
    def test_d_all_normal_headline_kept(self):
        self.assertEqual(self.line2({p: 15.0 for p in PARKS}), "All four parks normal.")

    def test_summary_matches_label_exactly(self):
        # only the exact label "Normal" is a standalone normal; "... than normal" labels are never confused with it
        self.assertEqual(tc.forecast_summary({"MK": "Normal", "EP": "Quieter than normal", "HS": "Normal", "AK": "Normal"}),
                         "EP quieter than normal.")
        self.assertEqual(tc.forecast_summary({p: "Normal" for p in PARKS}), "All four parks normal.")

    # (e)
    def test_e_card_html(self):
        fc = {"MK": 15.0, "EP": 5.0, "HS": 25.0, "AK": 15.0}
        _, html, _ = self.c.forecast_html(D, fc, S)
        self.assertNotIn(">Normal<", html)
        for p in ("MK", "AK"):
            self.assertNotIn("pqual", self.row(html, p))
        self.assertIn(">Quieter than normal<", self.row(html, "EP"))
        self.assertIn('class="pqual"', self.row(html, "EP"))
        self.assertIn(">Busier than normal<", self.row(html, "HS"))
        self.assertIn('class="pqual"', self.row(html, "HS"))
        _, html, _ = self.c.forecast_html(D, {p: 15.0 for p in PARKS}, S)
        self.assertNotIn("pqual", html)
        self.assertNotIn(">Normal<", html)

    # (f)
    def test_f_alt_text(self):
        fc = {"MK": 15.0, "EP": 5.0, "HS": 25.0, "AK": 15.0}
        _, _, alt = self.c.forecast_html(D, fc, S)
        self.assertNotIn(", Normal", alt)
        self.assertIn("EPCOT 5.0, Quieter than normal", alt)
        self.assertIn("Hollywood Studios 25.0, Busier than normal", alt)
        _, _, alt = self.c.forecast_html(D, {p: 15.0 for p in PARKS}, S)
        self.assertNotIn(", Normal", alt)


if __name__ == "__main__":
    unittest.main()
