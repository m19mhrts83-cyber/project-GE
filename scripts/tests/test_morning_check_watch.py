#!/usr/bin/env python3
"""9:00 の朝確認の見張り（jarvis_morning_check_watch.py）のテスト（ネットワーク不要）。"""
from __future__ import annotations

import io
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_morning_check_watch as w  # noqa: E402

JST = timezone(timedelta(hours=9))
HAWK, BANTO, TAISA = "U0CMQMUALDP", "U0CM0MLFBGT", "U0CLH5AARJT"


def ts(h: int, m: int = 0) -> str:
    return f"{datetime(2026, 11, 30, h, m, tzinfo=JST).timestamp():.6f}"


def msg(text: str, user: str | None = None, h: int = 6, m: int = 15, **kw) -> dict:
    d = {"text": text, "ts": ts(h, m), **kw}
    if user:
        d["user"] = user
    return d


class Morning(unittest.TestCase):
    def found(self, *messages) -> bool:
        return w.judge(list(messages), [], "9:00")["morning"] is not None

    def test_hawk_and_banto_apps(self):
        self.assertTrue(self.found(msg("朝確認 11/30\n変化なし", HAWK)))
        self.assertTrue(self.found(msg("おはようございます\n本日の担当：番頭", BANTO)))

    def test_ghost_written_posts_as_owner(self):
        self.assertTrue(self.found(msg("【ホーク（Grok）より】朝の確認・Banto代行（11/27）\n■ 変化", w.OWNER)))
        self.assertTrue(self.found(msg("朝の確認・Banto代行（11/26）\n■ 変化", w.OWNER)))
        self.assertTrue(self.found(msg("朝の確認\n本文\n【Banto（Muse）より】\n*使用して送信されました* Cursor", w.OWNER)))
        self.assertTrue(self.found(msg("【Grok・ホーク】朝確認", username="Jarvis AI Team")))

    def test_others_do_not_count(self):
        self.assertFalse(self.found(msg("【000 大佐 → ホーク】朝確認の時刻の件", TAISA)))
        self.assertFalse(self.found(msg("朝確認はどうしますか", w.OWNER)))
        self.assertFalse(self.found(msg("【不動産部長（Grok）より】本日分\n朝確認はホークから", w.OWNER)))

    def test_absence_notice_and_unrelated(self):
        self.assertFalse(self.found(msg("朝の見張り 06:35\n朝確認がまだ出ていません", BANTO)))
        self.assertFalse(self.found(msg("朝確認がホークから出ていません。代行します", BANTO)))
        self.assertFalse(self.found(msg("S9 の送信を終えました", BANTO)))

    def test_stand_in_with_substance_counts_despite_absent_preamble(self):
        head = "※ ホークの 6:15 朝確認が今朝は出ていないため、番頭が代行します。09:00 の再確認でホークの復帰を確認します。"
        r = w.judge([msg(f"{head}\n\n■ 天気\n・晴れ\n\n■ 変化があった点\n・なし", BANTO, h=6, m=39)], [], "9:00")
        self.assertIsNone(r["alert"])
        self.assertEqual(r["morning"][1], "番頭")
        self.assertTrue(self.found(msg(f"{head}\n本日の担当：番頭", BANTO)))
        self.assertTrue(self.found(msg(f"{head}\n・台帳は一致\n・未返信1件", BANTO)))
        self.assertTrue(self.found(msg(f"【Banto（Muse）より】\n{head}\n■ 天気\n・晴れ", w.OWNER)))
        self.assertFalse(self.found(msg(f"{head}\n■ 天気\n・晴れ", TAISA)))

    def test_short_absence_notice_does_not_count(self):
        self.assertFalse(self.found(msg("朝確認が今朝は出ていないため、番頭が代行します。", BANTO)))
        self.assertFalse(self.found(msg("朝確認がまだ出ていません。\n番頭が代行します。", BANTO)))
        self.assertFalse(self.found(msg("朝確認は未投稿です。天気もまだです", BANTO)))
        self.assertFalse(self.found(msg("朝確認が出ていません\n【Banto（Muse）より】\n*使用して送信されました* Cursor", w.OWNER)))

    def test_no_change_wording_still_counts(self):
        self.assertTrue(self.found(msg("朝の確認｜変化なし", HAWK)))

    def test_thread_reply_ignored(self):
        self.assertFalse(self.found(msg("朝確認です", HAWK, thread_ts=ts(5))))

    def test_blocks_only(self):
        m = {"user": HAWK, "ts": ts(6), "text": "", "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": "朝確認"}}]}
        self.assertTrue(self.found(m))


