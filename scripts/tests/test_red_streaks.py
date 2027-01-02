# -*- coding: utf-8 -*-
"""続いている赤（KPI /kpi/red）— 投稿の読み方・同じ信号のまとめ方・続き方。外には出ない。
取引先名・物件名は入れない（公開リポ）。"""
import json
import sys
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_red_streaks as R  # noqa: E402


def ev(key, d, color, ts=None):
    return R.Event(key, ts or f"{d.toordinal()}.{color}", d, color)


class ApplicationRecoveryTest(unittest.TestCase):
    def test_only_known_app_reply_closes_application_red_on_same_day(self):
        from kamiooya_application_runner import RECOVERY_TEXT, SYNC_HEAD
        parent = R.Event(R.norm_head(SYNC_HEAD), "1798502400.0", date(2026, 12, 29), "red", channel="ops")
        for trusted, text, expected in ((True, RECOVERY_TEXT, 1), (False, RECOVERY_TEXT, 0),
                                        (True, "🟢 たぶん戻りました", 0),
                                        (True, RECOVERY_TEXT.replace("🟢", ":large_green_circle:"), 1)):
            with self.subTest(trusted=trusted, text=text):
                parent.replies = [{"ts": "1798502500.0", "text": text, "jarvis_app": trusted}]
                recovered = R.application_thread_recoveries([parent])
                self.assertEqual(len(recovered), expected)
                if expected:
                    runs = R.runs_of([parent, *recovered], date(2026, 12, 29))
                    self.assertEqual(runs[-1].closed_why, "green")
        parent.key = "別の処理"
        self.assertEqual(R.application_thread_recoveries([parent]), [])


