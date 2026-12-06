#!/usr/bin/env python3
"""日報メールの --mark 行がメールの折り返しでちぎれても台帳に入ること（2026-12-06）。

12/3〜12/5 の日報で管理会社（mgmt-）の長い id の行が「--mark mgmt-… --status」と
「contacted --note "…"」の 2 行に折り返され、1 行ずつ読む取込で落ちていた。
実台帳・Gmail・Supabase は使わない（一時 YAML と偽クライアントのみ。id・社名は架空）。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import jarvis_kurashift_vendor_list as relist  # noqa: E402
from test_grok_bucho_mail_apply_marks_20261125 import Base, _read  # noqa: E402
from test_vendor_ledger_store_20261203 import DbBase  # noqa: E402

LONG_MGMT = "mgmt-sample-x"
WRAPPED_MAIL = (
    "📎 Jarvis 用（Mac同期）\r\n"
    f"--mark {LONG_MGMT} --status\r\n"
    'contacted --note "precheck:sample_area"\r\n'
    '--mark chubu-901 --status contacted --note "個人Web送信(estate)\r\n'
    '2026-12-01 | discovered_url:https://example.invalid/contact"\r\n'
    "\r\n"
    "📎 Jarvis 用（探索追記）\r\n"
)


class ParseWrappedTests(unittest.TestCase):
    def test_status_wrapped_to_next_line(self):
        cmds, skipped = relist.parse_mark_lines(WRAPPED_MAIL)
        by = {c["id"]: c for c in cmds}
        self.assertEqual(skipped, [])
        self.assertEqual(by[LONG_MGMT]["status"], "contacted")
        self.assertEqual(by[LONG_MGMT]["note"], "precheck:sample_area")

    def test_quoted_note_wrapped_keeps_date_and_url(self):
        cmds, _ = relist.parse_mark_lines(WRAPPED_MAIL)
        note = {c["id"]: c for c in cmds}["chubu-901"]["note"]
        self.assertEqual(note, "個人Web送信(estate) 2026-12-01 | discovered_url:https://example.invalid/contact")

    def test_id_line_then_status_line(self):
        cmds, _ = relist.parse_mark_lines(f"--mark {LONG_MGMT}\n--status contacted --note ok\n")
        self.assertEqual([(c["id"], c["status"]) for c in cmds], [(LONG_MGMT, "contacted")])

    def test_complete_lines_are_not_joined(self):
        text = (
            "--mark chubu-901 --status contacted --note ok\n"
            "--mark chubu-902 --status skip\n"
            "本文の続き（継ぎ足さない）\n"
        )
        cmds, _ = relist.parse_mark_lines(text)
        self.assertEqual([(c["id"], c["status"], c["note"]) for c in cmds],
                         [("chubu-901", "contacted", "ok"), ("chubu-902", "skip", "")])

    def test_blank_or_heading_stops_join(self):
        for nxt in ("", "📎 Jarvis 用（探索追記）"):
            cmds, skipped = relist.parse_mark_lines(f"--mark {LONG_MGMT} --status\n{nxt}\ncontacted\n")
            self.assertEqual(cmds, [], repr(nxt))
            self.assertEqual([s["reason"] for s in skipped], ["incomplete --mark line"], repr(nxt))

    def test_prose_mentioning_mark_is_ignored(self):
        cmds, skipped = relist.parse_mark_lines("--mark 行：番頭分は新規なし\n#ai-hub の --mark 行と照合\n")
        self.assertEqual((cmds, skipped), ([], []))

    def test_at_option_is_read(self):
        cmds, _ = relist.parse_mark_lines(f"--mark {LONG_MGMT} --status contacted --note x\n--at 2026-12-04\n")
        self.assertEqual(cmds[0]["at"], "2026-12-04")


class ApplyWrappedYamlTests(Base):
    """YAML 台帳（段階1）でも同じく入る。"""

    def test_wrapped_mgmt_line_applied_with_mail_date(self):
        text = "--mark mgmt-sample-a --status\ncontacted --note \"precheck:sample_area\"\n"
        out = relist.apply_marks_from_text(text, dry_run=False, default_date="2026-12-04", source="hawk")
        self.assertEqual((out["applied"], out["failed"], out["skipped"]), (1, 0, 0), out)
        m = _read(self.mg_p)["mgmt-sample-a"]
        self.assertEqual((m["status"], m["contacted_at"], m["precheck_sent_at"]),
                         ("contacted", "2026-12-04", "2026-12-04"))

    def test_at_wins_over_mail_date(self):
        text = "--mark mgmt-sample-a --status contacted --note x --at 2026-12-03\n"
        relist.apply_marks_from_text(text, dry_run=False, default_date="2026-12-05")
        self.assertEqual(_read(self.mg_p)["mgmt-sample-a"]["contacted_at"], "2026-12-03")


class ApplyWrappedDbTests(DbBase):
    """Supabase 正本（段階2・JARVIS_VENDOR_LEDGER_BACKEND=supabase）。偽クライアントで確認。"""

    def test_wrapped_lines_reach_db_and_are_idempotent(self):
        out = relist.apply_marks_from_text(WRAPPED_MAIL, dry_run=False, default_date="2026-12-04", source="hawk")
        self.assertEqual((out["parsed"], out["applied"], out["failed"]), (2, 2, 0), out)
        self.assertEqual(out["backend"], "supabase")
        m = self.row("kurashift_re_mgmt_vendors", LONG_MGMT)
        self.assertEqual((m["status"], m["contacted_at"], m["precheck_sent_at"]),
                         ("contacted", "2026-12-04", "2026-12-04"))
        r = self.row("kurashift_re_vendors", "chubu-901")
        self.assertEqual((r["status"], r["contacted_at"]), ("contacted", "2026-12-01"))  # note の日付
        self.assertEqual(r["contact_url"], "https://example.invalid/contact")
        marks = self.db["kurashift_vendor_marks"]
        self.assertEqual({(x["list"], x["source"]) for x in marks}, {("mgmt", "hawk"), ("re", "hawk")})
        self.assertEqual({x["extra"].get("at") for x in marks if x["list"] == "mgmt"}, {"2026-12-04"})
        # 同じメールをもう一度入れても変わらない
        again = relist.apply_marks_from_text(WRAPPED_MAIL, dry_run=False, default_date="2026-12-05", source="hawk")
        self.assertEqual((again["applied"], again["unchanged"], again["failed"]), (0, 2, 0), again)
        m2 = self.row("kurashift_re_mgmt_vendors", LONG_MGMT)
        self.assertEqual((m2["contacted_at"], m2["notes"]), ("2026-12-04", m["notes"]))

    def test_dry_run_writes_nothing(self):
        out = relist.apply_marks_from_text(WRAPPED_MAIL, dry_run=True, default_date="2026-12-04", source="hawk")
        self.assertEqual(out["applied"], 2, out)
        self.assertEqual(self.db["kurashift_vendor_marks"], [])
        self.assertEqual(self.row("kurashift_re_mgmt_vendors", LONG_MGMT)["status"], "pending")

    def test_at_goes_to_record_extra(self):
        relist.apply_marks_from_text(f"--mark {LONG_MGMT} --status contacted --at 2026-12-03\n",
                                     dry_run=False, default_date="2026-12-05", source="hawk")
        self.assertEqual(self.db["kurashift_vendor_marks"][0]["extra"]["at"], "2026-12-03")
        self.assertEqual(self.row("kurashift_re_mgmt_vendors", LONG_MGMT)["contacted_at"], "2026-12-03")


if __name__ == "__main__":
    unittest.main()
