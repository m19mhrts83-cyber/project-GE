# -*- coding: utf-8 -*-
"""定時の見張り（アイテム419）— 予定の読み方・5つの状態・収集のまとめ方。外には出ない。"""
import json
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_heartbeat as hb  # noqa: E402
import jarvis_schedule_watch as sw  # noqa: E402

JST = sw.JST
UTC = timezone.utc
JUDGE = {"grace_ratio": 0.5, "grace_min_minutes": 10, "grace_max_hours": 12, "zero_days": 3, "never_woke_days": 14,
         "observed_gap_kinds": ["gha"], "observed_gap_ratio": 1.5}


def jst(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=JST)


class PlanTest(unittest.TestCase):
    def test_cron_next(self):
        p = sw.orca_plan("35 8,18 * * *", "Asia/Tokyo")
        self.assertEqual(p.next_after(jst(2026, 12, 11, 9, 0)), jst(2026, 12, 11, 18, 35))
        self.assertEqual(p.next_after(jst(2026, 12, 11, 18, 35)), jst(2026, 12, 12, 8, 35))

    def test_cron_step_range_and_double_space(self):
        p = sw.orca_plan("*/30 8-21  * * *", "Asia/Tokyo")
        self.assertEqual(p.next_after(jst(2026, 12, 11, 21, 30)), jst(2026, 12, 12, 8, 0))
        self.assertEqual(p.interval_min(jst(2026, 12, 11, 10, 1)), 30)

    def test_cron_weekday(self):
        p = sw.orca_plan("30 17 * * 5", "Asia/Tokyo")  # 金曜
        self.assertEqual(p.next_after(jst(2026, 12, 11, 18, 0)), jst(2026, 12, 18, 17, 30))

    def test_rrule(self):
        p = sw.orca_plan("FREQ=WEEKLY;BYDAY=TU,TH,SA,SU;BYHOUR=8;BYMINUTE=0", "Asia/Tokyo")
        self.assertEqual(p.next_after(jst(2026, 12, 11, 9, 0)), jst(2026, 12, 12, 8, 0))  # 12/11 は金曜 → 土曜
        self.assertFalse(sw.orca_plan("FREQ=MONTHLY;BYMONTHDAY=1", "Asia/Tokyo").known)

    def test_gha_is_utc(self):
        p = sw.gha_plan('on:\n  schedule:\n    - cron: "0 21 * * *" # 06:00 JST\n')
        self.assertEqual(p.next_after(jst(2026, 12, 11, 7, 0)), jst(2026, 12, 12, 6, 0))

    def test_launchd(self):
        self.assertTrue(sw.launchd_plan({"KeepAlive": True}).daemon)
        self.assertEqual(sw.launchd_plan({"StartInterval": 900}).every_min, 15)
        p = sw.launchd_plan({"StartCalendarInterval": [{"Hour": 8, "Minute": 20}, {"Hour": 18, "Minute": 20}]})
        self.assertEqual(p.next_after(jst(2026, 12, 11, 9, 0)), jst(2026, 12, 11, 18, 20))
        w = sw.launchd_plan({"StartCalendarInterval": {"Weekday": 0, "Hour": 21, "Minute": 45}})  # 日曜
        self.assertEqual(w.next_after(jst(2026, 12, 11, 9, 0)), jst(2026, 12, 13, 21, 45))


class EarlyStampTest(unittest.TestCase):
    def test_last_just_before_schedule_counts_as_that_run(self):
        # 月・木 10:15 JST。last=木 10:14:29 JST（=01:14:29Z）は、その回が走った印
        p = sw.launchd_plan({"StartCalendarInterval": [
            {"Weekday": 1, "Hour": 10, "Minute": 15}, {"Weekday": 4, "Hour": 10, "Minute": 15}]})
        last = datetime(2026, 12, 17, 1, 14, 29, tzinfo=timezone.utc)
        due, dead = sw.deadline(p, last, {})
        self.assertEqual(due, datetime(2026, 12, 21, 1, 15, tzinfo=timezone.utc))  # 次の月曜 10:15 JST
        self.assertGreater(dead, datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc))

    def test_other_schedules_unchanged(self):
        p = sw.launchd_plan({"StartCalendarInterval": {"Hour": 8, "Minute": 20}})
        last = datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc)  # 09:00 JST
        due, _ = sw.deadline(p, last, {})
        self.assertEqual(due, datetime(2026, 12, 17, 23, 20, tzinfo=timezone.utc))


