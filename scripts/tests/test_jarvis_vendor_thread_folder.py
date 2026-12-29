"""python3 -m unittest scripts/tests/test_jarvis_vendor_thread_folder.py
業者開拓のやり取りフォルダの設定の読み方・--check・dry-run・書き込みの流れ（アイテム570）。
ネット・DB・Gmail・本物の token は使わない（すべて偽物）。業者名・アドレス・ID はすべて架空。
本文の整え方・返信の数え方は test_vendor_reply_fulltext_thread.py。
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
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jarvis_vendor_thread_folder as vtf  # noqa: E402

ME, VENDOR = "me@example.invalid", "info@example.invalid"
SB = {"JARVIS_SUPABASE_URL": "https://db.example.invalid", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy-key-value"}
TOKEN = {"refresh_token": "dummy-refresh", "client_id": "dummy-id", "client_secret": "dummy-secret"}
CLEAR = (*SB, vtf.PARTNER_BASE_ENV, vtf.ONEDRIVE_ROOT_ENV, vtf.TOKEN_DIR_ENV, vtf.ACCOUNT_ENV, vtf.MIN_REPLIES_ENV)
ROW = {"id": "t1", "from_email": VENDOR, "partner": "みどり不動産", "payload": {"vendor_id": "x-1"}}


def mail(i, frm, to, body="本文"):
    return {
        "id": f"m{i}", "internalDate": str(1_790_000_000_000 + i * 86_400_000), "labelIds": [],
        "payload": {
            "mimeType": "text/plain",
            "headers": [{"name": "From", "value": frm}, {"name": "To", "value": to}, {"name": "Subject", "value": f"件名{i}"}],
            "body": {"data": base64.urlsafe_b64encode(f"{body}{i}".encode()).decode()},
        },
    }


# 問合せ → 返信 → 自分の返信 3 回
MAILS = [mail(1, ME, VENDOR), mail(2, VENDOR, ME), *(mail(i, ME, VENDOR) for i in (3, 4, 5))]


def fake_gmail(mails):
    svc = MagicMock()
    messages = svc.users.return_value.messages.return_value
    messages.list.return_value.execute.return_value = {"messages": [{"id": m["id"]} for m in mails]}
    messages.get.side_effect = lambda userId, id, format: SimpleNamespace(
        execute=lambda: next(m for m in mails if m["id"] == id))
    svc.users.return_value.getProfile.return_value.execute.return_value = {"emailAddress": ME}
    return svc


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.base = self.tmp / "partners"
        self.base.mkdir()
        for p in (
            patch.dict(os.environ, {}),
            # 本物の .env.jarvis_private・token・OneDrive を使わない
            patch.object(vtf, "personal_value", lambda key: os.environ.get(key, "")),
            patch.object(vtf.Path, "home", lambda: self.tmp / "home"),
            patch.object(vtf, "MANUAL", self.tmp / "manual"),
            patch.dict(sys.modules, {"jarvis_kurashift_vendor_reply_triage": SimpleNamespace(
                is_vendor_newsletter=lambda subject, body: False)}),
        ):
            p.start()
            self.addCleanup(p.stop)
        for name in CLEAR:
            os.environ.pop(name, None)
        os.environ.update(SB, **{vtf.PARTNER_BASE_ENV: str(self.base)})

    def put_token(self, data=TOKEN):
        path = self.tmp / "manual" / vtf.TOKEN_NAME
        path.parent.mkdir(exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def files(self):
        return sorted(str(p.relative_to(self.base)) for p in self.base.rglob("*") if p.is_file())

    def main(self, *argv, rows=(ROW,), mails=MAILS, sb=None):
        """Supabase と Gmail を偽物にして動かす。rows が例外なら、読み込みの失敗にする。"""
        self.sb = sb or MagicMock()
        targets = {"side_effect": rows} if isinstance(rows, Exception) else {"return_value": list(rows)}
        out, err = io.StringIO(), io.StringIO()
        try:
            with patch.object(vtf, "_sb", lambda: self.sb), \
                    patch.object(vtf, "targets_from_supabase", **targets), \
                    patch.object(vtf, "gmail_service", lambda: (fake_gmail(mails), ME)), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                return vtf.main(list(argv))
        finally:
            self.out, self.err = out.getvalue(), err.getvalue()


class Settings(Base):
    def test_partner_base_order(self):
        self.assertEqual(vtf.partner_base(), self.base)
        del os.environ[vtf.PARTNER_BASE_ENV]
        self.assertTrue(vtf.partner_base().is_relative_to(self.tmp / "home"))
        os.environ[vtf.ONEDRIVE_ROOT_ENV] = "~/drive"
        with patch.dict(os.environ, {"HOME": str(self.tmp / "h2")}):
            self.assertEqual(vtf.partner_base(), self.tmp / "h2" / "drive" / vtf.PARTNER_BASE_REL)

    def test_broken_private_file_falls_back_to_env(self):
        with patch.object(vtf, "personal_value", side_effect=ValueError("No closing quotation")):
            self.assertEqual(vtf.partner_base(), self.base)

    def test_other_account_token_is_refused(self):
        svc = fake_gmail([])
        self.assertEqual(vtf.own_address(svc), ME)
        os.environ[vtf.ACCOUNT_ENV] = "Me@example.invalid"
        self.assertEqual(vtf.own_address(svc), ME)
        os.environ[vtf.ACCOUNT_ENV] = "other@example.invalid"
        with self.assertRaises(vtf.SetupError) as cm:
            vtf.own_address(svc)
        self.assertNotIn("@", str(cm.exception))

    def test_missing_supabase_and_token_stop_with_names_only(self):
        with self.assertRaises(vtf.SetupError) as cm:
            vtf.gmail_service()
        self.assertNotIn(str(self.tmp), str(cm.exception))
        del os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(vtf.main([]), 1)
        self.assertIn("JARVIS_SUPABASE_SERVICE_ROLE_KEY", err.getvalue())
        self.assertNotIn("db.example", err.getvalue())


class Check(Base):
    def check(self):
        out = io.StringIO()
        with patch.object(vtf.importlib.util, "find_spec", lambda name: object()), \
                patch.object(vtf, "run", side_effect=AssertionError("--check は動かさない")), \
                contextlib.redirect_stdout(out):
            code = vtf.main(["--check"])
        self.out = out.getvalue()
        for secret in ("dummy", "db.example", str(self.tmp), "@"):
            self.assertNotIn(secret, self.out)
        return code

    def test_ok(self):
        self.put_token()
        self.assertEqual(self.check(), 0)
        self.assertNotIn("NG", self.out)
        self.assertEqual(self.files(), [])

    def test_each_problem_is_ng(self):
        self.assertEqual(self.check(), 1)
        self.assertIn("NG Gmail の token", self.out)
        self.put_token("{broken")
        self.assertEqual(self.check(), 1)
        self.put_token({**TOKEN, "refresh_token": ""})
        self.assertEqual(self.check(), 1)
        self.assertIn("refresh_token", self.out)
        self.put_token()
        os.environ[vtf.PARTNER_BASE_ENV] = str(self.tmp / "none")
        self.assertEqual(self.check(), 1)
        self.assertIn("NG パートナー相談フォルダ", self.out)


class Run(Base):
    MD = "V_みどり不動産/5.やり取り.md"

    def saved(self):
        """triage_items に書いた vendor_thread。"""
        return [c.args[0]["payload"]["vendor_thread"] for c in self.sb.table.return_value.update.call_args_list]

    def test_dry_run_is_default_and_wins_over_apply(self):
        for argv in ((), ("--apply", "--dry-run")):
            self.assertEqual(self.main(*argv), 0)
            self.assertIn("# create V_みどり不動産 replies=3", self.out)
            self.assertEqual(self.files(), [])
            self.assertEqual(self.saved(), [])

    def test_apply_creates_then_appends_only_new_mail(self):
        self.assertEqual(self.main("--apply"), 0)
        self.assertEqual(self.files(), [self.MD])  # 一時ファイルを残さない
        self.assertEqual((self.saved()[0]["my_replies"], self.saved()[0]["folder"]), (3, "V_みどり不動産"))
        self.assertEqual(self.main("--apply", mails=[*MAILS, mail(6, VENDOR, ME)]), 0)
        text = (self.base / self.MD).read_text(encoding="utf-8")
        self.assertEqual(sorted(vtf.GMAIL_ID_RE.findall(text)), ["m1", "m2", "m3", "m4", "m5", "m6"])

    def test_below_threshold_writes_no_folder(self):
        self.assertEqual(self.main("--apply", "--min-replies", "4"), 0)
        self.assertEqual(self.files(), [])
        self.assertIsNone(self.saved()[0]["folder"])

    def test_same_name_vendors_never_overwrite(self):
        paths = []
        for local in ("a", "b", "c", "d"):
            path = vtf.new_thread_path(self.base, vtf.VendorTarget(f"{local}@example.invalid", "みどり不動産", "x-1"))
            vtf.write_md(path, local)
            paths.append(path)
        self.assertEqual([p.read_text() for p in paths], ["a", "b", "c", "d"])

    def test_failed_write_keeps_old_history(self):
        path = self.base / self.MD
        vtf.write_md(path, "今までの履歴")
        with patch.object(vtf.os, "replace", side_effect=OSError("full")), self.assertRaises(OSError):
            vtf.write_md(path, "新しい中身")
        self.assertEqual(path.read_text(encoding="utf-8"), "今までの履歴")
        self.assertEqual(self.files(), [self.MD])

    def test_supabase_read_failure_is_reported_without_details(self):
        self.assertEqual(self.main("--apply", rows=RuntimeError("https://db.example.invalid/secret")), 1)
        self.assertIn("RuntimeError", self.err)
        self.assertNotIn("db.example", self.err + self.out)

    def test_missing_partner_folder_stops(self):
        os.environ[vtf.PARTNER_BASE_ENV] = str(self.tmp / "none")
        self.assertEqual(self.main("--apply"), 1)
        self.assertFalse((self.tmp / "none").exists())
        self.assertNotIn(str(self.tmp), self.err)

    def test_email_option(self):
        other = {"id": "t2", "from_email": "other@example.invalid", "partner": "あおば不動産"}
        self.assertEqual(self.main("--apply", "--email", VENDOR.upper(), rows=[ROW, other]), 0)
        self.assertEqual(self.files(), [self.MD])
        self.assertIn("'vendors': 1", self.out)

    def test_bad_arguments(self):
        for argv in (("--email", "abc"), ("--email", "a@b.invalid OR x"), ("--min-replies", "0"), ("--days", "-1")):
            with self.subTest(argv), self.assertRaises(SystemExit) as cm:
                self.main(*argv)
            self.assertEqual(cm.exception.code, 2)


class Source(unittest.TestCase):
    def test_env_names_are_listed_and_no_personal_literals(self):
        source = Path(vtf.__file__).read_text(encoding="utf-8")
        names = (vtf.REPO / "config" / "personal.example.env").read_text(encoding="utf-8")
        for name in CLEAR:
            self.assertRegex(names, rf"(?m)^{name}=")
            self.assertIn(name, ast.get_docstring(ast.parse(source)))
        self.assertNotRegex(source, r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}|/Users/")


if __name__ == "__main__":
    unittest.main()