class ParseTest(unittest.TestCase):
    def test_form_a_same_key_across_channels(self):
        ops = "【ops】516 業者開拓フォロー｜S2地場紹介\n判定: :red_circle: 要対応\n送信が止まっています（最終 12/1）"
        con = "【consult】516 業者開拓フォロー｜S2地場紹介\n判定: :red_circle: 要対応\n2回以上渡して1日たっても送った記録が無い社があります。"
        a, b = R.parse_message(ops), R.parse_message(con)
        self.assertEqual(a[0].key, b[0].key)
        self.assertEqual(a[0].key, "516 業者開拓フォロー｜S2地場紹介")
        self.assertEqual(a[0].color, "red")
        self.assertEqual(a[0].line, "送信が止まっています（最終 12/1）")

    def test_form_a_dash_detail_and_alias(self):
        o = R.parse_message("【ops】メール要対応（パートナー・人のメール）\n判定: :red_circle: 要対応 — 2件が平日3日以上止まっています\n・A社｜件名")[0]
        self.assertEqual(o.key, "116 メール要対応")
        self.assertEqual(o.line, "2件が平日3日以上止まっています")

    def test_form_a_dates_and_words_removed(self):
        k1 = R.parse_message("【ops】715 家族会議週次 2026-12-06 停止\n判定: :red_circle: 要対応\nx")[0].key
        k2 = R.parse_message("【ops】715 家族会議週次 2026-12-13 失敗\n判定: :red_circle: 要対応\nx")[0].key
        self.assertEqual(k1, k2)
        self.assertEqual(R.norm_head("【相談】312 Todoist起票整理｜起票候補 2件"), "312 Todoist起票整理")
        self.assertEqual(R.norm_head(":large_yellow_circle: *今週の9件を選ぶ準備ができました*（12/7(月) からの週・土曜の午前中に）"), "313 今週のタスクを選ぶ")

    def test_form_a_red_line_preferred_over_green(self):
        o = R.parse_message("【ops】315 連携健全性・点検（Mac）\n判定: :red_circle:未解決\n\n:large_green_circle: 週次: OK\n:red_circle: トークン: 切れ")[0]
        self.assertEqual(o.key, "315 連携健全性・点検")
        self.assertEqual(o.line, ":red_circle: トークン: 切れ")

    def test_form_a_weekly_summary_tally_and_other_agents_are_not_the_reason(self):
        # 314 週次: 赤の理由は指摘の箇条。稼働の集計（🔴1）と別社員（715）の行は理由にしない（アイテム589）
        text = ("【ops】314 業務品質監査・週次\n判定: :red_circle: 要対応\nコミット10件／要確認2件\n"
                "・依存不足: x.yml: requests\n・時刻ずれ: 2 本\n\n"
                "稼働: 機能した社員 17/42（:large_green_circle:22 :large_yellow_circle:3 :red_circle:1 :white_circle:16）\n"
                "・:red_circle: 715 家族会議週次係: 失敗 2/2 回\n判断と修正は 9:30 の Claude 点検 → PR")
        got = {o.key: o for o in R.parse_message(text)}
        self.assertEqual(got["314 業務品質監査・週次"].color, "red")
        self.assertEqual(got["314 業務品質監査・週次"].line, "依存不足: x.yml: requests")
        self.assertEqual(got["715 家族会議週次"].color, "red")  # 715 は別の信号のまま
        self.assertTrue(R.is_tally("稼働 (🟢22 🟡3 🔴1 ⚪16)"))
        self.assertFalse(R.is_tally(":red_circle: トークン: 切れ"))

    def test_form_b_and_c(self):
        text = ("【600 リソース・家計：お金と使用量の見張りをまとめる隊長】:pray:頼む｜—｜再ログイン\n"
                "・:red_circle:618 資産記録: 一部未取得（継続5日目）\n"
                "【613 財務：お金の明細を整える係】:red_circle:止まった｜—｜再ログイン")
        got = {o.key: o for o in R.parse_message(text)}
        self.assertEqual(got["600 リソース・家計"].color, "yellow")
        self.assertEqual(got["618 資産記録"].color, "red")
        self.assertEqual(got["613 財務"].color, "red")
        self.assertEqual(got["613 財務"].line, "止まった｜—｜再ログイン")

    def test_form_b_suffix_kakari_merges(self):
        a = R.parse_message("・:red_circle: 715 家族会議週次係: 失敗 2/2 回")[0].key
        self.assertEqual(a, "715 家族会議週次")

    def test_zero_is_green(self):
        o = R.parse_message("【111 パートナー連絡整理：やり取りを集める】:white_circle:0件・異常なし｜件:—")[0]
        self.assertEqual(o.color, "white")
        o2 = R.parse_message("【111 パートナー連絡整理：やり取りを集める】0件｜件:—")[0]
        self.assertEqual(o2.color, "green")

    def test_long_head_is_cut_to_stable_key(self):
        # 失敗の中身まで1行に入った知らせ。鍵が200字を超えると upsert 全体が落ちる（2026-12-23・アイテム589）
        detail = "orca-bots=失敗(rc1:001/skills/x/SKILL.md mmap) " + "jarvis-state=失敗(rc1:a.json mmap) " * 6
        a = R.parse_message(f"【ops】夜のOneDrive写しが失敗: {detail}（記録: ~/Library/Logs/x.log）\n判定: 🔴 失敗")
        b = R.parse_message("【ops】夜のOneDrive写しが失敗: agent-handoff=失敗(rc1) " + "y" * 120 + "\n判定: 🔴 失敗")
        self.assertEqual([o.key for o in a], ["夜のOneDrive写しが失敗"])
        self.assertEqual([o.key for o in b], ["夜のOneDrive写しが失敗"])
        self.assertLessEqual(len(R.cap_key("x" * 500)), R.KEY_MAX)
        self.assertEqual(R.cap_key("000 短い見出し: 中身"), "000 短い見出し: 中身")

    def test_skip_summaries(self):
        self.assertEqual(R.parse_message("【大佐｜夜の総まとめ】12/17（木）\n・:red_circle:618 資産記録: x"), [])