class Alert(unittest.TestCase):
    def test_nothing_gives_one_line(self):
        r = w.judge([], [], "9:00")
        self.assertEqual(r["alert"], "【見張り】9:00 時点で朝確認がホーク・番頭どちらからも出ていません（15点の13）")
        self.assertEqual(r["bucho"], "skip")
        self.assertFalse(r["duplicate"])

    def test_present_gives_nothing(self):
        self.assertIsNone(w.judge([msg("朝確認", HAWK)], [], "9:00")["alert"])

    def test_own_alert_is_not_morning_check_and_not_repeated(self):
        first = w.judge([], [], "9:00")["alert"]
        r = w.judge([msg(first, h=9, m=0, bot_id="B1", username="朝の見張り")], [], "9:05")
        self.assertIsNone(r["morning"])
        self.assertTrue(r["duplicate"])

    def test_captain_faced_posts_are_judged_by_text(self):
        """隊長の名前で出ると username・user・bot_id が変わる。Webhook の時と同じ判定にする。"""
        app = {"bot_id": "B0C83CKLHV3", "subtype": "bot_message"}
        grok_report = msg("【Grok定型報告】朝確認の台帳を更新", username="Grok・ホーク", **app)
        self.assertIsNone(w.judge([grok_report], [], "9:00")["morning"])
        for extra in ({}, {"user": "U0C7TA8TA5D"}):
            stand_in = msg("【Grok・ホーク】朝確認\n■ 天気", username="Grok・ホーク", **app, **extra)
            self.assertEqual(w.judge([stand_in], [], "9:00")["morning"][1], "ホーク")
            first = w.judge([], [], "9:00")["alert"]
            r = w.judge([msg(first, h=9, m=0, username="シャア大佐", **app, **extra)], [], "9:05")
            self.assertIsNone(r["morning"])
            self.assertTrue(r["duplicate"])

    def test_bucho(self):
        app = msg("本日分 11/30", "U0APP", h=7, bot_id="B2", bot_profile={"name": "Grok・不動産部長"})
        hawk = msg("朝確認", HAWK)
        self.assertIsNone(w.judge([hawk, app], ["Grok・不動産部長"], "9:00")["alert"])
        self.assertIsNone(w.judge([hawk, app], ["U0APP"], "9:00")["alert"])
        r = w.judge([hawk], ["Grok・不動産部長"], "9:00")
        self.assertEqual(r["alert"], "【見張り】9:00 時点で部長の本日分なし")
        both = w.judge([], ["U0APP"], "9:00")["alert"]
        self.assertIn("どちらからも出ていません", both)
        self.assertIn("部長の本日分なし", both)
        self.assertNotIn("\n", both)


class Timing(unittest.TestCase):
    def plan(self, h: int, m: int = 0) -> str:
        return w.plan_wait(datetime(2026, 11, 30, h, m, tzinfo=JST))[0]

    def test_plan(self):
        self.assertEqual(self.plan(2, 0), "skip")
        self.assertEqual(self.plan(3, 20), "sleep")
        self.assertEqual(self.plan(8, 59), "sleep")
        self.assertEqual(self.plan(9, 0), "check")
        self.assertEqual(self.plan(17, 59), "check")
        self.assertEqual(self.plan(18, 0), "skip")
        self.assertEqual(self.plan(23, 30), "skip")

    def test_label(self):
        self.assertEqual(w.time_label(datetime(2026, 11, 30, 9, 3, tzinfo=JST)), "9:00")
        self.assertEqual(w.time_label(datetime(2026, 11, 30, 11, 5, tzinfo=JST)), "11:05")


class Run(unittest.TestCase):
    def run_main(self, argv, history) -> tuple[int, str, mock.MagicMock]:
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"SLACK_BOT_TOKEN": "x", "MORNING_WATCH_BUCHO": ""}), \
                mock.patch.object(w, "fetch_history", **history), \
                mock.patch.object(w, "post_hub", return_value=0) as post, \
                redirect_stdout(out), redirect_stderr(out):
            rc = w.main(argv)
        return rc, out.getvalue(), post

    def test_dry_run_never_posts_and_hides_body(self):
        rc, out, post = self.run_main(["--dry-run", "--date", "2026-11-01"], {"return_value": []})
        self.assertEqual(rc, 0)
        self.assertIn("dry-run", out)
        post.assert_not_called()
        rc, out, post = self.run_main(["--dry-run"], {"return_value": [msg("朝確認 ひみつの本文", HAWK)]})
        self.assertIn("朝確認: あり", out)
        self.assertNotIn("ひみつ", out)
        post.assert_not_called()

    def test_live_posts_once_when_absent(self):
        rc, _, post = self.run_main([], {"return_value": []})
        self.assertEqual(rc, 0)
        post.assert_called_once()

    def test_unreadable_is_failure_without_post(self):
        rc, out, post = self.run_main([], {"side_effect": RuntimeError("not_in_channel")})
        self.assertEqual(rc, 1)
        self.assertIn("招待", out)
        post.assert_not_called()

    def test_date_requires_dry_run(self):
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            w.main(["--date", "2026-11-01"])


if __name__ == "__main__":
    unittest.main()
