"""Slack 報告 FB（受けた → 対応した）の文面・未対応判定。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_slack_report_fb_lib as lib  # noqa: E402
import jarvis_slack_report_fb_poll as poll  # noqa: E402


class AckTextTest(unittest.TestCase):
    def test_unknown_does_not_ask_relabel(self) -> None:
        t = lib.build_ack_text("unknown", reply_preview="案件の間を空けて")
        self.assertTrue(t.startswith("【AIチーム】受けた"))
        self.assertNotIn("再送", t)
        self.assertNotIn("見栄え／内容／方針", t)
        self.assertNotIn("引用", t)

    def test_known_kind_has_label(self) -> None:
        self.assertIn("（見栄え）", lib.build_ack_text("layout"))

    def test_done_prefix(self) -> None:
        self.assertTrue(lib.build_done_text(summary="直した").startswith("【AIチーム】対応したよ"))


class OwnReplyTest(unittest.TestCase):
    def test_new_and_old_prefix_are_own(self) -> None:
        self.assertTrue(lib.is_ack_or_bot_reply({"text": "【AIチーム】受けた\n…"}))
        self.assertTrue(lib.is_ack_or_bot_reply({"text": "【Jarvis】対応したよ\n…"}))
        self.assertFalse(lib.is_ack_or_bot_reply({"text": "次と担当メモの間改行して"}))


class FooterTest(unittest.TestCase):
    def test_footer_off_by_default(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(lib.append_fb_footer("本文", channel="report"), "本文")

    def test_footer_opt_in(self) -> None:
        with mock.patch.dict(os.environ, {"JARVIS_SLACK_FB_FOOTER_ENABLE": "1"}, clear=True):
            self.assertIn(lib.FB_FOOTER_MARKER, lib.append_fb_footer("本文", channel="report"))


class PendingTest(unittest.TestCase):
    def test_is_pending(self) -> None:
        self.assertTrue(poll.is_pending({"kind": "unknown", "ack_ts": "1.2"}))
        self.assertTrue(poll.is_pending({"kind": "layout", "mark_only": True}))
        self.assertFalse(poll.is_pending({"kind": "skip_bot", "ack_ts": "1.2"}))
        self.assertFalse(poll.is_pending({"kind": "unknown", "ack_ts": "1.2", "done_at": "x"}))

    def test_hub_picks_only_banto(self) -> None:
        self.assertEqual(poll.channel_reply_rule("hub", "【Banto（Muse）より】715 が未投稿です"), "mark")
        self.assertEqual(poll.channel_reply_rule("hub", "【ホーク（Grok）より】715 起票しました"), "mark")
        self.assertEqual(poll.channel_reply_rule("hub", "Jarvis です。直しました"), "skip")
        self.assertEqual(poll.channel_reply_rule("report", "ここ直して"), "ack")
        self.assertEqual(poll.channel_reply_rule("report", "【Banto（Muse）より】指摘"), "ack")

    def test_prune_keeps_pending(self) -> None:
        processed = {f"report:{i}": {"kind": "skip_bot", "at": f"2026-10-25T{i:05d}"} for i in range(600)}
        processed["consult:old"] = {"kind": "unknown", "ack_ts": "1", "at": "2000-01-01"}
        out = poll.prune_processed(processed, keep=500)
        self.assertIn("consult:old", out)
        self.assertEqual(len(out), 500)


SHA = "U0CLH5AARJT"  # 000 シャア大佐（Orca ボット）
OWNER = "U0C7X79N4P7"
NOW = 1_796_200_000.0


def _human(ts: float, text: str) -> dict:
    return {"ts": f"{ts:.6f}", "user": OWNER, "text": text}


def _bot(ts: float, text: str, user: str = SHA) -> dict:
    return {"ts": f"{ts:.6f}", "user": user, "bot_id": "B1", "text": text}


class BotConversationTest(unittest.TestCase):
    """2026-12-03 #consult: 松野さんと大佐の会話を報告への指摘として拾った。"""

    def test_mention_to_bot_is_skipped(self) -> None:
        rep = _human(NOW - 3600, f"<@{SHA}> スマホでコピペして送れるようにして")
        self.assertEqual(
            poll.decide_reply(rep, [rep], channel="consult", now_ts=NOW), "skip_bot_mention"
        )

    def test_mention_to_unknown_bot_seen_in_thread(self) -> None:
        other = "U0ZZZZZZZZZ"
        rep = _human(NOW - 3600, f"<@{other}> 見て")
        msgs = [_bot(NOW - 7200, "前の報告", user=other), rep]
        self.assertEqual(
            poll.decide_reply(rep, msgs, channel="report", now_ts=NOW), "skip_bot_mention"
        )

    def test_mention_to_human_is_not_skipped(self) -> None:
        rep = _human(NOW - 3600, "<@U0HUMAN0001> これ見ておいて")
        self.assertEqual(poll.decide_reply(rep, [rep], channel="report", now_ts=NOW), "ack")

    def test_bot_answered_right_after_is_skipped(self) -> None:
        rep = _human(NOW - 3600, "スマホでは文章コピペできなかった")
        msgs = [rep, _bot(NOW - 3600 + 21, "原因の見当がつきました")]
        self.assertEqual(
            poll.decide_reply(rep, msgs, channel="consult", now_ts=NOW), "skip_bot_answered"
        )

    def test_bot_answer_long_after_does_not_count(self) -> None:
        rep = _human(NOW - 7200, "ここ直して")
        msgs = [rep, _bot(NOW - 7200 + poll.BOT_ANSWER_WINDOW_SEC + 60, "別件の報告")]
        self.assertEqual(poll.decide_reply(rep, msgs, channel="report", now_ts=NOW), "ack")

    def test_own_ack_is_not_a_bot_answer(self) -> None:
        rep = _human(NOW - 3600, "ここ直して")
        msgs = [rep, _bot(NOW - 3600 + 30, "【AIチーム】受けた\n直したら…", user="UOWN")]
        self.assertEqual(poll.decide_reply(rep, msgs, channel="report", now_ts=NOW), "ack")

    def test_fresh_reply_waits_for_bot(self) -> None:
        rep = _human(NOW - 30, "ここ直して")
        self.assertEqual(poll.decide_reply(rep, [rep], channel="report", now_ts=NOW), "defer")

    def test_old_reply_is_not_acked(self) -> None:
        rep = _human(NOW - (poll.STALE_ACK_HOURS + 3) * 3600, "ここ直して")
        self.assertEqual(poll.decide_reply(rep, [rep], channel="consult", now_ts=NOW), "stale")

    def test_hub_rule_unchanged(self) -> None:
        rep = _human(NOW - 3600, f"【Banto（Muse）より】<@{SHA}> 715 が未投稿です")
        self.assertEqual(poll.decide_reply(rep, [rep], channel="hub", now_ts=NOW), "mark")


