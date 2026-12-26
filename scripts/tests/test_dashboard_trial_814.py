"""814 Jarvisダッシュボード更新係（試運転）: 一時フォルダと架空の値だけ。Supabase・Slack・本物のログには触れない。"""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_dashboard_trial_814 as m  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 22, 14, 0, tzinfo=JST)
GOOD = '{"triage": 3, "watch": 1}\n# push: ok\n# end exit=0\n'


def day(n):
    return (NOW - timedelta(days=n)).strftime("%Y%m%d")


class Base(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        self.logs = self.dir / "logs"
        self.logs.mkdir()
        self.state = self.dir / "state"
        self.state.mkdir()

    def write_log(self, n, text=GOOD, hhmmss="123005"):
        (self.logs / f"push_{day(n)}_{hhmmss}.log").write_text(text, encoding="utf-8")

    def meta(self, hours=3, **over):
        iso = (NOW - timedelta(hours=hours)).isoformat()
        d = {s["key"]: iso for s in m.SCREENS}
        d.update(over)
        return d


class PushLogs(Base):
    def test_all_days_ok(self):
        for n in range(3):
            self.write_log(n)
        r = m.step_push_logs(self.logs, NOW)
        self.assertEqual(r["verdict"], "ok")

    def test_empty_log_is_flagged(self):
        self.write_log(0)
        self.write_log(1, text="")
        self.write_log(2)
        r = m.step_push_logs(self.logs, NOW)
        self.assertEqual(r["verdict"], "stale")
        self.assertTrue(any("empty" in p for p in r["problems"]))

    def test_log_without_end_line_is_flagged(self):  # set -e で push が落ちた日
        self.write_log(0)
        self.write_log(1, text="# start\n# card_debit_watch exit=1 (continue)\n")
        self.write_log(2)
        r = m.step_push_logs(self.logs, NOW)
        self.assertTrue(any("no_end" in p for p in r["problems"]))

    def test_missing_day_is_listed(self):
        self.write_log(0)
        self.write_log(2)
        r = m.step_push_logs(self.logs, NOW)
        self.assertEqual(r["missing_days"], [day(1)])

    def test_today_before_noon_is_pending_not_missing(self):
        early = datetime(2026, 12, 22, 9, 0, tzinfo=JST)
        self.write_log(1)
        self.write_log(2)
        r = m.step_push_logs(self.logs, early)
        self.assertEqual(r["verdict"], "ok")
        self.assertEqual(r["days"][0]["status"], "pending")

    def test_rerun_after_failed_run_counts_as_done(self):
        self.write_log(0)
        self.write_log(1, text="# start\n", hhmmss="123005")
        self.write_log(1, hhmmss="151344")
        self.write_log(2)
        self.assertEqual(m.step_push_logs(self.logs, NOW)["verdict"], "ok")

    def test_unreadable_dir_is_unknown_not_ok(self):
        r = m.step_push_logs(self.dir / "nope", NOW)
        self.assertEqual(r["verdict"], "unknown")


class Screens(Base):
    def test_all_fresh(self):
        self.assertEqual(m.step_screens(self.meta(), "ok", NOW)["verdict"], "ok")

    def test_one_stale_names_the_screen(self):
        r = m.step_screens(self.meta(**{"watch_pushed_at": (NOW - timedelta(hours=40)).isoformat()}), "ok", NOW)
        self.assertEqual(r["verdict"], "stale")
        self.assertTrue(any(p.startswith("watch") for p in r["problems"]))

    def test_finance_uses_longer_limit(self):
        r = m.step_screens(self.meta(**{"finance_pushed_at": (NOW - timedelta(hours=40)).isoformat()}), "ok", NOW)
        self.assertEqual(r["verdict"], "ok")

    def test_unreadable_remote_is_unknown_never_ok(self):
        r = m.step_screens(None, "鍵なし", NOW)
        self.assertEqual(r["verdict"], "unknown")
        self.assertTrue(all(x["status"] == "unknown" for x in r["screens"]))

    def test_missing_key_is_unknown_for_that_screen(self):
        meta = self.meta()
        del meta["cards_pushed_at"]
        r = m.step_screens(meta, "ok", NOW)
        self.assertNotEqual(r["verdict"], "ok")


class FreshnessLimits(Base):
    """Q2=A: 通常の画面は30h、お金系は48h で「古い」。"""

    def status_of(self, screen, hours):
        key = f"{screen}_pushed_at"
        r = m.step_screens(self.meta(**{key: (NOW - timedelta(hours=hours)).isoformat()}), "ok", NOW)
        return next(x["status"] for x in r["screens"] if x["id"] == screen)

    def test_normal_screens_30h(self):
        for s in ("triage", "watch", "cards"):
            self.assertEqual(self.status_of(s, 29), m.OK, s)
            self.assertEqual(self.status_of(s, 31), m.STALE, s)

    def test_money_screens_48h(self):
        for s in ("finance", "subscriptions"):
            self.assertEqual(self.status_of(s, 47), m.OK, s)
            self.assertEqual(self.status_of(s, 49), m.STALE, s)


class AgentTeam(Base):
    def test_fresh_and_old(self):
        p = self.dir / "a.json"
        p.write_text(json.dumps({"checked_at": (NOW - timedelta(days=2)).isoformat()}))
        self.assertEqual(m.step_agent_team(p, NOW)["verdict"], "ok")
        p.write_text(json.dumps({"checked_at": (NOW - timedelta(days=20)).isoformat()}))
        self.assertEqual(m.step_agent_team(p, NOW)["verdict"], "stale")

    def test_missing_is_unknown(self):
        self.assertEqual(m.step_agent_team(self.dir / "none.json", NOW)["verdict"], "unknown")


class RunTrial(Base):
    def run_it(self, env=None, meta=None, reason="ok", remote=True):
        at = self.dir / "a.json"
        at.write_text(json.dumps({"checked_at": (NOW - timedelta(days=1)).isoformat()}))
        return m.run_trial(self.state, NOW, env or {}, remote=remote, log_dir=self.logs, agent_team_path=at,
                           fetch_meta=lambda env: (meta, reason))

    def test_ok_run(self):
        for n in range(3):
            self.write_log(n)
        r = self.run_it(meta=self.meta())
        self.assertEqual(r["status"], "ok")
        self.assertFalse(r["summary"]["would_notify_ops"])

    def test_unreadable_remote_is_partial_not_ok(self):
        for n in range(3):
            self.write_log(n)
        r = self.run_it(meta=None, reason="鍵なし")
        self.assertEqual(r["status"], "partial")

    def test_missing_day_would_notify_and_existing_check_misses_it(self):
        self.write_log(0)
        self.write_log(2)
        r = self.run_it(meta=self.meta())
        self.assertTrue(r["summary"]["would_notify_ops"])
        self.assertTrue(r["summary"]["why_existing_check_would_miss"])

    def test_stop_switch(self):
        r = self.run_it(env={"JARVIS_UI_CYCLE_DISABLE": "1"})
        self.assertEqual(r["status"], "skipped_disabled")

    def test_never_sends_or_applies(self):
        for n in range(3):
            self.write_log(n)
        r = self.run_it(meta=self.meta())
        states = {s["step"]: s["state"] for s in r["steps"]}
        for n in ("n02", "n04", "n05", "n11", "n13"):
            self.assertEqual(states[n], "not_run")

    def test_sample_needs_no_network(self):
        r = m.run_trial(self.state, NOW, {}, sample=True)
        self.assertEqual(r["status"], "ok")

    def test_save_run_writes_only_state_dir(self):
        for n in range(3):
            self.write_log(n)
        r = self.run_it(meta=self.meta())
        m.save_run(r, self.state)
        self.assertTrue((self.state / "trial.log").is_file())
        self.assertTrue((self.state / "latest.json").is_file())

    def test_no_apply_or_post_flag(self):
        with self.assertRaises(SystemExit):
            m.main(["trial", "--post"])



class KnownHoles(Base):
    """Q8=B: 初回は failed、2回目以降は既知として partial、新しい穴は failed。"""

    def run_at(self, now=NOW):
        at = self.dir / "a.json"
        at.write_text(json.dumps({"checked_at": (now - timedelta(days=1)).isoformat()}))
        iso = (now - timedelta(hours=3)).isoformat()
        r = m.run_trial(self.state, now, {}, log_dir=self.logs, agent_team_path=at,
                        fetch_meta=lambda env: ({s["key"]: iso for s in m.SCREENS}, "ok"))
        m.save_run(r, self.state)
        return r

    def known(self):
        return json.loads((self.state / m.KNOWN_HOLES_FILE).read_text(encoding="utf-8"))

    def holed(self):
        self.write_log(0)
        self.write_log(1, text="")
        self.write_log(2)

    def test_first_failed_then_partial_with_first_seen_date(self):
        self.holed()
        first = self.run_at()
        self.assertEqual(first["status"], "failed")
        self.assertTrue(first["summary"]["would_notify_ops"])
        second = self.run_at(NOW + timedelta(hours=1))
        self.assertEqual(second["status"], "partial")
        self.assertEqual(second["summary"]["verdicts"]["n06"], m.KNOWN)
        self.assertFalse(second["summary"]["would_notify_ops"])
        self.assertEqual(second["summary"]["known_holes"], 1)
        self.assertIn(f"{day(1)}: push ログ empty（既知・初回検出 2026-12-22）", second["summary"]["problems"])
        self.assertIn("既知・初回検出", m.format_summary(second))

    def test_new_hole_is_failed_and_known_one_stays_listed(self):
        self.holed()
        self.run_at()
        self.write_log(0, text="# start\n")
        r = self.run_at(NOW + timedelta(hours=1))
        self.assertEqual(r["status"], "failed")
        self.assertEqual(len(r["summary"]["problems"]), 2)
        self.assertEqual(sum("既知" in p for p in r["summary"]["problems"]), 1)

    def test_known_missing_day_does_not_notify(self):
        self.write_log(0)
        self.write_log(2)
        self.assertEqual(self.run_at()["status"], "failed")
        r = self.run_at()
        self.assertEqual(r["status"], "partial")
        self.assertFalse(r["summary"]["would_notify_ops"])
        self.assertEqual(r["summary"]["missing_days"], 1)

    def test_hole_drops_out_after_window(self):
        self.holed()
        self.run_at()
        for n in (-1, -2):
            self.write_log(n)
        r = self.run_at(NOW + timedelta(days=2))  # 穴の日は3日の窓の外
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["summary"]["problems"], [])
        self.assertEqual(self.known(), {})

    def test_broken_record_is_failed_and_kept(self):
        self.holed()
        self.run_at()
        p = self.state / m.KNOWN_HOLES_FILE
        p.write_text("{", encoding="utf-8")
        r = self.run_at()
        self.assertEqual(r["status"], "failed")
        self.assertTrue(any("読めない" in x for x in r["summary"]["problems"]))
        self.assertEqual(p.read_text(encoding="utf-8"), "{")

    def test_unreadable_log_dir_keeps_record(self):
        self.holed()
        self.run_at()
        before = self.known()
        self.logs = self.dir / "nope"
        self.assertEqual(self.run_at()["status"], "partial")
        self.assertEqual(self.known(), before)

    def test_sample_and_stopped_runs_do_not_touch_record(self):
        for kw in ({"sample": True}, {"env": {"JARVIS_UI_CYCLE_DISABLE": "1"}}):
            r = m.run_trial(self.state, NOW, kw.get("env", {}), sample=kw.get("sample", False))
            m.save_run(r, self.state)
        self.assertFalse((self.state / m.KNOWN_HOLES_FILE).exists())


