"""jarvis_600_red_alert_precheck の単体テスト（架空の値だけ・実ファイル/gh/Slack に触れない）。"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_600_red_alert_precheck as m  # noqa: E402

JST = m.JST
NOON = datetime(2026, 12, 2, 12, 0, tzinfo=JST)
GOOD_RUN = {"conclusion": "success", "createdAt": "2026-12-02T01:00:00Z", "databaseId": 1}


def gh_ok(_wf):
    return [dict(GOOD_RUN)]


class Env:
    """一時ディレクトリに状態・ログの木を作る。"""

    def __init__(self, now=NOON, gh=gh_ok):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.state, self.logs = root / "state", root / "logs"
        self.state.mkdir()
        self.logs.mkdir()
        self.now, self.gh = now, gh
        for sub in ("jarvis_vpoint_routine", "jarvis_teiki", "jarvis_etc_rebate", "jarvis_card_benefit",
                    "jarvis_zaim", "jarvis_portfolio/asset618-runs"):
            (self.logs / sub).mkdir(parents=True)
        (self.state / "614_watch").mkdir()
        (self.state / "614_watch" / "runs.jsonl").write_text("")
        self.write_state("portfolio_weekly.json", {"sources": {}})
        self.write_state("zaim_bank_sync.json", {"stale": [], "ok": [{"sync_state": "alive"}]})
        self.write_state("zaim_bank_auto.json", {"attempts": {"a": {"ok": True, "reason": None}}})
        self.write_state("zaim_csv_weekly.json", {"last_ok": True, "last_error_kind": None})

    def close(self):
        self.tmp.cleanup()

    def ctx(self, now=None):
        return m.Ctx(self.state, self.logs, now or self.now, self.gh)

    def write_state(self, name, obj):
        (self.state / name).write_text(json.dumps(obj, ensure_ascii=False))

    def log(self, sub, name, text):
        (self.logs / sub / name).write_text(text)

    def argv(self, *args, now=None):
        out = ["--state-dir", str(self.state), "--log-root", str(self.logs)]
        out += ["--now", (now or self.now).isoformat()] + list(args)
        return out

    def main(self, *args, now=None):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return m.main(self.argv(*args, now=now), gh_runner=self.gh)

    def heartbeat(self):
        return json.loads((self.state / "red_alert_heartbeat.json").read_text())

    def events(self):
        return json.loads((self.state / "red_alert_events.json").read_text())

    def ledger(self):
        return json.loads((self.state / "red_alert_ledger.json").read_text())


class Base(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)


# ---------------------------------------------------------------- 判定の部品

class ClassifyLogTests(unittest.TestCase):
    def test_exit0_clean_is_good(self):
        self.assertEqual(m.classify_log("# start\nok\n# end exit=0\n"), "good")

    def test_end_ok_is_good(self):
        self.assertEqual(m.classify_log("# start\n# end ok 2026-12-01 12:02:03 +0900 push_ok=1\n"), "good")

    def test_nonzero_is_bad(self):
        self.assertEqual(m.classify_log("# start\n# end exit=1\n"), "bad")

    def test_no_end_line_is_neither(self):
        # portfolio の週次ログのように、終わっても `# end` が無いログは成功とも失敗とも言わない
        self.assertEqual(m.classify_log("# start\n" + "x\n" * 500), "neutral")

    def test_empty_log_is_not_success(self):
        self.assertEqual(m.classify_log(""), "neutral")

    def test_exit0_with_traceback_does_not_count_as_success(self):
        self.assertEqual(m.classify_log("Traceback (most recent call last):\n  boom\n# end exit=0\n"), "neutral")

    def test_exit0_with_manual_marker_does_not_count_as_success(self):
        self.assertEqual(m.classify_log("【要手動】x\n# end exit=0\n"), "neutral")

    def test_failed_none_words_do_not_trigger(self):
        # 『failed: なし』『失敗: 0』に反応しない（grep で fail を数える落とし穴）
        self.assertEqual(m.classify_log("failed: なし\n失敗: 0\nfails=なし\n# end exit=0\n"), "good")

    def test_unknown_end_format_is_neutral(self):
        self.assertEqual(m.classify_log("# end md_rc=0 db_rc=0\n"), "neutral")

    def test_last_end_wins(self):
        self.assertEqual(m.classify_log("# end exit=1\n# end exit=0\n"), "good")


class AssessSeriesTests(unittest.TestCase):
    def a(self, items):
        return m.assess_series(items, NOON, employee="615", base_id="x", what="テスト")

    def t(self, hours):
        return NOON - timedelta(hours=hours)

    def test_empty(self):
        d = self.a([])
        self.assertEqual((d.events, d.clears), ([], set()))

    def test_single_recent_failure_waits_for_retry(self):
        self.assertEqual(self.a([(self.t(1), "bad", "w")]).events, [])

    def test_single_old_failure_is_rule1(self):
        ev = self.a([(self.t(7), "bad", "w")]).events
        self.assertEqual([(e.rule, e.event_id) for e in ev], [(1, "x:failed")])

    def test_two_failures_is_rule1_even_if_recent(self):
        ev = self.a([(self.t(1), "bad", "w1"), (self.t(2), "bad", "w2")]).events
        self.assertEqual([e.rule for e in ev], [1])

    def test_three_failures_is_rule2_only(self):
        ev = self.a([(self.t(1), "bad", "a"), (self.t(2), "bad", "b"), (self.t(3), "bad", "c")]).events
        self.assertEqual([(e.rule, e.event_id) for e in ev], [(2, "x:streak3")])

    def test_success_in_between_breaks_streak(self):
        ev = self.a([(self.t(1), "bad", "a"), (self.t(2), "good", "b"), (self.t(3), "bad", "c"),
                     (self.t(4), "bad", "d")]).events
        self.assertEqual(ev, [])

    def test_latest_good_clears(self):
        d = self.a([(self.t(1), "good", "a"), (self.t(8), "bad", "b")])
        self.assertEqual(d.events, [])
        self.assertIn("x:failed", d.clears)

    def test_neutral_does_not_clear_or_count(self):
        d = self.a([(self.t(1), "neutral", "a"), (self.t(8), "bad", "b")])
        self.assertEqual([e.rule for e in d.events], [1])
        self.assertEqual(d.clears, set())

    def test_login_is_rule4_and_not_counted_in_streak(self):
        d = self.a([(self.t(1), "login", "a"), (self.t(2), "bad", "b"), (self.t(3), "bad", "c")])
        self.assertEqual([e.rule for e in d.events], [4])


# ---------------------------------------------------------------- 各元の検出

class GhaTests(Base):
    def test_success_is_quiet(self):
        d = m.detect_gha(self.env.ctx())
        self.assertEqual(d.events, [])
        self.assertEqual(d.errors, [])

    def test_gh_failure_is_a_source_error_not_silence(self):
        self.env.gh = lambda wf: None
        d = m.detect_gha(self.env.ctx())
        self.assertEqual(d.events, [])
        self.assertEqual(len(d.errors), 2)

    def test_old_failure_without_later_success_is_red(self):
        self.env.gh = lambda wf: [{"conclusion": "failure", "createdAt": "2026-12-01T20:00:00Z", "databaseId": 9}]
        ev = m.detect_gha(self.env.ctx()).events
        self.assertTrue(all(e.rule == 1 for e in ev) and len(ev) == 2)

    def test_failure_fixed_by_later_success_is_not_red(self):
        self.env.gh = lambda wf: [
            {"conclusion": "success", "createdAt": "2026-12-02T02:00:00Z", "databaseId": 2},
            {"conclusion": "failure", "createdAt": "2026-12-01T20:00:00Z", "databaseId": 1}]
        d = m.detect_gha(self.env.ctx())
        self.assertEqual(d.events, [])
        self.assertIn("gha:zaim-finance-sync.yml:failed", d.clears)

    def test_cancelled_and_in_progress_are_ignored(self):
        self.env.gh = lambda wf: [{"conclusion": "cancelled", "createdAt": "2026-12-01T00:00:00Z", "databaseId": 3},
                                  {"conclusion": None, "status": "in_progress", "createdAt": "2026-12-02T02:50:00Z"}]
        self.assertEqual(m.detect_gha(self.env.ctx()).events, [])

    def test_three_failures_in_a_row_is_rule2(self):
        self.env.gh = lambda wf: [{"conclusion": "failure", "createdAt": f"2026-12-0{i}T00:00:00Z", "databaseId": i}
                                  for i in (2, 1)] + [{"conclusion": "timed_out", "createdAt": "2026-11-30T00:00:00Z",
                                                       "databaseId": 0}]
        self.assertTrue(all(e.rule == 2 for e in m.detect_gha(self.env.ctx()).events))


class LogJobTests(Base):
    def test_recent_failed_log_waits_then_goes_red(self):
        self.env.log("jarvis_teiki", "run_20261202_113000.log", "# end exit=1\n")
        self.assertEqual(m.detect_log_jobs(self.env.ctx()).events, [])
        self.env.log("jarvis_teiki", "run_20261202_050000.log", "# end exit=1\n")  # 2回続けて
        ev = m.detect_log_jobs(self.env.ctx()).events
        self.assertEqual([(e.employee, e.rule) for e in ev], [("614", 1)])

    def test_old_failure_then_clean_success_clears(self):
        self.env.log("jarvis_teiki", "run_20261201_050000.log", "# end exit=1\n")
        self.env.log("jarvis_teiki", "run_20261202_050000.log", "# end exit=0\n")
        d = m.detect_log_jobs(self.env.ctx())
        self.assertEqual(d.events, [])
        self.assertIn("log:jarvis_teiki:failed", d.clears)

    def test_logs_without_end_line_are_not_evidence(self):
        self.env.log("jarvis_teiki", "run_20261201_050000.log", "# end exit=1\n")
        self.env.log("jarvis_teiki", "run_20261202_050000.log", "")  # 0バイト
        d = m.detect_log_jobs(self.env.ctx())
        self.assertEqual([e.rule for e in d.events], [1])
        self.assertEqual(d.clears, set())

    def test_missing_log_dir_is_a_source_error(self):
        (self.env.logs / "jarvis_card_benefit").rmdir()
        self.assertTrue(any("jarvis_card_benefit" in e for e in m.detect_log_jobs(self.env.ctx()).errors))

    def test_failures_older_than_lookback_are_ignored(self):
        self.env.log("jarvis_teiki", "run_20261120_050000.log", "# end exit=1\n")
        self.assertEqual(m.detect_log_jobs(self.env.ctx()).events, [])


class ExcludeUnconfirmedTests(Base):
    LINE = "【要手動】Zaim に登録済みだが『集計に含めない』を確認できない（再登録しない）: 2026-12-01 増収 ¥123,456 / x\n"

    def test_marker_is_rule3_occurrence(self):
        self.env.log("jarvis_zaim", "weekly_20261201_120005.log", self.LINE + "# end exit=0\n")
        ev = m.detect_exclude_unconfirmed(self.env.ctx()).events
        self.assertEqual([(e.employee, e.rule, e.kind) for e in ev], [("613", 3, "occurrence")])
        self.assertEqual(ev[0].event_id, "613:exclude_unconfirmed:weekly_20261201_120005")

    def test_amount_is_never_copied_into_the_event(self):
        self.env.log("jarvis_portfolio", "weekly_20261202_051341.log", self.LINE)
        ev = m.detect_exclude_unconfirmed(self.env.ctx()).events[0]
        self.assertNotIn("123", json.dumps(ev.__dict__, ensure_ascii=False))

    def test_no_marker_no_event(self):
        self.env.log("jarvis_zaim", "weekly_20261201_120005.log", "# end ok\n")
        self.assertEqual(m.detect_exclude_unconfirmed(self.env.ctx()).events, [])


class Detect614Tests(Base):
    def write_runs(self, rows):
        (self.env.state / "614_watch" / "runs.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    @staticmethod
    def mkrun(hour, stages, outcome, dry=False, system="vpoint", day=2):
        t = f"2026-12-{day:02d}T{hour:02d}:00:00+09:00"
        return {"run_id": f"r{day}{hour}", "dry_run": dry, "started_at": t, "ended_at": t,
                "systems": {system: {"outcome": outcome,
                                     "stages": {k: {"status": v, "detail": "", "error_code": None}
                                                for k, v in stages.items()}}}}

    def test_save_verify_unverified_is_rule3(self):
        self.write_runs([self.mkrun(9, {"save": "success", "save_verify": "unverified"}, "partial")])
        ev = m.detect_614_runs(self.env.ctx()).events
        self.assertIn(("614:vpoint:save_verify", 3), [(e.event_id, e.rule) for e in ev])

    def test_save_verify_success_clears(self):
        self.write_runs([self.mkrun(9, {"save_verify": "success"}, "success"),
                         self.mkrun(8, {"save_verify": "failed"}, "failed")])
        d = m.detect_614_runs(self.env.ctx())
        self.assertEqual(d.events, [])
        self.assertIn("614:vpoint:save_verify", d.clears)

    def test_skipped_save_verify_is_not_evidence_either_way(self):
        self.write_runs([self.mkrun(9, {"save_verify": "skipped"}, "skipped")])
        d = m.detect_614_runs(self.env.ctx())
        self.assertEqual((d.events, d.clears), ([], set()))

    def test_display_failure_is_yellow(self):
        self.write_runs([self.mkrun(9, {"save": "success", "save_verify": "success", "display": "failed"}, "partial")])
        d = m.detect_614_runs(self.env.ctx())
        self.assertEqual(d.events, [])
        self.assertEqual(d.yellow_ignored, {"614_display_failed_runs": 1})

    def test_dry_run_is_not_counted(self):
        self.write_runs([self.mkrun(9, {"fetch": "failed"}, "failed", dry=True)])
        self.assertEqual(m.detect_614_runs(self.env.ctx()).events, [])

    def test_stage_failure_three_times_is_rule2(self):
        self.write_runs([self.mkrun(h, {"fetch": "failed"}, "failed") for h in (9, 10, 11)])
        self.assertIn(2, [e.rule for e in m.detect_614_runs(self.env.ctx()).events])

    def test_login_failure_is_rule4(self):
        row = self.mkrun(9, {"fetch": "failed"}, "failed")
        row["systems"]["vpoint"]["stages"]["fetch"]["error_code"] = "login_required"
        self.write_runs([row])
        self.assertEqual([e.rule for e in m.detect_614_runs(self.env.ctx()).events], [4])

    def test_missing_runs_file_is_error(self):
        (self.env.state / "614_watch" / "runs.jsonl").unlink()
        self.assertTrue(m.detect_614_runs(self.env.ctx()).errors)

    def test_broken_last_line_is_error(self):
        p = self.env.state / "614_watch" / "runs.jsonl"
        p.write_text(json.dumps(self.mkrun(9, {"fetch": "success"}, "success")) + "\n{broken")
        self.assertTrue(m.detect_614_runs(self.env.ctx()).errors)

    def test_incidents_three_in_a_row(self):
        p = self.env.state / "614_watch" / "incidents.jsonl"
        p.write_text("\n".join(json.dumps({"event": "occurred", "key": "k1", "incident_id": str(i)})
                               for i in range(3)))
        ev = m.detect_614_incidents(self.env.ctx()).events
        self.assertEqual([(e.rule, e.event_id) for e in ev], [(2, "614:incident:k1")])

    def test_incidents_reset_clears_count(self):
        p = self.env.state / "614_watch" / "incidents.jsonl"
        rows = [{"event": "occurred", "key": "k1"}] * 3 + [{"event": "reset", "key": "k1"}]
        p.write_text("\n".join(json.dumps(r) for r in rows))
        d = m.detect_614_incidents(self.env.ctx())
        self.assertEqual(d.events, [])
        self.assertIn("614:incident:", d.auth_prefixes)

    def test_incidents_broken_line_is_not_treated_as_recovered(self):
        p = self.env.state / "614_watch" / "incidents.jsonl"
        p.write_text("{broken\n")
        d = m.detect_614_incidents(self.env.ctx())
        self.assertTrue(d.errors)
        self.assertEqual(d.auth_prefixes, set())


class Detect618Tests(Base):
    def put(self, name, **kw):
        base = {"run_id": name, "status": "complete", "started_at": "2026-12-02T01:00:00+00:00", "results": {}}
        base.update(kw)
        (self.env.logs / "jarvis_portfolio" / "asset618-runs" / f"{name}.json").write_text(json.dumps(base))

    def test_complete_and_partial_are_fine(self):
        self.put("a", status="partial")
        d = m.detect_618_runs(self.env.ctx())
        self.assertEqual(d.events, [])

    def test_failed_old_run_is_rule1(self):
        self.put("a", status="failed", started_at="2026-12-01T20:00:00+00:00")
        self.assertEqual([e.rule for e in m.detect_618_runs(self.env.ctx()).events], [1])

    def test_running_for_hours_is_interrupted(self):
        self.put("a", status="running", started_at="2026-12-01T20:00:00+00:00")
        self.assertEqual([e.rule for e in m.detect_618_runs(self.env.ctx()).events], [1])

    def test_fresh_running_is_not_a_problem(self):
        self.put("a", status="running", started_at="2026-12-02T02:30:00+00:00")
        self.assertEqual(m.detect_618_runs(self.env.ctx()).events, [])

    def test_pending_readback_is_rule3(self):
        self.put("a", numeric_readbacks={"portfolio_snapshots": {"x": {"status": "pending"},
                                                                "y": {"status": "verified"}}})
        ev = m.detect_618_runs(self.env.ctx()).events
        self.assertEqual([(e.event_id, e.rule) for e in ev], [("618:readback", 3)])

    def test_verified_and_not_collected_are_fine_and_clear(self):
        self.put("a", numeric_readbacks={"portfolio_snapshots": {"x": {"status": "verified"},
                                                                "y": {"status": "not_collected"}}})
        d = m.detect_618_runs(self.env.ctx())
        self.assertEqual(d.events, [])
        self.assertIn("618:readback", d.clears)

    def test_missing_dir_is_error(self):
        (self.env.logs / "jarvis_portfolio" / "asset618-runs").rmdir()
        self.assertTrue(m.detect_618_runs(self.env.ctx()).errors)

    def test_login_reason_is_rule4_but_maintenance_is_not(self):
        self.env.write_state("portfolio_weekly.json", {"sources": {
            "svc_a": {"status": "skipped", "reason": "外部サービス未ログイン"},
            "svc_b": {"status": "skipped", "reason": "外部サービスがメンテナンス中（時間をおいて再実行）"},
            "svc_c": {"status": "error", "reason": "liquidity_partially_uncollected"},
            "svc_d": {"status": "ok", "note": "ログイン済み"}}})
        d = m.detect_618_sources(self.env.ctx())
        self.assertEqual([e.event_id for e in d.events], ["618:login:svc_a"])
        self.assertEqual(d.yellow_ignored, {"618_sources_skipped_or_error": 2})

    def test_broken_sources_file_is_error(self):
        (self.env.state / "portfolio_weekly.json").write_text("{")
        d = m.detect_618_sources(self.env.ctx())
        self.assertTrue(d.errors)
        self.assertEqual(d.auth_prefixes, set())


class Detect613Tests(Base):
    def test_needs_reauth_is_rule4_and_sync_stopped_is_yellow(self):
        self.env.write_state("zaim_bank_sync.json", {"stale": [{"sync_state": "sync_stopped"},
                                                              {"sync_state": "needs_reauth"}], "ok": []})
        d = m.detect_613_state(self.env.ctx())
        self.assertEqual([(e.event_id, e.rule) for e in d.events], [("613:bank_reauth", 4)])
        self.assertEqual(d.yellow_ignored["613_sync_stopped"], 1)

    def test_auto_login_reason(self):
        self.env.write_state("zaim_bank_auto.json", {"attempts": {
            "a": {"ok": False, "reason": "login failed"}, "b": {"ok": False, "reason": "not found"}}})
        ev = m.detect_613_state(self.env.ctx()).events
        self.assertEqual([e.event_id for e in ev], ["613:bank_auto_login"])

    def test_csv_weekly_failure_rules(self):
        self.env.write_state("zaim_csv_weekly.json", {"last_ok": False, "last_error_kind": "timeout",
                                                      "last_error_at": "2026-12-02T01:00:00+09:00"})
        self.assertEqual([e.rule for e in m.detect_613_state(self.env.ctx()).events], [1])
        self.env.write_state("zaim_csv_weekly.json", {"last_ok": False, "last_error_kind": "login_expired",
                                                      "last_error_at": "2026-12-02T01:00:00+09:00"})
        self.assertEqual([e.rule for e in m.detect_613_state(self.env.ctx()).events], [4])

    def test_category_autofix_failure_is_yellow_only(self):
        self.env.write_state("zaim_money_apply_last.json", {"ok_n": 0, "fail_n": 2})
        d = m.detect_613_state(self.env.ctx())
        self.assertEqual(d.events, [])
        self.assertEqual(d.yellow_ignored["613_category_autofix_failed"], 2)

    def test_unreadable_state_is_error_not_silence(self):
        (self.env.state / "zaim_bank_sync.json").write_text("{")
        d = m.detect_613_state(self.env.ctx())
        self.assertTrue(any("zaim_bank_sync" in e for e in d.errors))
        self.assertNotIn("613:bank_reauth", d.auth_prefixes)


# ---------------------------------------------------------------- 控え・出力・終了コード

class AutoRecoveryWaitTests(Base):
    """松野さんの操作が要らない復旧待ちは知らせない（アイテム889）。要る物は今までどおり。"""

    def login_sources(self, **ids):
        self.env.write_state("portfolio_weekly.json", {"sources": {
            sid: {"status": "error", "reason": "MF 未ログイン" if sid == "bloomo" else "外部サービスが追加認証を要求"}
            for sid in ids}})

    def test_auto_relogin_source_is_held_and_manual_source_is_not(self):
        self.login_sources(bloomo=1, svc_manual=1)
        d = m.detect_618_sources(self.env.ctx())
        hold = {e.event_id: e.hold_sec for e in d.events}
        self.assertEqual(hold, {"618:login:bloomo": 6 * 3600, "618:login:svc_manual": 0})

    def test_auto_relogin_wait_is_not_emitted_then_emitted_after_grace(self):
        self.login_sources(bloomo=1)
        self.assertEqual(self.env.main("check"), 1)  # 見え始め: 知らせない
        hb = self.env.heartbeat()
        self.assertEqual((hb["result"], hb["emitted_count"], hb["open_unnotified"]), ("ok_none", 0, 0))
        self.assertEqual(hb["yellow_ignored"].get("auto_recovery_wait"), 1)
        self.assertFalse((self.env.state / "red_alert_events.json").exists())
        # 猶予の内（5時間半）は引き続き知らせない。猶予を過ぎても直らなければ人の操作が要る🔴として出す
        self.assertEqual(self.env.main("check", now=NOON + timedelta(hours=5, minutes=30)), 1)
        self.assertEqual(self.env.main("check", now=NOON + timedelta(hours=6, minutes=1)), 0)
        e = self.env.events()["events"][0]
        self.assertEqual((e["employee"], e["rule"]), ("618", 4))
        self.assertNotIn("auto_recovery_wait", self.env.heartbeat()["yellow_ignored"])

    def test_recovery_within_grace_never_notifies(self):
        self.login_sources(bloomo=1)
        self.env.main("check")
        self.env.write_state("portfolio_weekly.json", {"sources": {"bloomo": {"status": "ok"}}})
        self.assertEqual(self.env.main("check", now=NOON + timedelta(hours=4)), 1)
        self.assertEqual(self.env.main("check", now=NOON + timedelta(hours=8)), 1)
        self.assertFalse((self.env.state / "red_alert_events.json").exists())
        self.assertEqual([ep["state"] for ep in self.env.ledger()["episodes"].values()], ["resolved"])

    def test_manual_login_source_is_emitted_at_once(self):
        self.login_sources(svc_manual=1)
        self.assertEqual(self.env.main("check"), 0)
        self.assertEqual(self.env.events()["events"][0]["rule"], 4)

    def test_held_episode_does_not_make_night_hold_result(self):
        self.login_sources(bloomo=1)
        night = NOON.replace(hour=23, minute=30)
        self.env.main("check", now=night)
        self.assertEqual(self.env.heartbeat()["result"], "ok_none")

    def test_old_ledger_without_hold_field_is_unchanged(self):
        ep = {"hold_sec": 0, "first_seen": m.iso(NOON)}
        self.assertFalse(m.is_held({k: v for k, v in ep.items() if k != "hold_sec"}, NOON))
        self.assertTrue(m.is_held({"hold_sec": 60, "first_seen": m.iso(NOON)}, NOON + timedelta(seconds=59)))
        self.assertFalse(m.is_held({"hold_sec": 60, "first_seen": m.iso(NOON)}, NOON + timedelta(seconds=60)))


class CheckFlowTests(Base):
    def make_red(self):
        self.env.write_state("zaim_bank_sync.json", {"stale": [{"sync_state": "needs_reauth"}]})

    def test_nothing_new_exit1_and_heartbeat(self):
        self.assertEqual(self.env.main("check"), 1)
        hb = self.env.heartbeat()
        self.assertEqual((hb["result"], hb["exit_code"], hb["emitted_count"]), ("ok_none", 1, 0))
        self.assertTrue(hb["verdict"].startswith("判定:"))
        self.assertEqual(hb["last_run_at"], m.iso(NOON))

    def test_default_command_is_check(self):
        self.assertEqual(self.env.main(), 1)

    def test_new_red_exit0_writes_events_ledger_heartbeat(self):
        self.make_red()
        self.assertEqual(self.env.main("check"), 0)
        ev = self.env.events()
        self.assertEqual(len(ev["events"]), 1)
        e = ev["events"][0]
        self.assertEqual((e["employee"], e["rule"], e["previously_offered"]), ("613", 4, False))
        self.assertTrue(e["dedupe_token"].startswith("R-"))
        self.assertEqual(e["key"], "613|613:bank_reauth|2026-12-02")
        self.assertEqual(self.env.heartbeat()["result"], "ok_events")
        self.assertEqual(self.env.ledger()["episodes"][e["key"]]["offered_count"], 1)

    def test_not_confirmed_event_is_offered_again_with_flag_but_not_marked(self):
        self.make_red()
        self.env.main("check")
        self.assertEqual(self.env.main("check", now=NOON + timedelta(minutes=30)), 0)
        e = self.env.events()["events"][0]
        self.assertTrue(e["previously_offered"])
        self.assertIsNone(self.env.ledger()["episodes"][e["key"]]["notified_at"])

    def test_mark_notified_stops_repeats(self):
        self.make_red()
        self.env.main("check")
        key = self.env.events()["events"][0]["key"]
        self.assertEqual(self.env.main("mark-notified", "--key", key, "--post-ref", "slack:T1:C1::post-abc123"), 0)
        self.assertEqual(self.env.main("check", now=NOON + timedelta(minutes=30)), 1)
        self.assertEqual(self.env.ledger()["episodes"][key]["post_ref"], "slack:T1:C1::post-abc123")

    def test_mark_notified_needs_a_post_ref(self):
        self.make_red()
        self.env.main("check")
        key = self.env.events()["events"][0]["key"]
        for ref in ("", "ok", "unknown", "has space"):
            self.assertEqual(self.env.main("mark-notified", "--key", key, "--post-ref", ref), 3)
        self.assertIsNone(self.env.ledger()["episodes"][key]["notified_at"])

    def test_mark_notified_unknown_key_writes_nothing(self):
        self.make_red()
        self.env.main("check")
        key = self.env.events()["events"][0]["key"]
        rc = self.env.main("mark-notified", "--key", key, "--key", "nope", "--post-ref", "slack:T1:C1::post-abc123")
        self.assertEqual(rc, 3)
        self.assertIsNone(self.env.ledger()["episodes"][key]["notified_at"])

    def test_recovery_then_recurrence_is_new(self):
        self.make_red()
        self.env.main("check")
        key1 = self.env.events()["events"][0]["key"]
        self.env.main("mark-notified", "--key", key1, "--post-ref", "slack:T1:C1::post-abc123")
        self.env.write_state("zaim_bank_sync.json", {"stale": [], "ok": [{"sync_state": "alive"}]})
        self.assertEqual(self.env.main("check", now=NOON + timedelta(hours=1)), 1)
        self.assertEqual(self.env.ledger()["episodes"][key1]["state"], "resolved")
        self.make_red()
        self.assertEqual(self.env.main("check", now=NOON + timedelta(hours=2)), 0)
        key2 = self.env.events()["events"][0]["key"]
        self.assertNotEqual(key1, key2)
        self.assertFalse(self.env.events()["events"][0]["previously_offered"])

    def test_recurrence_next_day_gets_new_day_key(self):
        self.make_red()
        self.env.main("check")
        key1 = self.env.events()["events"][0]["key"]
        self.env.main("mark-notified", "--key", key1, "--post-ref", "slack:T1:C1::post-abc123")
        self.env.write_state("zaim_bank_sync.json", {"stale": []})
        self.env.main("check", now=NOON + timedelta(hours=1))
        self.make_red()
        self.assertEqual(self.env.main("check", now=NOON + timedelta(days=1)), 0)
        self.assertEqual(self.env.events()["events"][0]["key"], "613|613:bank_reauth|2026-12-03")

    def test_persisting_condition_is_not_renotified_the_next_day(self):
        self.make_red()
        self.env.main("check")
        key = self.env.events()["events"][0]["key"]
        self.env.main("mark-notified", "--key", key, "--post-ref", "slack:T1:C1::post-abc123")
        self.assertEqual(self.env.main("check", now=NOON + timedelta(days=1)), 1)

    def test_condition_without_recovery_evidence_stays_open(self):
        # 失敗したログが日替わりで窓から外れても、『直った』とは扱わない
        self.env.log("jarvis_teiki", "run_20261202_020000.log", "# end exit=1\n")
        self.assertEqual(self.env.main("check"), 0)
        key = self.env.events()["events"][0]["key"]
        self.env.main("mark-notified", "--key", key, "--post-ref", "slack:T1:C1::post-abc123")
        later = NOON + timedelta(days=5)
        self.env.main("check", now=later)
        self.assertEqual(self.env.ledger()["episodes"][key]["state"], "open")

    def test_quiet_hours_hold_until_morning(self):
        self.make_red()
        night = datetime(2026, 12, 2, 23, 30, tzinfo=JST)
        self.assertEqual(self.env.main("check", now=night), 1)
        hb = self.env.heartbeat()
        self.assertEqual(hb["result"], "hold_night")
        self.assertEqual(hb["open_unnotified"], 1)
        self.assertFalse((self.env.state / "red_alert_events.json").exists())
        self.assertEqual(self.env.main("check", now=datetime(2026, 12, 3, 6, 59, tzinfo=JST)), 1)
        self.assertEqual(self.env.main("check", now=datetime(2026, 12, 3, 7, 0, tzinfo=JST)), 0)
        self.assertEqual(self.env.ledger()["episodes"][self.env.events()["events"][0]["key"]]["day"], "2026-12-02")

    def test_quiet_boundaries(self):
        self.assertFalse(m.in_quiet_hours(datetime(2026, 12, 2, 21, 59, tzinfo=JST)))
        self.assertTrue(m.in_quiet_hours(datetime(2026, 12, 2, 22, 0, tzinfo=JST)))
        self.assertTrue(m.in_quiet_hours(datetime(2026, 12, 2, 6, 59, tzinfo=JST)))
        self.assertFalse(m.in_quiet_hours(datetime(2026, 12, 2, 7, 0, tzinfo=JST)))

    def test_offers_stop_after_max_and_are_reported(self):
        self.make_red()
        for i in range(m.MAX_OFFERS):
            self.assertEqual(self.env.main("check", now=NOON + timedelta(minutes=30 * i)), 0)
        self.assertEqual(self.env.main("check", now=NOON + timedelta(minutes=30 * m.MAX_OFFERS)), 1)
        self.assertEqual(len(self.env.heartbeat()["stuck_offers"]), 1)

    def test_corrupt_ledger_fails_loudly_and_is_not_overwritten(self):
        self.make_red()
        (self.env.state / "red_alert_ledger.json").write_text("{not json")
        self.assertEqual(self.env.main("check"), 2)
        hb = self.env.heartbeat()
        self.assertEqual((hb["result"], hb["exit_code"]), ("failed", 2))
        self.assertTrue(hb["verdict"].startswith("判定: 見張り失敗"))
        self.assertEqual((self.env.state / "red_alert_ledger.json").read_text(), "{not json")
        self.assertFalse((self.env.state / "red_alert_events.json").exists())

    def test_wrong_shape_ledger_fails(self):
        (self.env.state / "red_alert_ledger.json").write_text('{"episodes": []}')
        self.assertEqual(self.env.main("check"), 2)

    def test_source_errors_are_left_in_heartbeat_not_silenced(self):
        (self.env.state / "portfolio_weekly.json").write_text("{")
        self.assertEqual(self.env.main("check"), 1)
        hb = self.env.heartbeat()
        self.assertEqual(hb["result"], "partial")
        self.assertTrue(any("portfolio_weekly" in e for e in hb["source_errors"]))

    def test_heartbeat_write_failure_is_not_exit0(self):
        self.make_red()
        with mock.patch.object(m, "write_heartbeat", return_value=False):
            self.assertEqual(self.env.main("check"), 2)

    def test_unexpected_exception_is_exit2_with_heartbeat(self):
        with mock.patch.object(m, "run_detectors", side_effect=RuntimeError("boom")):
            self.assertEqual(self.env.main("check"), 2)
        self.assertEqual(self.env.heartbeat()["result"], "failed")

    def test_detector_exception_is_recorded_as_source_error(self):
        def boom(ctx):
            raise ValueError("x")
        with mock.patch.object(m, "DETECTORS", (("boom", boom),)):
            self.assertEqual(self.env.main("check"), 1)
        self.assertEqual(self.env.heartbeat()["result"], "partial")

    def test_events_file_has_no_amounts_or_account_text(self):
        self.env.log("jarvis_zaim", "weekly_20261201_120005.log",
                     "【要手動】Zaim に登録済みだが『集計に含めない』を確認できない（再登録しない）: 増収 ¥987,654 / x\n")
        self.assertEqual(self.env.main("check"), 0)
        text = (self.env.state / "red_alert_events.json").read_text()
        for needle in ("987", "¥"):
            self.assertNotIn(needle, text)
        self.assertNotIn("987", (self.env.state / "red_alert_ledger.json").read_text())

    def test_exit0_requires_real_event_not_just_files(self):
        # ファイルがあること・heartbeat があることは『🔴あり』の証拠にならない
        self.assertEqual(self.env.main("check"), 1)
        self.assertEqual(self.env.main("check", now=NOON + timedelta(minutes=30)), 1)

    def test_baseline_marks_existing_so_first_run_is_quiet(self):
        self.make_red()
        self.assertEqual(self.env.main("baseline"), 0)
        self.assertEqual(self.env.main("check"), 1)
        ep = next(iter(self.env.ledger()["episodes"].values()))
        self.assertTrue(ep["post_ref"].startswith("baseline:"))

    def test_dry_run_writes_nothing(self):
        self.make_red()
        self.assertEqual(self.env.main("check", "--dry-run"), 0)
        self.assertEqual(sorted(p.name for p in self.env.state.iterdir() if p.name.startswith("red_alert")), [])

    def test_status_reports_failure_as_nonzero(self):
        self.assertEqual(self.env.main("status"), 2)  # heartbeat がまだ無い＝動いた証拠なし
        self.env.main("check")
        self.assertEqual(self.env.main("status"), 0)

    def test_heartbeat_keeps_last_ok_across_a_failure(self):
        self.env.main("check")
        ok_at = self.env.heartbeat()["last_ok_at"]
        (self.env.state / "red_alert_ledger.json").write_text("{bad")
        self.env.main("check", now=NOON + timedelta(hours=1))
        hb = self.env.heartbeat()
        self.assertEqual((hb["result"], hb["last_ok_at"]), ("failed", ok_at))
        self.assertIsNotNone(hb["last_failed_at"])

    def test_bad_arguments_are_not_confused_with_none(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(m.main(["--bogus"]), 3)
            self.assertEqual(m.main(self.env.argv("mark-notified")), 3)


if __name__ == "__main__":
    unittest.main()