class OneAckPerThreadTest(unittest.TestCase):
    def _run(self, reps: list[dict]) -> tuple[list, dict]:
        posts: list = []
        state = {"processed": {}}

        def fake_post(cid, pts, text, *, token, dry_run):
            posts.append((pts, text))
            return f"9{len(posts)}.000001"

        parent = {"ts": "1796100000.000001", "reply_count": len(reps)}
        cfg = {"channels": {"report": {"id": "C1"}}}
        argv = ["poll", "--apply", "--channels", "report"]
        fixed_now = poll.datetime.fromtimestamp(NOW, tz=poll.timezone.utc)
        with mock.patch.object(poll, "load_state", return_value=state), mock.patch.object(
            poll, "save_state"
        ), mock.patch.object(poll, "load_config", return_value=cfg), mock.patch.object(
            poll, "slack_token", return_value="x"
        ), mock.patch.object(poll, "history", return_value=[parent]), mock.patch.object(
            poll, "replies", return_value=reps
        ), mock.patch.object(poll, "post_thread_ack", side_effect=fake_post), mock.patch.object(
            poll, "add_reaction", return_value=True
        ), mock.patch.object(poll, "datetime") as dt, mock.patch.object(sys, "argv", argv):
            dt.now.return_value = fixed_now
            self.assertEqual(poll.main(), 0)
        return posts, state["processed"]

    def test_several_replies_get_one_ack(self) -> None:
        reps = [
            _human(NOW - 3000, "ここ直して"),
            _human(NOW - 2900, "あとここも"),
            _human(NOW - 2800, "見栄え: 短く"),
        ]
        posts, processed = self._run(reps)
        self.assertEqual(len(posts), 1)
        self.assertIn("3件", posts[0][1])
        acks = {v["ack_ts"] for v in processed.values()}
        self.assertEqual(len(acks), 1)
        self.assertEqual(len(processed), 3)

    def test_bot_conversation_gets_no_ack(self) -> None:
        t = NOW - 3000
        reps = [
            _human(t, f"<@{SHA}> スマホでコピペして送れるようにして"),
            _human(t + 20, "スマホでは文章コピペできなかった"),
            _bot(t + 41, "原因の見当がつきました"),
            _human(t + 66, "これがコピーできた"),
            _bot(t + 83, "見立てを直しました"),
        ]
        posts, processed = self._run(reps)
        self.assertEqual(posts, [])
        kinds = sorted(v["kind"] for v in processed.values())
        self.assertEqual(
            kinds, ["skip_bot", "skip_bot", "skip_bot_answered", "skip_bot_answered", "skip_bot_mention"]
        )
        self.assertFalse(any(poll.is_pending(v) for v in processed.values()))


