"""LINE 公式エクスポートの複数受信箱取込と追記の重複除け（架空の値のみ。Gmail・OneDrive には触らない）。"""
import base64
import sys
import tempfile
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"))

# CI には google の認証ライブラリが無いので、Gmail 側の共通モジュールは差し替える
_stub = types.ModuleType("gmail_to_yoritoori")
_stub.SCRIPT_DIR = Path("/nonexistent")
_stub.build_service_for_token = None
_stub.sanitize_filename = lambda s: s.replace(" ", "_")
_stub.collect_attachment_parts = lambda payload: payload.get("parts", [])
with mock.patch.dict(sys.modules, {"gmail_to_yoritoori": _stub}):
    sys.modules.pop("line_export_gmail_to_inbox", None)
    import line_export_gmail_to_inbox as g  # noqa: E402
import line_export_to_yoritoori as y  # noqa: E402
from line_export_placeholder_repair import ExportMessage  # noqa: E402


class _Call:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class FakeGmail:
    """mails: {gmail_id: (rfc_message_id, 添付本文)}"""

    def __init__(self, mails):
        self.mails = mails

    def users(self):
        return self

    def messages(self):
        return self

    def attachments(self):
        outer = self

        class A:
            def get(self, userId, messageId, id):
                data = base64.urlsafe_b64encode(outer.mails[messageId][1].encode()).decode()
                return _Call({"data": data})

        return A()

    def list(self, **kw):
        return _Call({"messages": [{"id": k} for k in self.mails]})

    def get(self, userId, id, **kw):
        headers = [
            {"name": "Message-ID", "value": self.mails[id][0]},
            {"name": "Subject", "value": "[LINE] demo"},
            {"name": "Date", "value": "Mon, 05 Jan 2026 09:00:00 +0900"},
        ]
        parts = [{"filename": "demo.txt", "attachmentId": "a"}]
        return _Call({"payload": {"headers": headers, "parts": parts}})


class MultiInboxTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.dir = Path(td.name)
        self.inbox = self.dir / "inbox"
        self.state_path = self.dir / "state.json"
        self.routes = self.dir / "routes.yaml"
        self.routes.write_text("gmail: {}\n", encoding="utf-8")

    def run_fetch(self, first, second, *, dry_run=False):
        boxes = {"token_estate.json": (first, "a@example.com"), "token_livingsupport.json": (second, "b@example.com")}

        def connect(account, stats):
            box, addr = boxes[account["token_file"]]
            return None if box is None else (FakeGmail(box), addr)

        with mock.patch.object(g, "connect_account", connect):
            return g.fetch_line_exports_from_gmail(
                inbox_dir=self.inbox,
                routes_path=self.routes,
                state_path=self.state_path,
                dry_run=dry_run,
            )

    def saved(self):
        return sorted(p.read_text() for p in self.inbox.glob("*.txt"))

    def test_same_mail_in_both_boxes_saved_once(self):
        stats = self.run_fetch({"e1": ("<m1@x>", "one")}, {"a1": ("<m1@x>", "one")})
        self.assertEqual((stats.saved, self.saved()), (1, ["one"]))
        again = self.run_fetch({"e1": ("<m1@x>", "one")}, {"a1": ("<m1@x>", "one")})
        self.assertEqual(again.saved, 0)

    def test_mail_only_in_second_box_is_saved(self):
        self.run_fetch({}, {"a1": ("<m2@x>", "two")})
        self.assertEqual(self.saved(), ["two"])

    def test_forwarded_copy_with_new_message_id_dedup_by_content(self):
        stats = self.run_fetch({"e1": ("<m1@x>", "one")}, {"a1": ("<fwd@x>", "one")})
        self.assertEqual(stats.saved, 1)

    def test_legacy_state_entry_gets_message_id_backfilled(self):
        g.save_state(self.state_path, {"messages": {"e1": {"files": []}}})
        stats = self.run_fetch({"e1": ("<m1@x>", "one")}, {"a1": ("<m1@x>", "one")})
        self.assertEqual(stats.saved, 0)
        self.assertEqual(g.load_state(self.state_path)["messages"]["e1"]["rfc_id"], "<m1@x>")

    def test_one_box_unavailable_does_not_stop_the_other(self):
        self.run_fetch(None, {"a1": ("<m1@x>", "one")})
        self.assertEqual(self.saved(), ["one"])

    def test_dry_run_writes_nothing_and_counts_once(self):
        stats = self.run_fetch({"e1": ("<m1@x>", "one")}, {"a1": ("<m1@x>", "one")}, dry_run=True)
        self.assertEqual(stats.saved, 1)
        self.assertFalse(self.inbox.exists())
        self.assertFalse(self.state_path.exists())

    def test_extra_accounts_can_be_disabled(self):
        self.assertEqual(len(g.mail_accounts({})), 2)
        self.assertEqual(len(g.mail_accounts({"extra_accounts": []})), 1)


class AppendDedupTests(unittest.TestCase):
    def msg(self, minute, text):
        return ExportMessage(when=datetime(2026, 1, 5, 9, minute), username="架空太郎", text=text)

    def test_only_missing_messages_remain(self):
        md = "本文\n\n2026/01/05 09:00  架空太郎  はい\n"
        got = y.filter_new_messages(md, [self.msg(0, "はい"), self.msg(1, "次の話")])
        self.assertEqual([m.text for m in got], ["次の話"])

    def test_prefix_is_not_a_match_and_repeats_are_counted(self):
        md = "2026/01/05 09:00  架空太郎  はいそうです\n2026/01/05 09:02  架空太郎  OK\n"
        got = y.filter_new_messages(md, [self.msg(0, "はい"), self.msg(2, "OK"), self.msg(2, "OK")])
        self.assertEqual([m.text for m in got], ["はい", "OK"])


if __name__ == "__main__":
    unittest.main()
