"""python3 -m unittest scripts/tests/test_jarvis_kurashift_re_ops_drive_upload.py
神大家割当 Drive への資料アップロードの設定の読み方・--check・引数・入れ先の決め方（アイテム570）。
ネット・DB・Drive・本物の token は使わない（Drive は偽物）。物件・ID・値はすべて架空。
"""
import ast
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
import jarvis_kurashift_re_ops_drive_upload as up  # noqa: E402

SB = {"JARVIS_SUPABASE_URL": "https://db.example.invalid", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy-key-value"}
TOKEN = {"refresh_token": "dummy-refresh", "client_id": "dummy-id", "client_secret": "dummy-secret"}
CFG = {"root_folder_id": "yaml-root", "root_folder_name": "架空の親", "root_url": "https://drive.example.invalid/yaml-root",
       "login_hint": "架空の人", "token_name": "token_x.json"}
DEAL = {"id": "d1", "title": "[Grok調査] 架空町 戸建", "area": "架空県架空市", "price_man": 500}
CLEAR = (*SB, up.ROOT_FOLDER_ENV, up.TOKEN_DIR_ENV, up.EVIDENCE_ROOT_ENV, up.GDRIVE_ACCOUNT_ENV)


class FakeDrive:
    """files().list / create だけの偽物。folders は親の下のフォルダ、files は入れ先にあるファイル名。"""

    def __init__(self, folders=(), files=()):
        self.folders, self.existing, self.created = list(folders), list(files), []

    def files(self):
        return self

    def list(self, q, **_):
        rows = self.folders if "mimeType=" in q else [{"name": n} for n in self.existing]
        return MagicMock(execute=lambda: {"files": rows})

    def create(self, body, **_):
        self.created.append(body)
        return MagicMock(execute=lambda: {"id": "new-id", "name": body["name"]})


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for p in (
            patch.dict(os.environ, {}),
            # 本物の .env.jarvis_private・token・資料・状態を読まない
            patch.object(up, "personal_value", lambda key: os.environ.get(key, "")),
            patch.object(up.Path, "home", lambda: self.tmp / "home"),
            patch.object(up, "MANUAL", self.tmp / "manual"),
            patch.object(up, "ATTACH_ROOT", self.tmp / "attach"),
            patch.object(up, "STATE_PATH", self.tmp / "state" / "drive.json"),
            patch.object(up, "load_pipeline", lambda: {"kamiooya_ops_drive": dict(CFG)}),
        ):
            p.start()
            self.addCleanup(p.stop)
        for name in CLEAR:
            os.environ.pop(name, None)

    def put(self, *parts, text="x"):
        path = self.tmp.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def gdrive(self, account):
        return Path("home/Library/CloudStorage") / f"GoogleDrive-{account}" / up.EVIDENCE_REL

    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        try:
            with patch.object(sys, "argv", ["x", *argv]), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                return up.main()
        finally:
            self.out, self.err = out.getvalue(), err.getvalue()


class Settings(Base):
    def test_supabase_missing_names_only_the_missing_one(self):
        os.environ["JARVIS_SUPABASE_URL"] = SB["JARVIS_SUPABASE_URL"]
        with self.assertRaises(SystemExit) as cm:
            up.sb_client()
        self.assertIn("JARVIS_SUPABASE_SERVICE_ROLE_KEY", str(cm.exception))
        self.assertNotIn("JARVIS_SUPABASE_URL", str(cm.exception))
        self.assertNotIn(SB["JARVIS_SUPABASE_URL"], str(cm.exception))

    def test_setting_survives_broken_env_file(self):
        os.environ[up.ROOT_FOLDER_ENV] = " env-root "
        with patch.object(up, "personal_value", side_effect=ValueError("No closing quotation")):
            self.assertEqual(up.setting(up.ROOT_FOLDER_ENV), "env-root")

    def test_root_folder_from_yaml_or_setting(self):
        self.assertEqual(up.drive_config(), CFG)
        os.environ[up.ROOT_FOLDER_ENV] = "yaml-root"
        self.assertEqual(up.drive_config(), CFG)
        os.environ[up.ROOT_FOLDER_ENV] = "env-root"
        cfg = up.drive_config()
        self.assertEqual((cfg["root_folder_id"], cfg["token_name"]), ("env-root", "token_x.json"))
        self.assertTrue(cfg["root_url"].endswith("/env-root"))
        self.assertIsNone(cfg["root_folder_name"])
        self.assertIsNone(cfg["login_hint"])

    def test_missing_token_message_has_name_but_not_path(self):
        os.environ[up.TOKEN_DIR_ENV] = str(self.tmp / "other")
        self.assertEqual(up.token_dir(), self.tmp / "other")
        with self.assertRaises(SystemExit) as cm:
            up.drive_service("token_x.json")
        self.assertIn("token_x.json", str(cm.exception))
        self.assertNotIn(str(self.tmp), str(cm.exception))

    def test_source_is_plain_and_headless(self):
        """メール・ホームの直書きと、ブラウザの部品が無いこと。"""
        src = Path(up.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(src, r"[\w.-]+@[\w-]+\.\w+|/Users/\w")
        names = set()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add((node.module or "").split(".")[0])
        self.assertFalse(names & {"selenium", "playwright", "webbrowser"})


class SourceDir(Base):
    def test_setting_wins(self):
        self.put(self.gdrive("a"), "d1", "a.pdf")
        want = self.put("evidence", "d1", "b.pdf").parent
        os.environ[up.EVIDENCE_ROOT_ENV] = str(self.tmp / "evidence")
        self.assertEqual(up.source_dir("d1"), want)

    def test_account_drive_then_all_drives(self):
        a = self.put(self.gdrive("a"), "d1", "a.pdf").parent
        b = self.put(self.gdrive("b"), "d1", "b.pdf").parent
        self.assertEqual(up.source_dir("d1"), a)
        os.environ[up.GDRIVE_ACCOUNT_ENV] = "b"
        self.assertEqual(up.source_dir("d1"), b)

    def test_empty_evidence_falls_back_to_local(self):
        (self.tmp / self.gdrive("a") / "d1").mkdir(parents=True)
        want = self.put("attach", "d1", "c.pdf").parent
        self.assertEqual(up.source_dir("d1"), want)

    def test_none(self):
        with self.assertRaises(SystemExit) as cm:
            up.source_dir("d1")
        self.assertIn(up.EVIDENCE_ROOT_ENV, str(cm.exception))
        self.assertNotIn(str(self.tmp), str(cm.exception))


class Check(Base):
    def run_check(self):
        with patch.object(up, "sb_client", side_effect=AssertionError("DB へつないだ")), \
                patch.object(up, "build", side_effect=AssertionError("Drive へつないだ")):
            return self.main("--check")

    def test_all_missing(self):
        with patch.object(up, "load_pipeline", dict):
            self.assertEqual(self.run_check(), 1)
        for word in ("NG Supabase", "NG 上げ先の親フォルダ", f"NG token: {up.DEFAULT_TOKEN}", "NG 資料の置き場"):
            self.assertIn(word, self.out)

    def test_ok_and_values_are_not_printed(self):
        os.environ.update(SB, **{up.ROOT_FOLDER_ENV: "env-root", up.GDRIVE_ACCOUNT_ENV: "acct-value"})
        self.put("manual", "token_x.json", text=json.dumps(TOKEN))
        self.put(self.gdrive("acct-value"), "d1", "a.pdf")
        self.assertEqual(self.run_check(), 0)
        for value in (*SB.values(), *TOKEN.values(), "env-root", "acct-value", str(self.tmp)):
            self.assertNotIn(value, self.out + self.err)

    def test_local_only_is_ok_and_broken_token_is_not(self):
        os.environ.update(SB)
        self.put("attach", "d1", "a.pdf")
        self.put("manual", "token_x.json", text=json.dumps(TOKEN))
        self.assertEqual(self.run_check(), 0)
        self.assertIn("-- 問合せ証憑", self.out)
        self.put("manual", "token_x.json", text=json.dumps({**TOKEN, "refresh_token": ""}))
        self.assertEqual(self.run_check(), 1)
        self.assertIn("refresh_token が無い", self.out)
        self.put("manual", "token_x.json", text="{")
        self.assertEqual(self.run_check(), 1)
        self.assertIn("を読めない", self.out)


class Upload(Base):
    def setUp(self):
        super().setUp()
        for name in ("a.pdf", "b.png", ".DS_Store"):
            self.put("attach", "d1", name)

    def upload(self, drive, dry_run=False):
        with patch.object(up, "drive_service", lambda *_: drive):
            return up.upload_folder(deal=DEAL, dry_run=dry_run)

    def test_dry_run_writes_nothing(self):
        drive = FakeDrive([{"id": "f3", "name": "3_別の物件"}])
        r = self.upload(drive, dry_run=True)
        self.assertEqual((r["folder_id"], r["folder_name"]), (None, "4_架空町戸建_500万(架空県架空市)"))
        self.assertEqual(r["files"], ["a.pdf", "b.png"])
        self.assertEqual(drive.created, [])
        self.assertFalse(up.STATE_PATH.exists())

    def test_new_folder_and_state(self):
        drive = FakeDrive()
        r = self.upload(drive)
        self.assertEqual([b["parents"] for b in drive.created], [["yaml-root"], ["new-id"], ["new-id"]])
        self.assertEqual((r["uploaded"], r["skipped"]), (["a.pdf", "b.png"], []))
        state = json.loads(up.STATE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(state["deals"]["d1"]["folder_id"], "new-id")
        self.assertEqual({k: state[k] for k in CFG}, CFG)

    def test_existing_folder_and_same_name_is_skipped(self):
        drive = FakeDrive([{"id": "f2", "name": "2_架空町戸建"}], ["a.pdf"])
        r = self.upload(drive)
        self.assertEqual((r["folder_id"], r["uploaded"], r["skipped"]), ("f2", ["b.png"], ["a.pdf"]))
        self.assertEqual(drive.created, [{"name": "b.png", "parents": ["f2"]}])

    def test_recorded_folder_wins(self):
        up.save_state({"deals": {"d1": {"folder_id": "f9", "folder_name": "9_記録"}}})
        r = self.upload(FakeDrive([{"id": "f2", "name": "2_架空町戸建"}]), dry_run=True)
        self.assertEqual(r["folder_id"], "f9")


class Main(Base):
    def run_main(self, *argv, result):
        sb = MagicMock()
        sb.table().select().eq().single().execute.return_value.data = DEAL
        with patch.object(up, "sb_client", lambda: sb), \
                patch.object(up, "upload_folder", return_value=dict(result)) as self.upload, \
                patch.object(up, "update_deal_overrides") as self.update:
            return self.main(*argv)

    def test_deal_id_is_required(self):
        with self.assertRaises(SystemExit) as cm:
            self.main()
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("--deal-id", self.err)

    def test_default_is_dry_run_even_with_update_deal(self):
        code = self.run_main("--deal-id", "d1", "--update-deal", result={"ok": True, "dry_run": True, "files": ["a"]})
        self.assertEqual(code, 0)
        self.assertTrue(self.upload.call_args.kwargs["dry_run"])
        self.update.assert_not_called()
        self.assertIn("--apply で実行", self.out)
        self.assertIn("新規に作る", self.out)

    def test_dry_run_tells_existing_folder(self):
        self.run_main("--deal-id", "d1", result={"ok": True, "dry_run": True, "folder_id": "f2", "files": []})
        self.assertIn("既存のフォルダ", self.out)

    def test_apply_and_update_deal(self):
        code = self.run_main("--deal-id", "d1", "--apply", "--update-deal", "--json",
                             result={"ok": True, "url": "u", "folder_name": "n"})
        self.assertEqual(code, 0)
        self.assertFalse(self.upload.call_args.kwargs["dry_run"])
        self.update.assert_called_once_with("d1", "u", "n")
        self.assertTrue(json.loads(self.out)["deal_updated"])


if __name__ == "__main__":
    unittest.main()