class DoneSiblingsTest(unittest.TestCase):
    def test_siblings_share_ack(self) -> None:
        processed = {
            "report:1": {"channel": "report", "thread_ts": "T", "ack_ts": "A", "kind": "unknown"},
            "report:2": {"channel": "report", "thread_ts": "T", "ack_ts": "A", "kind": "unknown"},
            "report:3": {"channel": "report", "thread_ts": "T", "ack_ts": "B", "kind": "unknown"},
            "report:4": {"channel": "report", "thread_ts": "T", "ack_ts": "A", "kind": "x", "done_at": "d"},
        }
        self.assertEqual(poll.sibling_keys(processed, "report:1"), ["report:2"])
        self.assertEqual(poll.sibling_keys(processed, "report:3"), [])


class HistoryOrderTest(unittest.TestCase):
    def test_history_passes_latest_and_pages(self) -> None:
        calls: list[dict] = []

        def fake_api(method, token, params):
            calls.append(dict(params))
            if "cursor" not in params:
                return {"messages": [{"ts": "3"}, {"ts": "2"}], "has_more": True,
                        "response_metadata": {"next_cursor": "c1"}}
            return {"messages": [{"ts": "1"}], "has_more": False}

        with mock.patch.object(poll, "_api", side_effect=fake_api):
            out = poll.history("C1", token="x", limit=200, oldest=1.0)
        self.assertEqual([m["ts"] for m in out], ["3", "2", "1"])
        self.assertIn("latest", calls[0])
        self.assertEqual(calls[1]["cursor"], "c1")


class AckCountTextTest(unittest.TestCase):
    def test_count(self) -> None:
        self.assertTrue(lib.build_ack_text("unknown", count=3).startswith("【AIチーム】受けた（3件）"))
        self.assertTrue(lib.build_ack_text("layout", count=2).startswith("【AIチーム】受けた（見栄え・2件）"))
        self.assertEqual(lib.build_ack_text("unknown").split("\n")[0], "【AIチーム】受けた")


class MergeDoneFromDiskTest(unittest.TestCase):
    def test_keeps_done_written_by_other_process(self):
        mem = {"processed": {"consult:1": {"ack_ts": "9"}, "consult:2": {"ack_ts": "8"}}}
        disk = {"processed": {"consult:1": {"ack_ts": "9", "done_at": "x", "done_ts": "y", "done_summary": "z"}}}
        poll.merge_done_from_disk(mem, disk)
        self.assertEqual(mem["processed"]["consult:1"]["done_at"], "x")
        self.assertEqual(mem["processed"]["consult:1"]["done_summary"], "z")
        self.assertNotIn("done_at", mem["processed"]["consult:2"])
        self.assertFalse(poll.is_pending(mem["processed"]["consult:1"]))

    def test_memory_done_wins(self):
        mem = {"processed": {"consult:1": {"ack_ts": "9", "done_at": "new"}}}
        disk = {"processed": {"consult:1": {"ack_ts": "9", "done_at": "old"}}}
        poll.merge_done_from_disk(mem, disk)
        self.assertEqual(mem["processed"]["consult:1"]["done_at"], "new")


if __name__ == "__main__":
    unittest.main()