class JudgeTest(unittest.TestCase):
    def job(self, **kw):
        base = {"plan": sw.orca_plan("0 9 * * *", "Asia/Tokyo"), "last_run_at": jst(2026, 12, 11, 9, 0), "last_result": "ok"}
        return {**base, **kw}

    def test_green(self):
        self.assertEqual(sw.judge_job(self.job(), {}, jst(2026, 12, 11, 12), JUDGE)[0], "green")

    def test_black_after_interval_times_1_5(self):
        # 毎日 9:00。次の予定 12/12 9:00 ＋ 待ち（24h×0.5 = 12h）→ 21:00 を過ぎたら止まり
        j = self.job()
        self.assertEqual(sw.judge_job(j, {}, jst(2026, 12, 12, 20, 59), JUDGE)[0], "green")
        self.assertEqual(sw.judge_job(j, {}, jst(2026, 12, 12, 21, 1), JUDGE)[0], "black")

    def test_weekly_grace_is_capped(self):
        j = self.job(plan=sw.orca_plan("30 17 * * 5", "Asia/Tokyo"), last_run_at=jst(2026, 12, 4, 17, 30))
        self.assertEqual(sw.judge_job(j, {}, jst(2026, 12, 12, 5, 0), JUDGE)[0], "green")
        self.assertEqual(sw.judge_job(j, {}, jst(2026, 12, 12, 6, 0), JUDGE)[0], "black")  # 金 17:30 ＋ 12h

    def test_no_record_yet(self):
        j = self.job(last_run_at=None, last_result=None, first_seen=jst(2026, 12, 11, 10))
        self.assertEqual(sw.judge_job(j, {}, jst(2026, 12, 11, 12), JUDGE), ("green", "初回の予定の前"))
        self.assertEqual(sw.judge_job(j, {}, jst(2026, 12, 13, 0), JUDGE), ("black", "走った記録がない"))

    def test_red_error_and_alert(self):
        for res in ("error", "alert"):
            self.assertEqual(sw.judge_job(self.job(last_result=res), {}, jst(2026, 12, 11, 12), JUDGE)[0], "red")

    def test_red_by_exit_code_without_time(self):
        j = self.job(last_run_at=None, last_result=None, first_seen=jst(2026, 12, 11, 10), exit_bad=True, last_why="最後の終了コード 1")
        self.assertEqual(sw.judge_job(j, {}, jst(2026, 12, 11, 12), JUDGE), ("red", "最後の終了コード 1"))

    def test_yellow_zero_three_run_days(self):
        days = {"2026-12-09": {"runs": 1, "seen": 0}, "2026-12-10": {"runs": 1, "seen": 0}, "2026-12-11": {"runs": 1, "seen": 0}}
        self.assertEqual(sw.judge_job(self.job(), days, jst(2026, 12, 11, 12), JUDGE)[0], "yellow")
        days["2026-12-10"]["seen"] = 4
        self.assertEqual(sw.judge_job(self.job(), days, jst(2026, 12, 11, 12), JUDGE)[0], "green")

    def test_unknown_seen_is_not_zero(self):
        days = {f"2026-12-{d:02d}": {"runs": 1} for d in (9, 10, 11)}
        self.assertEqual(sw.judge_job(self.job(), days, jst(2026, 12, 11, 12), JUDGE)[0], "green")

    def test_zero_ok(self):
        days = {f"2026-12-{d:02d}": {"runs": 1, "seen": 0} for d in (9, 10, 11)}
        self.assertEqual(sw.judge_job(self.job(zero_ok=True), days, jst(2026, 12, 11, 12), JUDGE)[0], "green")

    def test_yellow_never_woke_needs_full_span(self):
        days = {(jst(2026, 12, 11).date() - timedelta(days=i)).isoformat(): {"runs": 5, "woke": 0} for i in range(14)}
        j = self.job(has_precheck=True)
        self.assertEqual(sw.judge_job(j, days, jst(2026, 12, 11, 12), JUDGE)[0], "yellow")
        days.pop("2026-12-01")  # 記録の無い日がある間は決めつけない
        self.assertEqual(sw.judge_job(j, days, jst(2026, 12, 11, 12), JUDGE)[0], "green")

    def test_never_woke_healthy_precheck_is_green(self):
        # 何かあった時だけ起きる定時: 事前チェックが見た物を報告して見送っていれば🟡にしない
        days = {(jst(2026, 12, 11).date() - timedelta(days=i)).isoformat(): {"runs": 5, "woke": 0} for i in range(14)}
        now = jst(2026, 12, 11, 12)
        seen_re = re.compile(r"\bseen=(\d+)")

        def state(*pres):
            evs = [sw.orca_event({"scheduledFor": int((now - timedelta(hours=len(pres) - i)).timestamp() * 1000),
                                  "status": "skipped_precheck", "precheckResult": p}, seen_re)
                   for i, p in enumerate(pres)]
            return sw.judge_job(self.job(has_precheck=True, events=evs), days, now, JUDGE)[0]

        ok = {"exitCode": 1, "stdout": "未届け 0 件\n", "stderr": "FutureWarning: x"}
        silent = {"exitCode": 1, "stdout": "", "stderr": "cd: no such file or directory"}
        crash = {"exitCode": 1, "stdout": "seen=1\n", "stderr": "Traceback (most recent call last):\n"}
        self.assertEqual(state(ok, ok, ok), "green")
        self.assertEqual(state(silent, ok, ok, ok), "green")  # 直った後は直近3回で見る
        self.assertEqual(state(ok, ok, silent), "yellow")
        self.assertEqual(state(crash, crash, crash), "yellow")
        self.assertEqual(state(), "yellow")

    def test_never_woke_window_per_job(self):
        # 月1回だけ起きる定時: 14日では🟡に見える。40日の窓なら、起きた日が入っている間は🟢・本当に起きなくなれば🟡
        now = jst(2026, 12, 30, 12)
        days = {(now.date() - timedelta(days=i)).isoformat(): {"runs": 0, "woke": 0} for i in range(40)}
        j = self.job(has_precheck=True, last_run_at=jst(2026, 12, 30, 9))
        self.assertEqual(sw.judge_job(j, days, now, JUDGE)[0], "yellow")
        days["2026-12-05"]["woke"] = 1
        self.assertEqual(sw.judge_job(j, days, now, JUDGE)[0], "yellow")
        self.assertEqual(sw.judge_job({**j, "never_woke_days": 40}, days, now, JUDGE)[0], "green")
        days["2026-12-05"]["woke"] = 0
        self.assertEqual(sw.judge_job({**j, "never_woke_days": 40}, days, now, JUDGE), ("yellow", "40日間1回も起きていない"))

    def test_config_idle_jobs_are_not_yellow(self):
        # 起きないのが普通の6本（アイテム778）。14日起きなくても🟡にせず、失敗は🔴のまま
        import yaml
        cfg = yaml.safe_load(sw.CONFIG.read_text(encoding="utf-8"))
        now = jst(2026, 12, 31, 12)
        days = {(now.date() - timedelta(days=i)).isoformat(): {"runs": 5, "woke": 0, "seen": 0} for i in range(14)}
        for ref in ("43c61eeb", "91eafd50", "18619422", "73b0111b", "b618b3f6", "ec018fbd"):
            with self.subTest(ref=ref):
                o = cfg["overrides"].get(f"orca:{ref}") or {}
                j = self.job(has_precheck=True, last_run_at=now, zero_ok=bool(o.get("zero_ok")))
                self.assertEqual(sw.judge_job(j, days, now, JUDGE)[0], "green")
                self.assertEqual(sw.judge_job({**j, "last_result": "error"}, days, now, JUDGE)[0], "red")

    def test_config_windows_fit_in_keep_days(self):
        import yaml
        cfg = yaml.safe_load(sw.CONFIG.read_text(encoding="utf-8"))
        wins = [o["never_woke_days"] for o in cfg["overrides"].values() if o.get("never_woke_days")]
        self.assertTrue(wins)
        self.assertLess(max(wins), cfg["collect"]["keep_days"])

    def test_daemon_and_white(self):
        self.assertEqual(sw.judge_job({"plan": sw.Plan(daemon=True), "daemon_running": True}, {}, jst(2026, 12, 11), JUDGE)[0], "green")
        self.assertEqual(sw.judge_job({"plan": sw.Plan(daemon=True), "daemon_running": False}, {}, jst(2026, 12, 11), JUDGE)[0], "black")
        self.assertEqual(sw.judge_job({"plan": sw.Plan(), "watch": False, "why": "外"}, {}, jst(2026, 12, 11), JUDGE), ("white", "外"))
        self.assertEqual(sw.judge_job({"plan": sw.Plan()}, {}, jst(2026, 12, 11), JUDGE)[0], "white")

    def test_observed_gap_keeps_throttled_gha_green(self):
        # 15分おきの予定でも、実績が3時間おきなら 3h×1.5 までは止まりにしない
        j = self.job(plan=sw.Plan([sw.cron_entry("*/15 * * * *", UTC)]), last_run_at=jst(2026, 12, 11, 9, 0), observed_gap_min=180)
        self.assertEqual(sw.judge_job(j, {}, jst(2026, 12, 11, 13, 0), JUDGE)[0], "green")
        self.assertEqual(sw.judge_job(j, {}, jst(2026, 12, 11, 13, 40), JUDGE)[0], "black")

    def test_interval_job_waits_one_round_after_mac_sleep(self):
        j = self.job(plan=sw.Plan(every_min=15), last_run_at=jst(2026, 12, 11, 1, 0), resumed_at=jst(2026, 12, 11, 7, 0))
        self.assertEqual(sw.judge_job(j, {}, jst(2026, 12, 11, 7, 10), JUDGE)[0], "green")
        self.assertEqual(sw.judge_job(j, {}, jst(2026, 12, 11, 7, 40), JUDGE)[0], "black")

    def test_streak(self):
        days = {"2026-12-09": {"worst": "green"}, "2026-12-10": {"worst": "green"}}
        self.assertEqual(sw.streak(days, "2026-12-11", "green"), 3)
        days["2026-12-10"]["worst"] = "red"
        self.assertEqual(sw.streak(days, "2026-12-11", "green"), 1)
        self.assertEqual(sw.streak(days, "2026-12-11", "red"), 0)