class ParseTs(unittest.TestCase):
    """Python 3.9 でも Supabase の updated_at（末尾 0 落ち・コロン無しオフセット）を読める。"""

    def test_formats(self):
        for v in ["2026-12-22T03:33:38.45606+00:00",  # 5桁（本件の原因）
                  "2026-12-22T03:33:38.456+00:00", "2026-12-22T03:33:38.456060+00:00",
                  "2026-12-22T03:33:38+00:00", "2026-12-22T12:33:38+0900",
                  "2026-12-22T03:33:38.4Z", "2026-12-22T03:33:38.4560601+00:00"]:
            with self.subTest(v=v):
                self.assertIsNotNone(m.parse_ts(v))

    def test_value_same_instant(self):
        a = m.parse_ts("2026-12-22T03:33:38.45606+00:00")
        b = m.parse_ts("2026-12-22T12:33:38.456060+09:00")
        self.assertEqual(a, b)

    def test_bad(self):
        for v in ["", None, "abc", "2026-13-99T00:00:00+00:00"]:
            self.assertIsNone(m.parse_ts(v))

    def test_screen_five_digit_fraction_is_ok(self):
        r = m.step_screens({"finance_pushed_at": "2026-12-22T03:33:38.45606+00:00"}, "ok", NOW,
                           [s for s in m.SCREENS if s["id"] == "finance"])
        self.assertEqual(r["screens"][0]["status"], m.OK)


if __name__ == "__main__":
    unittest.main()