class RunTest(unittest.TestCase):
    K = "516 業者開拓フォロー｜S2地場紹介"

    def test_run_continues_through_yellow_and_closes_on_green(self):
        evs = [ev(self.K, date(2026, 12, 4), "red"), ev(self.K, date(2026, 12, 5), "yellow"),
               ev(self.K, date(2026, 12, 6), "red"), ev(self.K, date(2026, 12, 7), "green")]
        rs = R.runs_of(evs, date(2026, 12, 18))
        self.assertEqual(len(rs), 1)
        self.assertEqual(R.span_days(rs[0]), 3)
        self.assertEqual(rs[0].closed_why, "green")
        open_rs = R.runs_of(evs, date(2026, 12, 6))
        self.assertIsNone(open_rs[-1].closed_on)

    def test_same_day_recovery_closes(self):
        d = date(2026, 12, 5)
        evs = [R.Event(self.K, "1.0", d, "red"), R.Event(self.K, "2.0", d, "green")]
        self.assertEqual(R.runs_of(evs, d)[-1].closed_why, "green")

    def test_quiet_closes_after_gap(self):
        evs = [ev(self.K, date(2026, 12, 4), "red")]
        self.assertIsNone(R.runs_of(evs, date(2026, 12, 12))[-1].closed_on)
        self.assertEqual(R.runs_of(evs, date(2026, 12, 13))[-1].closed_why, "quiet")

    def test_weekly_red_keeps_run(self):
        evs = [ev(self.K, date(2026, 12, 6), "red"), ev(self.K, date(2026, 12, 13), "red")]
        rs = R.runs_of(evs, date(2026, 12, 14))
        self.assertEqual(len(rs), 1)
        self.assertEqual(rs[0].red_posts, 2)

    def test_snapshot(self):
        by = {"a": [ev("a", date(2026, 12, 4), "red")], "b": [ev("b", date(2026, 12, 10), "red")]}
        self.assertEqual(R.snapshot(by, date(2026, 12, 10), 3), (2, 1))


class CountInKeyTest(unittest.TestCase):
    """件数を空白つきで書いた見出しは件数ごとに別の信号になり、0件の🟢でも閉じなかった（2026-12-23 アイテム589）"""

    def test_counts_with_space_merge_and_green_closes(self):
        r1 = R.parse_message("【ops】Drive 共有フォルダ 競合ファイル 113 件\n判定: 🔴 要対応\n・a 2.md")[0]
        r2 = R.parse_message("【ops】Drive 共有フォルダ 競合ファイル 100 件\n判定: 🔴 要対応\n・b 2.md")[0]
        g = R.parse_message("【ops】Drive 共有フォルダ 競合ファイル 0 件\n判定: 🟢 回っています — 残っていません")[0]
        self.assertEqual(r1.key, r2.key)
        self.assertEqual(r1.key, g.key)
        self.assertEqual(g.color, "green")
        evs = [ev(r1.key, date(2026, 12, 20), "red"), ev(r2.key, date(2026, 12, 21), "red"), ev(g.key, date(2026, 12, 24), "green")]
        run = R.runs_of(evs, date(2026, 12, 24))[-1]
        self.assertEqual((run.closed_on, run.closed_why), (date(2026, 12, 24), "green"))

    def test_rekey_old_stored_keys_and_close_merged_rows(self):
        old1, old2 = "Drive 共有フォルダ 競合ファイル 113 件", "Drive 共有フォルダ 競合ファイル 100 件"
        new = R.rekey(old1)
        self.assertEqual(new, R.rekey(old2))
        self.assertEqual(new, R.norm_head("【ops】" + old1))
        self.assertEqual(R.rekey("312 Todoist起票整理"), "312 Todoist起票整理")
        rows = R.merged_rows({old1, old2, "x"}, {new, "x"}, date(2026, 12, 24))
        self.assertEqual({r["signal_key"] for r in rows}, {old1, old2})
        self.assertTrue(all(not r["is_open"] and r["closed_why"] == "quiet" and r["id"] == R.signal_id(r["signal_key"]) for r in rows))
        self.assertIn(R.signal_id(new), rows[0]["latest_line"])


