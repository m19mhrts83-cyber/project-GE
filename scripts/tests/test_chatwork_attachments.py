"""Chatwork 送信の添付（2026-12-23）。本物の Chatwork へは送らず、API をまねた偽物で確かめる。架空データのみ。"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
sys.path.insert(0, str(TOOLS))

import chatwork_attachments as ca  # noqa: E402


class FakeResp:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self.ok = 200 <= status < 300
        self._payload = payload or {}
        self.text = str(self._payload)

    def json(self):
        return self._payload


class FakeChatwork:
    """POST /rooms/{id}/messages と /rooms/{id}/files を記録する。fail_on にファイル名を入れるとそこで 500。"""

    def __init__(self, fail_on: str = "", fail_message: bool = False):
        self.calls = []
        self.fail_on = fail_on
        self.fail_message = fail_message

    def post(self, url, headers=None, data=None, files=None, timeout=None):
        assert headers and headers.get("X-ChatWorkToken")
        if url.endswith("/messages"):
            self.calls.append(("message", url, data["body"]))
            if self.fail_message:
                return FakeResp(500)
            return FakeResp(200, {"message_id": "m1"})
        if url.endswith("/files"):
            name, fh = files["file"]
            content = fh.read()
            self.calls.append(("file", url, name, len(content), data))
            if name == self.fail_on:
                return FakeResp(500)
            return FakeResp(200, {"file_id": 1})
        raise AssertionError(url)


def _write(p: Path, size: int) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * size)
    return p


class AttachmentModuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.partner = Path(self.tmp.name) / "P899_テスト"
        self.attach = self.partner / "3.送信添付"
        self.attach.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_collect_sorted_and_skips_hidden(self):
        _write(self.attach / "b.txt", 3)
        _write(self.attach / "a.pdf", 3)
        _write(self.attach / ".DS_Store", 3)
        _write(self.attach / ".hidden", 3)
        (self.attach / "sub").mkdir()
        self.assertEqual([p.name for p in ca.collect_attachments(self.attach)], ["a.pdf", "b.txt"])
        self.assertEqual(ca.collect_attachments(self.partner / "無い"), [])

    def test_attach_dir_prefers_numbered_folder(self):
        self.assertEqual(ca.attach_dir_for(self.partner), self.attach)

    def test_over_limit_and_empty_stop(self):
        big = _write(self.attach / "big.pdf", ca.MAX_FILE_BYTES + 1)
        ok = _write(self.attach / "ok.txt", 10)
        with self.assertRaises(ca.AttachmentError) as cm:
            ca.check_attachments([ok, big])
        self.assertIn("big.pdf", str(cm.exception))
        _write(self.attach / "edge.pdf", ca.MAX_FILE_BYTES)
        ca.check_attachments([self.attach / "edge.pdf"])  # ちょうど 5MB は通す
        with self.assertRaises(ca.AttachmentError):
            ca.check_attachments([_write(self.attach / "empty.txt", 0)])

    def test_send_order_body_then_one_post_per_file(self):
        files = [_write(self.attach / "1.pdf", 5), _write(self.attach / "2.txt", 7)]
        fake = FakeChatwork()
        res = ca.send_with_attachments(fake, "tok", "123", "本文", files)
        self.assertTrue(res.ok)
        self.assertEqual([c[0] for c in fake.calls], ["message", "file", "file"])
        self.assertEqual(fake.calls[0][2], "本文")
        self.assertEqual([c[2] for c in fake.calls[1:]], ["1.pdf", "2.txt"])
        self.assertTrue(all(c[4] is None for c in fake.calls[1:]))  # ファイル投稿に本文を付けない
        self.assertTrue(fake.calls[1][1].endswith("/rooms/123/files"))

    def test_stops_at_failed_file(self):
        files = [_write(self.attach / "1.pdf", 5), _write(self.attach / "2.txt", 7), _write(self.attach / "3.txt", 7)]
        fake = FakeChatwork(fail_on="2.txt")
        res = ca.send_with_attachments(fake, "tok", "123", "本文", files)
        self.assertFalse(res.ok)
        self.assertTrue(res.message_sent)
        self.assertEqual([p.name for p in res.sent_files], ["1.pdf"])
        self.assertEqual(res.failed_file.name, "2.txt")
        self.assertEqual(len(fake.calls), 3)  # 3.txt は送らない

    def test_message_failure_sends_no_files(self):
        files = [_write(self.attach / "1.pdf", 5)]
        fake = FakeChatwork(fail_message=True)
        res = ca.send_with_attachments(fake, "tok", "123", "本文", files)
        self.assertFalse(res.ok)
        self.assertFalse(res.message_sent)
        self.assertEqual([c[0] for c in fake.calls], ["message"])

    def test_files_only_skips_message(self):
        files = [_write(self.attach / "1.pdf", 5)]
        fake = FakeChatwork()
        res = ca.send_with_attachments(fake, "tok", "123", "", files, files_only=True)
        self.assertTrue(res.ok)
        self.assertEqual([c[0] for c in fake.calls], ["file"])

    def test_move_to_dated_past_folder_with_rename(self):
        past = self.partner / "2.送信添付(過去)" / "2026-12-23"
        _write(past / "1.pdf", 1)
        f = _write(self.attach / "1.pdf", 5)
        dest = ca.move_sent_files(self.partner, [f], now=datetime(2026, 12, 23, 18, 0))
        self.assertEqual(dest, past)
        self.assertFalse(f.exists())
        self.assertTrue((past / "1_1.pdf").exists())

    def test_describe_plan_lists_everything(self):
        files = [_write(self.attach / "手順書.pdf", 2048)]
        text = ca.describe_plan(room_label="目黒さん", room_kind="個人チャット", room_id="9", body="こんにちは", files=files)
        self.assertIn("room_id=9", text)
        self.assertIn("こんにちは", text)
        self.assertIn("1. 手順書.pdf（2KB）", text)
        none = ca.describe_plan(room_label="x", room_kind="個人チャット", room_id="9", body="b", files=[])
        self.assertIn("添付: なし（本文だけ）", none)


class SendOnceEndToEndTests(unittest.TestCase):
    """chatwork_send_once.main を、yoritoori_send（google 系依存）を差し替えて通しで動かす。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.partner = base / "P806_神大家AI推進"
        (self.partner / "3.送信添付").mkdir(parents=True)
        (self.partner / "5.やり取り.md").write_text("# テスト\n\n## やり取り（時系列）\n\n", encoding="utf-8")
        self.draft = self.partner / "4.送信下書き.txt"
        self.draft.write_text("件名なし本文", encoding="utf-8")
        contact = base / "連絡先一覧.yaml"
        contact.write_text(
            "partners:\n"
            "  - folder: P806_神大家AI推進\n"
            "    name: テスト運営\n"
            "    chatwork_room_id: ['422374412', '439357504']\n"
            "    chatwork_rooms: {'422374412': 'テスト個人', '439357504': 'テストグループ'}\n",
            encoding="utf-8",
        )
        fake_send = types.ModuleType("yoritoori_send")
        fake_send.parse_draft = lambda p: ("", Path(p).read_text(encoding="utf-8"))
        fake_send.base_path = base
        fake_send.contact_path = contact
        fake_send.trigger_editor_save_all = lambda: True
        self._mods = mock.patch.dict(sys.modules, {"yoritoori_send": fake_send})
        self._mods.start()
        sys.modules.pop("chatwork_send_once", None)
        self._env = mock.patch.dict(os.environ, {"YORITOORI_BASE_PATH": str(base), "CHATWORK_API_TOKEN": "dummy"})
        self._env.start()
        import chatwork_send_once  # noqa: E402

        self.m = chatwork_send_once
        self.m.load_env = lambda: None

    def tearDown(self):
        self._env.stop()
        self._mods.stop()
        sys.modules.pop("chatwork_send_once", None)
        self.tmp.cleanup()

    def _run(self, *argv, fake=None):
        out, err = io.StringIO(), io.StringIO()
        fake = fake or FakeChatwork()
        with mock.patch.object(self.m, "requests", fake), mock.patch.object(sys, "argv", ["x", *argv]):
            with redirect_stdout(out), redirect_stderr(err):
                try:
                    self.m.main()
                    code = 0
                except SystemExit as e:
                    code = e.code
        return code, out.getvalue(), err.getvalue(), fake

    def test_dry_run_sends_and_moves_nothing(self):
        _write(self.partner / "3.送信添付" / "手順書.pdf", 100)
        code, out, _, fake = self._run("--room", "meguro", "--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(fake.calls, [])
        self.assertIn("テスト個人", out)
        self.assertIn("手順書.pdf", out)
        self.assertIn("件名なし本文", out)
        self.assertTrue((self.partner / "3.送信添付" / "手順書.pdf").exists())
        self.assertEqual(self.draft.read_text(encoding="utf-8"), "件名なし本文")

    def test_send_with_attachments_records_and_moves(self):
        _write(self.partner / "3.送信添付" / "手順書.pdf", 100)
        _write(self.partner / "3.送信添付" / "プロンプト.txt", 50)
        code, out, err, fake = self._run("--room", "meguro")
        self.assertEqual(code, 0, err)
        self.assertEqual([c[0] for c in fake.calls], ["message", "file", "file"])
        self.assertTrue(all("/rooms/422374412/" in c[1] for c in fake.calls))
        md = (self.partner / "5.やり取り.md").read_text(encoding="utf-8")
        self.assertIn("**添付ファイル**: プロンプト.txt, 手順書.pdf", md)
        self.assertEqual(self.draft.read_text(encoding="utf-8"), "")
        self.assertEqual(list((self.partner / "3.送信添付").iterdir()), [])
        moved = list((self.partner / "送信添付(過去)").glob("*/*"))
        self.assertEqual(sorted(p.name for p in moved), ["プロンプト.txt", "手順書.pdf"])
        self.assertIn("個人チャット", out)

    def test_no_attachments_is_body_only(self):
        code, _, err, fake = self._run("--room", "meguro")
        self.assertEqual(code, 0, err)
        self.assertEqual([c[0] for c in fake.calls], ["message"])
        md = (self.partner / "5.やり取り.md").read_text(encoding="utf-8")
        self.assertNotIn("添付ファイル", md)

    def test_over_limit_sends_nothing(self):
        _write(self.partner / "3.送信添付" / "big.pdf", 5 * 1024 * 1024 + 1)
        code, _, err, fake = self._run("--room", "meguro")
        self.assertEqual(code, 1)
        self.assertEqual(fake.calls, [])
        self.assertIn("big.pdf", err)
        self.assertEqual(self.draft.read_text(encoding="utf-8"), "件名なし本文")

    def test_partial_failure_records_sent_part_and_keeps_rest(self):
        _write(self.partner / "3.送信添付" / "a.pdf", 10)
        _write(self.partner / "3.送信添付" / "b.pdf", 10)
        code, _, err, _ = self._run("--room", "meguro", fake=FakeChatwork(fail_on="b.pdf"))
        self.assertEqual(code, 1)
        self.assertIn("--files-only", err)
        md = (self.partner / "5.やり取り.md").read_text(encoding="utf-8")
        self.assertIn("**添付ファイル**: a.pdf", md)
        self.assertEqual(self.draft.read_text(encoding="utf-8"), "")
        self.assertEqual([p.name for p in (self.partner / "3.送信添付").iterdir()], ["b.pdf"])
        code, _, err, fake = self._run("--room", "meguro", "--files-only")
        self.assertEqual(code, 0, err)
        self.assertEqual([c[0] for c in fake.calls], ["file"])

    def test_aliases_only_for_806(self):
        with self.assertRaises(SystemExit):
            with redirect_stderr(io.StringIO()):
                self.m.resolve_room(
                    {"chatwork_room_id": ["422374412", "1"]}, room="meguro", room_id=None, folder="P899_他社"
                )
        rid, _ = self.m.resolve_room({"chatwork_room_id": "777"}, room=None, room_id=None, folder="P899_他社")
        self.assertEqual(rid, "777")


if __name__ == "__main__":
    unittest.main()