class OrcaEventTest(unittest.TestCase):
    RE = sw.re.compile(r"\bseen=(\d+)")

    def ev(self, status, pre=None):
        return sw.orca_event({"scheduledFor": 1796981700000, "status": status, "runNumber": 3, "precheckResult": pre}, self.RE)

    def test_completed_and_quiet(self):
        self.assertEqual(self.ev("completed")["result"], "ok")
        e = self.ev("skipped_precheck", {"exitCode": 1, "stdout": "seen=12 new=0"})
        self.assertEqual((e["result"], e["seen"], e["woke"]), ("ok", 12, 0))
        self.assertEqual(self.ev("skipped_precheck", {"exitCode": 1, "stdout": "seen=0"})["result"], "zero")

    def test_other_numbers_are_not_seen(self):
        self.assertIsNone(self.ev("skipped_precheck", {"exitCode": 1, "stdout": "rc=3 未届け 0 件"})["seen"])

    def test_precheck_timeout_is_error(self):
        e = self.ev("skipped_precheck", {"exitCode": None, "timedOut": True, "error": "Precheck timed out"})
        self.assertEqual(e["result"], "error")

    def test_running_is_skipped(self):
        self.assertIsNone(self.ev("running"))

    def test_dispatching_is_in_progress_not_error(self):
        # 2026-12-19 の週1の回を dispatching の間に拾い、🔴「Orca の状態 dispatching」が1週間残った（アイテム589）
        self.assertIsNone(self.ev("dispatching"))
        self.assertEqual(self.ev("dispatch_failed")["result"], "error")

    def test_skip_behind_waiting_run_is_not_error(self):
        # Orca 1.4.328: 前の回が同じチャットで答え待ちの間は、次の回を skipped_unavailable で見送る（アイテム570）
        run = {"scheduledFor": 1796981700000, "status": "skipped_unavailable", "runNumber": 4}
        self.assertIsNone(sw.orca_event({**run, "errorCode": "earlierRunQueued"}, self.RE))
        # ほかの理由の見送り（動かす先が無い等）は、今までどおり失敗として出す
        self.assertEqual(sw.orca_event({**run, "errorCode": "targetUnavailable"}, self.RE)["result"], "error")
        self.assertEqual(sw.orca_event(run, self.RE)["result"], "error")


