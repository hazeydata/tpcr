"""TPCR-TWEET-RESTYLE-CUTOVER: dry-render every approved tpcr-meta#12 sample and compare against it.

Samples (tpcr-meta PR #12 @ 003735e, cycles/2026-10-24-forecast-tweet-theme/weather5/), copied verbatim into
tests/fixtures/tweet_v2_samples/expected/: forecast cards Sep 2-6 (html/2026-09-0N.html, alt-text.md) and
scorecard replies, design C, Sep 2-6 (reply/html/C-2026-09-0N.html, reply/alt-text.md). Inputs are the same real
data: wti_forecast_vs_actual_last14.csv rows for Sep 2-6 and the WDW historical rows of wti.parquet.

Forecast cards and replies now follow the Option A layouts (Fred, Dec 16 2026), so the #12 samples are used only as
the data reference: forecast kicker date, headline, each park's WTI value and qualifier (after the Oct 26 edits: no
"Today ·" in the kicker, no "today" in the headline); reply kicker, headline (after Fred's Oct 28 on-target ruling,
OCT28 below), each park's observed, forecast and gap, and the alt text's per-park values. Dry render = cards.py only: no
Chrome, no network, nothing posted."""
import re
import subprocess
import sys
import tempfile
import shutil
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FX = ROOT / "tests" / "fixtures" / "tweet_v2_samples"
EXP = FX / "expected"
CARDS = ROOT / "operations" / "tweet_v2" / "cards.py"
DATES = ["2026-09-02", "2026-09-03", "2026-09-04", "2026-09-05", "2026-09-06"]
HEADLINES = {  # the locked #12 reply headlines (THREAD-SUMMARY.md)
    "2026-09-02": "Every park came in low. Animal Kingdom by 12.2",
    "2026-09-03": "Animal Kingdom came in 16.3 below forecast",
    "2026-09-04": "Animal Kingdom 6.5 low. Two parks on target",
    "2026-09-05": "Three parks on target. Animal Kingdom 6.7 low",
    "2026-09-06": "All four parks within 2 of forecast",
}
# Fred, Oct 28 2026 2:57 PM ET: the card's on-target rule is the reply text's A (3.0, was 2.0). The only change to the
# #12 replies is the headline on the three days where a miss of 2.1-3.0 (or the "within" number) now reads differently.
OCT28 = {
    "2026-09-02": "Every park came in low. Animal Kingdom by 12.2",
    "2026-09-03": "Animal Kingdom 16.3 low. Two parks on target",
    "2026-09-04": "Three parks on target. Animal Kingdom 6.5 low",
    "2026-09-05": "Three parks on target. Animal Kingdom 6.7 low",
    "2026-09-06": "All four parks within 3 of forecast",
}


def oct28(s, d):
    """Apply Fred's Oct 28 on-target ruling to a #12 reply sample (html or alt text): its headline only."""
    assert HEADLINES[d] in s
    return s.replace(HEADLINES[d], OCT28[d])


def oct26(s):
    """Apply Fred's Oct 26 edits to a pre-Oct-26 #12 forecast sample (html or alt text)."""
    s = s.replace("Today · ", "")
    s = re.sub(r"\b(busy|quiet|normal) today\b", r"\1", s)
    return s.replace("normal range, 10–35", "shared scale, 10–35")


# TPCR-CARD-FONTS-001: cards.py embeds the bundled fonts (a <style> of data-URI @font-face rules) and adds generic
# fallbacks, with a UTF-8 charset in front (Chrome stops sniffing the encoding after that much base64). The #12 samples
# predate all three; this is the one place they are taken back out before comparing.
FONT_STYLE = re.compile(r'<meta charset="utf-8"><style>(?:@font-face\{[^}]*\})+</style>')
FONT_FALLBACKS = [("font-family:'Space Grotesk',sans-serif", "font-family:'Space Grotesk'"),
                  (".m{font-family:'Geist Mono',monospace}", ".m{font-family:'Geist Mono'}"),
                  ('font-family="\'Geist Mono\', monospace"', 'font-family="Geist Mono"')]


