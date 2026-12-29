"""python3 -m unittest scripts/tests/test_jarvis_mail_action_mute.py
見送り学習の一覧・解除・片付け・健全性・--check（アイテム570）。
ネット・本物の台帳・Slack は使わない。アドレス・値はすべて架空。
"""
import ast
import contextlib
import io
import json
import os
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jarvis_mail_action_mute as mute  # noqa: E402

SB = {"JARVIS_SUPABASE_URL": "https://db.example.invalid", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy-key-value"}
MUTED = "news@shop.example.invalid"
OTHER = "tantou@agent.example.invalid"
CLEAR = (*SB, mute.THRESHOLD_ENV, "JARVIS_MAIL_ACTION_HEALTH_OPS_LEGACY", "JARVIS_MAIL_ACTION_HEALTH_REPOST")


def registry(**extra):
    return {
        "threshold": 3,
        "entries": {
            f"from:{MUTED}": {"muted": True, "skips": 4, "last_subject": "架空のお知らせ"},
            f"from:{OTHER}": {"muted": False, "skips": 1},
        },
        **extra,
    }


class Response(io.BytesIO):
    headers = {"content-range": "0-0/7"}


class Base(unittest.TestCase):
    """Supabase の代わり。GET は用意した行を返し、書き込みは writes にためる。"""

    def setUp(self):
        self.meta = [{"value": json.dumps(registry())}]
        self.triage = []
        self.pending = 7
        self.writes = []
        self.fail = {}  # {HTTP メソッド: 例外}
        self.calls = 0
        for p in (
            patch.dict(os.environ, {}),
            patch.object(mute.urllib.request, "urlopen", self.urlopen),
            patch.object(mute.subprocess, "run", side_effect=AssertionError("Slack へ出した")),
        ):
            p.start()
            self.addCleanup(p.stop)
        for name in CLEAR:
            os.environ.pop(name, None)
        os.environ.update(SB)

    def urlopen(self, req, timeout=None):
        self.calls += 1
        method = req.get_method()
        if method in self.fail:
            raise self.fail[method]
        if method == "HEAD":
            res = Response()
            res.headers = {"content-range": f"0-0/{self.pending}"}
            return res
        if method != "GET":
            self.writes.append((method, req.full_url, json.loads(req.data)))
            return Response()
        rows = self.meta if "/sync_meta" in req.full_url else self.triage
        return Response(json.dumps(rows).encode("utf-8"))

    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["x", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mute.main()
        self.out, self.err = out.getvalue(), err.getvalue()
        return code

    def broken(self):
        """接続先と鍵が混ざった例外（表示に漏れないことを見る）。"""
        return urllib.error.URLError(" ".join(SB.values()))

    def assert_no_secret(self):
        for value in SB.values():
            self.assertNotIn(value, self.out + self.err)


class Settings(Base):
    def test_check_does_not_connect_or_print_values(self):
        self.assertEqual(self.main("--check", "--unmute", MUTED), 0)
        self.assertIn("OK Supabase", self.out)
        self.assertEqual(self.calls, 0)
        self.assert_no_secret()

    def test_check_names_only_the_missing_one(self):
        del os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"]
        self.assertEqual(self.main("--check"), 1)
        self.assertIn("JARVIS_SUPABASE_SERVICE_ROLE_KEY", self.out)
        self.assertNotIn("JARVIS_SUPABASE_URL", self.out)

    def test_threshold_order_is_registry_env_default(self):
        self.assertEqual(mute.load_registry()["threshold"], 3)
        self.meta = []
        self.assertEqual(mute.load_registry()["threshold"], 2)
        os.environ[mute.THRESHOLD_ENV] = "5"
        self.assertEqual(mute.load_registry()["threshold"], 5)
        for bad in ("abc", "0", "-1"):
            os.environ[mute.THRESHOLD_ENV] = bad
            self.assertEqual(mute.load_registry()["threshold"], 2)
        self.main("--check")
        self.assertIn(mute.THRESHOLD_ENV, self.out)

    def test_no_browser_library(self):
        """画面なしで動く前提（先頭の説明）を守る。"""
        names = set()
        for node in ast.walk(ast.parse(Path(mute.__file__).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add((node.module or "").split(".")[0])
        self.assertFalse(names & {"selenium", "playwright", "webbrowser"})


class ListAndUnmute(Base):
    def test_list(self):
        self.assertEqual(self.main("--list"), 0)
        self.assertIn(f"from:{MUTED}  MUTED", self.out)
        self.assertIn(f"from:{OTHER}  streak=1", self.out)
        self.assertEqual(self.writes, [])

    def test_empty_registry_is_not_an_error(self):
        for rows in ([], [{"value": None}], [{"value": ""}], [{"value": {}}]):
            with self.subTest(rows):
                self.meta = rows
                self.assertEqual(self.main("--list"), 0)
                self.assertIn("（なし）", self.out)

    def test_unmute_keeps_the_rest(self):
        self.meta = [{"value": registry()}]  # 文字列でなく JSON で入っている形
        self.assertEqual(self.main("--unmute", MUTED.upper()), 0)
        (method, url, body), = self.writes
        saved = json.loads(body["value"])
        self.assertEqual((method, body["key"]), ("POST", mute.MUTE_META_KEY))
        self.assertEqual(set(saved), {"threshold", "entries"})
        self.assertEqual(saved["threshold"], 3)
        entry = saved["entries"][f"from:{MUTED}"]
        self.assertEqual((entry["muted"], entry["skips"], entry["last_subject"]), (False, 0, "架空のお知らせ"))
        self.assertEqual(saved["entries"][f"from:{OTHER}"], registry()["entries"][f"from:{OTHER}"])

    def test_unmute_dry_run_and_unknown(self):
        self.assertEqual(self.main("--unmute", f"from:{MUTED}", "--dry-run"), 0)
        self.assertEqual(self.main("--unmute", "dare@example.invalid"), 1)
        self.assertEqual(self.writes, [])

    def test_bad_key(self):
        with self.assertRaises(SystemExit):
            self.main("--unmute", "アドレスではない")


class Unreadable(Base):
    """読めない時に「登録なし」と取り違えない。"""

    def assert_stops(self):
        for argv in (("--list",), ("--unmute", MUTED), ("--close-muted-pending",)):
            with self.subTest(argv):
                self.assertEqual(self.main(*argv), 1)
                self.assertIn("止めました", self.err)
                self.assertNotIn("（なし）", self.out)
                self.assert_no_secret()
        self.assertEqual(self.writes, [])

    def test_connection_error(self):
        self.fail["GET"] = self.broken()
        self.assert_stops()

    def test_no_settings(self):
        del os.environ["JARVIS_SUPABASE_URL"]
        self.assert_stops()
        self.assertEqual(self.calls, 0)

    def test_broken_value(self):
        for value in ("{", "[1]"):
            self.meta = [{"value": value}]
            self.assert_stops()


class CloseMutedPending(Base):
    def setUp(self):
        super().setUp()
        self.triage = [
            {"id": "a/1", "from_email": f"架空の店 <{MUTED.upper()}>", "payload": {"keep": 1}},
            {"id": "b2", "from_email": OTHER, "payload": None},
        ]

    def test_only_muted_sender_is_skipped(self):
        self.assertEqual(self.main("--close-muted-pending"), 0)
        (method, url, body), = self.writes
        self.assertEqual(method, "PATCH")
        self.assertTrue(url.endswith("id=eq.a%2F1"))
        self.assertEqual((body["status"], body["payload"]["keep"]), ("skipped", 1))
        self.assertEqual(body["payload"]["mail_skip_mute_auto"]["key"], f"from:{MUTED}")

    def test_dry_run_writes_nothing(self):
        self.assertEqual(self.main("--close-muted-pending", "--dry-run"), 0)
        self.assertIn("closed=1 (dry-run)", self.out)
        self.assertEqual(self.writes, [])

    def test_write_failure_is_reported(self):
        self.fail["PATCH"] = self.broken()
        self.assertEqual(self.main("--close-muted-pending"), 1)
        self.assertIn("closed=0 failed=1", self.out)
        self.assert_no_secret()


class Health(Base):
    """朝の Mac 更新からの呼び方。終了コードは必ず 0（夜の点検が見る）。"""

    ARGV = ("--health", "--notify-ops")

    def test_ok(self):
        self.assertEqual(self.main(*self.ARGV), 0)
        self.assertIn("pending=7  muted=1  threshold=3", self.out)
        self.assertIn("判定: OK", self.out)

    def test_many_pending_is_yellow_without_slack(self):
        self.pending = 50
        self.assertEqual(self.main(*self.ARGV), 0)
        self.assertIn("判定: 🟡 件数のみ", self.out)
        self.assertEqual(self.writes, [])

    def test_unreadable_is_not_ok_but_exit_0(self):
        self.fail = {"GET": self.broken(), "HEAD": self.broken()}
        self.assertEqual(self.main(*self.ARGV), 0)
        self.assertIn("pending=?  muted=?", self.out)
        self.assertIn("判定: 🟡 未確認（台帳・未対応の件数を読めない）", self.out)
        self.assertNotIn("判定: OK", self.out)
        self.assert_no_secret()

    def test_legacy_ops_post_and_cooldown(self):
        os.environ["JARVIS_MAIL_ACTION_HEALTH_OPS_LEGACY"] = "1"
        self.pending = 60
        with patch.object(mute, "_load_health_notify_state", return_value={}), \
                patch.object(mute.subprocess, "run") as run:
            self.assertEqual(self.main(*self.ARGV), 0)
        self.assertEqual(run.call_count, 1)
        state = json.loads(self.writes[0][2]["value"])
        # 6時間以内は、件数が少し動いても出さない
        self.pending = 61
        with patch.object(mute, "_load_health_notify_state", return_value=state), \
                patch.object(mute.subprocess, "run") as run:
            self.main(*self.ARGV)
            run.assert_not_called()
            os.environ["JARVIS_MAIL_ACTION_HEALTH_REPOST"] = "1"
            self.main(*self.ARGV)
            self.assertEqual(run.call_count, 1)

    def test_no_mode_shows_help(self):
        self.assertEqual(self.main(), 2)
        self.assertEqual(self.calls, 0)


if __name__ == "__main__":
    unittest.main()