class FoldTest(unittest.TestCase):
    def test_counts_once_and_keeps_late_runs(self):
        now = jst(2026, 12, 11, 12)
        ev = lambda h, ref: {"at": jst(2026, 12, 11, h), "result": "ok", "seen": 2, "woke": 1, "ref": ref}  # noqa: E731
        st = {}
        sw.fold({"events": [ev(9, "r1"), ev(11, "r3")]}, st, 35, now)
        # r2（10時の回）は前回は動いている途中で、あとから終わった
        sw.fold({"events": [ev(9, "r1"), ev(10, "r2"), ev(11, "r3")]}, st, 35, now)
        d = st["days"]["2026-12-11"]
        self.assertEqual((d["runs"], d["seen"], d["woke"]), (3, 6, 3))
        self.assertEqual(st["last_run_at"], jst(2026, 12, 11, 11).isoformat())

    def test_last_run_result_is_corrected_when_it_changes(self):
        # 前の版で途中の状態を error と数えた回が、いまは completed。最後の結果と失敗数を直す
        now = jst(2026, 12, 23, 5)
        at = jst(2026, 12, 19, 9, 20)
        st = {"last_run_at": at.isoformat(), "last_result": "error", "last_why": "Orca の状態 dispatching",
              "last_ref": "orca run 3", "last_from": "collector", "cursor": at.isoformat(), "refs": ["orca run 3"],
              "days": {"2026-12-19": {"runs": 1, "fails": 1, "woke": 0}}}
        sw.fold({"events": [{"at": at, "result": "ok", "seen": None, "woke": 1, "ref": "orca run 3", "why": None}]}, st, 35, now)
        self.assertEqual((st["last_result"], st["last_why"]), ("ok", None))
        self.assertEqual(st["days"]["2026-12-19"]["runs"], 1)
        self.assertEqual(st["days"]["2026-12-19"]["fails"], 0)
        # 同じ結果のまま・前の回は触らない
        sw.fold({"events": [{"at": at, "result": "ok", "seen": None, "woke": 1, "ref": "orca run 3", "why": None}]}, st, 35, now)
        self.assertEqual(st["days"]["2026-12-19"]["fails"], 0)

    def test_older_run_change_does_not_touch_last_result(self):
        now = jst(2026, 12, 23, 5)
        a, b = jst(2026, 12, 12, 9, 20), jst(2026, 12, 19, 9, 20)
        st = {"last_run_at": b.isoformat(), "last_result": "ok", "last_ref": "orca run 3", "last_from": "collector",
              "cursor": b.isoformat(), "refs": ["orca run 2", "orca run 3"], "days": {}}
        sw.fold({"events": [{"at": a, "result": "error", "seen": None, "woke": 0, "ref": "orca run 2", "why": "x"}]}, st, 35, now)
        self.assertEqual(st["last_result"], "ok")

    def test_no_ref_uses_cursor(self):
        st = {}
        e = {"at": jst(2026, 12, 11, 9), "result": "ok", "seen": None, "woke": None, "ref": None}
        sw.fold({"events": [e, dict(e)]}, st, 35, jst(2026, 12, 11, 9))
        sw.fold({"events": [e]}, st, 35, jst(2026, 12, 11, 9, 30))
        self.assertEqual(st["days"]["2026-12-11"]["runs"], 2)

    def test_writer_overrides_seen_and_result(self):
        st = {"last_run_at": jst(2026, 12, 11, 20, 30).isoformat(), "last_result": "ok", "days": {"2026-12-11": {"runs": 1, "fails": 0}}}
        sw.apply_writer(st, [{"job_id": "x", "day": "2026-12-11", "runs": 1, "fails": 0, "seen": 0,
                              "last_run_at": jst(2026, 12, 11, 20, 31).isoformat(), "last_result": "zero", "note": "今夜は試行済み"}])
        self.assertEqual(st["days"]["2026-12-11"]["seen"], 0)
        self.assertEqual((st["last_result"], st["last_from"]), ("zero", "writer"))


