"""管理会社・事前確認返信（jarvis_grok_mgmt_reply_apply）の単体テスト。

Gmail・台帳・sync は偽物。画面・ネット・秘密なしで走る。値はすべて仮（example.invalid）。
"""
import base64
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_grok_mgmt_reply_apply as m  # noqa: E402

SIG = {
    "OWNER_NAME": "仮名",
    "PERSONAL_NAME": "仮名太郎",
    "GMAIL_ESTATE_EMAIL": "estate@example.invalid",
    "mobile": "090-0000-0000",
}
VENDOR = {
    "id": "v-test-1",
    "name": "テスト管理株式会社",
    "status": "contacted",
    "contact_email": "info@vendor.example.invalid",
}


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode()


def _fake_gmail(messages: dict[str, dict]) -> MagicMock:
    """messages: id → {"from", "subject", "body"} の偽 Gmail サービス。"""
    svc = MagicMock()
    msgs = svc.users.return_value.messages.return_value
    msgs.list.return_value.execute.return_value = {"messages": [{"id": k} for k in messages]}

    def get(userId, id, format):  # noqa: A002, N803
        v = messages[id]
        req = MagicMock()
        req.execute.return_value = {
            "payload": {
                "headers": [{"name": "From", "value": v["from"]}, {"name": "Subject", "value": v["subject"]}],
                "mimeType": "text/plain",
                "body": {"data": _b64(v["body"])},
            }
        }
        return req

    msgs.get.side_effect = get
    return svc


class SettingsTest(unittest.TestCase):
    def test_signature_values_from_env(self):
        env = {k: SIG[k] for k in m.SIGNATURE_KEYS}
        with patch.dict(os.environ, env), patch.object(m.private_config, "owner_mobile", return_value="090-0000-0000"):
            self.assertEqual(m.signature_values(), SIG)

    def test_signature_values_missing_stops_without_value(self):
        def pv(key):
            return "" if key == "GMAIL_ESTATE_EMAIL" else "x"

        with patch.object(m, "personal_value", side_effect=pv):
            with self.assertRaises(m.private_config.PrivateConfigError) as cm:
                m.signature_values()
        self.assertIn("GMAIL_ESTATE_EMAIL", str(cm.exception))

    def test_main_write_drafts_exits_2_before_gmail(self):
        with patch.object(m, "signature_values", side_effect=m.private_config.PrivateConfigError("未設定")), \
             patch.object(m, "gmail_service", side_effect=AssertionError("must not call Gmail")), \
             patch.object(sys, "argv", ["x", "--write-drafts"]):
            self.assertEqual(m.main(), m.private_config.EXIT_CODE)

    def test_resolve_python_prefers_env(self):
        with patch.dict(os.environ, {"JARVIS_PYTHON": "~/venv/bin/python"}):
            self.assertEqual(m.resolve_python(), Path.home() / "venv" / "bin" / "python")
        with patch.dict(os.environ, {"JARVIS_PYTHON": ""}), patch.object(m, "_MAC_PY", Path("/nonexistent/py")):
            self.assertEqual(m.resolve_python(), Path(sys.executable))

    def test_env_path_override_and_default(self):
        d = Path("/tmp/default.json")
        with patch.dict(os.environ, {"JARVIS_MGMT_REPLY_STATE": ""}):
            self.assertEqual(m._env_path("JARVIS_MGMT_REPLY_STATE", d), d)
        with patch.dict(os.environ, {"JARVIS_MGMT_REPLY_STATE": "~/s.json"}):
            self.assertEqual(m._env_path("JARVIS_MGMT_REPLY_STATE", d), Path.home() / "s.json")

    def test_no_home_absolute_path_or_personal_literal(self):
        src = Path(m.__file__).read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)
        self.assertNotIn("@gmail.com", src)