def strip_fonts(html):
    """Generated card HTML minus the injected charset + @font-face <style> and the generic font fallbacks (fonts.py)."""
    html, n = FONT_STYLE.subn("", html)
    assert n == 1, f"expected one charset + @font-face <style>, found {n}"
    for new, old in FONT_FALLBACKS:
        html = html.replace(new, old)
    return html


def alt_sections(md, prefix=""):
    out, key = {}, None
    for line in md.read_text().splitlines():
        if line.startswith("## "):
            key = line[3:].strip()
        elif key and line.strip():
            out[key] = line.strip()
    return {k[len(prefix):]: v for k, v in out.items() if k.startswith(prefix)}


def have_deps():
    try:
        import pandas, pyarrow  # noqa: F401
        return True
    except ImportError:
        return False


@unittest.skipUnless(have_deps(), "pandas/pyarrow not installed (run with the TPCR venv)")
class Samples12(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix="tweetv2-samples-"))
        for d in DATES:
            r = subprocess.run([sys.executable, str(CARDS), d, str(cls.out), "--csv", str(FX / "forecast_vs_actual_2026-09-02_06.csv"),
                                "--history", str(FX / "history_wdw4_2022-01-01_2026-09-05.parquet"),
                                "--closures", str(ROOT / "data" / "closures.csv")],
                               capture_output=True, text=True, timeout=120, cwd=ROOT)
            assert r.returncode == 0, r.stderr
        cls.falt = alt_sections(EXP / "forecast-alt-text.md")
        cls.ralt = alt_sections(EXP / "reply-alt-text.md", "C-")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, True)

    def got(self, name):
        return (self.out / name).read_text()


PARKS = ["Magic Kingdom", "EPCOT", "Hollywood Studios", "Animal Kingdom"]
QUALS = ("Quieter than normal", "Busier than normal")


def sample_forecast_data(html):
    """Expected DATA from a #12 forecast sample, after the Oct 26 edits: kicker, headline, {park: (value, qualifier|None)}."""
    html = oct26(html)
    kicker = re.search(r'class="k">([^<]*)<', html).group(1)
    headline = re.search(r'class="h">([^<]*)<', html).group(1)
    parks = {}
    for p in PARKS:
        m = re.search(re.escape(p) + r'</div><div><span class="m"[^>]*>([\d.]+)</span></div><div[^>]*>([^<]*)</div>', html)
        assert m, p
        parks[p] = (m.group(1), m.group(2) if m.group(2) in QUALS else None)
    return kicker, headline, parks


def card_rows(html):
    """Option A card: {park: (value, qualifier|None)} from the positioned rows."""
    out = {}
    for chunk in html.split('<div class="r" data-park=')[1:]:
        name = re.search(r'class="pname"[^>]*>([^<]*)<', chunk).group(1)
        val = re.search(r'class="pval"[^>]*>([^<]*)<', chunk).group(1)
        q = re.search(r'class="pqual"[^>]*>([^<]*)<', chunk)
        out[name] = (val, q.group(1) if q else None)
    return out


def _forecast(d):
    def t(self):
        html = strip_fonts(self.got(f"F-{d}.html"))
        alt = self.got(f"F-{d}.alt.txt").strip()
        kicker, headline, parks = sample_forecast_data((EXP / f"F-{d}.html").read_text())
        self.assertEqual(re.search(r'class="k"[^>]*>([^<]*)<', html).group(1), kicker)
        self.assertEqual(re.search(r'class="h"[^>]*>([^<]*)<', html).group(1), headline)
        for p in PARKS:
            self.assertIn(p, html)
        self.assertEqual(card_rows(html), parks)  # same forecast WTI per park, qualifiers exactly where #12 had them
        self.assertNotIn(">Normal<", html)
        for q in QUALS:
            self.assertEqual(html.count(f">{q}<"), sum(1 for v in parks.values() if v[1] == q), q)
        self.assertIn("shaded box = park's normal range", html)
        self.assertNotIn("oday", html)
        # alt text
        self.assertNotIn(", Normal", alt)
        self.assertNotIn("today", alt.lower())
        for p, (val, q) in parks.items():
            self.assertIn(f"{p} {val}", alt)
            if q:
                self.assertIn(f"{p} {val}, {q}", alt)
        for q in QUALS:
            self.assertEqual(alt.count(q), sum(1 for v in parks.values() if v[1] == q), q)
        import importlib.util
        spec = importlib.util.spec_from_file_location("tweet_cards_mod", CARDS)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        if hasattr(mod, "ALT_MAX"):
            self.assertLessEqual(len(alt), mod.ALT_MAX)
    return t


