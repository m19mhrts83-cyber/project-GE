"""Tサイト履歴の定期取得の包み役（614・2026-11-25）。値はすべて架空。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import jarvis_vpoint_tsite_scheduled as ts  # noqa: E402

class ScheduleGuardTest(unittest.TestCase):
    def test_should_run(self):
        self.assertEqual(ts.should_run({}, "2099-01-24"), (True, "new_day"))
        self.assertEqual(ts.should_run({"date": "2099-01-23", "status": "ok"}, "2099-01-24"), (True, "new_day"))
        self.assertEqual(ts.should_run({"date": "2099-01-24", "status": "ok", "attempts": 1}, "2099-01-24")[0], False)
        self.assertEqual(ts.should_run({"date": "2099-01-24", "status": "auth_wait", "attempts": 1}, "2099-01-24")[0], False)
        self.assertEqual(ts.should_run({"date": "2099-01-24", "status": "failed", "attempts": 1}, "2099-01-24"), (True, "retry_today"))
        self.assertEqual(ts.should_run({"date": "2099-01-24", "status": "failed", "attempts": 2}, "2099-01-24"), (False, "attempts_exhausted"))

    def test_classify(self):
        self.assertEqual(ts.classify_failure(1, "RuntimeError: Gmail から Tサイト OTP を取得できませんでした", False), "auth_wait")
        self.assertEqual(ts.classify_failure(1, "ログイン未完了のままです url=x", False), "auth_wait")
        self.assertEqual(ts.classify_failure(1, "CDP 9236 not ready", False), "failed")
        self.assertEqual(ts.classify_failure(None, "", True), "failed")

    def test_readback(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "vpoint_tsite_history_20990124.json"
            p.write_text(json.dumps({"fetched_at": "2099-01-24T08:31:00+09:00", "key_entries": [{"date": "2099-01-05", "pt": 1}]}), encoding="utf-8")
            self.assertTrue(ts.history_readback_ok("2099-01-24", Path(d)))
            self.assertFalse(ts.history_readback_ok("2099-01-25", Path(d)))
            p.write_text(json.dumps({"fetched_at": "2099-01-23T08:31:00+09:00", "key_entries": [{"x": 1}]}), encoding="utf-8")
            self.assertFalse(ts.history_readback_ok("2099-01-24", Path(d)))

    def test_readback_balance_only_is_not_success(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "vpoint_tsite_history_20990124.json"
            base = {"fetched_at": "2099-01-24T08:31:00+09:00", "balance_pt": 1, "key_entries": []}
            p.write_text(json.dumps({**base, "history_rows": 0}), encoding="utf-8")
            self.assertFalse(ts.history_readback_ok("2099-01-24", Path(d)))
            p.write_text(json.dumps({**base, "history_rows": 3}), encoding="utf-8")
            self.assertTrue(ts.history_readback_ok("2099-01-24", Path(d)))

    def test_ops_text_has_no_secrets_and_signal(self):
        t = ts.ops_text("auth_wait", "2099-01-24", 1)
        self.assertIn("判定: 🟡", t)
        self.assertIn("判定: 🔴", ts.ops_text("failed", "2099-01-24", 2))


class HangTest(unittest.TestCase):
    """2026-12-24: 画面が消えた Mac で Chrome の描画が止まり、2回とも10分の時間切れ。"""

    SRC = (SCRIPTS / "jarvis_vpoint_tsite_fetch.py").read_text(encoding="utf-8")

    def test_timeout_closes_chrome_and_keeps_step(self):
        exc = ts.subprocess.TimeoutExpired("x", 1, output="📎 段: mypage\n残高 999\n📎 段: history_tab\n".encode())
        with mock.patch.object(ts.subprocess, "run", side_effect=exc), \
                mock.patch.object(ts, "stop_cdp_chrome") as stop:
            rc, out, timed_out = ts.run_fetch()
        self.assertEqual((rc, timed_out), (None, True))
        stop.assert_called_once()
        self.assertEqual(stop.call_args.args, (ts.FETCH_PROFILE, ts.FETCH_CDP_PORT))
        self.assertEqual(ts.last_step(out), "history_tab")

    def test_last_step_never_leaks_values(self):
        self.assertEqual(ts.last_step("📎 段: 残高 999\n"), "不明")
        self.assertEqual(ts.last_step(""), "不明")

    def test_profile_and_port_match_fetch(self):
        self.assertIn(f"CDP_PORT = {ts.FETCH_CDP_PORT}\n", self.SRC)
        self.assertIn(f'PROFILE = Path.home() / ".jarvis_state" / "{ts.FETCH_PROFILE.name}"', self.SRC)

    def test_fetch_has_no_unbounded_wheel(self):
        self.assertNotIn("mouse.wheel(", self.SRC)
        self.assertNotIn('goto(url', self.SRC)  # #point-history-tab/ へ移ると行が消える
        self.assertIn("frames_alive(page)", self.SRC)


class RecoveryTest(unittest.TestCase):
    """2026-12-28 アイテム589: 12/25 に取り直せたのに 🟢 が出ず、/kpi/red の赤が残っていた。"""

    LEGACY = {"date": "2099-01-24", "attempts": 2, "status": "failed",
              "updated_at": "2099-01-24T09:00:00+09:00", "ops_notified": True, "last_ok_at": None}

    def _close(self, state, histories, sent=True):
        with tempfile.TemporaryDirectory() as d:
            st = Path(d) / "run.json"
            st.write_text(json.dumps(state), encoding="utf-8")
            for i, h in enumerate(histories):
                (Path(d) / f"vpoint_tsite_history_2099012{i}.json").write_text(json.dumps(h), encoding="utf-8")
            with mock.patch.object(ts, "RUN_STATE", st), mock.patch.object(ts, "STATE_DIR", Path(d)), \
                    mock.patch.object(ts, "post_ops", return_value=sent) as post:
                got = [ts.close_recovered(), ts.close_recovered()]
            return got, post, json.loads(st.read_text(encoding="utf-8"))

    def test_green_once_after_manual_refetch(self):
        got, post, state = self._close(self.LEGACY, [{"fetched_at": "2099-01-25T04:29:07+09:00", "history_rows": 3, "balance_pt": 987654}])
        self.assertEqual(got, ["sent", "none"])
        post.assert_called_once()
        self.assertNotIn("987654", post.call_args.args[0])
        self.assertEqual((state["red_at"], state["status"]), (None, "failed"))

    def test_stays_red_without_newer_rows(self):
        old = {"fetched_at": "2099-01-24T08:59:59+09:00", "history_rows": 3}
        empty = {"fetched_at": "2099-01-25T04:29:07+09:00", "history_rows": 0, "key_entries": []}
        got, post, _ = self._close(self.LEGACY, [old, empty, [], {"history_rows": 3}])
        self.assertEqual(got, ["still_red", "still_red"])
        post.assert_not_called()

    def test_send_failure_is_retried_next_time(self):
        got, post, _ = self._close(self.LEGACY, [{"fetched_at": "2099-01-25T04:29:07+09:00", "history_rows": 3}], sent=False)
        self.assertEqual(got, ["send_failed", "send_failed"])

    def test_no_green_without_a_red(self):
        for state in ({}, {**self.LEGACY, "status": "auth_wait"}, {**self.LEGACY, "ops_notified": False}, {**self.LEGACY, "status": "ok"}):
            got, post, _ = self._close(state, [{"fetched_at": "2099-01-25T04:29:07+09:00", "history_rows": 3}])
            self.assertEqual(got, ["none", "none"])
            post.assert_not_called()

    def test_green_closes_the_same_red_card(self):
        import jarvis_red_streaks as R
        red = R.parse_message(ts.ops_text("failed", "2099-01-24", 2))
        green = R.parse_message(ts.recovered_text("2099-01-24T09:00:00+09:00", ts.datetime(2099, 1, 25, 4, 29, tzinfo=ts.JST)))
        self.assertEqual([o.color for o in red + green], ["red", "green"])
        self.assertEqual(red[0].key, green[0].key)
        self.assertEqual(R.signal_id(red[0].key), "035178e98103")  # 今の画面のカードと同じ ID のまま

    def test_routine_calls_it_only_when_applying(self):
        src = (SCRIPTS / "jarvis_vpoint_routine.py").read_text(encoding="utf-8")
        head, tail = src.split("tsite614.close_recovered()")
        self.assertIn("if args.apply and not args.dry_run:", head[-700:])


class ScheduleMainTest(unittest.TestCase):
    """main() の流れ。取得・通知・保存先はすべて差し替え（本番アクセスなし）。"""

    def _run(self, fetch_results, state=None, readback=True, vpass=None, env_text=""):
        self.vpass_calls = 0
        vpass_result = vpass if vpass is not None else {"status": "success", "code": "ok", "reason": "今回の取得・基準日が新しい"}

        def fake_vpass(started):
            self.vpass_calls += 1
            if isinstance(vpass_result, Exception):
                raise vpass_result
            return vpass_result

        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "none.env").write_text(env_text, encoding="utf-8")
            st = Path(d) / "run.json"
            if state is not None:
                st.write_text(json.dumps(state), encoding="utf-8")
            calls = {"fetch": 0, "post": 0}
            results = list(fetch_results)

            def fake_fetch():
                calls["fetch"] += 1
                return results.pop(0)

            def fake_post(text):
                calls["post"] += 1
                return True

            with mock.patch.object(ts, "RUN_STATE", st), \
                 mock.patch.object(ts, "PRIVATE_ENV", Path(d) / "none.env"), \
                 mock.patch.object(ts, "now_jst", return_value=__import__("datetime").datetime(2099, 1, 24, 8, 30, tzinfo=ts.JST)), \
                 mock.patch.object(ts, "run_fetch", side_effect=fake_fetch), \
                 mock.patch.object(ts, "post_ops", side_effect=fake_post), \
                 mock.patch.object(ts, "history_readback_ok", return_value=readback), \
                 mock.patch.object(ts, "run_vpass_balance", side_effect=fake_vpass), \
                 mock.patch.object(ts.time, "sleep"), \
                 mock.patch.dict(ts.os.environ, {}, clear=False):
                ts.os.environ.pop("JARVIS_VPOINT_TSITE_FETCH_DISABLE", None)
                ts.os.environ.pop("JARVIS_VPASS_BALANCE_DISABLE", None)
                rc = ts.main(["--retry-wait-sec", "0"])
            return rc, calls, json.loads(st.read_text(encoding="utf-8")) if st.exists() else {}

    def test_success_first_try(self):
        rc, calls, state = self._run([(0, "", False)])
        self.assertEqual((rc, calls["fetch"], calls["post"]), (0, 1, 0))
        self.assertEqual(state["status"], "ok")

    def test_retry_once_then_notify_once(self):
        rc, calls, state = self._run([(1, "CDP not ready", False), (1, "CDP not ready", False)])
        self.assertEqual((rc, calls["fetch"], calls["post"]), (1, 2, 1))  # 再試行は1回まで・通知は1回
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["attempts"], 2)

    def test_retry_succeeds(self):
        rc, calls, state = self._run([(1, "CDP not ready", False), (0, "", False)])
        self.assertEqual((rc, calls["fetch"], calls["post"]), (0, 2, 0))
        self.assertEqual(state["status"], "ok")

    def test_red_at_is_kept_then_closed_by_next_success(self):
        _, _, state = self._run([(1, "x", False), (1, "x", False)])
        self.assertEqual(state["red_at"], state["updated_at"])
        last_month = {**state, "date": "2098-12-24", "red_at": "2098-12-24T09:00:00+09:00"}
        with mock.patch.object(ts, "history_after", return_value=ts.datetime(2099, 1, 24, 8, 30, tzinfo=ts.JST)):
            rc, calls, state = self._run([(0, "", False)], state=last_month)
        self.assertEqual((rc, calls["post"], state["red_at"]), (0, 1, None))
        self.assertEqual(state["vpass"]["status"], "success")  # Vpass の記録で 🟢 済みの印を消さない
        self.assertIn("recovered_at", state)

    def test_auth_wait_stops_without_retry(self):
        rc, calls, state = self._run([(1, "Gmail から Tサイト OTP を取得できませんでした", False)])
        self.assertEqual((rc, calls["fetch"], calls["post"]), (1, 1, 1))
        self.assertEqual(state["status"], "auth_wait")

    def test_exit0_without_readback_is_not_success(self):
        rc, calls, state = self._run([(0, "", False), (0, "", False)], readback=False)
        self.assertEqual(rc, 1)
        self.assertEqual(state["status"], "failed")

    def test_skip_when_already_ok_today(self):
        rc, calls, _ = self._run([], state={"date": "2099-01-24", "status": "ok", "attempts": 1})
        self.assertEqual((rc, calls["fetch"]), (0, 0))

    def test_no_second_notice_same_day(self):
        rc, calls, state = self._run(
            [(1, "x", False)],
            state={"date": "2099-01-24", "status": "failed", "attempts": 1, "ops_notified": True},
        )
        self.assertEqual((rc, calls["fetch"], calls["post"]), (1, 1, 0))

    # ---- 同じ回の Vpass 残高（2026-12-02）
    def test_vpass_runs_once_right_after_tsite_success(self):
        rc, calls, state = self._run([(0, "", False)])
        self.assertEqual((rc, self.vpass_calls), (0, 1))
        self.assertEqual(state["vpass"]["status"], "success")
        self.assertEqual(state["status"], "ok")
        self.assertNotIn("balance", json.dumps(state))  # 残高の実額は run 状態に書かない

    def test_vpass_runs_after_a_retry_success_too(self):
        rc, calls, state = self._run([(1, "CDP not ready", False), (0, "", False)])
        self.assertEqual((rc, self.vpass_calls), (0, 1))

    def test_vpass_not_run_when_tsite_fails_or_waits(self):
        for results in ([(1, "CDP not ready", False), (1, "CDP not ready", False)],
                        [(1, "Gmail から Tサイト OTP を取得できませんでした", False)]):
            rc, calls, state = self._run(results)
            self.assertEqual((rc, self.vpass_calls), (1, 0))
            self.assertNotIn("vpass", state)  # 窓C の定例が従来どおり取り直す

    def test_vpass_failure_does_not_change_tsite_result(self):
        for v in ({"status": "failed", "code": "exit_1", "reason": "ログイン不可"},
                  {"status": "unverified", "code": "stale_file", "reason": "古い"},
                  RuntimeError("x")):
            rc, calls, state = self._run([(0, "", False)], vpass=v)
            self.assertEqual((rc, calls["post"]), (0, 0))  # 終了コード0・#ops に出さない
            self.assertEqual(state["status"], "ok")
            self.assertNotEqual(state["vpass"]["status"], "success")
        self.assertEqual(state["vpass"]["code"], "unexpected_error")

    def test_vpass_stop_switch(self):
        rc, calls, state = self._run([(0, "", False)], env_text="JARVIS_VPASS_BALANCE_DISABLE=1\n")
        self.assertEqual((rc, self.vpass_calls), (0, 0))
        self.assertNotIn("vpass", state)

    def test_vpass_not_rerun_on_skip(self):
        rc, calls, _ = self._run([], state={"date": "2099-01-24", "status": "ok", "attempts": 1})
        self.assertEqual(self.vpass_calls, 0)

    def test_dry_run_does_not_run_vpass(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(ts, "RUN_STATE", Path(d) / "run.json"), \
                 mock.patch.object(ts, "PRIVATE_ENV", Path(d) / "none.env"), \
                 mock.patch.object(ts, "run_fetch") as rf, \
                 mock.patch.object(ts, "run_vpass_balance") as rv:
                self.assertEqual(ts.main(["--dry-run"]), 0)
            rf.assert_not_called()
            rv.assert_not_called()


class RunVpassBalanceTest(unittest.TestCase):
    """子（実際の Vpass ログイン）はモック。成功の定義は定例と同じ assess_fetch。"""

    def run_it(self, rc, rec, started=None):
        import datetime as dt
        started = started or dt.datetime(2099, 1, 24, 8, 35, tzinfo=ts.JST)
        with tempfile.TemporaryDirectory() as d:
            if rec is not None:
                (Path(d) / "vpoint_vpass_balance.json").write_text(json.dumps(rec), encoding="utf-8")
            with mock.patch.object(ts, "STATE_DIR", Path(d)), \
                 mock.patch.object(ts.subprocess, "run", return_value=mock.Mock(returncode=rc)) as sp:
                out = ts.run_vpass_balance(started)
            return out, sp

    REC = {"ok": True, "fetched_at": "2099-01-24T08:36:00+09:00", "asof": "2099-01-24", "balance_pt": 1}

    def test_success_needs_fresh_record(self):
        out, sp = self.run_it(0, self.REC)
        self.assertEqual(out["status"], "success")
        self.assertIn("jarvis_vpass_balance_fetch.py", sp.call_args[0][0][-1])

    def test_exit0_with_old_file_is_not_success(self):
        out, _ = self.run_it(0, {**self.REC, "fetched_at": "2099-01-23T08:36:00+09:00"})
        self.assertEqual((out["status"], out["code"]), ("unverified", "stale_file"))

    def test_nonzero_and_missing(self):
        self.assertEqual(self.run_it(1, None)[0]["status"], "failed")
        self.assertEqual(self.run_it(0, None)[0]["status"], "unverified")

    def test_timeout_is_failed(self):
        import datetime as dt
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(ts, "STATE_DIR", Path(d)), \
             mock.patch.object(ts.subprocess, "run", side_effect=ts.subprocess.TimeoutExpired("x", 1)):
            out = ts.run_vpass_balance(dt.datetime(2099, 1, 24, 8, 35, tzinfo=ts.JST))
        self.assertEqual((out["status"], out["code"]), ("failed", "run_error"))


if __name__ == "__main__":
    unittest.main()