class ClearedRowsTest(unittest.TestCase):
    """読み直しで赤が1件も残らない信号は、開いた行を閉じる（2026-12-25 アイテム589）"""

    T = date(2026, 12, 25)

    def test_only_misread_red_is_closed(self):
        evs = [ev("green_now", date(2026, 12, 24), "green"), ev("yellow_now", date(2026, 12, 19), "yellow"),
               ev("still_red", date(2026, 12, 24), "red")]
        live = {r["signal_key"] for r in R.build_signal_rows(evs, {}, self.T, 6, {}, {})}
        self.assertEqual(live, {"still_red"})  # 赤の無い信号の行は作られない（残っていた原因）
        rows = R.cleared_rows({"green_now", "yellow_now", "still_red", "no_events"}, live, evs, self.T)
        self.assertEqual([r["signal_key"] for r in rows], ["green_now", "yellow_now"])
        for r in rows:
            self.assertFalse(r["is_open"] or r["over_line"])
            self.assertEqual((r["id"], r["closed_on"], r["closed_why"]), (R.signal_id(r["signal_key"]), "2026-12-25", "quiet"))
            self.assertEqual((r["first_red_on"], r["run_days"], r["red_days"], r["red_posts"]), (None, 0, 0, 0))

    def test_real_red_after_reread_opens_again(self):
        evs = [ev("a", date(2026, 12, 24), "green"), ev("a", date(2026, 12, 26), "red")]
        rows = R.build_signal_rows(evs, {}, date(2026, 12, 26), 6, {}, {})
        self.assertEqual([(r["is_open"], r["first_red_on"], r["run_days"]) for r in rows], [(True, "2026-12-26", 1)])
        self.assertEqual(R.cleared_rows({"a"}, {"a"}, evs, date(2026, 12, 26)), [])

    def test_collect_push_writes_the_closed_row(self):
        writes = []
        evs = [ev("a", date(2026, 12, 24), "green")]
        with mock.patch.dict(R.os.environ, {"SLACK_BOT_TOKEN": "x", "JARVIS_RED_STREAKS_DISABLE": ""}), \
                mock.patch.object(R, "load_env"), mock.patch.object(R, "fetch_channel", return_value=[]), \
                mock.patch.object(R, "rest", return_value=[{"signal_key": "a", "is_open": True}]), \
                mock.patch.object(R, "read_line_days", return_value=6), mock.patch.object(R, "read_events", return_value=evs), \
                mock.patch.object(R, "upsert", side_effect=lambda t, rows, c: writes.append((t, rows))):
            self.assertEqual(R.main(["collect", "--push"]), 0)
        sig = [r for t, rows in writes if t == "red_signals" for r in rows]
        self.assertEqual([(r["signal_key"], r["is_open"]) for r in sig], [("a", False)])


class TallyCopyTest(unittest.TestCase):
    """314 週次の「失敗 2/3 回」は、本人の 🟢 の後なら新しい赤にしない（アイテム589）"""
    KEY = "715 家族会議週次"

    def run_with(self, *steps, key=KEY):
        evs = []
        for i, (day, color, line) in enumerate(steps):
            evs.append(R.Event(key, f"{1797700000 + i}.0", date(2026, 12, day), color, line))
        R.settle_copies(evs)
        return R.runs_of(evs, date(2026, 12, 26))[-1]

    def test_copy_after_green_does_not_reopen(self):
        r = self.run_with((20, "red", "原因: x"), (21, "green", "会議: x"), (26, "red", "失敗 2/3 回"))
        self.assertEqual((r.closed_on, r.closed_why, r.last), (date(2026, 12, 21), "green", date(2026, 12, 21) - R.timedelta(days=1)))

    def test_unrecovered_or_new_failure_stays_red(self):
        for steps in (((20, "red", "原因: x"), (26, "red", "失敗 2/2 回")),
                      ((21, "green", "会議: x"), (22, "red", "原因: x"), (26, "red", "失敗 1/2 回")),
                      ((21, "green", "会議: x"), (26, "red", "今週は動いた跡なし"))):
            self.assertIsNone(self.run_with(*steps).closed_on, steps)

    def test_other_signals_are_untouched(self):
        r = self.run_with((21, "green", "x"), (26, "red", "失敗 2/3 回"), key="211 返信案内下書き")
        self.assertIsNone(r.closed_on)


