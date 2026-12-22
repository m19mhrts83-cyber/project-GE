"""615 円動向報告係: 本線の前に足した検証（Q1 B）・失敗の #ops（Q2 A）・急変 ±3%（Q3 C）・予備取得の一部成功（Q4 A）。

架空の系列と一時フォルダだけ。ネット・Supabase・Slack・reports には触れない（送信は差し替えて数えるだけ）。
"""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_yen_rate_watch as w  # noqa: E402
import jarvis_yen_validate_615 as yv  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 22, 9, 0, tzinfo=JST)


def series(n=400, last_gap=1, px=150.0, last_px=None):
    out = []
    d = NOW.date() - timedelta(days=last_gap)
    while len(out) < n:
        if d.weekday() < 5:
            out.append({"trade_date": d.isoformat(), "close": px, "high": px + 0.3, "low": px - 0.3})
        d -= timedelta(days=1)
    out = list(reversed(out))
    if last_px is not None:
        out[-1] = {**out[-1], "close": last_px, "high": last_px, "low": last_px}
    return out


class Thresholds(unittest.TestCase):
    def test_decided_values(self):
        self.assertEqual(yv.MAX_LAG_DAYS, 5)  # Q2 A
        self.assertEqual(yv.SPIKE_PCT, 3.0)  # Q3 C

    def test_lag_5_ok_6_failed(self):
        self.assertEqual(yv.validate(series(last_gap=5), "yahoo", NOW)["verdict"], "ok")
        self.assertEqual(yv.validate(series(last_gap=6), "yahoo", NOW)["verdict"], "failed")

    def test_frankfurter_partial(self):
        self.assertEqual(yv.validate(series(), "frankfurter", NOW)["verdict"], "partial")


class Spike(unittest.TestCase):
    def test_below_threshold(self):
        self.assertIsNone(yv.detect_spike(series(last_px=154.4)))  # +2.93%

    def test_up_and_down(self):
        up = yv.detect_spike(series(last_px=154.5))  # +3.0%
        self.assertIsNotNone(up)
        self.assertFalse(up["repeat"])
        down = yv.detect_spike(series(last_px=145.0))
        self.assertLess(down["change_pct"], -3)

    def test_same_day_is_repeat(self):
        rows = series(last_px=160.0)
        sp = yv.detect_spike(rows, [rows[-1]["trade_date"]])
        self.assertTrue(sp["repeat"])

    def test_ops_text_is_short_and_no_trade_words(self):
        sp = yv.detect_spike(series(last_px=160.0))
        for t in (yv.ops_text_spike("615", "円動向報告", sp, "https://example.invalid/yen"),
                  yv.ops_text_validate_failed("615", "円動向報告", ["a", "b", "c", "d", "e"], "yahoo")):
            self.assertLessEqual(len(t.splitlines()), 5)
            for word in ("買い", "売り", "ロング", "ショート", "エントリー"):
                self.assertNotIn(word, t)

    def test_remember_keeps_last(self):
        days = [f"2026-01-{i:02d}" for i in range(1, 30)]
        kept = yv.remember_spike(days, "2026-12-22")
        self.assertEqual(kept[-1], "2026-12-22")
        self.assertEqual(len(kept), yv.SPIKE_KEEP)


class MainGate(unittest.TestCase):
    """本線 main(): 検証 failed なら書かずに #ops で止め、急変は1回だけ #ops。"""

    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        root = Path(t.name)
        self.posts = []
        self.quiet = []
        self.patches = [
            mock.patch.object(w, "STATE_PATH", root / "state.json"),
            mock.patch.object(w, "REPORTS_DIR", root / "reports"),
            mock.patch.object(w, "CHARTS_DIR", root / "reports" / "charts"),
            mock.patch.object(w, "REPO", root),
            mock.patch.object(w, "_now", lambda: NOW),
            mock.patch.object(w, "render_chart", lambda *a, **k: None),
            mock.patch.object(w, "push_dashboard", lambda **k: {"ok": True, "n": 0}),
            mock.patch.object(w, "_slack_post", lambda text, channel="report": self.posts.append((channel, text)) or 0),
            mock.patch.object(w.quiet_report, "record", lambda *a, **k: self.quiet.append(a)),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.root = root

    def run_main(self, rows, source="yahoo", argv=("--apply", "--push")):
        with mock.patch.object(w, "fetch_series", lambda: (rows, source)), \
                mock.patch.object(sys, "argv", ["x", *argv]), \
                mock.patch.object(w, "split_series", lambda r: (r[-31:], r)):
            return w.main()

    def test_failed_validation_stops_and_notifies_ops(self):
        rc = self.run_main(series(last_gap=10))
        self.assertEqual(rc, 1)
        self.assertEqual([c for c, _ in self.posts], ["ops"])
        self.assertIn("検証で止めた", self.posts[0][1])
        self.assertFalse((self.root / "reports").exists())
        self.assertFalse((self.root / "state.json").exists())

    def test_failed_validation_dry_run_sends_nothing(self):
        rc = self.run_main([], argv=("--dry-run", "--push"))
        self.assertEqual(rc, 1)
        self.assertEqual(self.posts, [])

    def test_ok_run_posts_nothing(self):
        self.assertEqual(self.run_main(series()), 0)
        self.assertEqual(self.posts, [])
        self.assertEqual(len(self.quiet), 1)

    def test_partial_is_recorded_not_notified(self):
        self.assertEqual(self.run_main(series(), source="frankfurter"), 0)
        self.assertEqual(self.posts, [])
        import json
        st = json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(st["last_verdict"], "partial")

    def test_spike_notified_once(self):
        rows = series(last_px=160.0)
        self.assertEqual(self.run_main(rows), 0)
        self.assertEqual([c for c, _ in self.posts], ["ops"])
        self.assertIn("急変", self.posts[0][1])
        self.assertEqual(self.run_main(rows), 0)  # 同じ取引日の急変は2回目に出さない
        self.assertEqual(len(self.posts), 1)

    def test_spike_dry_run_sends_nothing(self):
        self.assertEqual(self.run_main(series(last_px=160.0), argv=("--dry-run",)), 0)
        self.assertEqual(self.posts, [])


if __name__ == "__main__":
    unittest.main()
