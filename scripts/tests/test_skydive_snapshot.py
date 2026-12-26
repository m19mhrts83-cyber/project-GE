"""スカイダイブの写し（アイテム651）。架空の設定だけを使い、Mac の本物の設定・Supabase には触らない。"""
import json
import plistlib
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_skydive_snapshot as s  # noqa: E402


def cmd(name, code, flags, scope=s.BUNDLE_ID, enabled=True):
    return {"CustomCommands": {"ja_JP": [name]}, "CustomScope": scope, "CustomShortcutKeyCode": code,
            "CustomShortcutModifierFlags": flags, "CustomModifyDate": datetime(2026, 12, 26, 9, 7), "Enabled": enabled}


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)

    def read(self, data, counts=None):
        (self.d / "c.plist").write_bytes(plistlib.dumps(data))
        if counts is not None:
            (self.d / "p.plist").write_bytes(plistlib.dumps({"DictationIMCommandCounts": counts}))
        return s.read_commands(self.d / "c.plist", self.d / "p.plist")

    def test_reads_only_skydive_commands(self):
        got = self.read({"Custom.1": cmd("スカイダイブ切り替え", 2, 1048576),
                         "Custom.2": cmd("スカイダイブを呼び出す", 49, 262144, scope="com.apple.speech.SystemWideScope"),
                         "Custom.3": cmd("別の私用コマンド", 3, 0, scope="com.example"),
                         "System.Find": {"Enabled": "0"}}, {"Custom.1": 3})
        self.assertEqual([(c["name"], c["shortcut"], c["heard"]) for c in got],
                         [("スカイダイブ切り替え", "Command＋D", 3), ("スカイダイブを呼び出す", "Control＋Space", 0)])

    def test_heard_is_none_when_counts_unreadable(self):
        self.assertIsNone(self.read({"Custom.1": cmd("スカイダイブ", 2, 0)})[0]["heard"])

    def test_status(self):
        manual = [{"name": "スカイダイブ 切り替え"}, {"name": "スカイダイブを呼び出す", "expected_shortcut": "Control＋Space"}]
        found = self.read({"Custom.1": cmd("スカイダイブ切り替え", 2, 1048576)})
        self.assertEqual([r["status"] for r in s.merge_commands(found, manual)], ["registered", "missing"])
        # 設定を読めなかった時は「未登録」と言わない
        self.assertEqual([r["status"] for r in s.merge_commands(None, manual)], ["unknown", "unknown"])
        found = self.read({"Custom.1": cmd("スカイダイブ切り替え", 2, 0, enabled=False),
                           "Custom.2": cmd("スカイダイブを呼び出す", 49, 1048576),
                           "Custom.3": cmd("スカイダイブを閉じる", 53, 0)})
        manual[1]["verified_on"] = "2026-12-27"
        rows = s.merge_commands(found, manual)
        self.assertEqual([r["status"] for r in rows], ["off", "verified", "registered"])
        self.assertEqual([r["mismatch"] for r in rows], [False, True, False])


class JobTests(unittest.TestCase):
    def test_jobs_masked_and_dismissed_counted_only(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "abc"
            d.mkdir()
            con = sqlite3.connect(d / "primary.sqlite3")
            con.execute("create table tasks (id integer, record blob)")
            for i, r in enumerate([
                {"title": "定時を止める", "request": "a@example.com の 1234-5678 を見て", "state": "done", "created": 100, "changed": 200},
                {"title": "", "request": "独り言", "state": "done", "hidden": True, "created": 150},
                {"title": "新しい方", "request": "", "state": "active", "created": 300, "changed": 300},
            ]):
                con.execute("insert into tasks values (?,?)", (i, json.dumps(r).encode()))
            con.commit()
            con.close()
            got = s.read_jobs(Path(t))
        self.assertEqual([j["title"] for j in got["items"]], ["新しい方", "定時を止める"])
        self.assertEqual(got["dismissed"], 1)
        self.assertEqual(got["items"][1]["prompt"], "（メール） の （数字） を見て")
        self.assertNotIn("独り言", json.dumps(got, ensure_ascii=False))

    def test_no_store_is_error_not_zero(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(FileNotFoundError):
                s.read_jobs(Path(t))


class ManualTests(unittest.TestCase):
    def test_manual_file_shape(self):
        m = json.loads(s.MANUAL_PATH.read_text(encoding="utf-8"))
        self.assertTrue(m["quota"]["text"])
        for c in m["commands"] + m["planned_jobs"]:
            self.assertIn("source", c)
            if c["verified_on"]:
                datetime.strptime(c["verified_on"], "%Y-%m-%d")


if __name__ == "__main__":
    unittest.main()
