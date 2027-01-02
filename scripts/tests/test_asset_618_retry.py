"""618: 同じ週の中で、失敗した物だけを次の日に取り直す（ネット・DB・ログインなし）。値はすべて架空。"""
from __future__ import annotations

import contextlib
import copy
import io
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_asset_618_retry as retry  # noqa: E402
import jarvis_asset_618_runtime as rt  # noqa: E402
import jarvis_portfolio_weekly as pw  # noqa: E402

MON, TUE = date(2027, 1, 4), date(2027, 1, 5)
OK = {"status": "ok", "value_jpy": 10}


def err(reason: str, **extra) -> dict:
    return {"status": "error", "reason": reason, "attempted_on": "2027-01-04", **extra}


def state(**sources) -> dict:
    return {"iso_week": "2027-W01", "collected_iso_week": "2027-W01", "ok": 5, "sources": sources,
            "finished_at": "2027-01-04T09:14:00+0900"}


class Policy(unittest.TestCase):
    def pick(self, today="2027-01-05", **sources):
        return retry.weekly_retry_targets(state(**sources), pw.ALL_TARGETS, today)

    def test_only_failures_and_only_next_day(self) -> None:
        src = {"sbi_index": err("exit 1"), "mhi_stock": OK, "sony_life": {"status": "skipped", "reason": "サービス停止中"}}
        self.assertEqual(self.pick(**src), ["sbi_index"])
        self.assertEqual(self.pick(today="2027-01-04", **src), [])

    def test_auth_failures_are_never_retried(self) -> None:
        for reason in ("MyAXA がログインを拒否しました（ID/パスワード不一致の表示）", "MyAXA が OTP を要求し、自動取得に失敗しました",
                       "あかつき証券: メール認証コードが通りませんでした", "試行過多により認証コードが一時ロックされています",
                       "MF 未ログイン。--save-session で", "HTTP 401", "login timeout",
                       "あかつき証券: ログインできていません（ログイン画面のまま）"):
            for target in ("axa_life", "akatsuki_bond", "bloomo", "sbi_index"):
                self.assertEqual(self.pick(**{target: err(reason)}), [], (target, reason))

    def test_direct_login_site_needs_a_known_harmless_reason_and_once_a_week(self) -> None:
        self.assertEqual(self.pick(axa_life=err("債券金額を抽出できませんでした")), [])
        timeout = "Timeout 45000ms exceeded at https://myweb.axa.co.jp/login"
        self.assertEqual(self.pick(axa_life=err(timeout)), ["axa_life"])
        self.assertEqual(self.pick(axa_life=err("vault_read_failed")), ["axa_life"])
        self.assertEqual(self.pick(axa_life=err(timeout, auto_retries=1)), [])

    def test_other_sources_stop_after_two(self) -> None:
        self.assertEqual(self.pick(sbi_index=err("x", auto_retries=1)), ["sbi_index"])
        self.assertEqual(self.pick(sbi_index=err("x", auto_retries=2)), [])

    def test_out_of_hours_can_be_retried_the_same_day(self) -> None:
        rec = {"status": "skipped", "reason": "MyAXA 積立金は 5:00–8:00 メンテナンス", "attempted_on": "2027-01-04"}
        self.assertEqual(self.pick(today="2027-01-04", axa_life=rec), ["axa_life"])

    def test_zaim_writer_follows_origin_but_its_own_failure_is_left_alone(self) -> None:
        origin = err("net::ERR_TIMED_OUT")
        self.assertEqual(self.pick(akatsuki_bond=origin, akatsuki_zaim={"status": "skipped", "reason": "dep"}),
                         ["akatsuki_bond", "akatsuki_zaim"])
        self.assertEqual(self.pick(akatsuki_bond=origin, akatsuki_zaim=err("exit=4")), ["akatsuki_bond"])
        self.assertEqual(self.pick(akatsuki_bond=OK, akatsuki_zaim=err("exit=4")), [])

    def test_breakdown_only_failure_refetches_that_account(self) -> None:
        s = {**state(sbi_index={**OK, "attempted_on": "2027-01-04"}, bloomo=OK), "holdings_failed": ["sbi_index"]}
        self.assertEqual(retry.weekly_retry_targets(s, pw.ALL_TARGETS, "2027-01-05"), ["sbi_index"])