class SourceRecoveryTest(unittest.TestCase):
    """直っても 🟢 を投稿しない信号は、元の見張りの状態で閉じる（アイテム589）"""
    KEY = "516 業者開拓フォロー｜S2地場紹介"
    NOW = datetime(2026, 12, 26, 8, 0, tzinfo=R.JST)

    def meta(self, **kw):
        return json.dumps({"at": "2026-12-25T20:22:59+00:00", "health": "green", "stall_status": "ok",
                           "last_contacted": "2026-12-24", **kw})

    def test_closes_only_when_every_condition_holds(self):
        red = date(2026, 12, 23)
        e = R.recovery_event(self.KEY, self.meta(), red, self.NOW)
        self.assertEqual((e.color, e.day), ("green", date(2026, 12, 26)))
        run = R.runs_of([ev(self.KEY, red, "red", "1797951745.0"), e], date(2026, 12, 26))[-1]
        self.assertEqual((run.closed_on, run.closed_why), (date(2026, 12, 26), "green"))
        for bad in ({"health": "yellow"}, {"health": "red"}, {"stall_status": "stale_marks"},
                    {"last_contacted": "2026-12-23"}, {"last_contacted": None}, {"last_contacted": "2026-12-27"},
                    {"at": "2026-12-24T00:00:00+00:00"}, {"at": "2026-12-27T00:00:00+00:00"}, {"at": "2026-12-25T20:22:59"}):
            self.assertIsNone(R.recovery_event(self.KEY, self.meta(**bad), red, self.NOW), bad)
        for broken in (None, "", "x", "[]"):
            self.assertIsNone(R.recovery_event(self.KEY, broken, red, self.NOW))

    def test_new_red_after_recovery_opens_again(self):
        e = R.recovery_event(self.KEY, self.meta(), date(2026, 12, 23), self.NOW)
        later = ev(self.KEY, date(2026, 12, 28), "red", "1798400000.0")
        rs = R.runs_of([ev(self.KEY, date(2026, 12, 23), "red", "1797951745.0"), e, later], date(2026, 12, 28))
        self.assertEqual((len(rs), rs[-1].first, rs[-1].closed_on), (2, date(2026, 12, 28), None))

    def test_reads_only_open_signals(self):
        other = ev("315 連携健全性・点検", date(2026, 12, 23), "red")
        with mock.patch.object(R, "rest") as rest:
            self.assertEqual(R.source_recoveries([other], self.NOW), [])
            rest.assert_not_called()
            rest.return_value = [{"key": "vendor_outreach_stall", "value": self.meta()}]
            got = R.source_recoveries([other, ev(self.KEY, date(2026, 12, 23), "red")], self.NOW)
        self.assertEqual([e.key for e in got], [self.KEY])
        self.assertNotIn("vendor_outreach_stall_s9", rest.call_args[0][1])

    def test_keys_match_what_the_runner_posts(self):
        import jarvis_vendor_outreach_stall_runner as V
        want = {R.norm_head(f"【ops】516 業者開拓フォロー｜{V.LANE_CFG[x]['label']}"): V.LANE_CFG[x]["meta_key"] for x in ("s2", "s9")}
        self.assertEqual(R.SOURCE_META, want)


class OnedriveHeadOnlyTest(unittest.TestCase):
    """夜のOneDrive写しの失敗は、詳細（rc1・件数・ok(1)）が違っても1枚（2026-12-23 アイテム589）"""

    HEAD = "夜のOneDrive写しが失敗"

    def test_detail_variants_share_one_key(self):
        details = [
            "orca-bots=失敗(rc1) jarvis-local-share=失敗(rc1) jarvis-reports=失敗(rc1) jarvis-state=失敗(rc1) agent-handoff=ok(1)（記録: ~/Library/Logs/mac_onedrive_backup/backup.log）",
            "orca-bots=失敗(rc1) jarvis-state=失敗(rc1) agent-handoff=ok(0)",
            "jarvis-state=失敗(rc1:agent_run_locks.json mmap)",
        ]
        keys = {R.norm_head(f"{self.HEAD}: {d}") for d in details} | {R.norm_head(self.HEAD)}
        self.assertEqual(keys, {self.HEAD})

    def test_recovery_green_closes_same_card(self):
        # 写し側が戻った回に出す 🟢（mac_to_onedrive_backup.sh・アイテム589）が同じ鍵で赤を閉じる
        o = R.parse_message("【ops】夜のOneDrive写しが失敗から戻った: 全部 ok（新規・更新 48件）"
                            "（記録: ~/Library/Logs/mac_onedrive_backup/backup.log）\n判定: 🟢 回っています")
        self.assertEqual([(x.key, x.color) for x in o], [(self.HEAD, "green")])
        evs = [ev(self.HEAD, date(2026, 12, 21), "red"), ev(self.HEAD, date(2026, 12, 23), "red"),
               ev(self.HEAD, date(2026, 12, 25), "green")]
        r = R.runs_of(evs, date(2026, 12, 25))[-1]
        self.assertEqual((r.closed_on, r.closed_why), (date(2026, 12, 25), "green"))

    def test_other_heads_keep_their_text(self):
        self.assertEqual(R.norm_head("Drive 同期が失敗: 3 件"), "Drive 同期が失敗:件")