class LogicTest(unittest.TestCase):
    def test_guess_intent(self):
        self.assertEqual(m.guess_intent("今回はお断りいたします"), "ng")
        self.assertEqual(m.guess_intent("募集のご協力は可能です"), "ok_or_unclear")
        self.assertEqual(m.guess_intent("abc"), "unclear")
        self.assertEqual(m.suggest_vacancy("ng"), "false")
        self.assertEqual(m.suggest_vacancy("unclear"), "review")

    def test_domain_from_url(self):
        self.assertEqual(m.domain_from_url("www.vendor.example.invalid/x"), "vendor.example.invalid")
        self.assertEqual(m.domain_from_url(""), "")

    def test_match_vendors_by_email(self):
        hits = m.match_vendors("担当 <info@vendor.example.invalid>", "Re: ご相談", "", [dict(VENDOR)])
        self.assertEqual([h["id"] for h in hits], ["v-test-1"])
        self.assertGreaterEqual(hits[0]["_match_score"], 5)
        self.assertEqual(m.match_vendors("other@else.example.invalid", "x", "y", [dict(VENDOR)]), [])

    def test_draft_body_uses_settings(self):
        ng = m.draft_reply_body(vendor_name="A社", intent="ng", their_snippet="s", sig=SIG)
        self.assertIn("お世話になります。仮名です。", ng)
        self.assertTrue(ng.endswith("仮名太郎\nestate@example.invalid\n090-0000-0000\n"))
        ok = m.draft_reply_body(vendor_name="A社", intent="ok_or_unclear", their_snippet="抜粋", sig=SIG)
        self.assertIn("estate@example.invalid\n090-0000-0000\n\n---\n（相手文面抜粋）抜粋", ok)

    def test_write_draft(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(m, "DRAFT_DIR", Path(tmp)):
            prop = {"vendor_id": "v/1", "vendor_name": "A社", "intent_guess": "ng", "subject": "S"}
            text = m.write_draft(prop, SIG).read_text(encoding="utf-8")
        self.assertIn("## 判定（仮名へ）", text)
        self.assertIn("From: estate@example.invalid", text)
        self.assertIn("**仮名承認後**", text)
        self.assertIn("--mark v/1 --status skip", text)


class RunTest(unittest.TestCase):
    def _run(self, *, apply, dry_run, write_drafts=False):
        gmail = _fake_gmail({
            "m1": {"from": "担当 <info@vendor.example.invalid>", "subject": "Re: ご相談",
                   "body": "今回はお断りいたします"},
            "m2": {"from": "noreply@news.example.invalid", "subject": "news", "body": "x"},
        })
        with tempfile.TemporaryDirectory() as tmp:
            tmpd = Path(tmp)
            with patch.object(m, "STATE_PATH", tmpd / "state.json"), \
                 patch.object(m, "DRAFT_DIR", tmpd / "drafts"), \
                 patch.object(m, "gmail_service", return_value=gmail), \
                 patch.object(m, "load_list", return_value={"vendors": [dict(VENDOR)]}), \
                 patch.object(m, "mark_vendor") as mark, \
                 patch.object(m.subprocess, "run") as sub, \
                 patch.object(m, "SYNC_SCRIPT", tmpd / "sync.py"), \
                 redirect_stdout(io.StringIO()):
                (tmpd / "sync.py").write_text("")
                out = m.run(days=7, apply=apply, dry_run=dry_run, write_drafts=write_drafts, sig=SIG)
                state = (tmpd / "state.json").read_text(encoding="utf-8")
                drafts = sorted((tmpd / "drafts").glob("*.md")) if write_drafts else []
        return out, mark, sub, state, drafts

    def test_dry_run_proposes_without_writes_to_ledger(self):
        out, mark, sub, state, _ = self._run(apply=False, dry_run=True)
        self.assertEqual(len(out["proposals"]), 1)
        self.assertEqual(out["proposals"][0]["intent_guess"], "ng")
        self.assertEqual(out["auto_applied_ng"], 0)
        mark.assert_not_called()
        sub.assert_not_called()
        self.assertIn("v-test-1", state)

    def test_apply_marks_ng_and_calls_sync(self):
        out, mark, sub, state, _ = self._run(apply=True, dry_run=False)
        self.assertEqual(out["auto_applied_ng"], 1)
        mark.assert_called_once()
        self.assertEqual(mark.call_args.kwargs["status"], "skip")
        sub.assert_called_once()
        cmd = sub.call_args.args[0]
        self.assertTrue(cmd[1].endswith("sync.py"))
        self.assertEqual(cmd[2:], ["--apply"])
        self.assertIn('"m1"', state)

    def test_write_drafts(self):
        out, _, _, _, drafts = self._run(apply=False, dry_run=True, write_drafts=True)
        self.assertEqual(len(drafts), 1)
        self.assertEqual(len(out["draft_paths"]), 1)


if __name__ == "__main__":
    unittest.main()
