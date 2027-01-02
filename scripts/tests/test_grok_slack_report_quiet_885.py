"""Grok 定型報告の #report 出し分け（アイテム885）。Slack・Drive・実 state に触れない。

正常の定型報告（🔴なし・要ボスなし・問いの形なし）は #report に出さず実行ログへ。
🔴・要ボスあり・問いの形・#report 以外の行き先は今までどおり出す。戻し: JARVIS_GROK_SLACK_REPORT_QUIET=0。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_grok_slack_report_apply as g  # noqa: E402

# 実物（12/27 コーチング週次）の形だけをまねた架空の本文。要ボス: なし・①②は次の一手の箇条
NORMAL_WEEKLY = """【コーチング部長】2026-12-27 週次
SB週次: Drive OK
- DX次アクション（48時間以内・2件）:
　① 架空の確認を12/29までに返す
　② 架空の案を出す
- 要ボス: なし
- 関連:
　・[材料](https://docs.google.com/document/d/x/edit?usp=drivesdk&ouid=1)
"""


class KeepReasonTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict("os.environ", {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        import os

        os.environ.pop(g.QUIET_ENV, None)

    def keep(self, body, **meta):
        return g.report_keep_reason(meta, body)

    def test_normal_weekly_is_quiet(self):
        self.assertEqual(self.keep(NORMAL_WEEKLY, title="コーチング部 週次", kind="週次"), "")

    def test_boss_none_variants_are_quiet(self):
        for line in ("要ボス: なし", "要ボス：なし（12/22までに案が出たら続きへ）", "*要ボス*: なし", "要ボスなし", "📌要ボス: 無し"):
            with self.subTest(line=line):
                self.assertEqual(self.keep(f"週次のまとめ\n{line}\n"), "")

    def test_boss_ask_is_kept(self):
        for line in (
            "要ボス: 戸建の頭金をどこから出すか（持越）",
            "要ボス（今朝の相談のまま）: 不足分",
            "要ボス*: 月額を1行で",
            "要ボス_: 上の①②の回答",
            "📌要ボス\n1. 架空の判断",
            "要ボス判断",
        ):
            with self.subTest(line=line):
                self.assertEqual(self.keep(f"週次のまとめ\n{line}\n"), "boss")

    def test_boss_consult_pointer_only_is_quiet(self):
        # ホークの書き方（2027-01-02〜）: 中身は #consult に出し、#report には指し示す1行だけ
        for line in (
            "要ボス：#consult 参照",
            "要ボス: #consult参照（1件）",
            "- *要ボス*: ＃consult を参照。",
            "要ボス: <#C0ABC123|consult> 参照",
        ):
            with self.subTest(line=line):
                self.assertEqual(self.keep(f"月次のまとめ\n{line}\n"), "")

    def test_boss_consult_pointer_with_extra_ask_is_kept(self):
        for line in ("要ボス：#consult 参照、ほかに架空の判断", "要ボス：#consult で架空の判断"):
            with self.subTest(line=line):
                self.assertEqual(self.keep(f"月次のまとめ\n{line}\n"), "boss")
        # 指し示す行とは別に、中身のある要ボスがあれば残す
        self.assertEqual(self.keep("要ボス：#consult 参照\n要ボス: 架空の判断\n"), "boss")

    def test_boss_in_kind_is_kept(self):
        self.assertEqual(self.keep("本文だけ", kind="要ボス判断"), "boss")

    def test_red_and_yellow_are_kept(self):
        self.assertEqual(self.keep("🔴 取込が止まった\n要ボス: なし"), "red")
        self.assertEqual(self.keep("🟡 途中\n要ボス: なし"), "red")

    def test_question_forms_are_kept(self):
        for body in (
            "この進め方でよいか？",
            "続けますか",
            "どちらにしますか",
            "年会費は続けるでしょうか",
            "A/B のどれか",
            "案1: 続ける 案2: やめる",
            "選択肢は3つ",
        ):
            with self.subTest(body=body):
                self.assertEqual(self.keep(body + "\n要ボス: なし"), "question")

    def test_url_query_and_numbered_list_are_not_questions(self):
        body = ("1. 架空の箇条\n2. 次の箇条\n① 一つ目\n② 二つ目\n[x](https://example.com/a?b=c)\n"
                "画面 `?diag=1` と（?diag=1）を見る。2件はどちらも済み\n要ボス: なし")
        self.assertEqual(self.keep(body), "")

    def test_rollback_env_keeps_everything(self):
        with patch.dict("os.environ", {g.QUIET_ENV: "0"}):
            self.assertEqual(self.keep(NORMAL_WEEKLY), "rollback_env")


class ApplyRoutingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inbox = self.root / "inbox"
        self.archive = self.root / "archive"
        self.inbox.mkdir()
        self.archive.mkdir()
        self.state = self.root / "state" / "grok_bridge_inbox.json"
        self.state.parent.mkdir()
        self.log = self.state.parent / g.QUIET_LOG_NAME
        for target, kw in (
            ("INBOX_STATE_PATH", {"new": self.state}),
            ("folder", {"side_effect": lambda name: self.inbox if name == "inbox_from_grok" else self.archive}),
        ):
            p = patch.object(g, target, **kw)
            p.start()
            self.addCleanup(p.stop)
        self.posts: list[tuple[str, str]] = []
        p = patch.object(g, "post_slack", side_effect=lambda ch, text, **k: self.posts.append((ch, text)) or {"ok": True})
        p.start()
        self.addCleanup(p.stop)
        env = patch.dict("os.environ", {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        import os

        os.environ.pop(g.QUIET_ENV, None)
        os.environ.pop("SLACK_CHANNEL_PURCHASE", None)

    def put(self, name, body, **meta):
        meta = {"action": "slack_report", "source": "coaching", "bot": "架空部長", "title": "週次", **meta}
        path = self.inbox / name
        path.write_text("---\n" + "\n".join(f"{k}: {v}" for k, v in meta.items()) + "\n---\n" + body, encoding="utf-8")
        return path

    def run_apply(self, dry_run=False):
        return g.apply_reports(g.iter_targets(), dry_run=dry_run, archive_done=True)

    def test_normal_report_is_logged_archived_not_posted(self):
        self.put("weekly.md", NORMAL_WEEKLY, channel="report")
        res = self.run_apply()
        self.assertEqual(self.posts, [])
        self.assertTrue(res[0]["post"]["quiet"])
        self.assertTrue(res[0]["post"]["ok"])
        self.assertTrue((self.archive / "weekly.md").exists())  # 本文は 90_archive に残る
        row = json.loads(self.log.read_text(encoding="utf-8").strip())
        self.assertEqual((row["file"], row["bot"], row["title"]), ("weekly.md", "架空部長", "週次"))
        self.assertNotIn("架空の確認", self.log.read_text(encoding="utf-8"))  # 本文は記録に写さない

    def test_boss_report_still_posts_to_report(self):
        self.put("resource.md", "まとめ\n要ボス: 架空の判断\n", channel="report")
        self.run_apply()
        self.assertEqual([c for c, _ in self.posts], ["report"])
        self.assertFalse(self.log.exists())

    def test_other_channels_unchanged(self):
        self.put("c.md", NORMAL_WEEKLY, channel="consult")
        self.put("h.md", NORMAL_WEEKLY, channel="ai-hub")
        self.put("o.md", NORMAL_WEEKLY, channel="ops")
        self.run_apply()
        self.assertEqual(sorted(c for c, _ in self.posts), ["consult", "hub", "ops"])

    def test_default_channel_is_report_and_quiet(self):
        self.put("nochan.md", NORMAL_WEEKLY)
        self.run_apply()
        self.assertEqual(self.posts, [])

    def test_dry_run_writes_no_log_and_keeps_file(self):
        self.put("weekly.md", NORMAL_WEEKLY, channel="report")
        res = self.run_apply(dry_run=True)
        self.assertTrue(res[0]["post"]["quiet"] and res[0]["post"]["dry_run"])
        self.assertEqual(self.posts, [])
        self.assertFalse(self.log.exists())
        self.assertTrue((self.inbox / "weekly.md").exists())

    def test_log_write_failure_keeps_file_in_inbox(self):
        self.put("weekly.md", NORMAL_WEEKLY, channel="report")
        with patch("builtins.open", side_effect=OSError("read-only")):
            res = self.run_apply()
        self.assertFalse(res[0]["post"]["ok"])
        self.assertTrue((self.inbox / "weekly.md").exists())  # 黙って捨てず次回に回す
        self.assertEqual(self.posts, [])

    def test_quiet_revision_counts_as_delivered(self):
        self.put("w_2027-W01_rev1.md", NORMAL_WEEKLY, channel="report")
        self.run_apply()
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(list(state["slack_report_versions"].values())[0]["rev"], 1)
        # 次の版で要ボスが付いたら #report に出る
        self.put("w_2027-W01_rev2.md", "要ボス: 架空の判断\n", channel="report")
        self.run_apply()
        self.assertEqual([c for c, _ in self.posts], ["report"])

    def test_rollback_env_posts_normal_report(self):
        self.put("weekly.md", NORMAL_WEEKLY, channel="report")
        with patch.dict("os.environ", {g.QUIET_ENV: "0"}):
            self.run_apply()
        self.assertEqual([c for c, _ in self.posts], ["report"])
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
