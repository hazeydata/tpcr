"""TPCR-JAN-03: a card that can't be built posts the same text without the card, and every skip alerts
to the local alert file (Discord delivery fails on the Mini)."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_tweet_v2 import D, ROOT, Base, content, tweet_v2, wot, wpt  # noqa: E402

import requests  # noqa: E402

REAL = Path(os.environ.get("TPCR_JAN03_MINI_COPY", Path(__file__).resolve().parent / "fixtures" / "jan03"))
R_META = {"date": D, "headline": "Every park came in low. Animal Kingdom by 20.7",
          "parks": {"Magic Kingdom": {"ob": 15.0, "fc": 21.5, "gap": -6.5}, "EPCOT": {"ob": 17.6, "fc": 24.4, "gap": -6.8},
                    "Hollywood Studios": {"ob": 16.2, "fc": 31.9, "gap": -15.7},
                    "Animal Kingdom": {"ob": 10.0, "fc": 30.7, "gap": -20.7}},
          "graded": ["Magic Kingdom", "EPCOT", "Hollywood Studios", "Animal Kingdom"]}
F_META = {"date": D, "headline": "Animal Kingdom busy",
          "labels": {"Magic Kingdom": "Normal", "EPCOT": "Normal", "Hollywood Studios": "Normal",
                     "Animal Kingdom": "Busier than normal"}}


def refusing_build(meta_name, meta):
    def build(d, out, *a, **k):
        if meta is not None:
            (Path(out) / meta_name.format(d=d)).write_text(json.dumps(meta))
        raise RuntimeError("build_day.sh failed rc=1: REFUSING TO BUILD: gap exceeds the fixed \u00b120 scale")
    return build


class Jan03(Base):
    def setUp(self):
        super().setUp()
        (self.tmp / "tweet_formats.json").write_text(json.dumps({"1850000000000000001": {"format": "new", "kind": "predicted", "reference_date": D}}))

    def alerts(self):
        p = self.tmp / "tweet_alerts.log"
        return p.read_text() if p.exists() else ""

    def live(self, mod, post, build):
        env = {k: "x" for k in ("TWITTER_CONSUMER_KEY", "TWITTER_CONSUMER_SECRET", "TWITTER_ACCESS_TOKEN", "TWITTER_ACCESS_TOKEN_SECRET")}
        env["TPCR_TWEET_DRY_RUN"] = "0"
        import tweet_format
        pc = mock.patch.object(tweet_format, "FIRST_NEW_RUN", tweet_v2.now()); pc.start(); self.addCleanup(pc.stop)
        with mock.patch.object(mod, "load_env"), mock.patch.object(mod, "enforce"), \
             mock.patch.dict("os.environ", env), mock.patch.object(requests, "post", post), \
             mock.patch.object(tweet_v2, "build", build), mock.patch.object(mod, "fetch_history", return_value="h", create=True), \
             mock.patch.object(tweet_v2, "fetch_history", return_value="h"):
            try:
                return self.run_main(mod, ["--date", D, "--content-dir", str(self.cdir), "--history", "h",
                                           "--state-file", str(self.state), "--out", str(self.tmp / "out")])
            except SystemExit as e:
                return e.code, "", ""

    def tweet_ok(self, calls):
        def post(url, **kw):
            calls.append((url, kw.get("json")))
            if url == wot.TWITTER_UPLOAD_API:
                raise AssertionError("uploaded media for a text-only post")
            r = mock.Mock(status_code=201)
            r.json.return_value = {"data": {"id": "1900000000000000001"}}
            return r
        return post

    def test_observed_card_refusal_posts_text_only_reply(self):
        calls = []
        rc, out, _ = self.live(wot, self.tweet_ok(calls), refusing_build("R-{d}.meta.json", R_META))
        tweets = [c for c in calls if c[0] == wot.TWITTER_API]
        self.assertEqual(len(tweets), 1, out)
        body = tweets[0][1]
        self.assertNotIn("media", body)
        self.assertEqual(body["reply"]["in_reply_to_tweet_id"], "1850000000000000001")
        self.assertIn("WDW Crowds OBSERVED", body["text"])
        self.assertIn("Animal Kingdom: 10.0 (forecast 30.7)", body["text"])
        self.assertIn("TEXT_ONLY kind=observed", out)
        self.assertIn("posted text-only reply", self.alerts())
        saved = json.loads(self.state.read_text())["observed"][D]
        self.assertEqual(saved["tweet_id"], "1900000000000000001")

    def test_predicted_card_failure_posts_text_only(self):
        calls = []
        self.state.write_text("{}")
        rc, out, _ = self.live(wpt, self.tweet_ok(calls), refusing_build("F-{d}.meta.json", F_META))
        tweets = [c for c in calls if c[0] == wpt.TWITTER_API]
        self.assertEqual(len(tweets), 1, out)
        self.assertNotIn("media", tweets[0][1])
        self.assertNotIn("reply", tweets[0][1])
        self.assertIn("WDW Crowd FORECAST", tweets[0][1]["text"])
        self.assertIn("TEXT_ONLY kind=predicted", out)
        self.assertEqual(json.loads(self.state.read_text())["predicted"][D]["tweet_id"], "1900000000000000001")

    def test_card_failure_without_meta_skips_and_alerts(self):
        post = mock.Mock(side_effect=AssertionError("posted without text"))
        rc, out, _ = self.live(wot, post, refusing_build("R-{d}.meta.json", None))
        post.assert_not_called()
        self.assertIn("skipped", self.alerts())
        self.assertIn("ALERT:", out)

    def test_observed_dry_run_card_refusal_would_post_text(self):
        out_dir = self.tmp / "dry"
        with mock.patch.object(tweet_v2, "build", refusing_build("R-{d}.meta.json", R_META)), \
             mock.patch.object(tweet_v2, "fetch_history", return_value="h"):
            rc, out, _ = self.run_main(wot, ["--dry-run", "--date", D, "--content-dir", str(self.cdir), "--history", "h",
                                             "--state-file", str(self.state), "--out", str(out_dir)])
        m = json.loads((out_dir / "dry_run.json").read_text())
        self.assertEqual(rc, 0)
        self.assertTrue(m["would_post"])
        self.assertTrue(m["text_only"])
        self.assertIsNone(m["media"])
        self.assertIn("DRY RUN alert (not sent)", out)
        self.assertFalse((self.tmp / "tweet_alerts.log").exists())

    def test_first_skipped_no_data_alerts_to_file(self):
        for f in self.cdir.iterdir():
            f.unlink()
        post = mock.Mock(side_effect=AssertionError("posted on a no-data day"))
        for mod in (wot, wpt):
            rc, out, _ = self.live(mod, post, self.fake_build)
            self.assertEqual(rc, 0)
            self.assertIn("skipped_no_data", out)
        lines = self.alerts().splitlines()
        self.assertEqual(len(lines), 2, lines)
        self.assertIn("observed tweet skipped_no_data", lines[0])
        self.assertIn("predicted tweet skipped_no_data", lines[1])

    def test_dry_run_skip_prints_alert_and_writes_no_file(self):
        for f in self.cdir.iterdir():
            f.unlink()
        rc, out, _ = self.run_main(wot, ["--dry-run", "--date", D, "--content-dir", str(self.cdir), "--history", "h",
                                         "--state-file", str(self.state)])
        self.assertIn("DRY RUN alert (not sent): WTI observed tweet skipped_no_data", out)
        self.assertFalse((self.tmp / "tweet_alerts.log").exists())

    @unittest.skipUnless((REAL / "observed_2026-12-24.json").exists(), "Dec 24 fixture not present")
    def test_cards_writes_reply_meta_before_the_20_point_refusal(self):
        out = self.tmp / "cards"
        r = subprocess.run([sys.executable, str(ROOT / "operations" / "tweet_v2" / "cards.py"), "2026-12-24", str(out),
                            "--history", str(REAL / "wti.parquet"), "--predicted", str(REAL / "predicted_2026-12-24.json"),
                            "--observed", str(REAL / "observed_2026-12-24.json")], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("exceeds the fixed", r.stderr + r.stdout)
        meta = json.loads((out / "R-2026-12-24.meta.json").read_text())
        self.assertEqual(meta["parks"]["Animal Kingdom"]["gap"], -20.7)


if __name__ == "__main__":
    unittest.main()