def sample_reply_data(html):
    """Expected DATA from a #12 reply sample: kicker, {park: (observed, forecast, gap label)}."""
    kicker = re.search(r'class="k">([^<]*)<', html).group(1)
    parks = {}
    for p in PARKS:
        m = re.search(re.escape(p) + r'</div><svg.*?<text[^>]*>([^<]*)</text></svg><div[^>]*><span[^>]*>([\d.]+)</span><span[^>]*>([\d.]+)</span>', html)
        assert m, p
        parks[p] = (m.group(2), m.group(3), m.group(1))
    return kicker, parks


def reply_rows(html):
    """Option A observed card: {park: (observed, forecast, gap label)} from the positioned rows."""
    out = {}
    for chunk in html.split('<div class="r" data-park=')[1:]:
        g = lambda c: re.search(rf'class="{c}"[^>]*>([^<]*)<', chunk).group(1)
        out[g("pname")] = (g("pobs"), g("pfc"), g("pgap"))
    return out


def _reply(d):
    # The observed card follows the Option A layout (Fred, Dec 16 2026), so the #12 reply samples are the data
    # reference: kicker, headline (after Oct 28), each park's observed, forecast and gap, and the alt text's values.
    def t(self):
        html = self.got(f"R-{d}.html")
        kicker, parks = sample_reply_data((EXP / f"R-{d}.html").read_text())
        self.assertEqual(re.search(r'class="k"[^>]*>([^<]*)<', html).group(1), kicker)
        self.assertEqual(re.search(r'class="h"[^>]*>([^<]*)<', html).group(1), OCT28[d])
        self.assertEqual(reply_rows(html), parks)
        self.assertNotIn("WTI Observed · Forecast", html)
        self.assertNotIn("Bar = observed", html)
        alt, exp = self.got(f"R-{d}.alt.txt").strip(), oct28(self.ralt[d], d)
        self.assertEqual(alt.split(" Each park shows")[0], exp.split(" In the middle,")[0])
        self.assertEqual(alt.split("labelled with the gap. ")[1], exp.split("beside it. ")[1])
    return t


def _embeds_fonts(self):
    for name in (f"F-{DATES[0]}.html", f"R-{DATES[0]}.html"):
        h = self.got(name)
        self.assertEqual(len(FONT_STYLE.findall(h)), 1, name)
        for fam in ("Space Grotesk", "Geist Mono"):
            self.assertIn(f"@font-face{{font-family:'{fam}';src:url(data:font/ttf;base64,", h)


Samples12.test_cards_embed_bundled_fonts = _embeds_fonts

for _d in DATES:
    setattr(Samples12, f"test_forecast_{_d.replace('-', '_')}_matches_12", _forecast(_d))
    setattr(Samples12, f"test_reply_C_{_d.replace('-', '_')}_matches_12", _reply(_d))


class Oct26Edits(unittest.TestCase):
    def test_only_the_three_approved_edits_are_applied(self):
        s = (EXP / "F-2026-09-05.html").read_text()
        self.assertIn("Today · ", s); self.assertIn("busy today", s); self.assertIn("normal range, 10–35", s)
        self.assertLess(len(s) - len(oct26(s)), 20)


if __name__ == "__main__":
    unittest.main()
