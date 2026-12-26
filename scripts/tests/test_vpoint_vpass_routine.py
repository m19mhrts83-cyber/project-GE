"""614 Vpass 残高の定例組み込み（2026-12-02）。値はすべて架空。

実際の Vpass へのログイン・取得はしない（子プロセス run_py はモック）。state・ログは一時フォルダ。
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_614_display as display614  # noqa: E402
import jarvis_614_ops as ops614  # noqa: E402
import jarvis_614_runlog as runlog614  # noqa: E402
import jarvis_vpass_balance_fetch as vb  # noqa: E402
import jarvis_vpoint_routine as rt  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
NOW = datetime(2099, 1, 25, 9, 40, tzinfo=JST)


def rec(fetched_at="2099-01-25T09:41:00+09:00", asof="2099-01-25", bal=1234, ok=True, tsite_check=None):
    return {
        "ok": ok, "fetched_at": fetched_at, "asof": asof, "balance_pt": bal,
        "nearest_expiry": "2099-03-31", "source": "vpass_mypage",
        "tsite_check": tsite_check or {
            "tsite_asof": "2099-01-24", "tsite_balance_pt": 1200, "same_day": False, "match": None,
            "reason": "基準日が違う（Vpass 2099-01-25 / Tサイト 2099-01-24）ので照合しない",
        },
    }


class AssessFetchTest(unittest.TestCase):
    NB = NOW.replace(microsecond=0)

    def a(self, **kw):
        base = dict(returncode=0, error=None, rec=rec(), not_before=self.NB)
        base.update(kw)
        return vb.assess_fetch(**base)

    def test_success_needs_fresh_fetch_and_fresh_asof(self):
        r = self.a()
        self.assertEqual((r["status"], r["code"]), ("success", "ok"))

    def test_exit0_with_no_file_is_not_success(self):
        r = self.a(rec=None)
        self.assertEqual((r["status"], r["code"]), ("unverified", "no_record"))

    def test_exit0_with_old_file_is_not_success(self):
        r = self.a(rec=rec(fetched_at="2099-01-24T09:00:00+09:00"))
        self.assertEqual((r["status"], r["code"]), ("unverified", "stale_file"))

    def test_missing_fetched_at_is_unverified(self):
        r = self.a(rec={**rec(), "fetched_at": ""})
        self.assertEqual(r["status"], "unverified")

    def test_nonzero_exit_is_failed_with_reason(self):
        for code in (1, 2, 3, 4, 5, 6, 7, 9):
            r = self.a(returncode=code)
            self.assertEqual((r["status"], r["code"]), ("failed", f"exit_{code}"))
            self.assertTrue(r["reason"])

    def test_run_error_is_failed(self):
        r = self.a(returncode=None, error="timeout: x")
        self.assertEqual((r["status"], r["code"]), ("failed", "run_error"))

    def test_unreadable_record_is_failed(self):
        self.assertEqual(self.a(rec=rec(asof=None))["status"], "failed")
        self.assertEqual(self.a(rec=rec(bal=None))["status"], "failed")
        self.assertEqual(self.a(rec=rec(ok=False))["status"], "failed")
        self.assertEqual(self.a(rec=rec(asof="bad"))["code"], "bad_asof")

    def test_old_asof_is_partial(self):
        r = self.a(rec=rec(asof="2099-01-20"))
        self.assertEqual((r["status"], r["code"]), ("partial", "asof_stale"))
        self.assertIn("2099-01-20", r["reason"])

    def test_asof_within_two_days_is_ok(self):
        self.assertEqual(self.a(rec=rec(asof="2099-01-23"))["status"], "success")
        self.assertEqual(self.a(rec=rec(asof="2099-01-22"))["status"], "partial")

    def test_future_asof_is_partial(self):
        self.assertEqual(self.a(rec=rec(asof="2099-01-27"))["code"], "asof_in_future")

    def test_reason_never_contains_balance(self):
        for r in (self.a(), self.a(rec=rec(asof="2099-01-10")), self.a(rec=rec(fetched_at="2099-01-01T00:00:00+09:00"))):
            self.assertNotIn("1234", r["reason"])

    def test_report_text(self):
        ok = vb.fetch_text_for_report(rec(), self.a())
        self.assertIn("1234pt", ok)
        self.assertIn("基準日 2099-01-25", ok)
        self.assertIn("Tサイト履歴の基準日 2099-01-24", ok)
        self.assertIn("基準日が違うので照合せず", ok)
        ng = vb.fetch_text_for_report(None, self.a(rec=None))
        self.assertIn("unverified", ng)
        self.assertNotIn("pt", ng)

    def test_compare_label(self):
        self.assertEqual(vb.compare_label({"match": True}), "一致")
        self.assertEqual(vb.compare_label({"match": False}), "同日だが残高が違う")
        self.assertEqual(vb.compare_label({"same_day": False}), "基準日が違うので照合せず")
        self.assertEqual(vb.compare_label(None), "照合できず")


class VpassDueTest(unittest.TestCase):
    def due(self, prev, **kw):
        base = dict(in_window=True, force=False)
        base.update(kw)
        return rt.vpass_due(prev, NOW, **base)

    def test_outside_window(self):
        self.assertEqual(self.due(None, in_window=False), (False, "窓C外"))

    def test_first_time_and_new_month(self):
        self.assertTrue(self.due(None)[0])
        self.assertTrue(self.due({"status": "success", "checked_at": "2098-12-26T09:00:00+09:00"})[0])

    def test_success_this_month_is_not_repeated(self):
        self.assertEqual(self.due({"status": "success", "checked_at": "2099-01-26T09:00:00+09:00"})[1], "今月は取得済み")

    def test_failed_earlier_this_month_retries_next_day(self):
        self.assertTrue(self.due({"status": "failed", "checked_at": "2099-01-24T09:00:00+09:00"})[0])

    def test_tried_today_is_not_retried_unless_forced(self):
        prev = {"status": "failed", "checked_at": "2099-01-25T08:00:00+09:00"}
        self.assertEqual(self.due(prev), (False, "今日は試行済み"))
        self.assertTrue(self.due(prev, force=True)[0])

    def test_transient_failure_is_retried_once_the_same_day(self):
        prev = {"status": "failed", "code": "exit_1", "checked_at": "2099-01-25T05:15:00+09:00"}
        self.assertTrue(self.due(prev)[0])  # tries_today の無い古い記録は1回とみなす
        self.assertFalse(self.due({**prev, "tries_today": 2})[0])
        self.assertFalse(self.due({**prev, "checked_at": "2099-01-25T09:00:00+09:00"})[0])  # 1時間あける

    def test_login_failure_is_not_retried_the_same_day(self):
        for code in ("exit_2", "exit_5", "exit_6"):
            prev = {"status": "failed", "code": code, "checked_at": "2099-01-25T05:15:00+09:00"}
            self.assertFalse(self.due(prev)[0], code)


class ExitCodeTest(unittest.TestCase):
    def test_exception_to_code(self):
        class TimeoutError(Exception):  # playwright と同じ名前の別の型
            pass
        for exc, code in ((vb.NotLoggedIn("x"), 6), (vb.NoCredentials("x"), 5), (TimeoutError("x"), 7),
                          (RuntimeError("Vpass アクセス集中（ログイン後）"), 4), (RuntimeError("CDP 9231 not ready"), 1)):
            self.assertEqual(vb.exit_code_for(exc), code)

    def test_main_reports_code_and_kind(self):
        err = io.StringIO()
        with mock.patch.object(vb, "scrape_mypage_text", side_effect=ValueError("x")), contextlib.redirect_stderr(err):
            self.assertEqual(vb.main([]), 1)
        self.assertEqual(vb.failure_kind(err.getvalue()), "ValueError")
        self.assertIsNone(vb.failure_kind("⚠️ 何か"))

    def test_only_login_reasons_look_like_login_to_the_600_watch(self):
        import jarvis_600_red_alert_precheck as ra
        hit = {c for c, reason in vb._EXIT_REASONS.items() if ra.LOGIN_RE.search(f"vpass_exit_{c} {reason}")}
        self.assertEqual(hit, {vb.EXIT_NO_CREDENTIALS, vb.EXIT_NOT_LOGGED_IN})


class RoutineVpassTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sd = Path(self.tmp.name)
        p = mock.patch.dict(os.environ, {
            "JARVIS_STATE_DIR": str(self.sd),
            "JARVIS_614_LOG_DIR": str(self.sd / "614_watch"),
            "JARVIS_614_EMERGENCY_DIR": str(self.sd / "emergency"),
        })
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("JARVIS_614_GLOBAL_STOP", None)
        self.monthly = self.sd / "vpoint_monthly.json"
        self.vfile = self.sd / rt.VPASS_BALANCE_PATH_NAME
        self.env_file = self.sd / "none.env"
        self.monthly.write_text(json.dumps({"disabled": False}))
        self.calls = []
        self.vpass = {"returncode": 0, "write": rec()}  # 子の動き（write=None なら何も書かない）
        self.grant_quality = "success"
        for patcher in (
            mock.patch.object(rt.display614, "sync_and_verify",
                              lambda ids, **kw: {"push": "success", "display": "success", "attempts": 1,
                                                 "mismatches": [], "error": ""}),
            mock.patch.object(rt.ops614, "flush_pending", lambda **kw: {}),
            mock.patch.object(rt.ops614, "notify_ops", lambda **kw: {"status": "sent"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake_run_py(self, args, *, timeout=300):
        self.calls.append(args)
        joined = " ".join(args)
        if "jarvis_vpass_balance_fetch" in joined:
            if self.vpass.get("error"):
                return {"ok": False, "error": self.vpass["error"]}
            if self.vpass.get("write") is not None:
                self.vfile.write_text(json.dumps(self.vpass["write"]))
            rc = self.vpass["returncode"]
            return {"ok": rc == 0, "returncode": rc, "stdout_tail": "", "stderr_tail": self.vpass.get("stderr", "")}
        if "jarvis_vpoint_monthly_check" in joined:
            cur = json.loads(self.monthly.read_text())
            if self.grant_quality == "success":
                cur["last_check_c"] = rt.month_key(self.now)
            cur["last_result_c"] = {"grant_summary": {
                "quality": self.grant_quality, "quality_reason": "テスト", "source_note": "n",
                "history_asof": "2099-01-24"}}
            self.monthly.write_text(json.dumps(cur))
        return {"ok": True, "returncode": 0, "stdout_tail": "", "stderr_tail": ""}

    def run_routine(self, *flags, now=NOW):
        self.now = now
        self_now = now

        class FakeDT(datetime):
            @classmethod
            def now(cls, tz=None):
                return self_now

        out = io.StringIO()
        with mock.patch.object(rt, "MONTHLY_PATH", self.monthly), \
                mock.patch.object(rt, "CADENCE_PATH", self.sd / "c.json"), \
                mock.patch.object(rt, "TEIKI_PATH", self.sd / "t.json"), \
                mock.patch.object(rt, "PRIVATE_ENV", self.env_file), \
                mock.patch.object(rt, "STATE_DIR", self.sd), \
                mock.patch.object(rt, "datetime", FakeDT), \
                mock.patch.object(rt, "run_py", self.fake_run_py), \
                mock.patch.object(sys, "argv", ["x", "--skip-teiki", "--skip-cadence", *flags]), \
                contextlib.redirect_stdout(out):
            rc = rt.main()
        text = out.getvalue()
        self.report = json.loads(text[text.rindex("\n{") + 1:]) if "\n{" in text else json.loads(text)
        self.stdout = text
        return rc

    def state(self):
        return json.loads(self.monthly.read_text())

    def vpass_calls(self):
        return [a for a in self.calls if any("jarvis_vpass_balance_fetch" in x for x in a)]

    def slack_note(self):
        for a in self.calls:
            if any("jarvis_points_rebate_slack_report" in x for x in a):
                return a[a.index("--note") + 1]
        return None

    def vpass_stage(self):
        return runlog614.read_runs()[-1]["systems"]["vpass_balance"]["stages"]["fetch"]

    # ---- 成功
    def test_success_records_balance_asof_and_reports_them(self):
        self.assertEqual(self.run_routine("--apply", "--push"), 0)
        v = self.state()["vpass_balance"]
        self.assertEqual((v["status"], v["balance_pt"], v["asof"]), ("success", 1234, "2099-01-25"))
        self.assertEqual(v["tsite_check"]["tsite_asof"], "2099-01-24")
        self.assertEqual(self.vpass_stage()["status"], "success")
        self.assertIn("Vpass残高 1234pt・基準日 2099-01-25", self.stdout)
        self.assertIn("Tサイト履歴の基準日 2099-01-24", self.slack_note())
        self.assertEqual(self.state()["last_check_c"], "2099-01")  # 付与サマリの月印は別に付く
        self.assertFalse(any(a["id"] == "vpass_balance" for a in self.state()["jarvis_asks"]))

    # ---- 成功にしない
    def _assert_not_success(self, status, code):
        self.assertEqual(self.run_routine("--apply", "--push"), 0)  # 定例本線は止めない
        v = self.state()["vpass_balance"]
        self.assertEqual((v["status"], v["code"]), (status, code))
        self.assertTrue(v["reason"])
        self.assertEqual(self.vpass_stage()["status"], status)
        self.assertNotEqual(self.vpass_stage()["status"], "success")
        self.assertTrue(any(a["id"] == "vpass_balance" for a in self.state()["jarvis_asks"]))
        self.assertIn(status, self.stdout)
        return v

    def test_exit0_but_no_file_is_unverified(self):
        self.vpass = {"returncode": 0, "write": None}
        v = self._assert_not_success("unverified", "no_record")
        self.assertNotIn("balance_pt", v)

    def test_exit0_but_old_file_is_not_success_and_old_balance_is_not_kept(self):
        self.vpass = {"returncode": 0, "write": None}
        self.vfile.write_text(json.dumps(rec(fetched_at="2099-01-10T09:00:00+09:00", asof="2099-01-10", bal=777)))
        v = self._assert_not_success("unverified", "stale_file")
        self.assertNotIn("balance_pt", v)
        self.assertNotIn("777", json.dumps(self.state()["vpass_balance"]))

    def test_login_failure_is_failed_and_grant_summary_is_unaffected(self):
        self.vpass = {"returncode": 1, "write": None}
        self._assert_not_success("failed", "exit_1")
        self.assertEqual(self.state()["last_check_c"], "2099-01")

    def test_unreadable_page_is_failed(self):
        self.vpass = {"returncode": 2, "write": None}
        self._assert_not_success("failed", "exit_2")

    def test_runner_error_is_failed(self):
        self.vpass = {"error": "timeout: x"}
        self._assert_not_success("failed", "run_error")

    def test_old_asof_is_partial_but_shows_values(self):
        self.vpass = {"returncode": 0, "write": rec(asof="2099-01-15")}
        v = self._assert_not_success("partial", "asof_stale")
        self.assertEqual(v["asof"], "2099-01-15")

    def test_unexpected_exception_does_not_stop_routine(self):
        with mock.patch.object(rt, "fetch_vpass_balance", side_effect=ValueError("x")):
            self.assertEqual(self.run_routine("--apply"), 0)
        self.assertEqual(self.state()["vpass_balance"]["code"], "unexpected_error")
        self.assertEqual(self.state()["last_check_c"], "2099-01")

    # ---- 取りに行かない
    def test_dry_run_does_not_log_in(self):
        self.assertEqual(self.run_routine("--dry-run"), 0)
        self.assertEqual(self.vpass_calls(), [])
        self.assertTrue(self.report["auto"]["vpass_balance"]["planned"])
        self.assertEqual(self.report["auto"]["vpass_balance"]["status"], "dry_run_or_no_apply")
        self.assertNotIn("vpass_balance", self.state())

    def test_outside_window_does_not_log_in(self):
        self.run_routine("--apply", now=datetime(2099, 1, 10, 9, 40, tzinfo=JST))
        self.assertEqual(self.vpass_calls(), [])
        self.assertEqual(self.report["auto"]["vpass_balance"]["reason"], "窓C外")

    def test_success_this_month_is_not_repeated(self):
        self.monthly.write_text(json.dumps({"disabled": False, "vpass_balance": {
            "status": "success", "checked_at": "2099-01-25T08:00:00+09:00", "balance_pt": 1}}))
        self.run_routine("--apply", now=datetime(2099, 1, 26, 9, 40, tzinfo=JST))
        self.assertEqual(self.vpass_calls(), [])
        self.assertEqual(self.state()["vpass_balance"]["balance_pt"], 1)  # 試行しない日は前回分を残す

    def test_transient_failure_today_is_retried_and_counted(self):
        self.monthly.write_text(json.dumps({"disabled": False, "vpass_balance": {
            "status": "failed", "code": "exit_1", "checked_at": "2099-01-25T05:15:00+09:00"}}))
        self.vpass = {"returncode": 7, "write": None, "stderr": "⚠️ x\n📎 失敗の種類: TimeoutError\n"}
        self.run_routine("--apply")
        v = self.state()["vpass_balance"]
        self.assertEqual((len(self.vpass_calls()), v["code"], v["tries_today"]), (1, "exit_7", 2))
        self.assertIn("TimeoutError", v["reason"])
        self.run_routine("--apply", now=datetime(2099, 1, 25, 12, 0, tzinfo=JST))
        self.assertEqual(len(self.vpass_calls()), 1)  # 3回目は無い

    def test_login_failure_today_is_not_retried_same_day(self):
        self.monthly.write_text(json.dumps({"disabled": False, "vpass_balance": {
            "status": "failed", "code": "exit_6", "checked_at": "2099-01-25T08:00:00+09:00"}}))
        self.run_routine("--apply")
        self.assertEqual(self.vpass_calls(), [])
        self.assertIn("今日は試行済み", self.stdout)

    def test_failed_yesterday_is_retried(self):
        self.monthly.write_text(json.dumps({"disabled": False, "vpass_balance": {
            "status": "failed", "code": "exit_1", "checked_at": "2099-01-24T08:00:00+09:00"}}))
        self.run_routine("--apply")
        self.assertEqual(len(self.vpass_calls()), 1)
        self.assertEqual(self.state()["vpass_balance"]["status"], "success")

    def test_fresh_file_from_today_is_reused_without_login(self):
        self.vfile.write_text(json.dumps(rec(fetched_at="2099-01-25T07:00:00+09:00")))
        self.run_routine("--apply")
        self.assertEqual(self.vpass_calls(), [])
        v = self.state()["vpass_balance"]
        self.assertEqual((v["status"], v["reused_today"]), ("success", True))

    def test_record_from_24th_is_adopted_without_login(self):
        # Tサイト定期取得（24日）と同じ回に取れた記録＝同日の照合が成り立つ。25日の定例は再ログインしない
        same_day = {"tsite_asof": "2099-01-24", "tsite_balance_pt": 1234, "same_day": True, "match": True, "reason": "一致"}
        self.vfile.write_text(json.dumps(rec(fetched_at="2099-01-24T08:36:00+09:00", asof="2099-01-24",
                                             tsite_check=same_day)))
        self.run_routine("--apply", "--push")
        self.assertEqual(self.vpass_calls(), [])
        v = self.state()["vpass_balance"]
        self.assertEqual((v["status"], v["reused_today"], v["adopted_from"]), ("success", False, "2099-01-24"))
        self.assertTrue(v["tsite_check"]["match"])
        self.assertIn("2099-01-24 の取得を採用", v["reason"])
        self.assertIn("照合: 一致", self.stdout)
        self.assertEqual(self.vpass_stage()["status"], "success")

    def test_record_before_24th_is_not_adopted(self):
        self.vpass = {"returncode": 0, "write": rec()}
        self.vfile.write_text(json.dumps(rec(fetched_at="2099-01-23T08:36:00+09:00", asof="2099-01-23", bal=777)))
        self.run_routine("--apply")
        self.assertEqual(len(self.vpass_calls()), 1)  # 24日に取れていない＝従来どおり窓Cで取り直す
        self.assertEqual(self.state()["vpass_balance"]["balance_pt"], 1234)

    def test_failed_24th_record_is_retaken_in_window_c(self):
        # 24日の取得が基準日古いで部分成功相当なら採用しない（成功の定義は変えない）
        self.vfile.write_text(json.dumps(rec(fetched_at="2099-01-24T08:36:00+09:00", asof="2099-01-15", bal=777)))
        self.run_routine("--apply")
        self.assertEqual(len(self.vpass_calls()), 1)
        self.assertEqual(self.state()["vpass_balance"]["status"], "success")

    def test_adopt_window_helpers(self):
        self.assertEqual(rt.vpass_adopt_from(datetime(2099, 1, 27, 9, 40, tzinfo=JST)), datetime(2099, 1, 24, tzinfo=JST))
        self.assertEqual(rt.vpass_adopt_from(datetime(2099, 1, 10, 9, 40, tzinfo=JST)), datetime(2099, 1, 10, tzinfo=JST))

    def test_stop_switch(self):
        self.env_file.write_text("JARVIS_VPASS_BALANCE_DISABLE=1\n")
        self.run_routine("--apply")
        self.assertEqual(self.vpass_calls(), [])
        self.assertEqual(self.report["auto"]["vpass_balance"]["reason"], "disabled")

    def test_vpass_failure_does_not_count_as_vpoint_success_or_failure(self):
        self.vpass = {"returncode": 1, "write": None}
        self.run_routine("--apply", "--push")
        run = runlog614.read_runs()[-1]
        self.assertEqual(run["systems"]["vpass_balance"]["outcome"], "failed")
        self.assertEqual(run["systems"]["vpoint"]["stages"]["fetch"]["status"], "success")  # 付与サマリは別


if __name__ == "__main__":
    unittest.main()
