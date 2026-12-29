"""python3 -m unittest scripts/tests/test_jarvis_kurashift_s1_evidence_to_drive.py
Grok調査メールの添付 → 証憑フォルダ・Drive の設定の読み方・--check・引数・保存の流れ（アイテム570）。
ネット・DB・Gmail・Drive・本物の token は使わない（すべて偽物）。案件・ID・値はすべて架空。
"""
import ast
import base64
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jarvis_kurashift_re_inquiry as inquiry  # noqa: E402
import jarvis_kurashift_s1_evidence_to_drive as ev  # noqa: E402

SB = {"JARVIS_SUPABASE_URL": "https://db.example.invalid", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy-key-value"}
TOKEN = {"refresh_token": "dummy-refresh", "client_id": "dummy-id", "client_secret": "dummy-secret"}
DISABLE = "KURASHIFT_EVIDENCE_DRIVE_API_DISABLE"
CLEAR = (*SB, ev.EVIDENCE_ROOT_ENV, ev.GDRIVE_ACCOUNT_ENV, ev.TOKEN_DIR_ENV, DISABLE)
DEAL = {"id": "d1", "source": "mail_grok", "summary_json": {"gmail_id": "mail12345678"}}


def fake_gmail(*names, subject="[Grok調査] 架空町 戸建"):
    """messages().get と attachments().get だけの偽物。中身はファイル名そのもの。"""
    parts = [{"filename": n, "mimeType": "", "body": {"attachmentId": n}} for n in names]
    svc = MagicMock()
    messages = svc.users.return_value.messages.return_value
    messages.get.return_value.execute.return_value = {
        "payload": {"headers": [{"name": "Subject", "value": subject}], "parts": parts}
    }
    messages.attachments.return_value.get.side_effect = lambda userId, messageId, id: MagicMock(
        execute=lambda: {"data": base64.urlsafe_b64encode(id.encode()).decode()}
    )
    return svc


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for p in (
            patch.dict(os.environ, {}),
            # 本物の .env.jarvis_private・token・証憑フォルダ・手元の写しを使わない
            patch.object(ev, "personal_value", lambda key: os.environ.get(key, "")),
            patch("jarvis_personal_config.personal_value", lambda key: os.environ.get(key, "")),
            patch.object(ev.Path, "home", lambda: self.tmp / "home"),
            patch.object(ev, "REPO", self.tmp),
            patch.object(ev, "LOCAL_MIRROR", self.tmp / "mirror"),
            patch.object(ev, "DRIVE_TOKEN", self.tmp / "manual" / "token_drive.json"),
            patch.object(inquiry, "MANUAL", self.tmp / "manual"),
        ):
            p.start()
            self.addCleanup(p.stop)
        for name in CLEAR:
            os.environ.pop(name, None)

    def cloud(self, *parts):
        """同期フォルダの中に 230_物件調査 を作り、証憑フォルダのパスを返す。"""
        root = self.tmp.joinpath("home", "Library", "CloudStorage", *parts) / ev.EVIDENCE_REL
        root.parent.mkdir(parents=True)
        return root

    def put_token(self, name, data=TOKEN):
        path = self.tmp / "manual" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        try:
            with patch.object(sys, "argv", ["x", *argv]), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                return ev.main()
        finally:
            self.out, self.err = out.getvalue(), err.getvalue()


class Settings(Base):
    def test_setting_wins(self):
        self.cloud("OneDrive-a")
        os.environ[ev.EVIDENCE_ROOT_ENV] = str(self.tmp / "evidence")
        self.assertEqual(ev.evidence_root(), self.tmp / "evidence")

    def test_onedrive_then_google_drive(self):
        google = self.cloud("GoogleDrive-a", "マイドライブ")
        self.assertEqual(ev.evidence_root(), google)
        one = self.cloud("OneDrive-a")
        self.assertEqual(ev.evidence_root(), one)

    def test_two_candidates_stop_and_account_decides(self):
        self.cloud("GoogleDrive-a", "マイドライブ")
        want = self.cloud("GoogleDrive-b", "マイドライブ")
        with self.assertRaises(SystemExit) as cm:
            ev.evidence_root()
        self.assertIn(ev.EVIDENCE_ROOT_ENV, str(cm.exception))
        os.environ[ev.GDRIVE_ACCOUNT_ENV] = "b"
        self.assertEqual(ev.evidence_root(), want)

    def test_nowhere_stops_without_path(self):
        with self.assertRaises(SystemExit) as cm:
            ev.evidence_root()
        self.assertIn(ev.EVIDENCE_ROOT_ENV, str(cm.exception))
        self.assertNotIn(str(self.tmp), str(cm.exception))

    def test_setting_survives_broken_env_file(self):
        os.environ[ev.EVIDENCE_ROOT_ENV] = " /x "
        with patch.object(ev, "personal_value", side_effect=ValueError("No closing quotation")):
            self.assertEqual(ev.setting(ev.EVIDENCE_ROOT_ENV), "/x")

    def test_source_is_plain_and_headless(self):
        """メール・ホームの直書きと、ブラウザの部品が無いこと。"""
        src = Path(ev.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(src, r"[\w.-]+@[\w-]+\.\w+|/Users/\w")
        names = set()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add((node.module or "").split(".")[0])
        self.assertFalse(names & {"selenium", "playwright", "webbrowser"})


class DriveToken(Base):
    def creds(self, **kw):
        creds = MagicMock(**kw)
        for p in (
            patch("google.oauth2.credentials.Credentials.from_authorized_user_file", return_value=creds),
            patch("jarvis_google_token_save.save_creds_keep_scopes"),
        ):
            self.save = p.start()
            self.addCleanup(p.stop)
        return creds

    def test_missing_token_stops(self):
        with self.assertRaises(SystemExit) as cm:
            ev.require_drive_token()
        self.assertIn("token_drive.json が無い", str(cm.exception))
        self.assertNotIn(str(self.tmp), str(cm.exception))

    def test_valid_token_is_left_alone(self):
        self.put_token("token_drive.json")
        creds = self.creds(valid=True)
        ev.require_drive_token()
        creds.refresh.assert_not_called()
        self.save.assert_not_called()

    def test_expired_token_is_refreshed_and_saved(self):
        self.put_token("token_drive.json")
        creds = self.creds(valid=False)
        ev.require_drive_token()
        creds.refresh.assert_called_once()
        self.save.assert_called_once_with(ev.DRIVE_TOKEN, creds)

    def test_refresh_failure_stops_without_detail(self):
        self.put_token("token_drive.json")
        self.creds(valid=False).refresh.side_effect = RuntimeError("secret-detail")
        with self.assertRaises(SystemExit) as cm:
            ev.require_drive_token()
        self.assertIn("RuntimeError", str(cm.exception))
        self.assertNotIn("secret-detail", str(cm.exception))
        self.save.assert_not_called()


class Check(Base):
    def run_check(self):
        boom = AssertionError("通信した")
        with patch.object(ev, "sb_client", side_effect=boom), patch.object(ev, "gmail_for_account", side_effect=boom), \
                patch.object(ev, "require_drive_token", side_effect=boom), \
                patch.object(ev, "upload_evidence_file", side_effect=boom):
            return self.main("--check", "--poll-recent")

    def test_all_missing(self):
        self.assertEqual(self.run_check(), 1)
        for word in ("NG Supabase", "NG Gmail の token", "NG Drive の token", "NG 証憑フォルダ"):
            self.assertIn(word, self.out)

    def test_ok_writes_nothing_and_hides_values(self):
        os.environ.update(SB, **{ev.GDRIVE_ACCOUNT_ENV: "acct-value"})
        root = self.cloud("GoogleDrive-acct-value", "マイドライブ")
        self.put_token(ev.ESTATE_TOKEN)
        self.put_token("token_drive.json")
        self.assertEqual(self.run_check(), 0)
        self.assertFalse(root.exists())
        for value in (*SB.values(), *TOKEN.values(), "acct-value", str(self.tmp)):
            self.assertNotIn(value, self.out + self.err)

    def test_drive_disabled_and_token_dir(self):
        os.environ.update(SB, **{DISABLE: "1", ev.TOKEN_DIR_ENV: str(self.tmp / "manual")})
        self.cloud("OneDrive-a")
        self.put_token(ev.ESTATE_TOKEN)
        self.assertEqual(self.run_check(), 0)
        self.assertIn("-- Drive の token", self.out)

    def test_broken_tokens_and_wrong_setting(self):
        os.environ.update(SB, **{ev.EVIDENCE_ROOT_ENV: str(self.tmp / "no" / "such")})
        self.put_token(ev.ESTATE_TOKEN, "{")
        self.put_token("token_drive.json", {**TOKEN, "refresh_token": ""})
        self.assertEqual(self.run_check(), 1)
        self.assertIn("を読めない", self.out)
        self.assertIn("refresh_token が無い", self.out)
        self.assertIn(f"{ev.EVIDENCE_ROOT_ENV} の場所が無い", self.out)


class Fetch(Base):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "evidence"
        os.environ[ev.EVIDENCE_ROOT_ENV] = str(self.root)
        self.sb = MagicMock()

    def fetch(self, svc, deal=DEAL, seen=(), dry_run=False, token=None):
        up = {"ok": True, "drive_web_view_link": "https://drive.example.invalid/f", "drive_file_id": "f1"}
        with patch.object(ev, "gmail_for_account", return_value=svc), \
                patch.object(ev, "existing_keys", return_value=set(seen)), \
                patch.object(ev, "require_drive_token", side_effect=token) as self.token, \
                patch.object(ev, "upload_evidence_file", return_value=up) as self.upload, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            try:
                return ev.fetch_evidence_for_deal(self.sb, deal, dry_run=dry_run)
            finally:
                self.out = out.getvalue()
                self.rows = [c.args[0] for c in self.sb.table.return_value.insert.call_args_list]

    def test_dry_run_writes_nothing(self):
        r = self.fetch(fake_gmail("a.pdf", "b.png", "c.txt"), dry_run=True)
        self.assertEqual(r["saved"], 2)
        self.assertFalse(self.root.exists() or ev.LOCAL_MIRROR.exists())
        self.token.assert_not_called()
        self.upload.assert_not_called()
        self.assertEqual(self.rows, [])
        self.assertNotIn(str(self.tmp), self.out)

    def test_save_upload_and_record(self):
        r = self.fetch(fake_gmail("a 1.pdf", "b.png", "c.txt"), seen=[("mail12345678", "b.png")])
        self.assertEqual(r, {"ok": True, "deal_id": "d1", "saved": 1})
        for folder in (self.root, ev.LOCAL_MIRROR):
            self.assertEqual({p.name: p.read_bytes() for p in (folder / "d1").iterdir()}, {"a_1.pdf": b"a 1.pdf"})
        self.token.assert_called_once()
        self.assertEqual(self.rows[0]["storage_path"], "mirror/d1/a_1.pdf")
        self.assertEqual(self.rows[0]["payload"]["open_url"], "https://drive.example.invalid/f")
        self.assertNotIn(str(self.tmp), self.out)

    def test_same_name_is_not_overwritten(self):
        old = self.root / "d1" / "a.pdf"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"old")
        self.fetch(fake_gmail("a.pdf"))
        self.assertEqual(old.read_bytes(), b"old")
        self.assertEqual((old.parent / "a_mail1234.pdf").read_bytes(), b"a.pdf")

    def test_unusable_drive_token_saves_nothing(self):
        with self.assertRaises(SystemExit):
            self.fetch(fake_gmail("a.pdf"), token=SystemExit("token"))
        self.assertFalse(self.root.exists() or ev.LOCAL_MIRROR.exists())
        self.assertEqual(self.rows, [])

    def test_drive_disabled_keeps_file_link(self):
        os.environ[DISABLE] = "1"
        self.fetch(fake_gmail("a.pdf"))
        self.token.assert_not_called()
        self.upload.assert_not_called()
        self.assertTrue(self.rows[0]["payload"]["open_url"].startswith("file://"))

    def test_skips(self):
        self.assertEqual(self.fetch(None, deal={"id": "d1"})["skipped"], "no_gmail_id")
        self.assertEqual(self.fetch(fake_gmail())["skipped"], "no_attachments")
        other = {**DEAL, "source": "mail_other"}
        self.assertEqual(self.fetch(fake_gmail("a.pdf", subject="別の件"), deal=other)["skipped"], "not_grok_subject")
        self.assertEqual(self.fetch(fake_gmail("a.pdf"), deal=other)["saved"], 1)


class Main(Base):
    def test_nothing_to_do_is_2(self):
        with patch.object(ev, "sb_client", side_effect=AssertionError("DB へつないだ")):
            self.assertEqual(self.main(), 2)
        self.assertIn("--poll-recent", self.out)

    def test_no_place_stops_before_db(self):
        with patch.object(ev, "sb_client", side_effect=AssertionError("DB へつないだ")), \
                self.assertRaises(SystemExit) as cm:
            self.main("--poll-recent")
        self.assertIn(ev.EVIDENCE_ROOT_ENV, str(cm.exception))

    def test_poll_and_deal_id(self):
        self.cloud("OneDrive-a")
        sb = MagicMock()
        sb.table().select().eq().order().limit().execute.return_value.data = [DEAL, {**DEAL, "id": "d2"}]
        with patch.object(ev, "sb_client", return_value=sb), patch.object(ev, "get_deal", side_effect=[DEAL, None]), \
                patch.object(ev, "fetch_evidence_for_deal", return_value={"ok": True, "saved": 2}) as fetch:
            self.assertEqual(self.main("--poll-recent", "--dry-run"), 0)
            self.assertEqual([c.kwargs["dry_run"] for c in fetch.call_args_list], [True, True])
            self.assertIn("'saved': 4, 'scanned': 2", self.out)
            self.assertEqual(self.main("--deal-id", "d1"), 0)
            self.assertFalse(fetch.call_args.kwargs["dry_run"])
            self.assertEqual(self.main("--deal-id", "none"), 1)


if __name__ == "__main__":
    unittest.main()