class SupabaseBackupHeadOnlyTest(unittest.TestCase):
    """Supabase予備の失敗と、戻った回の 🟢 は1枚（2027-01-02 アイテム589・red:9ac83b77ed64）"""

    HEAD = "Supabase予備の取り込みが失敗"
    LOG = "（記録: ~/Library/Logs/supabase_mac_backup/backup.log）"

    def test_red_variants_share_one_key(self):
        long_red = R.parse_message(f"【ops】{self.HEAD}: Storage: 取れなかった物が 1件（次の回に取り直す）{self.LOG}\n判定: :red_circle: 要対応")
        short_red = R.parse_message(f"【ops】{self.HEAD}: Drive が見えない\n判定: :red_circle: 要対応")
        self.assertEqual([(o.key, o.color) for o in long_red + short_red], [(self.HEAD, "red")] * 2)
        self.assertEqual(R.signal_id(self.HEAD), "9ac83b77ed64")

    def test_recovery_green_closes_same_card(self):
        o = R.parse_message(f"【ops】{self.HEAD}から戻った: 全部 ok{self.LOG}\n判定: :large_green_circle: 回っています")
        self.assertEqual([(x.key, x.color) for x in o], [(self.HEAD, "green")])
        # 同じ日の 15:54 の 🔴 と 18:00 の 🟢（実際の投稿の時刻）
        evs = [ev(self.HEAD, date(2027, 1, 2), "red", "1798872873.482699"),
               ev(self.HEAD, date(2027, 1, 2), "green", "1798880406.679869")]
        r = R.runs_of(evs, date(2027, 1, 2))[-1]
        self.assertEqual((r.closed_on, r.closed_why), (date(2027, 1, 2), "green"))

    def test_size_warning_stays_separate(self):
        o = R.parse_message("🟡【ops】Supabase予備の大きさのずれ: Storage の全部の大きさが前の全部から+40%\n判定: 🟡 遅れ気味")
        # 🟡 の大きさのずれは失敗の赤とは別の信号のまま（🟢 で閉じる対象にしない）
        self.assertTrue(all(not x.key.startswith(self.HEAD) for x in o))

    def test_old_stored_keys_merge_into_head(self):
        old = [self.HEAD + ": orca-bots=失敗(rc1) agent-handoff=ok(1)", self.HEAD + ": jarvis-state=失敗(rc1)"]
        self.assertTrue(all(R.rekey(k) == self.HEAD for k in old))
        rows = R.merged_rows(set(old) | {self.HEAD}, {self.HEAD}, date(2026, 12, 24))
        self.assertEqual({r["signal_key"] for r in rows}, set(old))
        self.assertTrue(all(not r["is_open"] for r in rows))
        self.assertTrue(all(R.signal_id(self.HEAD) in r["latest_line"] for r in rows))


