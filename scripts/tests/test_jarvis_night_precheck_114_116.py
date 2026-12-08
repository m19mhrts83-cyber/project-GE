"""夜の点検の追加分（114・116・111日中便・オプチャ）の判定ロジック単体テスト。

架空値のみ。実ファイル・gh・LINE・DB には触れない。
"""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_111_night_precheck as base  # noqa: E402
import jarvis_night_precheck_114_116 as m  # noqa: E402
import jarvis_night_precheck_openchat as oc  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 8, 21, 10, tzinfo=JST)  # 火曜
SAT = datetime(2026, 12, 5, 21, 10, tzinfo=JST)

GOOD_GATE = (
    "# property_gate_114 20261208_111505\n"
    "lane=C xxx\n"
    'KURASHIFT_RESULT:{"ok": true, "count": 3, "lanes": {"A": 0, "B": 1, "C": 2}}\n'
    "---\n📎 次善策（Jarvis 上限時）\n---\n"
)


def utc(jst_hm: str, day: int = 8) -> str:
    """JST の 12/day HH:MM を UTC ISO に。"""
    t = datetime(2026, 12, day, int(jst_hm[:2]), int(jst_hm[3:]), tzinfo=JST)
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(jst_hm, day=8, conclusion="success", status="completed", rid=1, event="schedule"):
    return {"createdAt": utc(jst_hm, day), "conclusion": conclusion, "status": status,
            "databaseId": rid, "event": event}


def jobs(mapping):
    return lambda r: mapping.get(r["databaseId"])


