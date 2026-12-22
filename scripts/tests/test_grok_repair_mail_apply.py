"""Grok修繕候補メール取込（jarvis_grok_repair_mail_apply）の単体テスト。

Gmail・台帳・sync は偽物。画面・ネット・秘密なしで走る。値はすべて仮（example.invalid）。
"""
import base64
import io
import json
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_grok_repair_mail_apply as m  # noqa: E402

BODY = """area: テスト市
trade: 電気

## 候補
| 会社名 | 職種 | 電話 | URL | sole_score | 備考 |
|---|---|---|---|---|---|
| 仮設備工房 | 水回り | 000-0000-0000 | vendor.example.invalid | high | 仮メモ |
| 仮電工 |  |  | https://denko.example.invalid | low |  |
| ... | | | | | |

## 次の節
| 会社名 | 職種 |
| 対象外 | 屋根 |
"""


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode()


def _fake_gmail(messages: dict[str, dict]) -> MagicMock:
    """messages: id → {"subject", "body"} の偽 Gmail サービス。"""
    svc = MagicMock()
    msgs = svc.users.return_value.messages.return_value
    msgs.list.return_value.execute.return_value = {"messages": [{"id": k} for k in messages]}

    def get(userId, id, format):  # noqa: A002, N803
        v = messages[id]
        req = MagicMock()
        req.execute.return_value = {
            "payload": {
                "headers": [{"name": "Subject", "value": v["subject"]}, {"name": "Date", "value": "x"}],
                "mimeType": "multipart/alternative",
                "parts": [{"mimeType": "text/plain", "body": {"data": _b64(v["body"])}}],
            }
        }
        return req

    msgs.get.side_effect = get
    return svc


def _fake_list_module(merge_added: int = 1, alive_ok: bool = True) -> types.ModuleType:
    mod = types.ModuleType("jarvis_kurashift_repair_vendor_list")
    mod.ensure_local_yaml = MagicMock()
    mod.merge_append = MagicMock(return_value={"ok": True, "added": merge_added})
    mod.mark_vendor_alive = MagicMock(return_value={"ok": alive_ok, "error": "仮エラー"})
    return mod


class ParseTest(unittest.TestCase):
    def test_table_rows_and_mapping(self):
        rows = m.parse_candidates_from_body(BODY, subject="[Grok修繕候補] 別市 水廻り")
        self.assertEqual([r["name"] for r in rows], ["仮設備工房", "仮電工"])
        a, b = rows
        self.assertEqual(a["trade"], "plumbing")
        self.assertEqual(a["area"], "テスト市")  # 本文の area が件名より優先
        self.assertEqual(a["url"], "https://vendor.example.invalid")
        self.assertEqual(a["recommend"], "A")
        self.assertEqual(a["channel"], "phone")
        self.assertEqual(a["source"], "grok_repair_mail")
        self.assertEqual(b["trade"], "electric")  # 空欄は本文の trade
        self.assertEqual(b["recommend"], "C")
        self.assertEqual(b["channel"], "web_form")

    def test_subject_fallback(self):
        body = "| name | phone |\n|---|---|\n| 仮工務店 | |\n"
        rows = m.parse_candidates_from_body(body, subject="[Grok修繕候補] 仮区 内装")
        self.assertEqual(rows[0]["area"], "仮区")
        self.assertEqual(rows[0]["trade"], "interior")

    def test_no_table(self):
        self.assertEqual(m.parse_candidates_from_body("表なし"), [])

    def test_decode_body_prefers_table_text(self):
        payload = {
            "mimeType": "multipart/alternative",
            "parts": [
                {"mimeType": "text/plain", "body": {"data": _b64("| a | b |")}},
                {"mimeType": "text/html", "body": {"data": _b64("<p>html</p>")}},
            ],
        }
        self.assertEqual(m.decode_body(payload), "| a | b |")


class MarkAliveTest(unittest.TestCase):
    def test_parse_and_apply(self):
        mod = _fake_list_module()
        text = '--mark-alive v-1 --alive-status ok --alive-method web --note "仮 メモ"\n--mark-alive v-2 --alive-status fail'
        with patch.dict(sys.modules, {"jarvis_kurashift_repair_vendor_list": mod}):
            out = m.apply_mark_alive_from_text(text, dry_run=True)
        self.assertEqual(out["applied"], 2)
        self.assertTrue(out["ok"])
        first = mod.mark_vendor_alive.call_args_list[0]
        self.assertEqual(first.args, ("v-1",))
        self.assertEqual(first.kwargs, {"alive_status": "ok", "method": "web", "note": "仮 メモ", "dry_run": True})
        self.assertEqual(mod.mark_vendor_alive.call_args_list[1].kwargs["method"], "phone")

    def test_error_marks_not_ok(self):
        mod = _fake_list_module(alive_ok=False)
        with patch.dict(sys.modules, {"jarvis_kurashift_repair_vendor_list": mod}):
            out = m.apply_mark_alive_from_text("--mark-alive v-1 --alive-status ok", dry_run=False)
        self.assertFalse(out["ok"])
        self.assertEqual(out["errors"], ["仮エラー"])