class GrokConsultSplitTest(unittest.TestCase):
    """Grok 定型報告の #consult の相談は、#report の週次の 🟢 では閉じない別の信号（2027-01-01 アイテム589）"""
    NAME = "リソース経営部長"
    SPLIT = NAME + R.CONSULT_SUFFIX

    def post(self, color, kind, ch):
        label = {"red": ":red_circle: 要対応", "green": ":large_green_circle: 回っています"}[color]
        return f"【Grok定型報告】{self.NAME}\n判定: {label}\n・種別: {kind}\n・題: x\n・ch: #{ch}\n\n本文"

    def test_consult_and_report_get_different_keys(self):
        con = R.parse_message(self.post("red", "要ボス判断", "consult"))
        rep = R.parse_message(self.post("green", "週次", "report"))
        self.assertEqual([(o.key, o.color, o.line) for o in con], [(self.SPLIT, "red", "種別: 要ボス判断")])
        self.assertEqual([(o.key, o.color) for o in rep], [(self.NAME, "green")])
        # Grok 以外の投稿は分けない
        self.assertEqual(R.parse_message("【consult】516 業者開拓フォロー｜S2地場紹介\n判定: 🔴 要対応\n・ch: #consult")[0].key,
                         "516 業者開拓フォロー｜S2地場紹介")

    def test_weekly_green_does_not_close_consult_red(self):
        con = R.parse_message(self.post("red", "要ボス判断", "consult"))[0]
        rep = R.parse_message(self.post("green", "週次", "report"))[0]
        evs = [ev(rep.key, date(2027, 1, 1), "green", "1.0"), ev(con.key, date(2027, 1, 1), "red", "2.0"),
               ev(rep.key, date(2027, 1, 3), "green", "3.0")]
        rows = {r["signal_key"]: r for r in R.build_signal_rows(evs, {}, date(2027, 1, 3), 6, {}, {})}
        self.assertEqual(set(rows), {self.SPLIT})
        self.assertTrue(rows[self.SPLIT]["is_open"])
        # 8日赤が来なければ閉じる
        r = R.runs_of([e for e in evs if e.key == self.SPLIT], date(2027, 1, 10))[-1]
        self.assertEqual((r.closed_on, r.closed_why), (date(2027, 1, 9), "quiet"))

    def test_stored_rows_are_split_and_old_card_points_to_new(self):
        self.assertEqual(R.split_consult(self.NAME, "consult", "種別: 要ボス判断"), self.SPLIT)
        self.assertEqual(R.split_consult(self.NAME, "report", "種別: 週次"), self.NAME)
        self.assertEqual(R.split_consult(self.SPLIT, "consult", "種別: 要ボス判断"), self.SPLIT)
        self.assertEqual(R.split_consult("516 業者開拓フォロー", "consult", "種別: x"), "516 業者開拓フォロー")
        self.assertEqual(R.split_consult("夜の点検", "consult", "止まっています"), "夜の点検")
        evs = [ev(self.NAME, date(2027, 1, 1), "green", "1.0"), ev(self.SPLIT, date(2027, 1, 1), "red", "2.0")]
        live = {r["signal_key"] for r in R.build_signal_rows(evs, {}, date(2027, 1, 1), 6, {}, {})}
        rows = R.cleared_rows({self.NAME}, live, evs, date(2027, 1, 2))
        self.assertEqual([r["signal_key"] for r in rows], [self.NAME])
        self.assertIn(R.signal_id(self.SPLIT), rows[0]["latest_line"])
        self.assertFalse(rows[0]["is_open"])

    def test_read_events_splits_and_dedups(self):
        stored = [{"signal_key": self.NAME, "ts": "2.0", "day": "2027-01-01", "color": "red", "line": "種別: 要ボス判断", "channel": "consult"},
                  {"signal_key": self.SPLIT, "ts": "2.0", "day": "2027-01-01", "color": "red", "line": "種別: 要ボス判断", "channel": "consult"},
                  {"signal_key": self.NAME, "ts": "1.0", "day": "2027-01-01", "color": "green", "line": "種別: 週次", "channel": "report"}]
        with mock.patch.object(R, "rest", return_value=stored):
            got = R.read_events(date(2026, 12, 4))
        self.assertEqual(sorted((e.key, e.ts) for e in got), [(self.NAME, "1.0"), (self.SPLIT, "2.0")])


if __name__ == "__main__":
    unittest.main()
