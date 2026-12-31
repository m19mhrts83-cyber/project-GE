#!/usr/bin/env python3
"""Zaim 連携 KPI（アイテム366）: 画面の全口座を分母にした数え方。架空の値だけ。ネットワーク不要。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_zaim_link_kpi as kpi  # noqa: E402

NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=kpi.JST)

CFG = {
    "default_stale_days": 12,
    "accounts": [
        {"id": "a", "label": "架空銀行A", "match": "★架空銀行A"},
        {"id": "b", "label": "架空カードB", "match": "CARD B", "online_match": ["架空カードB"]},
        {"id": "c", "label": "架空銀行C", "match": "★架空銀行C"},
        {"id": "h", "label": "架空銀行H（束の中）", "match": "★架空銀行H"},
        {"id": "x", "label": "連携しない口座", "match": "架空連携不可", "unlinkable": True},
    ],
}


def acc(website, account="", updated="2026-12-07T10:00:00+0900", **kw):
    row = {"website": website, "account": account, "last_updated": updated, "auto_unsupported": False,
           "notice": None, "group": "3日以内に更新予定", "periodic_only": False, "link_broken": False}
    row.update(kw)
    return row


SNAP = {
    "status": "ok",
    "fetched_at": "2026-12-08T09:00:00+0900",
    "accounts": [
        acc("架空銀行A", "★架空銀行A 本店"),
        acc("架空カードB", "架空カードB ほか2件"),
        acc("架空銀行C", "★架空銀行C 支店", "2026-11-18T09:00:00+0900", group="更新再開の操作待ち",
            notice="ログインの有効期限が切れました。"),
        acc("架空ポイントP", "", "2026-11-26T10:00:00+0900", group="更新再開の操作待ち", link_broken=True,
            notice="ログイン情報に誤りがありました。連携設定からログイン情報を修正してください。"),
        acc("架空電子マネー", "架空電子マネー", "2026-09-01T10:00:00+0900", group="自分で更新", auto_unsupported=True),
        acc("架空銀行E", "架空銀行E(廃止)", "2020-01-01T10:00:00+0900", group="更新再開の操作待ち"),
        acc("架空証券", "", "2026-12-07T10:00:00+0900"),
        acc("架空連携不可", "架空連携不可 口座", "2026-01-01T10:00:00+0900"),
        acc("架空古い財布", "架空古い財布", "2026-11-01T10:00:00+0900"),
    ],
}

BANK = {
    "updated_at": "2026-12-08T12:00:00+0900",
    "ok": [{"id": "a", "label": "架空銀行A"}, {"id": "b", "label": "架空カードB"},
           {"id": "h", "label": "架空銀行H（束の中）", "zaim_update_age_days": 1.0}],
    "stale": [{"id": "c", "label": "架空銀行C", "zaim_update_age_days": 20.0, "zaim_group": "更新再開の操作待ち",
               "zaim_notice": "ログインの有効期限が切れました。"}],
    "missing": [],
    "unlinkable": [{"id": "x", "label": "連携しない口座"}],
}


class ZaimLinkKpiTest(unittest.TestCase):
    def setUp(self):
        self.rep = kpi.build(BANK, SNAP, CFG, NOW)
        self.by = {r["name"]: r for r in self.rep["accounts"]}

    def test_denominator_is_whole_screen(self):
        k = self.rep["kpi"]
        # 画面9＋束の中1 − 既知の連携不可1 = 9
        self.assertEqual(k["linkable"], 9)
        self.assertEqual(k["excluded"], 1)
        # 正常: A・B・H・証券
        self.assertEqual(k["ok"], 4)
        self.assertAlmostEqual(k["ok_ratio"], 44.4)
        # 止まり: C（名簿）・P（名簿外・エラー）・古い財布（名簿外・37日更新なし）
        self.assertEqual(k["stopped"], 3)
        self.assertEqual((k["manual_only"], k["long_dead"], k["needs_decision"]), (1, 1, 2))
        self.assertEqual(k["off_list"], 5)
        self.assertEqual(k["off_list_stopped"], 2)

    def test_watch_status_comes_from_bank_sync(self):
        c = self.by["★架空銀行C 支店"]
        self.assertEqual((c["status"], c["on_list"], c["age_days"], c["cause"]), ("stopped", True, 20.0, "再認証"))
        self.assertTrue(self.by["架空銀行H（束の中）"]["not_on_screen"])

    def test_top_stopped_longest_first(self):
        days = [x["days"] for x in self.rep["top_stopped"]]
        self.assertEqual(days, sorted(days, reverse=True))
        self.assertEqual(self.rep["top_stopped"][0]["name"], "架空古い財布")

    def test_decisions(self):
        rep = kpi.build(BANK, SNAP, CFG, NOW, {"架空銀行E": "unlink", "架空電子マネー": "manual", "架空証券": "watch"})
        k = rep["kpi"]
        by = {r["name"]: r for r in rep["accounts"]}
        self.assertEqual(by["架空銀行E(廃止)"]["status"], "excluded")
        self.assertEqual(by["架空電子マネー"]["status"], "manual_kept")
        self.assertTrue(by["架空証券"]["on_list"])
        self.assertEqual((k["linkable"], k["ok"], k["needs_decision"], k["excluded"]), (8, 5, 0, 2))

    def test_owner_actions(self):
        names = {x["name"] for x in self.rep["owner_actions"]}
        self.assertIn("架空ポイントP", names)
        self.assertIn("架空電子マネー", names)
        self.assertIn("架空銀行E(廃止)", names)
        self.assertNotIn("★架空銀行C 支店", names)  # 再認証はボットで試せる

    def test_metric_row_has_counts_only(self):
        row = kpi.metric_row(self.rep)
        self.assertEqual(row["metric"], "kpi_zaim_link_ok_ratio")
        self.assertEqual(row["recorded_at"], "2026-12-08")
        self.assertNotIn("架空", json.dumps(row, ensure_ascii=False))

    def test_off_list_summary_has_no_names(self):
        s = kpi.off_list_summary(self.rep)
        self.assertEqual(s["off_list"], 5)
        self.assertNotIn("架空", json.dumps(s, ensure_ascii=False))

    def test_no_snapshot_falls_back_to_watch(self):
        rep = kpi.build(BANK, {}, CFG, NOW)
        self.assertEqual(rep["kpi"]["screen_total"], 0)
        self.assertEqual(rep["kpi"]["linkable"], 4)  # 名簿の A・B・C・H

    def test_hidden_unreadable_by_default(self):
        k = self.rep["kpi"]
        self.assertEqual((k["hidden"], k["hidden_status"]), (0, "unreadable"))
        self.assertTrue(self.rep["hidden_reason"])

    def test_hidden_check_reason_and_partial(self):
        snap = {**SNAP, "accounts": [dict(a) for a in SNAP["accounts"]],
                "hidden_check": {"status": "unreadable", "reason": "架空の理由"}}
        rep = kpi.build(BANK, snap, CFG, NOW)
        self.assertEqual((rep["kpi"]["hidden_status"], rep["hidden_reason"]), ("unreadable", "架空の理由"))
        snap["hidden_check"] = {"status": "ok"}
        for a in snap["accounts"]:
            a["hidden"] = False
            a["hidden_partial"] = a["account"] == "架空カードB ほか2件"
        rep = kpi.build(BANK, snap, CFG, NOW)
        by = {r["name"]: r for r in rep["accounts"]}
        self.assertEqual(rep["kpi"]["hidden_status"], "ok")
        self.assertEqual(rep["kpi"]["hidden"], 0)
        self.assertTrue(by["架空カードB ほか2件"]["hidden_partial"])
        self.assertNotEqual(by["架空カードB ほか2件"]["status"], "excluded")

    def test_hidden_flag_excludes(self):
        snap = {**SNAP, "accounts": [dict(a) for a in SNAP["accounts"]]}
        for a in snap["accounts"]:
            a["hidden"] = a["account"] == "架空銀行E(廃止)"
        rep = kpi.build(BANK, snap, CFG, NOW)
        k = rep["kpi"]
        self.assertEqual((k["hidden"], k["hidden_status"], k["linkable"], k["long_dead"]), (1, "ok", 8, 0))
        self.assertIsNone(rep["hidden_reason"])
        by = {r["name"]: r for r in rep["accounts"]}
        self.assertEqual(by["架空銀行E(廃止)"]["excluded_why"], "非表示")

    def test_hidden_decision_excludes(self):
        rep = kpi.build(BANK, SNAP, CFG, NOW, {"架空電子マネー": "hidden"})
        self.assertEqual(rep["kpi"]["hidden"], 1)
        self.assertEqual(rep["kpi"]["hidden_status"], "unreadable")  # 写しから読めたわけではない

    def test_load_decisions(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            self.assertEqual(kpi.load_decisions(p), ({}, None))
            p.write_text('{"decisions": {"架空": "unlink", "変": "bad"}}', encoding="utf-8")
            self.assertEqual(kpi.load_decisions(p), ({"架空": "unlink"}, None))
            p.write_text("{", encoding="utf-8")
            got, err = kpi.load_decisions(p)
            self.assertEqual(got, {})
            self.assertIn("読めない", err)


# ---------- アイテム825（アイテム822 の段1）: 日々の行・人の手なし・止まり→直り ----------
from datetime import date, timedelta  # noqa: E402

TODAY = NOW.date()


def hist_row(day, key, status="ok", **kw):
    row = {"day": day.isoformat(), "account_key": key, "status": status, "cause": None, "blocked_by": None,
           "human_actions": [], "fixed_by": None, "fixed_basis": None}
    row.update(kw)
    return row


def full_history(days, keys, status="ok"):
    """今日の前の days 日ぶん、keys の全部を同じ状態で。"""
    return [hist_row(TODAY - timedelta(days=i), k, status) for i in range(1, days + 1) for k in keys]


OK_KEYS = ["a", "b", "x_f11a8495c7", "h"]  # 今日 ok の口座（SNAP の A・B・証券・束の中の H）


def act(key, action="update_press", result="updated", days_ago=0, trigger="manual_only"):
    at = NOW - timedelta(days=days_ago)
    return {"at": at.strftime("%Y-%m-%dT%H:%M:%S%z"), "key": key, "action": action, "trigger": trigger,
            "result": result, "run_id": "r1"}


class NewMeasuresTest(unittest.TestCase):
    def build(self, **kw):
        return kpi.build(BANK, SNAP, CFG, NOW, kw.pop("decisions", None), kw.pop("derr", None), **kw)

    def by(self, rep):
        return {r["name"]: r for r in rep["accounts"]}

    def test_existing_kpi_numbers_do_not_move(self):
        base = kpi.build(BANK, SNAP, CFG, NOW)
        full = self.build(actions=[act("a")], history=full_history(30, OK_KEYS))
        for k in ("ok_ratio", "ok", "linkable", "stopped", "manual_only", "long_dead", "needs_decision", "excluded", "owner_actions"):
            self.assertEqual(base["kpi"][k], full["kpi"][k], k)

    def test_account_rows_get_new_fields(self):
        rep = self.build(actions=[], history=[])
        by = self.by(rep)
        for r in rep["accounts"]:
            for f in ("key", "method", "how", "consent", "blocked_by", "stopped_since", "turn"):
                self.assertIn(f, r)
        self.assertEqual(by["★架空銀行A 本店"]["key"], "a")
        self.assertTrue(by["架空ポイントP"]["key"].startswith("x_"))
        self.assertEqual(by["架空電子マネー"]["method"], "none")  # 画面が自動取得非対応
        self.assertEqual(by["★架空銀行A 本店"]["method"], "unknown")
        self.assertIsNone(by["★架空銀行A 本店"]["consent"])
        # 誰の番か: 本人の操作が要る→松野さん／ボットが試せる→ボット／分からない→未定
        self.assertEqual(by["架空ポイントP"]["turn"], "owner")
        self.assertEqual(by["★架空銀行C 支店"]["turn"], "bot")
        self.assertEqual(by["架空古い財布"]["turn"], "undecided")
        self.assertIsNone(by["★架空銀行A 本店"]["turn"])
        self.assertEqual(by["架空古い財布"]["stopped_since"], "2026-11-01")

    def test_keys_are_unique_and_names_not_in_keys(self):
        snap = {**SNAP, "accounts": SNAP["accounts"] + [acc("架空銀行A", "★架空銀行A 別支店")]}
        rep = kpi.build(BANK, snap, CFG, NOW)
        keys = [r["key"] for r in rep["accounts"]]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertNotIn("架空", json.dumps(keys, ensure_ascii=False))

    def test_daily_rows_have_no_names_and_match_accounts(self):
        rep = self.build(actions=[act("a")], history=[])
        self.assertEqual(len(rep["daily"]), len(rep["accounts"]))
        self.assertEqual({d["account_key"] for d in rep["daily"]}, {r["key"] for r in rep["accounts"]})
        self.assertNotIn("架空", json.dumps(rep["daily"], ensure_ascii=False))
        d = {x["account_key"]: x for x in rep["daily"]}
        self.assertEqual((d["a"]["day"], d["a"]["status"]), ("2026-12-08", "ok"))
        self.assertEqual([x["action"] for x in d["a"]["bot_actions"]], ["update_press"])
        self.assertEqual(d["c"]["cause"], "再認証")
        self.assertEqual(d["a"]["snapshot_at"], "2026-12-08T09:00:00+09:00")

    def test_snapshot_not_today_is_unverified(self):
        snap = {**SNAP, "fetched_at": "2026-12-07T09:00:00+0900"}
        rep = kpi.build(BANK, snap, CFG, NOW, actions=[], history=[])
        self.assertTrue(all(d["status"] == "unverified" for d in rep["daily"]))
        self.assertTrue(all(d["snapshot_at"] is None and d["cause"] is None for d in rep["daily"]))
        self.assertFalse(rep["kpi"]["snapshot_today"])
        self.assertEqual(rep["kpi"]["observed_days"], 0)
        # 今の KPI は今までどおり（写しが古い日の扱いは画面側の「写しが古い」）
        self.assertEqual(rep["kpi"]["ok"], kpi.build(BANK, snap, CFG, NOW)["kpi"]["ok"])
        # 写しが無い日も unverified
        rep = kpi.build(BANK, {}, CFG, NOW, actions=[], history=[])
        self.assertTrue(all(d["status"] == "unverified" for d in rep["daily"]))

    def test_snapshot_is_today(self):
        self.assertTrue(kpi.snapshot_is_today(SNAP, NOW))
        self.assertFalse(kpi.snapshot_is_today({**SNAP, "fetched_at": "2026-12-07T23:59:00+0900"}, NOW))
        self.assertFalse(kpi.snapshot_is_today({**SNAP, "status": "auth_blocked"}, NOW))
        self.assertFalse(kpi.snapshot_is_today({}, NOW))

    def test_hands_free_counts_and_reasons(self):
        hist = full_history(29, OK_KEYS)
        # B: 10日前に止まりの日がある → 手なしでない
        hist = [h for h in hist if not (h["account_key"] == "b" and h["day"] == (TODAY - timedelta(days=10)).isoformat())]
        hist.append(hist_row(TODAY - timedelta(days=10), "b", "stopped", cause="再認証"))
        # H: 5日前に人が直した → 手なしでない
        hist.append(hist_row(TODAY - timedelta(days=5), "h", "ok", fixed_by="human", fixed_basis="inferred"))
        # 証券: 30日のうち写しの無い日が6日 → 判定できない
        hist = [h for h in hist if not (h["account_key"] == "x_f11a8495c7" and (TODAY - date.fromisoformat(h["day"])).days <= 6)]
        hist += [hist_row(TODAY - timedelta(days=i), "x_f11a8495c7", "unverified") for i in range(1, 7)]
        rep = self.build(actions=[], history=hist)
        by = self.by(rep)
        self.assertEqual(by["★架空銀行A 本店"]["hands_free"], "yes")
        self.assertEqual(by["架空カードB ほか2件"]["hands_free"], "no")
        self.assertEqual(by["架空銀行H（束の中）"]["hands_free"], "no")
        self.assertEqual(by["架空証券"]["hands_free"], "unknown")
        self.assertEqual(by["★架空銀行C 支店"]["hands_free"], "no")  # 今日止まり
        k = rep["kpi"]
        self.assertEqual((k["hands_free_n"], k["hands_free_unknown"]), (1, 1))
        self.assertEqual(k["hands_free_ratio"], round(100 * 1 / 9, 1))  # 分母は今の KPI と同じ 9
        self.assertEqual(k["linkable"], 9)

    def test_bank_side_stop_days_do_not_break_hands_free(self):
        hist = full_history(29, OK_KEYS)
        hist.append(hist_row(TODAY - timedelta(days=3), "a", "stopped", blocked_by="bank"))
        hist = [h for h in hist if not (h["account_key"] == "a" and h["day"] == (TODAY - timedelta(days=3)).isoformat() and h["status"] == "ok")]
        rep = self.build(actions=[], history=hist)
        self.assertEqual(self.by(rep)["★架空銀行A 本店"]["hands_free"], "yes")

    def test_measuring_until_30_days(self):
        rep = self.build(actions=[], history=full_history(10, OK_KEYS))
        k = rep["kpi"]
        self.assertEqual(k["observed_days"], 11)  # 過去10日＋今日
        self.assertTrue(k["hands_free_measuring"])
        self.assertIsNone(kpi.hands_free_metric_row(rep))  # 途中の値は推移に入れない
        rep = self.build(actions=[], history=full_history(29, OK_KEYS))
        self.assertEqual(rep["kpi"]["observed_days"], 30)
        self.assertFalse(rep["kpi"]["hands_free_measuring"])
        row = kpi.hands_free_metric_row(rep)
        self.assertEqual((row["metric"], row["entity"], row["recorded_at"]), ("kpi_zaim_hands_free_ratio", "zaim", "2026-12-08"))
        self.assertNotIn("架空", json.dumps(row, ensure_ascii=False))

    def test_history_unreadable_means_unmeasurable(self):
        rep = self.build(actions=[], history=None)
        k = rep["kpi"]
        self.assertEqual(k["history_status"], "unreadable")
        for f in ("hands_free_ratio", "hands_free_n", "mttr_days", "mttr_n", "hands_free_unknown"):
            self.assertIsNone(k[f], f)  # 0 や 100 にしない
        self.assertIsNone(kpi.hands_free_metric_row(rep))
        self.assertIn("測れない", kpi.render(rep))
        # まだ履歴が無い（表はあるが空）は「測れない」ではなく none
        self.assertEqual(self.build(actions=[], history=[])["kpi"]["history_status"], "none")
        self.assertEqual(self.build(actions=[], history=full_history(2, OK_KEYS))["kpi"]["history_status"], "ok")

    def test_mttr_median_of_ended_stops_in_90_days(self):
        hist = []
        # 口座 a: 12日前〜10日前が止まり（3日分）→ 9日前に ok → 3日で直った（9日前−12日前）
        for i, st in ((12, "stopped"), (11, "stopped"), (10, "stopped"), (9, "ok")):
            hist.append(hist_row(TODAY - timedelta(days=i), "a", st, cause="不明"))
        # 口座 b: 40日前〜36日前が止まり → 35日前に ok → 5日
        for i, st in ((40, "stopped"), (39, "stopped"), (36, "stopped"), (35, "ok")):
            hist.append(hist_row(TODAY - timedelta(days=i), "b", st))
        # 口座 h: 銀行側の停止 20日前〜15日前 → 14日前 ok（別に集計）
        for i, st in ((20, "stopped"), (15, "stopped"), (14, "ok")):
            hist.append(hist_row(TODAY - timedelta(days=i), "h", st, blocked_by="bank" if st == "stopped" else None))
        # 90日より前に終わった止まりは入れない
        hist += [hist_row(TODAY - timedelta(days=100), "x_f11a8495c7", "stopped"), hist_row(TODAY - timedelta(days=95), "x_f11a8495c7", "ok")]
        rep = self.build(actions=[], history=hist)
        self.assertEqual(rep["kpi"]["mttr_n"], 2)
        self.assertEqual(rep["kpi"]["mttr_days"], 4.0)  # (3, 5) の中央値
        # 続いている止まり（C は今日も止まり）は終わった分に入らない
        hist2 = hist + [hist_row(TODAY - timedelta(days=3), "c", "stopped")]
        self.assertEqual(self.build(actions=[], history=hist2)["kpi"]["mttr_n"], 2)
        # 終わった止まりが無ければ None（「0日」にしない）
        self.assertIsNone(self.build(actions=[], history=full_history(5, OK_KEYS))["kpi"]["mttr_days"])

    def test_stop_episodes_skip_unverified_and_break_on_long_dead(self):
        d0 = date(2026, 12, 1)

        def row(i, st, **kw):
            return {"_day": d0 + timedelta(days=i), "status": st, **kw}
        done, cur = kpi.stop_episodes([row(0, "ok"), row(1, "stopped"), row(2, "unverified"), row(3, "unverified"), row(4, "ok")])
        self.assertEqual([e["days"] for e in done], [3])
        self.assertIsNone(cur)
        done, cur = kpi.stop_episodes([row(0, "stopped"), row(1, "long_dead"), row(2, "ok")])
        self.assertEqual(done, [])  # 長期停止に移ったら直ったと数えない
        done, cur = kpi.stop_episodes([row(0, "ok"), row(1, "stopped")])
        self.assertEqual((done, cur["start"]), ([], d0 + timedelta(days=1)))

    def test_fixed_by_bot_human_zaim_auto_unknown(self):
        yday = TODAY - timedelta(days=1)

        def go(prev_cause, acts, prev_blocked=None):
            hist = [hist_row(yday, "a", "stopped", cause=prev_cause, blocked_by=prev_blocked)]
            rep = self.build(actions=acts, history=hist)
            return {d["account_key"]: d for d in rep["daily"]}["a"]
        d = go("再認証", [act("a", days_ago=1)])
        self.assertEqual((d["fixed_by"], d["fixed_basis"], d["human_actions"]), ("bot", "observed", []))
        d = go("パスワード変更", [])
        self.assertEqual((d["fixed_by"], d["fixed_basis"]), ("human", "inferred"))
        self.assertEqual(d["human_actions"][0]["basis"], "inferred")
        d = go("一時エラー", [])
        self.assertEqual((d["fixed_by"], d["fixed_basis"], d["human_actions"]), ("zaim_auto", "inferred", []))
        d = go("再認証", [], prev_blocked="bank")
        self.assertEqual(d["fixed_by"], "unknown")
        d = go("再認証", None)  # 行動の記録を読めない
        self.assertEqual((d["fixed_by"], d["fixed_basis"]), ("unknown", "inferred"))
        # 失敗の記録（成功でない）は bot にしない
        d = go("パスワード変更", [act("a", result="needs_human", days_ago=1)])
        self.assertEqual(d["fixed_by"], "human")
        # 止まり→正常でない日は付けない
        rep = self.build(actions=[], history=[hist_row(yday, "a", "ok")])
        self.assertIsNone({x["account_key"]: x for x in rep["daily"]}["a"]["fixed_by"])
        # 同じ日にもう一度走っても同じ（今日の行は過去分に数えない）
        hist = [hist_row(yday, "a", "stopped", cause="再認証"), hist_row(TODAY, "a", "ok", fixed_by="human")]
        rep = self.build(actions=[], history=hist)
        self.assertEqual({x["account_key"]: x for x in rep["daily"]}["a"]["fixed_by"], "zaim_auto")

    def test_how_order_human_bot_zaim_auto(self):
        by = lambda rep: {r["name"]: r for r in rep["accounts"]}  # noqa: E731
        # ボットの成功が2回 → ボット（最後の行動・回数）
        rep = self.build(actions=[act("a", days_ago=3), act("a", days_ago=1), act("a", result="needs_human", days_ago=0)], history=[])
        h = by(rep)["★架空銀行A 本店"]["how"]
        self.assertEqual((h["by"], h["action"], h["n30"], h["basis"]), ("bot", "update_press", 2, "observed"))
        # 30日より前の成功は入れない
        rep = self.build(actions=[act("a", days_ago=45)], history=[])
        self.assertEqual(by(rep)["★架空銀行A 本店"]["how"]["by"], "zaim_auto")
        self.assertEqual(by(rep)["★架空銀行A 本店"]["how"]["basis"], "inferred")
        # 人の行動があれば、ボットの成功より先に出す
        hist = [hist_row(TODAY - timedelta(days=4), "a", "ok", fixed_by="human", fixed_basis="inferred")]
        rep = self.build(actions=[act("a", days_ago=1)], history=hist)
        h = by(rep)["★架空銀行A 本店"]["how"]
        self.assertEqual((h["by"], h["basis"], h["at"]), ("human", "inferred", (TODAY - timedelta(days=4)).isoformat()))
        # 行動の記録・過去の行を読めない時は「Zaim の自動更新」と決めつけない
        self.assertEqual(by(self.build(actions=None, history=[]))["★架空銀行A 本店"]["how"]["by"], "unknown")
        self.assertEqual(by(self.build(actions=[], history=None))["★架空銀行A 本店"]["how"]["by"], "unknown")
        # 読めなくても、ボットの成功の記録があればそれは言える
        self.assertEqual(by(self.build(actions=[act("a", days_ago=1)], history=None))["★架空銀行A 本店"]["how"]["by"], "bot")
        # 止まりの行には「成功」の説明を付けない
        self.assertIsNone(by(rep)["★架空銀行C 支店"]["how"])

    def test_manual_kept_how(self):
        rep = self.build(actions=[], history=[], decisions={"架空電子マネー": "manual"})
        self.assertEqual({r["name"]: r for r in rep["accounts"]}["架空電子マネー"]["how"]["by"], "manual")
        # 手動で続ける口座は人の手なしに数えない
        self.assertNotEqual({r["name"]: r for r in rep["accounts"]}["架空電子マネー"]["hands_free"], "yes")

    def test_external_decision_is_bank_side_stop(self):
        d, err = {"架空銀行C": "external"}, None
        rep = self.build(actions=[], history=[], decisions=d)
        c = self.by(rep)["★架空銀行C 支店"]
        self.assertEqual((c["status"], c["blocked_by"], c["cause"], c["turn"]), ("stopped", "bank", "銀行側の停止", "bank"))
        k = rep["kpi"]
        base = kpi.build(BANK, SNAP, CFG, NOW)["kpi"]
        self.assertEqual((k["ok_ratio"], k["stopped"], k["linkable"]), (base["ok_ratio"], base["stopped"], base["linkable"]))  # 今の割合は動かない
        self.assertEqual((k["bank_stopped"], k["self_fixable_stopped"]), (1, base["stopped"] - 1))
        self.assertEqual([x["status"] for x in rep["daily"] if x["account_key"] == "c"], ["stopped"])
        self.assertEqual([x["blocked_by"] for x in rep["daily"] if x["account_key"] == "c"], ["bank"])
        # 銀行側でない止まりには付けない
        self.assertIsNone(self.by(rep)["架空ポイントP"]["blocked_by"])

    def test_load_decisions_external_needs_until_and_expires(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            p.write_text(json.dumps({"decisions": {
                "架空銀行C": {"kind": "external", "until": "2027-01-31", "note": "銀行側の停止"},
                "架空古い": {"kind": "external", "until": "2026-12-07"},     # 期限切れ→自動で外れる
                "架空期限なし": {"kind": "external"},                         # 期限なしは読まない
                "架空銀行E": "unlink",                                        # 今までの書き方
                "架空連携": {"kind": "unlink"},
            }}, ensure_ascii=False), encoding="utf-8")
            got, err = kpi.load_decisions(p, today=TODAY)
            self.assertEqual(got, {"架空銀行C": "external", "架空銀行E": "unlink", "架空連携": "unlink"})
            self.assertIn("until", err)
            # 期限の最終日はまだ有効、翌日に外れる
            self.assertIn("架空銀行C", kpi.load_decisions(p, today=date(2027, 1, 31))[0])
            self.assertNotIn("架空銀行C", kpi.load_decisions(p, today=date(2027, 2, 1))[0])

    def test_consent_fields_are_unmeasured_until_ledger(self):
        k = self.build(actions=[], history=[])["kpi"]
        self.assertEqual((k["consent_due"], k["consent_due_human"], k["consent_unknown"]), (None, None, None))
        # 名簿に link_method が入ったら（段2）、api で同意の日数が無い口座を数える
        cfg = {**CFG, "accounts": [{**CFG["accounts"][0], "link_method": "api"}] + CFG["accounts"][1:]}
        rep = kpi.build(BANK, SNAP, cfg, NOW, actions=[], history=[])
        self.assertEqual(rep["kpi"]["consent_unknown"], 1)
        self.assertEqual(self.by(rep)["★架空銀行A 本店"]["method"], "api")

    def test_old_shape_without_new_inputs_still_builds(self):
        rep = kpi.build(BANK, SNAP, CFG, NOW)  # actions・history を渡さない（今までの呼び方）
        self.assertEqual(rep["kpi"]["history_status"], "unreadable")
        self.assertEqual(rep["kpi"]["actions_status"], "unreadable")  # 渡していない＝読めていない
        json.dumps(rep, ensure_ascii=False)  # JSON にできる

    def test_render_shows_new_line(self):
        txt = kpi.render(self.build(actions=[], history=full_history(3, OK_KEYS)))
        self.assertIn("人の手なし", txt)
        self.assertIn("計測中（4日分）", txt)


class MigrationFileTest(unittest.TestCase):
    """zaim_link_daily の migration（適用はしない。ファイルの形だけ確かめる）。書く側の行と列が合う。"""
    SQL_PATH = REPO / "apps" / "jarvis-dashboard" / "supabase" / "migrations" / "20270105_zaim_link_daily.sql"

    def sql(self):
        import re
        return re.sub(r"--[^\n]*", "", self.SQL_PATH.read_text(encoding="utf-8"))

    def columns(self):
        import re
        body = re.search(r"create table if not exists public\.zaim_link_daily \((.*?)\n\);", self.sql(), re.S).group(1)
        cols = []
        for line in body.splitlines():
            m = re.match(r"\s{2}([a-z_]+)\s+(date|text|timestamptz|jsonb)\b", line)
            if m:
                cols.append(m.group(1))
        return cols

    def test_daily_rows_match_the_table_columns(self):
        rep = kpi.build(BANK, SNAP, CFG, NOW, actions=[], history=[])
        cols = set(self.columns())
        for d in rep["daily"]:
            self.assertLessEqual(set(d), cols)  # 書く行の項目は、全部表に列がある
        self.assertEqual({"day", "account_key", "status", "cause", "blocked_by", "method", "last_updated", "snapshot_at",
                          "bot_actions", "human_actions", "fixed_by", "fixed_basis"} - set(rep["daily"][0]), set())
        self.assertIn("primary key (day, account_key)", self.sql())

    def test_status_and_key_constraints_cover_what_we_write(self):
        import re
        sql = self.sql()
        allowed = set(re.search(r"status in \(([^)]*)\)", sql).group(1).replace("'", "").replace(" ", "").split(","))
        self.assertEqual(allowed, {"ok", "manual_kept", "stopped", "manual_only", "long_dead", "excluded", "unverified"})
        key_re = re.compile(re.search(r"account_key ~ '([^']*)'", sql).group(1))
        snap = {**SNAP, "accounts": SNAP["accounts"] + [acc("架空銀行A", "★架空銀行A 別支店")]}
        for d in kpi.build(BANK, snap, CFG, NOW, actions=[], history=[])["daily"]:
            self.assertRegex(d["account_key"], key_re)
            self.assertIn(d["status"], allowed)
            self.assertIn(d["method"], ("api", "idpw", "apikey", "none", "unknown"))

    def test_permissions_read_only_for_screen_and_no_anon(self):
        sql = self.sql().lower()
        self.assertIn("enable row level security", sql)
        self.assertIn("private.app_is_member()", sql)
        self.assertNotRegex(sql, r"using\s*\(\s*true\s*\)")
        self.assertIn("grant select on table public.zaim_link_daily to authenticated;", sql)
        self.assertIn("grant select, insert, update on table public.zaim_link_daily to service_role;", sql)
        self.assertNotIn("anon", sql.replace("revoke all on table public.zaim_link_daily from public, anon, authenticated, service_role", ""))
        self.assertNotRegex(sql, r"\b(delete|drop table|alter table public\.[a-z_]+ (drop|alter))\b")
        # 口座の名前・番号・金額の列は無い
        self.assertEqual(set(self.columns()) & {"name", "account", "account_name", "balance", "amount", "number"}, set())


class FakeSupabase:
    """upsert の中身を記録するだけの偽の Supabase（ネットに出ない）。"""
    def __init__(self, fail_tables=()):
        self.calls, self.fail = [], set(fail_tables)

    def table(self, name):
        outer = self

        class T:
            def upsert(self, rows, on_conflict=None):
                outer.calls.append((name, rows, on_conflict))
                return self

            def execute(self):
                if name in outer.fail:
                    raise RuntimeError("table missing")
                return self
        return T()


class PushTest(unittest.TestCase):
    def setUp(self):
        self._orig = kpi._client

    def tearDown(self):
        kpi._client = self._orig

    def rep(self, history):
        return kpi.build(BANK, SNAP, CFG, NOW, actions=[], history=history)

    def test_push_writes_daily_and_keeps_names_out_of_daily(self):
        fake = FakeSupabase()
        kpi._client = lambda: fake
        rep = self.rep([])
        self.assertTrue(kpi.push(rep))
        names = [c[0] for c in fake.calls]
        self.assertEqual(names[:2], ["sync_meta", "metrics"])
        self.assertIn("zaim_link_daily", names)
        sync = next(c for c in fake.calls if c[0] == "sync_meta")[1]
        self.assertNotIn('"daily"', sync["value"])  # 日々の行は sync_meta に入れない
        daily = next(c for c in fake.calls if c[0] == "zaim_link_daily")
        self.assertEqual(daily[2], "day,account_key")
        self.assertNotIn("架空", json.dumps(daily[1], ensure_ascii=False))

    def test_push_skips_daily_when_history_unreadable(self):
        fake = FakeSupabase()
        kpi._client = lambda: fake
        self.assertTrue(kpi.push(self.rep(None)))
        self.assertNotIn("zaim_link_daily", [c[0] for c in fake.calls])  # 今の KPI は送る

    def test_missing_daily_table_does_not_fail_main_push(self):
        fake = FakeSupabase(fail_tables=("zaim_link_daily",))
        kpi._client = lambda: fake
        self.assertTrue(kpi.push(self.rep([])))
        # sync_meta・metrics は書けている
        self.assertEqual([c[0] for c in fake.calls][:2], ["sync_meta", "metrics"])

    def test_load_history_unreadable_returns_none_not_empty(self):
        class Boom:
            def table(self, _):
                raise RuntimeError("no table")
        self.assertIsNone(kpi.load_history(TODAY, sb=Boom()))

    def test_load_history_pages(self):
        pages = [[{"day": "2026-12-01", "account_key": "a"}] * 1000, [{"day": "2026-12-02", "account_key": "a"}] * 3]

        class Q:
            def __init__(self):
                self.i = 0

            def table(self, _):
                return self

            def select(self, *_):
                return self

            def gte(self, *_):
                return self

            def order(self, *_):
                return self

            def range(self, a, b):
                self.a = a
                return self

            def execute(self):
                class R:
                    pass
                r = R()
                r.data = pages[self.a // 1000]
                return r
        self.assertEqual(len(kpi.load_history(TODAY, sb=Q())), 1003)

    def test_no_env_means_no_push(self):
        import os
        for k in ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY"):
            os.environ.pop(k, None)
        kpi._client = self._orig
        self.assertFalse(kpi.push(self.rep([])))
        self.assertIsNone(kpi.load_history(TODAY))


if __name__ == "__main__":
    unittest.main()