class WeekPlan(unittest.TestCase):
    def plan(self, s, day=TUE):
        with patch.object(pw, "today_jst", lambda: day):
            return pw.week_plan(s)

    def test_new_week_is_full_even_after_partial_run(self) -> None:
        self.assertEqual(self.plan({**state(), "collected_iso_week": "2026-W53", "partial_scope": True})[0], "full")

    def test_manual_partial_run_does_not_trigger_full_again(self) -> None:
        self.assertEqual(self.plan({**state(sbi_index=OK), "partial_scope": True})[0], "skip")

    def test_state_from_before_this_change(self) -> None:
        old = {"iso_week": "2027-W01", "ok": 3, "partial_scope": False, "cloud_only": False,
               "finished_at": "2027-01-04T09:14:00+0900", "sources": {"mhi_stock": {"status": "error", "reason": "x"}}}
        self.assertEqual(self.plan(old), ("retry", ["mhi_stock"]))
        self.assertEqual(self.plan({**old, "partial_scope": True})[0], "full")
        self.assertEqual(self.plan({**old, "ok": 0})[0], "full")


class Collect(unittest.TestCase):
    """_collect_main を、取得器と保存を差し替えて通す。"""

    def run_week(self, prev, targets, *, auto, day=TUE, fetch=None, save_fail=(), **data):
        fetch = fetch or {}
        saved, kept = [], []

        def upsert(_sb, aid, *_a, **_k):
            if aid in save_fail:
                raise RuntimeError("db")
            saved.append(aid)

        names = {"axa_life": "fetch_axa", "sbi_index": "fetch_sbi", "mhi_stock": "fetch_mhi_zaim",
                 "akatsuki_bond": "fetch_akatsuki", "bloomo": "fetch_bloomo"}
        args = SimpleNamespace(force=False, cloud_only=False, dry_run=False, sony_only=False)
        with tempfile.TemporaryDirectory() as tmp, patch.object(rt.DecisionStore, "read", return_value=[]), \
                rt.Run("weekly", list(targets), Mock(), root=Path(tmp)) as run, contextlib.ExitStack() as stack:
            run.data.update({"auto_retry": auto, "restricted": auto, "explicit_scope": False, **data})
            add = stack.enter_context
            add(patch.object(pw, "today_jst", lambda: day))
            add(patch.object(pw, "load_state", return_value=copy.deepcopy(prev)))
            add(patch.object(pw, "save_state", side_effect=lambda s: kept.append(copy.deepcopy(s))))
            add(patch.object(pw, "upsert_snapshot", side_effect=upsert))
            add(patch.object(pw, "holdings_failures", return_value=[]))
            sub = add(patch.object(pw.subprocess, "run", return_value=SimpleNamespace(
                returncode=0, stdout='{"numeric_readbacks": {"a": {"status": "verified"}}}', stderr="")))
            for name in ("write_review", "upsert_sync_meta", "ingest_sony", "collect_tachibana_and_paper",
                         "upsert_akatsuki_holding"):
                add(patch.object(pw, name))
            add(patch.object(pw, "fetch_prudential_by_account", return_value={"status": "skipped"}))
            add(patch.object(pw, "collect_manual", return_value={"status": "skipped", "reason": "AS_OF"}))
            calls = {}
            for aid, name in names.items():
                result = fetch.get(aid, AssertionError("not requested: " + aid))
                calls[aid] = add(patch.object(pw, name, **(
                    {"side_effect": result} if isinstance(result, Exception) else {"return_value": result})))
            add(contextlib.redirect_stdout(io.StringIO()))
            add(contextlib.redirect_stderr(io.StringIO()))
            rc = pw._collect_main(args, run)
        return SimpleNamespace(rc=rc, saved=saved, states=kept, calls=calls, sub=sub)

    def test_auto_retry_touches_only_the_failed_source(self) -> None:
        prev = state(sbi_index=err("exit 1"), mhi_stock=OK, axa_life=err("ログインを拒否"))
        prev["asset_618"] = {"target_ids": ["mhi_stock", "sbi_index"],
                             "numeric_readbacks": {"portfolio_snapshots": {"mhi_stock": {"status": "verified"}}}}
        out = self.run_week(prev, ["sbi_index"], auto=True, fetch={"sbi_index": dict(OK)})
        self.assertEqual((out.rc, out.saved), (0, ["sbi_index"]))
        self.assertIn("--sbi-only", out.sub.call_args.args[0])  # 内訳も同じ日にそろえる
        last = out.states[-1]
        self.assertEqual({k: r["status"] for k, r in last["sources"].items()},
                         {"sbi_index": "ok", "mhi_stock": "ok", "axa_life": "error"})
        self.assertEqual(last["sources"]["sbi_index"]["auto_retries"], 1)
        self.assertEqual(last["collected_iso_week"], "2027-W01")
        self.assertIn("mhi_stock", last["asset_618"]["numeric_readbacks"]["portfolio_snapshots"])
        self.assertEqual(last["asset_618"]["target_ids"], ["mhi_stock", "sbi_index"])

    def test_attempt_is_recorded_before_touching_the_site(self) -> None:
        prev = state(axa_life=err("vault_read_failed"))
        out = self.run_week(prev, ["axa_life"], auto=True, fetch={"axa_life": RuntimeError("Timeout")})
        first = out.states[0]["sources"]["axa_life"]
        self.assertEqual((first["attempted_on"], first["auto_retries"]), ("2027-01-05", 1))
        self.assertEqual(out.rc, 1)
        wed = retry.weekly_retry_targets(out.states[-1], pw.ALL_TARGETS, "2027-01-06")
        self.assertEqual(wed, [])  # 直接ログインの取得元は週1回まで

    def test_stale_plan_is_dropped_under_the_lock(self) -> None:
        out = self.run_week(state(sbi_index=OK), ["sbi_index"], auto=True)
        self.assertEqual((out.rc, out.saved, out.states), (0, [], []))

    def test_full_week_continues_after_fetch_and_save_failures(self) -> None:
        prev = {**state(), "iso_week": "2026-W53", "collected_iso_week": "2026-W53"}
        fetch = {"axa_life": RuntimeError("boom"), "sbi_index": dict(OK), "mhi_stock": dict(OK),
                 "akatsuki_bond": RuntimeError("Timeout"), "bloomo": dict(OK)}
        out = self.run_week(prev, pw.ALL_TARGETS, auto=False, day=MON, fetch=fetch, save_fail=["sbi_index"])
        self.assertEqual(out.saved, ["mhi_stock", "bloomo"])
        last = out.states[-1]
        self.assertEqual(last["sources"]["sbi_index"]["reason"], "save_failed: RuntimeError")
        self.assertEqual(last["sources"]["liquidity_weekly"]["status"], "ok")
        self.assertEqual(last["collected_iso_week"], "2027-W01")
        # 翌日は、失敗した物だけ（直接ログインのアクサは理由が不明なので人の確認待ち）
        self.assertEqual(retry.weekly_retry_targets(last, pw.ALL_TARGETS, "2027-01-05"),
                         ["sbi_index", "akatsuki_bond", "akatsuki_zaim"])

    def test_same_week_second_run_does_nothing(self) -> None:
        out = self.run_week(state(sbi_index=OK), pw.ALL_TARGETS, auto=False)
        self.assertEqual((out.saved, out.states), ([], []))

    def test_manual_partial_run_keeps_other_failures_visible(self) -> None:
        prev = state(axa_life=err("ログインを拒否"), sbi_index=err("exit 1"), mhi_stock=OK)
        out = self.run_week(prev, ["sbi_index"], auto=False, fetch={"sbi_index": dict(OK)},
                            restricted=True, explicit_scope=True)
        last = out.states[-1]
        self.assertEqual(out.rc, 0)  # 頼まれた物は取れた
        self.assertEqual(last["sources"]["axa_life"]["status"], "error")
        self.assertEqual(last["sources"]["mhi_stock"]["status"], "reference")
        self.assertEqual(last["collected_iso_week"], "2027-W01")


class Entry(unittest.TestCase):
    def test_main_narrows_targets_to_failures(self) -> None:
        args = SimpleNamespace(only=None, retry_run=None, sony_only=False, cloud_only=False, dry_run=False,
                               force=False, run_id=None)
        original, seen = rt.Run, {}

        def collect(_args, run):
            seen.update(run.data)
            return 0

        with tempfile.TemporaryDirectory() as tmp, patch.object(rt.DecisionStore, "read", return_value=[]), \
                patch.object(pw, "parse_args", return_value=args), patch.object(pw, "load_private_env"), \
                patch.object(pw, "sb_client", return_value=Mock()), patch.object(pw, "today_jst", lambda: TUE), \
                patch.object(pw, "load_state", return_value=state(sbi_index=err("x"), mhi_stock=OK)), \
                patch.object(pw, "Run", side_effect=lambda *a, **k: original(*a, **k, root=Path(tmp))), \
                patch.object(pw, "_collect_main", side_effect=collect), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pw.main(), 0)
        self.assertEqual(seen["target_ids"], ["sbi_index"])
        self.assertTrue(seen["auto_retry"] and seen["restricted"])


if __name__ == "__main__":
    unittest.main()