class SyncTest(unittest.TestCase):
    def test_dry_run_skips(self):
        with patch.object(m.subprocess, "run", side_effect=AssertionError("must not run")):
            self.assertEqual(m.maybe_sync(dry_run=True)["skipped"], "dry_run")

    def test_no_supabase_env_skips(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("JARVIS_SUPABASE_")}
        with patch.dict(os.environ, env, clear=True), \
             patch.object(m.subprocess, "run", side_effect=AssertionError("must not run")):
            self.assertEqual(m.maybe_sync(dry_run=False)["skipped"], "no JARVIS_SUPABASE_*")

    def test_runs_sync_with_resolved_python(self):
        env = {"JARVIS_SUPABASE_URL": "https://x.example.invalid", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy",
               "JARVIS_PYTHON": "/tmp/fake-python"}
        done = MagicMock(returncode=0, stdout="ok", stderr="")
        with patch.dict(os.environ, env), patch.object(m.subprocess, "run", return_value=done) as run:
            out = m.maybe_sync(dry_run=False)
        self.assertTrue(out["ok"])
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[0], "/tmp/fake-python")
        self.assertEqual(cmd[-1], "--apply")


class SettingsTest(unittest.TestCase):
    def test_resolve_python_prefers_env(self):
        with patch.dict(os.environ, {"JARVIS_PYTHON": "~/venv/bin/python"}):
            self.assertEqual(m.resolve_python(), Path(os.path.expanduser("~/venv/bin/python")))

    def test_resolve_python_default_home_based(self):
        env = {k: v for k, v in os.environ.items() if k != "JARVIS_PYTHON"}
        with patch.dict(os.environ, env, clear=True), patch.object(m, "_MAC_PY", Path("/nonexistent/py")):
            self.assertEqual(m.resolve_python(), Path(sys.executable))
        self.assertEqual(m._MAC_PY, Path.home() / "selenium_env" / "venv" / "bin" / "python")

    def test_env_path_override(self):
        with patch.dict(os.environ, {"X_TEST_PATH": "~/a.json"}):
            self.assertEqual(m._env_path("X_TEST_PATH", Path("/d")), Path(os.path.expanduser("~/a.json")))
        self.assertEqual(m._env_path("X_TEST_PATH_UNSET", Path("/d")), Path("/d"))

    def test_gmail_service_missing_token(self):
        with patch.object(m, "TOKEN_PATH", Path("/nonexistent/token.json")):
            try:
                m.gmail_service()
            except ImportError:
                self.skipTest("google ライブラリなし")
            except FileNotFoundError:
                return
            self.fail("FileNotFoundError が出ない")

    def test_source_has_no_home_absolute_path(self):
        src = Path(m.__file__).read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)
        self.assertNotIn("@gmail.com", src)


class ApplyFromGmailTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "state.json"
        self.svc = _fake_gmail({
            "m2": {"subject": "[Grok修繕候補] 仮区 水廻り", "body": BODY},
            "m1": {"subject": "[Grok修繕候補] 仮区 電気", "body": "表なし\n--mark-alive v-9 --alive-status ok"},
        })

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *, dry_run: bool, mod=None, reprocess=False):
        mod = mod or _fake_list_module()
        sync = MagicMock(return_value={"ok": True, "returncode": 0})
        buf = io.StringIO()
        with patch.dict(sys.modules, {"jarvis_kurashift_repair_vendor_list": mod}), \
             patch.object(m, "STATE_PATH", self.state), \
             patch.object(m, "gmail_service", return_value=self.svc), \
             patch.object(m, "maybe_sync", sync), redirect_stdout(buf):
            out = m.apply_from_gmail(dry_run=dry_run, days=30, reprocess=reprocess, max_results=50)
        return out, mod, sync, buf.getvalue()

    def test_dry_run_does_not_write_state_or_sync(self):
        out, mod, sync, stdout = self._run(dry_run=True)
        self.assertTrue(out["ok"])
        self.assertEqual(out["messages_processed"], 2)
        self.assertEqual(out["candidates_parsed"], 2)
        self.assertFalse(self.state.exists())
        sync.assert_not_called()
        self.assertTrue(mod.merge_append.call_args.kwargs["dry_run"])
        last = stdout.strip().splitlines()[-1]
        self.assertTrue(last.startswith("REPAIR_MAIL_APPLY:"))
        self.assertTrue(json.loads(last.split(":", 1)[1])["dry_run"])

    def test_apply_writes_state_and_skips_processed_next_time(self):
        out, _, sync, _ = self._run(dry_run=False)
        self.assertTrue(out["ok"])
        self.assertEqual(out["candidates_added"], 1)
        self.assertEqual(out["alive_marks_applied"], 1)
        sync.assert_called_once_with(dry_run=False)
        saved = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(saved["processed_ids"], ["m1", "m2"])
        out2, _, _, _ = self._run(dry_run=False)
        self.assertEqual(out2["messages_processed"], 0)
        out3, _, _, _ = self._run(dry_run=False, reprocess=True)
        self.assertEqual(out3["messages_processed"], 2)

    def test_alive_error_makes_not_ok(self):
        out, _, _, _ = self._run(dry_run=False, mod=_fake_list_module(alive_ok=False))
        self.assertFalse(out["ok"])

    def test_main_defaults_to_dry_run(self):
        with patch.object(m, "apply_from_gmail", return_value={"ok": True}) as af, \
             patch.object(sys, "argv", ["x"]):
            self.assertEqual(m.main(), 0)
        self.assertTrue(af.call_args.kwargs["dry_run"])
        with patch.object(m, "apply_from_gmail", return_value={"ok": False}) as af, \
             patch.object(sys, "argv", ["x", "--apply", "--days", "90"]):
            self.assertEqual(m.main(), 1)
        self.assertFalse(af.call_args.kwargs["dry_run"])
        self.assertEqual(af.call_args.kwargs["days"], 90)


if __name__ == "__main__":
    unittest.main()
