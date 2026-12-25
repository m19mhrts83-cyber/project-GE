#!/usr/bin/env python3
"""業者開拓フォロー（アイテム541・2026-12-25）の単体テスト。

ネットワーク・Drive・Slack・Supabase 不要（箱は一時フォルダ）。社名と URL は架空。

1. 同じ中身の束を re/ に重ねない（中身・週・経路・上限が変われば出す／処理済みなら出す）
2. 出さなかった時も「渡した」と数え、保留→次の社へ進む流れは変えない
3. 2日続けて未実行の社は skip。メール・電話には回さず、送り済み・見送り済みの社は候補に戻さない
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import jarvis_kurashift_vendor_list as s2list  # noqa: E402
import jarvis_kurashift_vendor_marks_apply as marks_apply  # noqa: E402
import jarvis_vendor_outreach_stall_runner as runner  # noqa: E402

T0 = datetime(2026, 12, 24, 5, 4, tzinfo=runner.JST)


def body(ids, **kw) -> str:
    vendors = [{"id": i, "channel": "web_form"} for i in ids]
    payload = {"day": "2026-12-24", "daily_limit": 1, "vendors": vendors, **kw}
    return "【S9 送信再開 · 本日分】\n\n" + json.dumps(payload, ensure_ascii=False, indent=2)


class BoxCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.box = Path(tmp.name)
        p = mock.patch.object(runner, "outbox_dir_for_target", return_value=self.box)
        p.start()
        self.addCleanup(p.stop)

    def put(self, text, *, hours=0.0, action="s9_send_resume", title="S9送信再開_本日分", dry_run=False):
        with mock.patch.object(runner, "now_jst", return_value=T0 + timedelta(hours=hours)), \
             contextlib.redirect_stdout(io.StringIO()):
            return runner.write_outbox_md(action=action, title=title, body=text, dry_run=dry_run)

    def names(self):
        return sorted(p.name for p in self.box.glob("*.md"))


class DedupeTests(BoxCase):
    def test_same_bundle_is_not_added(self):
        first = self.put(body(["mgmt-a", "mgmt-b"]))
        before = Path(first["path"]).read_bytes()
        for h in (6, 12, 24):
            r = self.put(body(["mgmt-a", "mgmt-b"], day=f"day+{h}"), hours=h)
            self.assertTrue(r["ok"] and r["skipped"] and r["duplicate"])
            self.assertEqual(r["path"], first["path"])
        self.assertEqual(len(self.names()), 1)
        self.assertEqual(Path(first["path"]).read_bytes(), before, "前の版は触らない")

    def test_changed_bundle_is_added(self):
        self.put(body(["mgmt-a", "mgmt-b"]))
        changed = [
            body(["mgmt-c", "mgmt-d"]),
            body(["mgmt-d", "mgmt-c"]),
            body(["mgmt-d", "mgmt-c"], daily_limit=2),
            body([], daily_limit=2, vendors=[{"id": "mgmt-d", "channel": "email"}, {"id": "mgmt-c"}]),
        ]
        for i, text in enumerate(changed, 1):
            self.assertNotIn("duplicate", self.put(text, hours=i))
            self.assertEqual(len(self.names()), i + 1)

    def test_only_latest_version_is_compared(self):
        for h, ids in enumerate((["mgmt-a"], ["mgmt-b"], ["mgmt-a"])):
            self.put(body(ids), hours=h)
        self.assertEqual(len(self.names()), 3)

    def test_processed_version_does_not_block(self):
        path = Path(self.put(body(["mgmt-a"]))["path"])
        path.unlink()  # 受け手が 90_archive へ移した
        path = Path(self.put(body(["mgmt-a"]), hours=1)["path"])
        self.assertTrue(path.exists())
        path = path.rename(path.with_name(path.stem + "_done.md"))
        path = Path(self.put(body(["mgmt-a"]), hours=2)["path"])
        path.write_text(path.read_text(encoding="utf-8") + "\nprocessed: 2026-12-24 08:00\n", encoding="utf-8")
        self.assertNotIn("duplicate", self.put(body(["mgmt-a"]), hours=3))

    def test_other_action_and_other_lane_do_not_block(self):
        self.put(body(["x"]))
        self.assertNotIn("duplicate", self.put(body(["x"]), action="s9_precheck", title="S9事前確認_自律refill"))
        self.assertNotIn("duplicate", self.put(body(["x"]), action="s4_send_resume", title="S4送信再開_本日分"))

    def test_s2_new_week_is_added_but_same_week_is_not(self):
        def s2(batch, h):
            return self.put(body(["shiga-1"], batch_id=batch), hours=h, action="s2_batch",
                            title=f"S2週次バッチ_{batch}_自律refill")
        s2("2026-W52", 0)
        r = s2("2026-W52-r2", 1)
        self.assertTrue(r["duplicate"])
        self.assertEqual(r["existing_batch_id"], "2026-W52")
        self.assertNotIn("duplicate", s2("2026-W53", 2))

    def test_unreadable_or_broken_previous_version_still_writes(self):
        (self.box / "2026-12-24_0000_S9送信再開_本日分.md").write_bytes(b"\xff\xfe\x00")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertNotIn("duplicate", self.put(body(["mgmt-a"])))

    def test_dry_run_reports_duplicate_and_writes_nothing(self):
        self.put(body(["mgmt-a"]), dry_run=True)
        self.assertEqual(self.names(), [])
        self.put(body(["mgmt-a"]))
        self.assertTrue(self.put(body(["mgmt-a"]), hours=1, dry_run=True)["duplicate"])


class LaneFlowTests(BoxCase):
    """run_lane から本物の write_outbox_md まで通す。"""

    def run_s9(self, state):
        rows = [{"id": f"mgmt-{c}", "name": f"架空管理{c}", "channel": "web_form", "status": "pending"}
                for c in "abcd"]
        data = {"settings": {"daily_outreach_limit": 1}, "vendors": rows}
        q = {"lane": "s9", "phase": 1, "daily_limit": 1, "queue_ready": 4, "pending_discovered": 4,
             "needs_refill": False, "followup": 0, "contacted_today": 0, "last_contacted": "2020-01-06",
             "by_status": {}, "total": 4, "extra": {}}
        with mock.patch.dict(runner.ASSESSORS, {"s9": lambda: q}), \
             mock.patch.object(runner, "load_s9", return_value=data), \
             mock.patch.object(runner, "s9_next_pending", side_effect=lambda limit, **_k: rows[:limit]), \
             mock.patch.object(runner, "mark_import_cutoff", return_value=None), \
             mock.patch.object(runner, "bridge_available", return_value=True), \
             mock.patch.object(runner, "post_slack", return_value={"ok": True}), \
             mock.patch.object(runner, "push_sync_meta"), \
             contextlib.redirect_stdout(io.StringIO()):
            return runner.run_lane("s9", dry=False, force_refill=False, skip_sync=True, skip_refill=False,
                                   state=state, inbox_hits=[], archive_inbox=False)

    def test_skipped_offer_still_counts_and_next_vendors_follow(self):
        state: dict = {"lanes": {"s9": {}}}
        lst = state["lanes"]["s9"]

        def back(days):
            """記録済みの日時を過去へずらす（同じ日付名のファイルを避けるため箱の名前もずらす）。"""
            delta = timedelta(days=days)
            for o in lst["offers"].values():
                o["days"] = [(datetime.fromisoformat(d) - delta).date().isoformat() for d in o["days"]]
                o["last"] = (runner.parse_iso(o["last"]) - delta).isoformat()
            lst["last_send_resume_at"] = (runner.parse_iso(lst["last_send_resume_at"]) - delta).isoformat()
            for p in list(self.box.glob("2*.md")):
                p.rename(p.with_name("0000-" + p.name))

        self.run_s9(state)
        back(1)
        r = self.run_s9(state)
        self.assertTrue(r["refill"]["duplicate"])
        self.assertEqual(r["health"], self.run_s9(state)["health"], "重複止めを失敗と扱わない")
        self.assertEqual(len(self.names()), 1)
        self.assertEqual(lst["offers"]["mgmt-a"]["count"], 2, "出さなくても渡した日に数える")
        self.assertLess(datetime.now(runner.JST) - runner.parse_iso(lst["last_send_resume_at"]),
                        timedelta(minutes=5), "クールダウンも従来どおり")
        back(1)
        r = self.run_s9(state)
        self.assertNotIn("duplicate", r["refill"])
        self.assertEqual(r["refill"]["vendor_ids"], ["mgmt-c", "mgmt-d"])
        self.assertEqual(len(self.names()), 2)


class UnexecutedTests(unittest.TestCase):
    def mark(self, v, day, note="未実行 {d} 確認ダイアログ", status="pending", kind="re"):
        return s2list._apply_one_mark(v, status=status, note=note.format(d=day), send_date=day, kind=kind)

    def test_two_days_becomes_skip_and_keeps_channel(self):
        for extra in ({}, {"contact_email": "info@example.com"}, {"phone": "000"}):
            for kind in ("re", "mgmt"):
                with self.subTest(extra=extra, kind=kind):
                    v = {"id": "x", "status": "discovered", "channel": "web_form", **extra}
                    self.assertTrue(self.mark(v, "2026-12-23", kind=kind))
                    self.assertEqual(v["status"], "discovered", "1日目は候補のまま")
                    self.assertTrue(self.mark(v, "2026-12-24", kind=kind))
                    self.assertEqual(v["status"], "skip")
                    self.assertEqual(v["channel"], "web_form", "メール・電話へ回さない")
                    self.assertIn(s2list.UNEXECUTED_SKIP_NOTE, v["notes"])
                    self.assertNotIn("contacted_at", v)

    def test_same_day_twice_counts_once(self):
        v = {"id": "x", "status": "pending"}
        self.mark(v, "2026-12-23")
        self.assertFalse(self.mark(v, "2026-12-23"), "同じ印の再取込は変化なし")
        self.mark(v, "2026-12-23", note="{d} 完了画面なし")
        self.assertEqual(v["status"], "pending")

    def test_old_mark_does_not_reopen_skipped_or_sent(self):
        for v in ({"id": "x", "status": "skip"}, {"id": "x", "status": "invalid"},
                  {"id": "x", "status": "contacted", "contacted_at": "2026-12-01"},
                  {"id": "x", "status": "pending", "precheck_sent_at": "2026-12-01"}):
            before = dict(v)
            self.assertFalse(self.mark(v, "2026-12-24"))
            self.assertEqual(v, before)

    def test_explicit_skip_and_form_block_rules_unchanged(self):
        v = {"id": "x", "status": "pending"}
        self.mark(v, "2026-12-23", note="確認ダイアログが通らない", status="skip")
        self.assertEqual(v["status"], "skip", "送り手が skip と書けば1日目でも skip（従来どおり）")
        v = {"id": "x", "status": "pending", "channel": "web_form", "email": "info@example.com"}
        self.mark(v, "2026-12-23", note="未実行 ロボット確認")
        self.assertEqual((v["status"], v["channel"]), ("pending", "email"), "ロボット確認は #1305 の扱いが先")

    def test_pattern(self):
        for t in ("未実行", "確認ダイアログが通らない", "確認ダイアログでキャンセル扱い", "完了画面なし",
                  "送信ボタンが反応せず完了画面に進まない", "完了画面が出ない", "完了画面を確認できず"):
            self.assertTrue(s2list.UNEXECUTED_RE.search(t), t)
        for t in ("未実行なし", "確認ダイアログあり", "完了画面を確認", "最寄: 膳所駅"):
            self.assertFalse(s2list.UNEXECUTED_RE.search(t), t)

    def test_via_mark_line_and_record(self):
        cmds = s2list.parse_mark_commands('--mark shiga-9 --status pending --note "未実行 2026-12-24 確認ダイアログ"')
        self.assertEqual(cmds[0]["status"], "pending")
        v = {"id": "shiga-9", "status": "pending", "notes": "最寄 | 未実行日:2026-12-23"}
        m = {"list": "re", "vendor_id": "shiga-9", "status": "pending", "note": cmds[0]["note"]}
        self.assertEqual(marks_apply.validate_mark(m), "")
        self.assertTrue(marks_apply.apply_mark_to_vendor(v, m))
        self.assertEqual(v["status"], "skip")

    def test_skipped_vendor_leaves_queue_and_next_fills(self):
        rows = [{"id": f"s-{i}", "name": f"架空{i}", "status": "pending", "list_no": i} for i in range(3)]
        self.mark(rows[0], "2026-12-23")
        self.mark(rows[0], "2026-12-24")
        with mock.patch.object(s2list, "load_list", return_value={"vendors": rows}):
            self.assertEqual([v["id"] for v in s2list.next_pending(limit=2)], ["s-1", "s-2"])

    def test_sender_text_tells_how_to_record(self):
        self.assertIn('--status pending --note "未実行', s2list.FORM_BLOCK_RULES)
        self.assertIn("2日続けて未実行", s2list.FORM_BLOCK_RULES)


if __name__ == "__main__":
    unittest.main()