class LaunchdRerunTest(unittest.TestCase):
    """週1の launchd 定時が失敗したあと、手で走り直して ok を書いた（715 の 12/20 週）。"""
    CFG = {"judge": JUDGE, "overrides": {}}

    def job(self):
        return {"job_id": "launchd:w", "kind": "launchd", "label": "w", "room": "700", "owner": "715",
                "plan": sw.launchd_plan({"StartCalendarInterval": {"Weekday": 0, "Hour": 21, "Minute": 30}}),
                "exit_bad": True, "exit_why": "最後の終了コード 1", "events": []}

    def state(self):
        fail = jst(2026, 12, 20, 21, 33)
        return {"last_run_at": fail.isoformat(), "last_result": "error", "last_from": "collector",
                "cursor": fail.isoformat(), "first_seen": jst(2026, 12, 11).isoformat(), "days": {}}

    def test_later_writer_ok_clears_exit_code(self):
        st = self.state()
        sw.apply_writer(st, [{"job_id": "launchd:w", "day": "2026-12-21", "runs": 1, "fails": 0, "seen": 1,
                              "last_run_at": jst(2026, 12, 21, 8, 2).isoformat(), "last_result": "ok", "note": "完了"}])
        row = sw.build_row(self.job(), st, jst(2026, 12, 22, 12), self.CFG, None)
        self.assertEqual(row["state"], "green")

    def test_same_run_writer_does_not_hide_exit_code(self):
        st = self.state()
        # 書いた時刻が失敗の回を見た時刻より前（同じ回の途中で書いて、そのあと落ちた）
        sw.apply_writer(st, [{"job_id": "launchd:w", "day": "2026-12-20", "runs": 1, "fails": 0, "seen": 1,
                              "last_run_at": jst(2026, 12, 20, 21, 31).isoformat(), "last_result": "ok", "note": "途中"}])
        row = sw.build_row(self.job(), st, jst(2026, 12, 22, 12), self.CFG, None)
        self.assertEqual(row["state"], "red")

    def test_no_writer_stays_red(self):
        row = sw.build_row(self.job(), self.state(), jst(2026, 12, 22, 12), self.CFG, None)
        self.assertEqual(row["state"], "red")


class LaunchdTest(unittest.TestCase):
    def test_launchctl_info(self):
        t = "\tstate = not running\n\truns = 15\n\tlast exit code = 1\n"
        self.assertEqual(sw.launchctl_info(t), {"runs": 15, "exit": 1, "running": False})
        self.assertTrue(sw.launchctl_info("\tpid = 2632\n\truns = 1\n\tlast exit code = (never exited)\n")["running"])

    def test_counter_delta_becomes_runs(self):
        import plistlib

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "com.x.a.plist").write_bytes(plistlib.dumps({"Label": "com.x.a", "StartInterval": 900}))
            cfg = {"collect": {"launchd_prefix": "com.x."}, "owners": {"launchd": [{"match": "a", "room": "300"}]}}
            out = lambda *_a, **_k: "\truns = 18\n\tlast exit code = 0\n"  # noqa: E731
            now = jst(2026, 12, 11, 12)
            first = sw.collect_launchd(cfg, {}, now, run_cmd=out, agents_dir=d)[0]
            self.assertEqual((first["events"], first["counter"], first["room"]), ([], 18, "300"))
            again = sw.collect_launchd(cfg, {"launchd:a": {"counter": 15}}, now, run_cmd=out, agents_dir=d)[0]
            self.assertEqual(len(again["events"]), 3)

            def boom(*_a, **_k):
                raise RuntimeError("not loaded")

            self.assertEqual(sw.collect_launchd(cfg, {}, now, run_cmd=boom, agents_dir=d)[0]["watch"], False)


