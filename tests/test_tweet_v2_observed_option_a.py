"""Option A observed (scorecard reply) card: name | observed + forecast WTI | diverging bar on x 880-1552, text at least
44 CSS px, "WTI Observed · Forecast" key bottom left, gap labels outside the bar end unless they would leave the plot."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "operations" / "tweet_v2"))

D = "2026-12-15"
FC = {"MK": 14.8, "EP": 21.5, "HS": 25.2, "AK": 24.2}
OB = {"MK": 10.1, "EP": 16.2, "HS": 17.0, "AK": 8.1}


class ObservedOptionA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import pandas  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("pandas not installed")
        import cards
        cls.c = cards
        cls.t, cls.html, cls.alt = cards.reply_html(D, FC, OB)

    def row(self, html, park):
        m = re.search(rf'<div class="r[^"]*" data-park="{park}">(.*?)(?=<div class="r[^"]*" data-park=|<div class="rl")', html, re.S)
        self.assertIsNotNone(m, park)
        return m.group(1)

    def gap_label(self, html, park):
        return re.search(r'<text class="pgap" x="([\d.]+)"[^>]*text-anchor="(\w+)">([^<]*)<', self.row(html, park)).groups()

    # (a)
    def test_a_name_numbers_bar_order(self):
        for p in self.c.P:
            r = self.row(self.html, p)
            name_x = int(re.search(r'class="pname" style="[^"]*left:(\d+)px', r).group(1))
            nums_right = int(re.search(r'class="pnums[^"]*" style="[^"]*right:(\d+)px', r).group(1))
            plot_x = int(re.search(r'class="pplot"[^>]*left:(\d+)px', r).group(1))
            self.assertEqual(name_x, 48)
            self.assertLess(name_x, 1600 - nums_right)
            self.assertLess(1600 - nums_right, plot_x)
            self.assertEqual(plot_x, 880)
            self.assertRegex(r, rf'class="pobs"[^>]*>{OB[p]:.1f}<')
            self.assertRegex(r, rf'class="pfc"[^>]*>{FC[p]:.1f}<')

    # (b)
    def test_b_no_text_below_44px(self):
        body = self.html.split("<body>", 1)[1]
        head = self.html.split("<body>", 1)[0].split("@font-face")[-1]
        sizes = [int(x) for x in re.findall(r'font-size[:=]"?(\d+)', body + head)]
        self.assertTrue(sizes)
        self.assertGreaterEqual(min(sizes), 44, sizes)

    # (c)
    def test_c_key_and_no_note_or_normal(self):
        self.assertIn(">WTI Observed · Forecast<", self.html)
        self.assertNotIn("Bar = observed", self.html)
        self.assertNotIn(">Normal<", self.html)
        self.assertIn(">← quieter than forecast<", self.html)
        self.assertIn(">busier than forecast →<", self.html)

    # (d)
    def test_d_gap_label_placement(self):
        x, anc, lab = self.gap_label(self.html, "AK")
        self.assertEqual((anc, lab), ("start", "−16.1"))   # inside, toward zero
        self.assertGreater(float(x), 0)
        x, anc, lab = self.gap_label(self.html, "HS")
        self.assertEqual((anc, lab), ("end", "−8.2"))      # outside, away from zero
        for p in ("MK", "EP"):
            self.assertEqual(self.gap_label(self.html, p)[1], "end")
        _, html, _ = self.c.reply_html(D, {**FC, "MK": 10.0, "EP": 20.0}, {**OB, "MK": 29.0, "EP": 22.5})
        x, anc, lab = self.gap_label(html, "MK")
        self.assertEqual((anc, lab), ("end", "+19.0"))     # inside on the right
        self.assertLessEqual(float(x), 672)
        self.assertEqual(self.gap_label(html, "EP")[1:], ("start", "+2.5"))

    # (e)
    def test_e_closed_row(self):
        fc = {**FC, "EP": None}; ob = {**OB, "EP": None}
        _, html, alt = self.c.reply_html(D, fc, ob, {"EP": "closed"})
        r = self.row(html, "EP")
        self.assertIn('<div class="r closed" data-park="EP">', html)
        self.assertIn(">Closed<", r)
        for c in ("pbar", "pgap", "pobs", "pfc", "<svg"):
            self.assertNotIn(c, r)
        self.assertEqual(html.count(">Closed<"), 1)
        self.assertIn("EPCOT closed", alt)
        self.assertEqual(html.count('class="pbar"'), 3)

    # (f)
    def test_f_forecast_card_unchanged(self):
        S = {p: [10.0, 20.0] for p in self.c.P}
        _, html, _ = self.c.forecast_html(D, {"MK": 15.0, "EP": 5.0, "HS": 25.0, "AK": 15.0}, S)
        self.assertIn(".brand{position:absolute;top:60px;right:96px;font-size:28px;color:#9FB0C6}", html)
        self.assertNotIn(".lab{", html)
        self.assertRegex(html, r'<div class="h" style="[^"]*top:84px;font-size:68px;[^"]*font-weight:700;')
        self.assertIn(">shaded box = park's normal range<", html)
        self.assertEqual(html.count('class="pplot" width="752"'), 4)

    # (g)
    def test_g_headline_64px(self):
        self.assertEqual(self.t, "Every park came in low. Animal Kingdom by 16.1")
        self.assertRegex(self.html, r'<div class="h" style="[^"]*top:86px;font-size:64px;[^"]*font-weight:700;[^"]*">Every park came in low')
        self.assertRegex(self.html, r'<div class="k" style="[^"]*font-size:44px;[^"]*">Observed · Tuesday, Dec 15<')

    # (h)
    def test_h_animation(self):
        js = (ROOT / "operations" / "tweet_v2" / "anim_reply.js").read_text()
        self.assertNotRegex(js, r"\b280\b")
        self.assertIn(":not(.closed)", js)
        self.assertIn("location.hash", js)
        for cls in (".pobs", ".pfc", ".pbar", ".pgap", ".zero", ".scale", ".key", ".sub", ".rl"):
            self.assertIn(cls, js)
            self.assertIn(f'class="{cls[1:]}', self.html)

    def test_alt_text(self):
        self.assertIn("Each park shows its observed WTI in large type with its forecast beside it, and a diverging bar of "
                      "observed minus forecast on a −20 to +20 scale", self.alt)
        self.assertTrue(self.alt.endswith("Hollywood Studios observed 17.0, forecast 25.2, gap −8.2; "
                                          "Animal Kingdom observed 8.1, forecast 24.2, gap −16.1."), self.alt)
        self.assertLessEqual(len(self.c.check_alt(self.alt)), self.c.ALT_MAX)

    def test_scale_and_gap_limit(self):
        ticks = re.findall(r'<div class="scale" style="[^"]*left:([\d.]+)px[^"]*">([^<]*)<', self.html)
        self.assertEqual([t for _, t in ticks], ["−20", "−10", "0", "+10", "+20"])
        self.assertEqual([float(x) for x, _ in ticks], [880.0, 1048.0, 1216.0, 1384.0, 1512.0])
        with self.assertRaises(SystemExit):
            self.c.reply_html(D, FC, {**OB, "AK": 2.0})


if __name__ == "__main__":
    unittest.main()
