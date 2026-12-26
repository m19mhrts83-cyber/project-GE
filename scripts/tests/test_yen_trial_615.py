"""615 円動向報告係（試運転）: 架空の系列と一時フォルダだけ。ネット・Supabase・Slack・reports には触れない。"""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_yen_trial_615 as m  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=JST)


def series(n=400, last_gap=1, px=150.0):
    out = []
    d = NOW.date() - timedelta(days=last_gap)
    while len(out) < n:
        if d.weekday() < 5:
            out.append({"trade_date": d.isoformat(), "close": px, "high": px + 0.3, "low": px - 0.3})
        d -= timedelta(days=1)
    return list(reversed(out))


class Base(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.state = Path(t.name)

    def run_it(self, fetch, env=None):
        return m.run_trial(self.state, NOW, env or {}, fetch=fetch)


class Validate(unittest.TestCase):
    def test_zero_rows_is_failed(self):
        self.assertEqual(m.step_validate([], "yahoo", NOW)["verdict"], "failed")

    def test_stale_is_failed(self):
        v = m.step_validate(series(last_gap=10), "yahoo", NOW)
        self.assertEqual(v["verdict"], "failed")
        self.assertTrue(any("古い" in p for p in v["problems"]))

    def test_out_of_range_is_failed(self):
        self.assertEqual(m.step_validate(series(px=1.5), "yahoo", NOW)["verdict"], "failed")

    def test_short_series_is_failed(self):
        self.assertEqual(m.step_validate(series(n=5), "yahoo", NOW)["verdict"], "failed")

    def test_fallback_source_is_partial(self):
        self.assertEqual(m.step_validate(series(), "frankfurter", NOW)["verdict"], "partial")

    def test_ok(self):
        self.assertEqual(m.step_validate(series(), "yahoo", NOW)["verdict"], "ok")

    def test_big_drop_in_rows_is_failed(self):
        self.assertEqual(m.step_validate(series(n=100), "yahoo", NOW, prev_rows=300)["verdict"], "failed")


class Trial(Base):
    def test_ok_run(self):
        r = self.run_it(lambda: (series(), "yahoo"))
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["summary"]["failures"], [])
        states = {s["step"]: s["state"] for s in r["steps"]}
        for n in ("n07", "n08", "n09", "n10", "n13"):
            self.assertEqual(states[n], "not_run")

    def test_fetch_error_is_failed_not_zero(self):
        def boom():
            raise RuntimeError("down")
        r = self.run_it(boom)
        self.assertEqual(r["status"], "failed")
        self.assertTrue(r["summary"]["would_notify_ops"])
        self.assertEqual(next(s for s in r["steps"] if s["step"] == "n06")["state"], "skipped")

    def test_empty_fetch_is_failed(self):
        self.assertEqual(self.run_it(lambda: ([], "yahoo"))["status"], "failed")

    def test_fallback_is_partial(self):
        self.assertEqual(self.run_it(lambda: (series(), "frankfurter"))["status"], "partial")

    def test_disabled_switch(self):
        called = []
        r = self.run_it(lambda: called.append(1) or (series(), "yahoo"), env={"JARVIS_YEN_TRIAL_615_DISABLE": "1"})
        self.assertEqual(r["status"], "skipped_disabled")
        self.assertEqual(called, [])

    def test_no_trade_words(self):
        r = self.run_it(lambda: (series(), "yahoo"))
        text = json.dumps(r, ensure_ascii=False)
        for w in ("買い", "ロング", "ショート"):
            self.assertNotIn(w, text)

    def test_save_and_latest(self):
        r = self.run_it(lambda: (series(), "yahoo"))
        p = m.save_run(r, self.state)
        self.assertTrue(p.is_file())
        self.assertTrue((self.state / "latest.json").is_file())
        self.assertEqual(len((self.state / "daily_log.jsonl").read_text().splitlines()), 1)

    def test_sample_does_not_overwrite_latest(self):
        r = m.run_trial(self.state, NOW, {}, sample=True)
        self.assertEqual(r["status"], "ok")
        m.save_run(r, self.state)
        self.assertFalse((self.state / "latest.json").exists())

    def test_no_writes_outside_state(self):
        before = set(m.REPO.glob("docs/**/615_円動向報告係/reports/*"))
        self.run_it(lambda: (series(), "yahoo"))
        self.assertEqual(before, set(m.REPO.glob("docs/**/615_円動向報告係/reports/*")))


    def test_spike_would_notify_once(self):
        rows = series()
        rows[-1] = {**rows[-1], "close": 160.0, "high": 160.0, "low": 160.0}
        r = self.run_it(lambda: (rows, "yahoo"))
        self.assertTrue(r["summary"]["would_notify_ops"])
        self.assertFalse(r["summary"]["spike"]["repeat"])
        m.save_run(r, self.state)
        r2 = self.run_it(lambda: (rows, "yahoo"))
        self.assertTrue(r2["summary"]["spike"]["repeat"])
        self.assertFalse(r2["summary"]["would_notify_ops"])

    def test_partial_does_not_notify(self):
        r = self.run_it(lambda: (series(), "frankfurter"))
        self.assertFalse(r["summary"]["would_notify_ops"])

    def test_validate_failed_would_notify(self):
        r = self.run_it(lambda: (series(last_gap=10), "yahoo"))
        self.assertEqual(r["status"], "failed")
        self.assertTrue(r["summary"]["would_notify_ops"])


if __name__ == "__main__":
    unittest.main()
