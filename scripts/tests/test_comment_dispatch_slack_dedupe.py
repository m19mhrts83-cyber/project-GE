#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""317 #report fingerprint dedupe（同一未処理バックログ連投防止）."""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))


def _load():
    path = SCRIPTS / "jarvis_comment_dispatch.py"
    spec = importlib.util.spec_from_file_location("jarvis_comment_dispatch", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cd = _load()


class TestSlackReportFingerprint(unittest.TestCase):
    def test_stable_for_same_notes(self):
        notes = [
            {"row_id": 2, "kind": "要判断"},
            {"row_id": 1, "kind": "確認のみ"},
        ]
        a = cd.slack_report_fingerprint(path="mac", notes=notes, phase_b=[])
        b = cd.slack_report_fingerprint(
            path="mac",
            notes=list(reversed(notes)),
            phase_b=[],
        )
        self.assertEqual(a, b)
        self.assertIn("1:確認のみ", a)
        self.assertIn("2:要判断", a)

    def test_changes_when_note_added(self):
        n1 = [{"row_id": 1, "kind": "要判断"}]
        n2 = [{"row_id": 1, "kind": "要判断"}, {"row_id": 9, "kind": "要実装"}]
        a = cd.slack_report_fingerprint(path="mac", notes=n1, phase_b=[])
        b = cd.slack_report_fingerprint(path="mac", notes=n2, phase_b=[])
        self.assertNotEqual(a, b)

    def test_path_matters(self):
        notes = [{"row_id": 1, "kind": "要判断"}]
        a = cd.slack_report_fingerprint(path="mac", notes=notes, phase_b=[])
        b = cd.slack_report_fingerprint(path="failover", notes=notes, phase_b=[])
        self.assertNotEqual(a, b)


class TestShouldPostSlackReport(unittest.TestCase):
    def test_skip_identical_backlog(self):
        notes = [{"row_id": 88, "kind": "要判断"}]
        fp = cd.slack_report_fingerprint(path="mac", notes=notes, phase_b=[])
        ok, out_fp, reason = cd.should_post_slack_report(
            path="mac", notes=notes, phase_b=[], last_fp=fp
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "dedupe_same_fingerprint")
        self.assertEqual(out_fp, fp)

    def test_post_when_fingerprint_new(self):
        notes = [{"row_id": 88, "kind": "要判断"}]
        ok, _fp, reason = cd.should_post_slack_report(
            path="mac", notes=notes, phase_b=[], last_fp=None
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "new_or_changed")

    def test_noop_when_empty_mac(self):
        ok, _fp, reason = cd.should_post_slack_report(
            path="mac", notes=[], phase_b=[], last_fp=None
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "noop")

    def test_failover_empty_still_interesting_once(self):
        ok, fp, reason = cd.should_post_slack_report(
            path="failover", notes=[], phase_b=[], last_fp=None
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "new_or_changed")
        ok2, _fp2, reason2 = cd.should_post_slack_report(
            path="failover", notes=[], phase_b=[], last_fp=fp
        )
        self.assertFalse(ok2)
        self.assertEqual(reason2, "dedupe_same_fingerprint")


class TestFailoverStateless(unittest.TestCase):
    """GHA 冗長は Mac の .jarvis_state を持たない前提。"""

    def test_python_falls_back_off_mac(self):
        self.assertTrue(cd.PY.exists() or cd.PY == Path(sys.executable))

    def test_reacted_reply_counts_as_handled(self):
        from jarvis_slack_report_fb_lib import has_handled_reaction

        self.assertTrue(has_handled_reaction({"reactions": [{"name": "eyes"}]}))
        self.assertTrue(
            has_handled_reaction({"reactions": [{"name": "white_check_mark"}]})
        )
        self.assertFalse(has_handled_reaction({"reactions": [{"name": "+1"}]}))
        self.assertFalse(has_handled_reaction({"text": "見栄え: グラフにして"}))


class TestSlackReportLayout(unittest.TestCase):
    """#report 本文は iPhone 向け（41_）: rc・path を出さない／項目は空行で区切る。"""

    def _notes(self):
        return [
            {"row_id": 1, "kind": "要判断", "task_title": "A案件の件", "comment": "方針どうする？"},
            {"row_id": 2, "kind": "無関係", "task_title": "B案件の件", "comment": "了承済みのためクローズ。"},
        ]

    def test_empty_when_nothing_to_report(self):
        self.assertEqual(cd.build_report(path="mac", fb_rc=0, wh_rc=0, notes=[], phase_b=[]), "")

    def test_no_internal_codes(self):
        text = cd.build_report(path="mac", fb_rc=0, wh_rc=1, notes=self._notes(), phase_b=[])
        self.assertNotIn("rc=", text)
        self.assertNotIn("path=", text)
        self.assertNotIn("[要判断]", text)
        self.assertTrue(text.startswith("【報告】317 コメント起動"))

    def test_items_separated_by_blank_line(self):
        text = cd.build_report(path="mac", fb_rc=0, wh_rc=0, notes=self._notes(), phase_b=[])
        self.assertIn("\n\n1. A案件の件\n", text)
        self.assertIn("\n\n2. B案件の件\n", text)
        self.assertIn("判断待ち｜", text)
        self.assertIn("メモ｜", text)

    def test_failover_marker_and_next_line(self):
        text = cd.build_report(path="failover", fb_rc=0, wh_rc=0, notes=self._notes(), phase_b=[])
        self.assertIn("（Mac停止中・GHA）", text)
        self.assertIn("次: 判断待ちは大佐に一声", text)

    def test_clip_cuts_on_boundary(self):
        out = cd._clip("あいうえお。かきくけこさしすせそ", 9)
        self.assertTrue(out.endswith("…"))
        self.assertLessEqual(len(out), 10)


class TestReportShape(unittest.TestCase):
    def _note(self, i, title, comment, kind="要判断"):
        return {"row_id": i, "task_title": title, "comment": comment, "kind": kind}

    def test_agent_header_comments_are_excluded(self):
        from jarvis_todoist_webhook_handle import is_agent_comment

        for t in (
            "【300 ラス隊長 11/25 期日なしの棚卸し】 判定: やめる候補？",
            "【Jarvis】サマリ: 完了",
            "【318】記録",
            "【317 コメント拾い】報告",
        ):
            self.assertTrue(is_agent_comment(t), t)
        self.assertFalse(is_agent_comment("これはどうする？"))
        self.assertFalse(is_agent_comment("【急ぎ】この件どうする？"))

    def test_decision_line_strips_header_and_label(self):
        out = cd._decision_line("【ダミー 11/25 棚卸し】 判定: 古いので閉じる。やめてよいですか？")
        self.assertEqual(out, "やめてよいですか？")
        self.assertNotIn("【", out)
        self.assertNotIn("判定", cd._decision_line("判定: 期日を決める"))

    def test_same_decision_is_folded(self):
        notes = [
            self._note(i, f"ダミータスク{i}", "【ダミー】 判定: 棚卸し。やめてよいですか？")
            for i in range(1, 4)
        ] + [self._note(9, "別件", "来週にずらす？")]
        out = cd.build_report(path="mac", fb_rc=0, wh_rc=0, notes=notes, phase_b=[])
        self.assertIn("未処理 4件", out)
        self.assertIn("ほか2件", out)
        self.assertIn("同じ内容の判断 3件 → 項目でまとめて", out)
        self.assertEqual(out.count("やめてよいですか"), 0)
        self.assertIn("来週にずらす？", out)
        self.assertIn("次: 判断待ちは大佐に一声", out)

    def test_no_next_line_when_no_decision_pending(self):
        notes = [self._note(1, "ダミー", "確認済み、了承です", kind="要判断")]
        out = cd.build_report(path="mac", fb_rc=0, wh_rc=0, notes=notes, phase_b=[])
        self.assertNotIn("次: 判断待ち", out)


class TestSlackTargets(unittest.TestCase):
    """#report は判断待ちだけ。受付・メモ・自分の受領返信の戻りは出さない（ダミー値）。"""

    def _note(self, i, comment, uid="1"):
        return {
            "row_id": i,
            "task_title": f"ダミー{i}",
            "comment": comment,
            "kind": cd.classify_todoist_comment(comment),
            "posted_uid": uid,
        }

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"TODOIST_JARVIS_USER_IDS": "999"})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("JARVIS_COMMENT_DISPATCH_REPORT_ALL", None)

    def _notes(self):
        return [
            self._note(1, "【AIチーム】見たよ（受けた）\n引用: どちらにする？"),
            self._note(2, "どちらにする？", uid="999"),
            self._note(3, "了承です"),
            self._note(4, "クローズして"),
            self._note(5, "直して"),
            self._note(6, "来週と再来週、どちらにする？"),
        ]

    def test_only_judgment_remains(self):
        notes, pb = cd.slack_targets(self._notes(), ["1:local_ok", "2:cloud_fail:x"])
        self.assertEqual([n["row_id"] for n in notes], [6])
        self.assertEqual(pb, ["2:cloud_fail:x"])

    def test_receipts_only_is_noop(self):
        notes, pb = cd.slack_targets(self._notes()[:5], [])
        ok, _fp, reason = cd.should_post_slack_report(path="mac", notes=notes, phase_b=pb, last_fp=None)
        self.assertFalse(ok)
        self.assertEqual(reason, "noop")

    def test_closure_word_with_question_remains(self):
        for text in (
            "了承です。次も進めますか",
            "クローズしてもいいですか？",
            "完了しました。来月分も続けるでしょうか。",
            "確認済。どちらで進めるか教えて",
            "対応済。残りは A/B",
            "完了。次の案: 1) 続ける 2) 止める",
            "了承。①今週 ②来週",
        ):
            notes, _ = cd.slack_targets([self._note(1, text)], [])
            self.assertEqual(len(notes), 1, text)

    def test_closure_only_stays_memo(self):
        for text in (
            "了承です",
            "完了しました",
            "確認済みです。問題ありません。",
            "完了しますからお待ちください",
            "完了しました https://example.com/x?a=1",
            "1.5 から 2.5 に直して完了",
        ):
            notes, _ = cd.slack_targets([self._note(1, text)], [])
            self.assertEqual(notes, [], text)

    def test_report_all_restores(self):
        with mock.patch.dict(os.environ, {"JARVIS_COMMENT_DISPATCH_REPORT_ALL": "1"}):
            notes, pb = cd.slack_targets(self._notes(), ["1:local_ok"])
        self.assertEqual(len(notes), 6)
        self.assertEqual(pb, ["1:local_ok"])


if __name__ == "__main__":
    unittest.main()