class Gate114LogTests(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(m.check_114_log([("gate114_20261208_111505.log", GOOD_GATE)], NOW)[0], [])

    def test_missing_after_due(self):
        ab, _ = m.check_114_log([], NOW)
        self.assertTrue(any("定時ログなし" in x for x in ab))

    def test_missing_before_due_is_not_abnormal(self):
        ab, un = m.check_114_log([], NOW.replace(hour=10))
        self.assertEqual(ab, [])
        self.assertTrue(un)

    def test_empty(self):
        ab, _ = m.check_114_log([("gate114_20261208_111505.log", "")], NOW)
        self.assertTrue(any("0バイト" in x for x in ab))

    def test_result_not_ok(self):
        text = GOOD_GATE.replace('"ok": true', '"ok": false')
        ab, _ = m.check_114_log([("g", text)], NOW)
        self.assertTrue(any("ok でない" in x for x in ab))

    def test_no_result_line(self):
        text = "# property_gate_114\n---\n📎 次善策\n"
        ab, _ = m.check_114_log([("g", text)], NOW)
        self.assertTrue(any("KURASHIFT_RESULT の行なし" in x for x in ab))

    def test_traceback_and_cut(self):
        text = GOOD_GATE.split("---")[0] + "Traceback (most recent call last):\n"
        ab, _ = m.check_114_log([("g", text)], NOW)
        self.assertTrue(any("Traceback" in x for x in ab))
        self.assertTrue(any("最後まで" in x for x in ab))


class Launchd114Tests(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(m.check_114_launchd("\tlast exit code = 0\n", True), ([], []))

    def test_nonzero(self):
        ab, _ = m.check_114_launchd("\tlast exit code = 1\n", True)
        self.assertTrue(ab)

    def test_unreadable(self):
        ab, _ = m.check_114_launchd(None, True)
        self.assertTrue(ab)

    def test_past_day_skipped(self):
        self.assertEqual(m.check_114_launchd(None, False)[0], [])


class Gha114Tests(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(m.check_114_gha([run("12:40")], NOW)[0], [])

    def test_failure_today(self):
        ab, _ = m.check_114_gha([run("12:40"), run("17:40", conclusion="failure")], NOW)
        self.assertTrue(any("failure" in x for x in ab))

    def test_gap(self):
        ab, _ = m.check_114_gha([run("12:00", day=7 - 1)], NOW)  # 12/6 12:00 → 57時間前
        self.assertTrue(any("成功した実行なし" in x for x in ab))

    def test_delayed_yesterday_within_gap_ok(self):
        self.assertEqual(m.check_114_gha([run("18:16", day=7)], NOW)[0], [])

    def test_fetch_failed(self):
        self.assertTrue(m.check_114_gha(None, NOW)[0])

    def test_future_runs_ignored(self):
        ab, _ = m.check_114_gha([run("22:00", day=8, conclusion="failure"), run("12:00")], NOW)
        self.assertEqual(ab, [])


MORNING = """# morning_mac_refresh start 2026-12-07T05:01:29+0900 with_line=False
# step:mail_action_slack: exit=1
# morning_mac_refresh done ok=True failures=0
# morning_mac_refresh start 2026-12-08T05:01:18+0900 with_line=False
# step:mail_action_slack: exit=0
# step:mail_action_health: exit=0
# morning_mac_refresh done ok=True failures=0
# skip: already refreshed today (2026-12-08)
"""


class Morning116Tests(unittest.TestCase):
    def test_ok_uses_only_today_block(self):
        self.assertEqual(m.check_116_morning(MORNING, NOW)[0], [])

    def test_yesterday_failure_not_counted_but_today_missing_is(self):
        ab, _ = m.check_116_morning(MORNING, NOW.replace(day=9))
        self.assertTrue(any("今日の朝バンドルの実行なし" in x for x in ab))

    def test_today_failure(self):
        ab, _ = m.check_116_morning(MORNING, NOW.replace(day=7))
        self.assertTrue(any("mail_action_slack が exit!=0" in x for x in ab))
        self.assertTrue(any("mail_action_health の記録なし" in x for x in ab))

    def test_unreadable(self):
        self.assertTrue(m.check_116_morning(None, NOW)[0])


class NightTriage116Tests(unittest.TestCase):
    def test_ok(self):
        files = [("run_20261208_050500.log", '{"lane": "all"}'),
                 ("run_20261208_050937.log", '{"lane": "partner"}')]
        self.assertEqual(m.check_116_night_triage(files, NOW)[0], [])

    def test_only_partner(self):
        ab, _ = m.check_116_night_triage([("r", '{"lane": "partner"}')], NOW)
        self.assertTrue(ab)

    def test_missing(self):
        self.assertTrue(m.check_116_night_triage([], NOW)[0])


class Noon116Tests(unittest.TestCase):
    def test_ok(self):
        runs = [run("12:35", rid=1, event="workflow_dispatch")]
        self.assertEqual(m.check_116_noon(runs, NOW, jobs({1: {"post": "success"}}))[0], [])

    def test_morning_delayed_run_not_counted(self):
        runs = [run("06:50", rid=1)]
        ab, _ = m.check_116_noon(runs, NOW, jobs({1: {"post": "success"}}))
        self.assertTrue(any("昼の投稿" in x for x in ab))

    def test_post_skipped_not_counted(self):
        runs = [run("13:43", rid=1)]
        ab, _ = m.check_116_noon(runs, NOW, jobs({1: {"post": "skipped"}}))
        self.assertTrue(ab)

    def test_failure(self):
        runs = [run("12:35", rid=1), run("13:00", rid=2, conclusion="failure")]
        ab, _ = m.check_116_noon(runs, NOW, jobs({1: {"post": "success"}}))
        self.assertTrue(any("failure" in x for x in ab))

    def test_jobs_unreadable(self):
        ab, _ = m.check_116_noon([run("12:35", rid=1)], NOW, jobs({}))
        self.assertTrue(any("ジョブを読めない" in x for x in ab))

    def test_holiday_skipped(self):
        self.assertEqual(m.check_116_noon(None, SAT, jobs({}))[0], [])

    def test_fetch_failed(self):
        self.assertTrue(m.check_116_noon(None, NOW, jobs({}))[0])


class Daytime111Tests(unittest.TestCase):
    def test_ok(self):
        runs = [run("05:05", rid=1, event="workflow_dispatch"), run("10:44", rid=2)]
        self.assertEqual(m.check_111_daytime(runs, NOW, jobs({2: {"triage": "success"}}))[0], [])

    def test_zero_in_window(self):
        # 早朝の遅延便と 20:56 の遅延便だけ（12/4 の形）
        runs = [run("07:43", rid=1), run("20:56", rid=2)]
        ab, _ = m.check_111_daytime(runs, NOW, jobs({1: {"triage": "success"}, 2: {"triage": "success"}}))
        self.assertTrue(any("0回" in x for x in ab))

    def test_guard_skipped_not_counted(self):
        runs = [run("10:00", rid=1)]
        ab, _ = m.check_111_daytime(runs, NOW, jobs({1: {"triage": "skipped", "guard / check": "success"}}))
        self.assertTrue(ab)

    def test_before_window_end(self):
        self.assertEqual(m.check_111_daytime([], NOW.replace(hour=12), jobs({}))[0], [])

    def test_jobs_unreadable(self):
        ab, _ = m.check_111_daytime([run("10:00", rid=1)], NOW, jobs({}))
        self.assertTrue(any("確かめられない" in x for x in ab))


class OpenchatTests(unittest.TestCase):
    END_OK = "# end md_rc=0 db_rc=0 attachment_rc=0 2026-12-08 20:38:53 +0900\n"
    END_NG = "# end md_rc=1 db_rc=0 attachment_rc=0 2026-12-08 07:48:00 +0900\n"

    def test_n1_ok_with_days_left(self):
        last = oc.last_text_success([self.END_OK], None, NOW)
        ab, un = oc.check_n1(last, NOW)
        self.assertEqual(ab, [])
        self.assertTrue(any("期限まで残り" in x for x in un))

    def test_n1_red_after_two_failures(self):
        old = "# end md_rc=0 db_rc=0 attachment_rc=0 2026-12-07 07:48:00 +0900\n"
        last = oc.last_text_success([old, self.END_NG], None, NOW)
        ab, _ = oc.check_n1(last, NOW)
        self.assertTrue(any("期限まで残り" in x for x in ab))

    def test_n1_yellow(self):
        last = oc.last_text_success(["# end md_rc=0 db_rc=0 x 2026-12-08 07:00:00 +0900\n"], None, NOW)
        ab, un = oc.check_n1(last, NOW)
        self.assertEqual(ab, [])
        self.assertTrue(any("黄" in x for x in un))

    def test_n1_daily_health_used_and_text_rc_checked(self):
        h = {"at": "2026-12-08T20:40:00+09:00", "text_rc": 0}
        self.assertIsNotNone(oc.last_text_success([], h, NOW))
        self.assertIsNone(oc.last_text_success([], {**h, "text_rc": 1}, NOW))

    def test_n1_unreadable(self):
        self.assertTrue(oc.check_n1(None, NOW)[0])

    def test_n2(self):
        md = "### 2026/12/07 10:00 x\n### 2026/12/07 11:00 y\n### 2026/12/08 z\n"
        self.assertEqual(oc.count_day_headings([md, md], "20261207"), 4)
        ab, un = oc.check_n2([md], 0, NOW)
        self.assertEqual(ab, [])
        self.assertTrue(any("黄" in x for x in un))

    def test_n2_zero_and_unreadable(self):
        ab, _ = oc.check_n2(["### 2026/12/01 a\n"], 1, NOW)
        self.assertTrue(any("0件" in x for x in ab))
        self.assertTrue(any("読めない" in x for x in ab))
        self.assertTrue(oc.check_n2(None, 0, NOW)[0])

    def test_routes_paths(self):
        y = "routes:\n- id: a\n  output_md: '~/x/5.md'\n- id: b\n  output_md: /abs/y.md\n"
        ps = oc.md_paths_from_routes(y)
        self.assertEqual(len(ps), 2)
        self.assertTrue(str(ps[0]).endswith("x/5.md"))

    def test_n4(self):
        self.assertTrue(oc.check_n4(["NEEDS_RELOGIN.txt"], None, True)[0])
        self.assertTrue(oc.check_n4([], {"requires_attention": "watch_resume_failed"}, True)[0])
        self.assertEqual(oc.check_n4([], {}, True)[0], [])
        self.assertEqual(oc.check_n4(["x"], None, False)[0], [])

    def test_n5(self):
        b = '{"state": "blocked", "reason": "mac_line_running"}'
        d = '{"at": "2026-12-08T07:49:00+09:00", "text_rc": 0}'
        self.assertTrue(oc.check_n5(f"{b}\n{b}\n", True)[0])
        ab, un = oc.check_n5(f"{d}\n{b}\n", True)
        self.assertEqual(ab, [])
        self.assertTrue(un)
        self.assertEqual(oc.check_n5(f"{b}\n{d}\n", True), ([], []))
        self.assertTrue(oc.check_n5(None, True)[0])

    def test_n6(self):
        self.assertEqual(oc.check_n6({"updated_at": "2026-12-08T09:20:00+09:00"}, NOW)[0], [])
        self.assertTrue(oc.check_n6({"updated_at": "2026-12-06T09:20:00+09:00"}, NOW)[0])
        self.assertTrue(oc.check_n6(None, NOW)[0])


class GhBudgetTests(unittest.TestCase):
    def test_budget_used_up_returns_none_without_calling(self):
        gh = m.Gh(budget_sec=0)
        with mock.patch.object(m.subprocess, "run") as sp:
            self.assertIsNone(gh.runs("x.yml"))
            self.assertIsNone(gh.jobs({"databaseId": 1}))
            sp.assert_not_called()


class IntegrationTests(unittest.TestCase):
    def test_extra_results_wake_ai(self):
        ok = [([], [])] * 5
        with mock.patch.object(base, "collect", return_value=ok + [(["114: x"], [])]):
            self.assertEqual(base.main(["--json"]), 0)

    def test_module_missing_wakes_ai(self):
        with mock.patch.object(base, "extra", None):
            self.assertEqual(base.main([]), 0)


if __name__ == "__main__":
    unittest.main()
