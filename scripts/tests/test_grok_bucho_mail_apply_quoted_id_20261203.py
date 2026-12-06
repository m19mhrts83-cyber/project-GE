#!/usr/bin/env python3
"""日報メールの --mark：引用符つき id・note と、ひな形のまま（{上のid}）の id の扱い。

実台帳・Gmail・Slack は使わない（一時 YAML とモックのみ。id・社名は架空）。
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import jarvis_grok_bucho_mail_apply as bucho  # noqa: E402
import jarvis_kurashift_vendor_list as relist  # noqa: E402
from test_grok_bucho_mail_apply_marks_20261125 import Base, _msg, _read  # noqa: E402

QUOTED_ID = "架空不動産テスト-本店-架空県架空市1-2-3"


class ParseTests(unittest.TestCase):
    def test_strips_quotes_around_id(self):
        for wrapped in (f'"{QUOTED_ID}"', f"'{QUOTED_ID}'", f"“{QUOTED_ID}”", f"「{QUOTED_ID}」"):
            cmds = relist.parse_mark_commands(f"--mark {wrapped} --status contacted")
            self.assertEqual([c["id"] for c in cmds], [QUOTED_ID], wrapped)

    def test_quoted_id_with_space(self):
        cmds = relist.parse_mark_commands('--mark "sample id 1" --status contacted --note "送信"')
        self.assertEqual((cmds[0]["id"], cmds[0]["note"]), ("sample id 1", "送信"))

    def test_stray_quote_on_one_side_is_removed_from_id(self):
        cmds = relist.parse_mark_commands('--mark chubu-900" --status contacted')
        self.assertEqual(cmds[0]["id"], "chubu-900")

    def test_note_quote_variants(self):
        for raw, want in (
            ('"送信 2026-11-20"', "送信 2026-11-20"),
            ("'送信 2026-11-20'", "送信 2026-11-20"),
            ("“送信 2026-11-20”", "送信 2026-11-20"),
            ("「送信 2026-11-20」", "送信 2026-11-20"),
            ('"""送信"""', "送信"),
            ('"返信 \\"了解\\""', '返信 "了解"'),
            ("ok", "ok"),
        ):
            cmds = relist.parse_mark_commands(f"--mark chubu-900 --status contacted --note {raw}")
            self.assertEqual(cmds[0]["note"], want, raw)

    def test_note_inner_quotes_are_kept(self):
        cmds = relist.parse_mark_commands('--mark chubu-900 --status contacted --note 「"A" と返信」')
        self.assertEqual(cmds[0]["note"], '"A" と返信')

    def test_status_quoted(self):
        cmds = relist.parse_mark_commands('--mark chubu-900 --status "Contacted"')
        self.assertEqual(cmds[0]["status"], "contacted")

    def test_placeholder_ids_are_split_out(self):
        text = (
            "--mark {上のid} --status contacted\n"
            '--mark "<vendor_id>" --status contacted\n'
            "--mark [id] --status contacted\n"
            "--mark chubu-900 --status contacted\n"
        )
        cmds, skipped = relist.parse_mark_lines(text)
        self.assertEqual([c["id"] for c in cmds], ["chubu-900"])
        self.assertEqual([s["raw_id"] for s in skipped], ["{上のid}", '"<vendor_id>"', "[id]"])
        self.assertEqual([c["id"] for c in relist.parse_mark_commands(text)], ["chubu-900"])

    def test_normal_ids_are_not_placeholders(self):
        for vid in ("chubu-900", "mgmt-sample-a", "repair-x-1", QUOTED_ID):
            self.assertFalse(relist.is_placeholder_mark_id(vid), vid)


class ApplyTests(Base):
    def test_quoted_id_applies_to_ledger(self):
        out = relist.apply_marks_from_text('--mark "chubu-900" --status contacted --note "送信"',
                                           dry_run=False, default_date="2026-11-29")
        self.assertTrue(out["ok"])
        self.assertEqual(out["applied"], 1)
        got = _read(self.re_p)["chubu-900"]
        self.assertEqual((got["status"], got["contacted_at"], got["notes"]),
                         ("contacted", "2026-11-29", "送信"))

    def test_placeholder_only_is_skipped_not_failed(self):
        out = relist.apply_marks_from_text("--mark {上のid} --status contacted", dry_run=False)
        self.assertTrue(out["ok"])
        self.assertEqual((out["applied"], out["failed"], out["skipped"]), (0, 0, 1))
        self.assertEqual(out["skipped_items"][0]["id"], "{上のid}")
        self.assertEqual(_read(self.re_p)["chubu-900"]["status"], "pending")

    def test_placeholder_with_real_line(self):
        out = relist.apply_marks_from_text(
            "--mark chubu-900 --status contacted\n--mark {上のid} --status contacted\n",
            dry_run=False, default_date="2026-11-29")
        self.assertTrue(out["ok"])
        self.assertEqual((out["applied"], out["skipped"]), (1, 1))


class MailFlowTests(Base):
    def setUp(self):
        super().setUp()
        d = Path(self.tmp.name)
        for k, v in {"STATE_PATH": d / "state.json"}.items():
            p = mock.patch.object(bucho, k, v)
            p.start()
            self.addCleanup(p.stop)
        env = mock.patch.dict(os.environ, {"JARVIS_GROK_BUCHO_KEEP_INBOX": "1"})
        env.start()
        self.addCleanup(env.stop)
        for name, kw in (("gmail_service", {"return_value": mock.MagicMock()}),
                         ("fetch_bucho_messages", {"side_effect": lambda *a, **k: self.msgs})):
            p = mock.patch.object(bucho, name, **kw)
            p.start()
            self.addCleanup(p.stop)
        self.msgs: list[dict] = []
        self.notify = mock.Mock(return_value=True)

    def run_apply(self):
        with mock.patch("builtins.print"):
            return bucho.apply_from_gmail(dry_run=False, days=14, reprocess=False,
                                          notify_fn=self.notify)

    def test_quoted_id_mail_is_processed(self):
        self.msgs = [_msg("q1", '--mark "chubu-900" --status contacted --note "送信"\n')]
        s = self.run_apply()
        self.assertEqual((s["marks_applied"], s["marks_failed"]), (1, 0))
        self.assertIn("q1", bucho.load_state()["processed_ids"])

    def test_placeholder_mail_is_skipped_and_recorded(self):
        self.msgs = [_msg("p1", "本日の送信なし\n--mark {上のid} --status contacted\n")]
        with mock.patch("builtins.print") as pr:
            s = bucho.apply_from_gmail(dry_run=False, days=14, reprocess=False,
                                       notify_fn=self.notify)
        self.assertEqual((s["marks_failed"], s["marks_skipped_placeholder"]), (0, 1))
        r = s["results"][0]
        self.assertTrue(r["ok"])
        self.assertEqual(r["result"], "partial")
        self.assertEqual(r["skipped_marks"][0]["id"], "{上のid}")
        logged = "".join(str(c.args[0]) for c in pr.call_args_list
                         if c.args and c.kwargs.get("file") is sys.stderr)
        self.assertIn("{上のid}", logged)
        state = bucho.load_state()
        self.assertIn("p1", state["processed_ids"])  # 再試行を続けない
        self.assertNotIn("p1", state.get("fail_counts") or {})
        # 2回目は処理済みとして飛ばされ、失敗回数も通知も増えない
        s2 = self.run_apply()
        self.assertEqual(s2["messages_processed"], 0)
        self.notify.assert_not_called()

    def test_summary_line_mentions_skip(self):
        self.msgs = [_msg("p2", "--mark {上のid} --status contacted\n")]
        with mock.patch("builtins.print") as pr:
            bucho.apply_from_gmail(dry_run=True, days=14, reprocess=False, notify_fn=self.notify)
        out = "\n".join(str(c.args[0]) for c in pr.call_args_list if c.args)
        self.assertIn("--mark 飛ばした: 1 件", out)


if __name__ == "__main__":
    unittest.main()