class GhaTest(unittest.TestCase):
    def repo(self, td):
        d = Path(td) / ".github" / "workflows"
        d.mkdir(parents=True)
        for n in ("a.yml", "local-only.yml"):
            (d / n).write_text('on:\n  schedule:\n    - cron: "0 21 * * *"\n', encoding="utf-8")
        (d / "no-schedule.yml").write_text("on: push\n", encoding="utf-8")
        return Path(td)

    def test_one_missing_workflow_does_not_stop_the_rest(self):
        def gh(cmd, **_k):
            if "local-only.yml" in cmd:
                raise RuntimeError("HTTP 404: workflow local-only.yml not found on the default branch")
            return json.dumps([{"databaseId": 1, "createdAt": "2026-12-11T21:00:00Z", "conclusion": "success", "event": "schedule", "status": "completed"},
                               {"databaseId": 2, "createdAt": "2026-12-11T22:00:00Z", "conclusion": "success", "event": "pull_request", "status": "completed"}])

        with tempfile.TemporaryDirectory() as td:
            jobs = {j["job_id"]: j for j in sw.collect_gha({}, self.repo(td), run_cmd=gh)}
        self.assertEqual(sorted(jobs), ["gha:a.yml", "gha:local-only.yml"])
        self.assertEqual(len(jobs["gha:a.yml"]["events"]), 1)  # PR での起動は定時に数えない
        self.assertEqual(jobs["gha:local-only.yml"]["watch"], False)

    def test_workflow_in_another_repo(self):
        # 別のリポで動く定時は -R を付けて読む。手元に同じ名前の古い写しがあっても二重にしない
        calls = []

        def gh(cmd, **_k):
            calls.append(cmd)
            return json.dumps([{"databaseId": 1, "createdAt": "2026-12-11T21:00:00Z", "conclusion": "success", "event": "schedule", "status": "completed"}])

        cfg = {"collect": {"gha_other_repos": [{"file": "local-only.yml", "repo": "o/private", "cron": "5 18 * * *"}]}}
        with tempfile.TemporaryDirectory() as td:
            jobs = {j["job_id"]: j for j in sw.collect_gha(cfg, self.repo(td), run_cmd=gh)}
        self.assertEqual(sorted(jobs), ["gha:a.yml", "gha:local-only.yml"])
        j = jobs["gha:local-only.yml"]
        self.assertEqual(len(j["events"]), 1)
        self.assertNotIn("watch", j)
        self.assertEqual(j["plan"].next_after(jst(2026, 12, 11, 12)), jst(2026, 12, 12, 3, 5))
        self.assertEqual([("-R" in c) for c in calls], [False, True])

    def test_all_failing_raises(self):
        def gh(cmd, **_k):
            raise RuntimeError("error connecting to api.github.com")

        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(RuntimeError):
                sw.collect_gha({}, self.repo(td), run_cmd=gh)


class RunTest(unittest.TestCase):
    CFG = {"judge": JUDGE, "collect": {}, "external": [{"id": "ext:hawk", "label": "外", "room": "000"}]}

    def jobs(self, at, result="ok"):
        return [{"job_id": "orca:aaaaaaaa", "kind": "orca", "label": "朝の定時", "room": "300", "owner": "隊長",
                 "plan": sw.orca_plan("0 9 * * *", "Asia/Tokyo"), "has_precheck": False, "first_seen": jst(2026, 12, 1),
                 "events": [{"at": at, "result": result, "seen": None, "woke": 1, "ref": f"orca run {at.day}", "why": None}]}]

    def test_apply_writes_files_and_rows(self):
        with tempfile.TemporaryDirectory() as td:
            repo, pushed = Path(td), []
            rows, meta = sw.run(self.CFG, apply=True, now=jst(2026, 12, 11, 12), repo=repo,
                                collectors={"orca": lambda: self.jobs(jst(2026, 12, 11, 9))},
                                writer_rows=lambda since: [], push=lambda r, m: pushed.append((r, m)))
            self.assertEqual(meta["counts"], {"green": 1, "yellow": 0, "red": 0, "black": 0, "white": 1})
            self.assertEqual(len(pushed[0][0]), 2)
            ops = json.loads((repo / ".jarvis_state" / "schedule_watch.json").read_text(encoding="utf-8"))
            self.assertTrue(all(r["status"] == "ok" for r in ops["rows"]))
            self.assertEqual((repo / ".jarvis_state" / "schedule_watch_night.txt").read_text(encoding="utf-8"), "")
            # 翌日の夜、走っていない → ⚫。315 の事前チェックには stopped として出る
            rows, meta = sw.run(self.CFG, apply=True, now=jst(2026, 12, 12, 22), repo=repo,
                                collectors={"orca": lambda: self.jobs(jst(2026, 12, 11, 9))},
                                writer_rows=lambda since: [], push=lambda r, m: None)
            self.assertEqual(meta["counts"]["black"], 1)
            ops = json.loads((repo / ".jarvis_state" / "schedule_watch.json").read_text(encoding="utf-8"))
            self.assertEqual([r["status"] for r in ops["rows"] if r["id"] == "orca:aaaaaaaa"], ["stopped"])
            self.assertIn("⚫1本（朝の定時）", meta["night_line"])
            self.assertEqual(sorted(meta["daily"]), ["2026-12-11", "2026-12-12"])
            self.assertEqual(meta["daily"]["2026-12-11"]["green"], 1)

    def test_failed_collection_keeps_previous_rows(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            kw = dict(repo=repo, writer_rows=lambda since: [], push=lambda r, m: None)
            sw.run(self.CFG, apply=True, now=jst(2026, 12, 11, 12), collectors={"orca": lambda: self.jobs(jst(2026, 12, 11, 9))}, **kw)

            def down():
                raise RuntimeError("orca が動いていない")

            rows, meta = sw.run(self.CFG, apply=True, now=jst(2026, 12, 11, 12, 30), collectors={"orca": down}, **kw)
            kept = [r for r in rows if r["job_id"] == "orca:aaaaaaaa"]
            # 確認先にアクセスできなかった回は 🟢 に数えない（⚪・連続日数0）
            self.assertEqual((kept[0]["state"], kept[0]["streak_days"]), ("white", 0))
            self.assertIn("収集できず（確かめられていない・前回は🟢）", kept[0]["note"])
            self.assertEqual(meta["counts"]["green"], 0)
            self.assertIn("orca", meta["errors"])
            # 続けて読めなくても書き方は変わらない。読めたら 🟢 に戻る
            rows, _ = sw.run(self.CFG, apply=True, now=jst(2026, 12, 11, 13), collectors={"orca": down}, **kw)
            self.assertIn("前回は🟢", [r for r in rows if r["job_id"] == "orca:aaaaaaaa"][0]["note"])
            rows, _ = sw.run(self.CFG, apply=True, now=jst(2026, 12, 11, 13, 30),
                             collectors={"orca": lambda: self.jobs(jst(2026, 12, 11, 9))}, **kw)
            self.assertEqual([r for r in rows if r["job_id"] == "orca:aaaaaaaa"][0]["state"], "green")

    def test_red_stays_red_when_unreachable(self):
        with tempfile.TemporaryDirectory() as td:
            kw = dict(repo=Path(td), writer_rows=lambda since: [], push=lambda r, m: None)
            sw.run(self.CFG, apply=True, now=jst(2026, 12, 11, 12), collectors={"orca": lambda: self.jobs(jst(2026, 12, 11, 9), "error")}, **kw)

            def down():
                raise RuntimeError("x")

            rows, _ = sw.run(self.CFG, apply=True, now=jst(2026, 12, 11, 12, 30), collectors={"orca": down}, **kw)
            self.assertEqual([r for r in rows if r["job_id"] == "orca:aaaaaaaa"][0]["state"], "red")

    def test_single_unreadable_workflow_is_not_green(self):
        job = {"job_id": "gha:a.yml", "kind": "gha", "label": "a.yml", "room": "300", "owner": None,
               "plan": sw.Plan([sw.cron_entry("0 0 * * *", UTC)]),
               "events": [{"at": jst(2026, 12, 11, 9), "result": "ok", "seen": None, "woke": None, "ref": "gh run 1", "why": None}]}
        with tempfile.TemporaryDirectory() as td:
            kw = dict(repo=Path(td), writer_rows=lambda since: [], push=lambda r, m: None)
            cfg = {**self.CFG, "external": []}
            rows, _ = sw.run(cfg, apply=True, now=jst(2026, 12, 11, 12), collectors={"gha": lambda: [dict(job)]}, **kw)
            self.assertEqual(rows[0]["state"], "green")
            rows, _ = sw.run(cfg, apply=True, now=jst(2026, 12, 11, 13, 30),
                             collectors={"gha": lambda: [{**job, "events": [], "fetch_failed": True}]}, **kw)
            self.assertEqual(rows[0]["state"], "white")
            self.assertIn("今回は確認先を読めなかった", rows[0]["note"])

    def test_external_job_leaves_white_once_it_writes(self):
        cfg = {**self.CFG, "external": [{"id": "ext:hawk", "label": "ホーク", "room": "000"},
                                        {"id": "ext:banto", "label": "番頭さんの巡回", "room": "000", "owner": "番頭さん"}]}
        beat = {"job_id": "ext:banto", "day": "2026-12-11", "runs": 1, "fails": 0, "seen": 7,
                "last_run_at": jst(2026, 12, 11, 5, 50).isoformat(), "last_result": "ok", "note": None}
        with tempfile.TemporaryDirectory() as td:
            kw = dict(repo=Path(td), collectors={}, push=lambda r, m: None)
            st = lambda rows: {r["job_id"]: r["state"] for r in rows}  # noqa: E731
            rows, _ = sw.run(cfg, apply=True, now=jst(2026, 12, 11, 5), writer_rows=lambda since: [], **kw)
            self.assertEqual(st(rows), {"ext:hawk": "white", "ext:banto": "white"})
            rows, _ = sw.run(cfg, apply=True, now=jst(2026, 12, 11, 6), writer_rows=lambda since: [beat], **kw)
            self.assertEqual(st(rows), {"ext:hawk": "white", "ext:banto": "green"})
            self.assertEqual([r["seen"] for r in rows if r["job_id"] == "ext:banto"], [7])
            # 書かなくなったら ⚪ に戻さず、1日半で ⚫（書き込み口の行が3日の窓から消えた後も）
            rows, _ = sw.run(cfg, apply=True, now=jst(2026, 12, 16, 6), writer_rows=lambda since: [], **kw)
            self.assertEqual(st(rows), {"ext:hawk": "white", "ext:banto": "black"})

    def test_external_child_id_inherits_room(self):
        cfg = {**self.CFG, "external": [{"id": "ext:banto", "label": "番頭さんの巡回", "room": "000", "owner": "番頭さん"}]}
        beat = {"job_id": "ext:banto-morning", "day": "2026-12-11", "runs": 1, "fails": 0, "seen": None,
                "last_run_at": jst(2026, 12, 11, 5, 50).isoformat(), "last_result": "ok", "note": None}
        other = {**beat, "job_id": "ext:someone"}
        with tempfile.TemporaryDirectory() as td:
            rows, _ = sw.run(cfg, apply=True, now=jst(2026, 12, 11, 6), repo=Path(td), collectors={},
                             writer_rows=lambda since: [beat, other], push=lambda r, m: None)
            got = {r["job_id"]: (r["state"], r["room"], r["owner"]) for r in rows}
            self.assertEqual(got, {"ext:banto-morning": ("green", "000", "番頭さん"), "ext:someone": ("green", None, None)})

    def test_absent_workflow_stays_white_between_github_calls(self):
        gone = {"job_id": "gha:local-only.yml", "kind": "gha", "label": "local-only.yml", "room": None, "owner": None,
                "plan": sw.Plan([sw.cron_entry("0 21 * * *", UTC)]), "events": []}
        with tempfile.TemporaryDirectory() as td:
            kw = dict(repo=Path(td), writer_rows=lambda since: [], push=lambda r, m: None)
            cfg = {**self.CFG, "external": []}
            rows, _ = sw.run(cfg, apply=True, now=jst(2026, 12, 11, 12),
                             collectors={"gha": lambda: [{**gone, "watch": False, "why": "GitHub にまだ無い"}]}, **kw)
            self.assertEqual(rows[0]["state"], "white")
            # 30分後は GitHub を呼ばない回（予定だけ読む）。⚪のまま
            rows, _ = sw.run(cfg, apply=True, now=jst(2026, 12, 11, 12, 30), collectors={"gha": lambda: [dict(gone)]}, **kw)
            self.assertEqual((rows[0]["state"], rows[0]["note"]), ("white", "GitHub にまだ無い"))
            # 次に呼んだ回で見つかれば、外れる
            rows, _ = sw.run(cfg, apply=True, now=jst(2026, 12, 11, 13, 30), collectors={"gha": lambda: [dict(gone)]}, **kw)
            self.assertEqual(rows[0]["state"], "green")

    def test_spooled_beat_is_merged_and_flushed(self):
        with tempfile.TemporaryDirectory() as td:
            repo, pushed = Path(td), []
            sp = repo / ".jarvis_state" / "schedule_watch" / "heartbeat_spool.jsonl"
            sp.parent.mkdir(parents=True)
            beat = hb.make_beat("orca:aaaaaaaa", "zero", 0, "対象なし", jst(2026, 12, 11, 9, 1))
            sp.write_text(json.dumps(beat, ensure_ascii=False) + "\n", encoding="utf-8")
            rows, _ = sw.run(self.CFG, apply=True, now=jst(2026, 12, 11, 12), repo=repo,
                             collectors={"orca": lambda: self.jobs(jst(2026, 12, 11, 9))},
                             writer_rows=lambda since: [], push=lambda r, m: pushed.extend(r))
            row = next(r for r in rows if r["job_id"] == "orca:aaaaaaaa")
            self.assertEqual((row["seen"], row["last_result"]), (0, "zero"))
            self.assertTrue(any(r["source"] == "writer" for r in pushed))
            self.assertFalse(sp.exists())


class HeartbeatTest(unittest.TestCase):
    def test_merge_adds_up(self):
        now = jst(2026, 12, 11, 20, 30)
        a = hb.merge_beat(None, hb.make_beat("launchd:jarvis.x", "ok", 12, None, now))
        b = hb.merge_beat(a, hb.make_beat("launchd:jarvis.x", "error", None, "途中で失敗", now))
        self.assertEqual((b["runs"], b["fails"], b["seen"], b["last_result"]), (2, 1, 12, "error"))

    def test_rejects_bad_input(self):
        now = jst(2026, 12, 11)
        for job, res in (("partner night", "ok"), ("launchd:x", "fine")):
            with self.assertRaises(ValueError):
                hb.make_beat(job, res, None, None, now)
        self.assertEqual(len(hb.make_beat("gha:a.yml", "ok", 1, "あ" * 200, now)["note"]), 80)

    def test_never_fails_the_caller(self):
        self.assertEqual(hb.main(["--job", "bad id", "--result", "ok"]), 0)
        self.assertEqual(hb.main([]), 0)
        self.assertEqual(hb.main(["--job", "gha:a.yml", "--result", "ok", "--dry-run"]), 0)


if __name__ == "__main__":
    unittest.main()
