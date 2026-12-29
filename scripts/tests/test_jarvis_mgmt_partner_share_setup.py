"""python3 -m unittest scripts/tests/test_jarvis_mgmt_partner_share_setup.py
仲介パートナー共有フォルダの設定の読み方・--check・dry-run・共有の動き（アイテム570）。
ネット・Drive・本物の token は使わない（Drive は偽物）。フォルダ名・ID・値はすべて架空。
"""
import ast
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jarvis_mgmt_partner_share_setup as sh  # noqa: E402

REPO = Path(sh.__file__).resolve().parents[1]
EXAMPLE = REPO / "config" / "kurashift_mgmt_share_setup.example.yaml"
ACCOUNT = "admin.example.invalid"  # 本物の形のメールは書かない
SETUP = {
    "root_folder_name": "架空の親",
    "folders": [
        {"path": "00_共通", "key": "common", "share": True, "url_env": "MGMT_SHARE_URL_COMMON", "readme": "共通の資料"},
        {"path": "10_架空", "key": "area", "share": True, "url_env": "MGMT_SHARE_URL_KITA"},
        {"path": "10_架空/物件'X", "key": "prop", "share": True},
        {"path": "90_メモ", "key": "ops", "share": False},
    ],
}


class HttpError(Exception):
    def __init__(self, status):
        super().__init__("https://drive.example.invalid/secret-id")
        self.resp = SimpleNamespace(status=status)


class FakeDrive:
    """tree は {(親ID, 名前): [ID, ...]}。書き込みは created・shared に残す。"""

    def __init__(self, tree=None, email=ACCOUNT, fail=()):
        self.tree, self.email, self.fail = dict(tree or {}), email, set(fail)
        self.created, self.shared, self.queries = [], [], []

    def _run(self, value):
        return SimpleNamespace(execute=lambda: value)

    def about(self):
        return SimpleNamespace(get=lambda **_: self._run({"user": {"emailAddress": self.email}}))

    def files(self):
        return SimpleNamespace(list=self._list, create=self._create)

    def permissions(self):
        return SimpleNamespace(create=self._share)

    def _list(self, q, **_):
        self.queries.append(q)
        m = re.match(r"'([^']+)' in parents and name = '((?:\\.|[^'\\])*)' and ", q)
        name = re.sub(r"\\(.)", r"\1", m.group(2))
        return self._run({"files": [{"id": i} for i in self.tree.get((m.group(1), name), [])]})

    def _create(self, body, **_):
        new = f"new{len(self.created)}"
        self.created.append((body["parents"][0], body["name"]))
        self.tree[(body["parents"][0], body["name"])] = [new]
        return self._run({"id": new})

    def _share(self, fileId, body, **_):
        if fileId in self.fail:
            raise HttpError(403)
        self.shared.append((fileId, body["type"], body["role"]))
        return self._run({"id": "p"})


FULL = {("root", "架空の親"): ["R"], ("R", "00_共通"): ["C"], ("R", "10_架空"): ["A"],
        ("A", "物件'X"): ["X"], ("R", "90_メモ"): ["O"]}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for p in (
            patch.dict(os.environ, {sh.ACCOUNT_ENV: ACCOUNT}),
            # 本物の .env.jarvis_private・token・設定・Drive を読まない
            patch.object(sh, "personal_value", lambda key: os.environ.get(key, "")),
            patch.object(sh.Path, "home", lambda: self.tmp / "home"),
            patch.object(sh, "MANUAL", self.tmp / "manual"),
            patch.object(sh, "SETUP_PATH", self.tmp / "state" / "setup.yaml"),
            patch.object(sh, "RESULT_PATH", self.tmp / "state" / "result.yaml"),
            patch.object(sh, "ENV_PRIVATE", self.tmp / "env"),
        ):
            p.start()
            self.addCleanup(p.stop)
        for name in (sh.SETUP_ENV, sh.TOKEN_DIR_ENV, sh.CREDENTIALS_ENV):
            os.environ.pop(name, None)
        self.put("state/setup.yaml", yaml.safe_dump(SETUP, allow_unicode=True))
        self.drive_dir = self.tmp / "home/Library/CloudStorage" / f"GoogleDrive-{ACCOUNT}" / "マイドライブ"

    def put(self, rel, text):
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def files(self):
        return sorted(str(p.relative_to(self.tmp)) for p in self.tmp.rglob("*"))

    def main(self, *argv, drive=None):
        out, err = io.StringIO(), io.StringIO()
        service = patch.object(sh, "drive_service", lambda: drive) if drive else contextlib.nullcontext()
        try:
            with service, patch.object(sys, "argv", ["x", *argv]), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                return sh.main()
        finally:
            self.out, self.err = out.getvalue(), err.getvalue()


class Setup(Base):
    def broken(self, change):
        data = json.loads(json.dumps(SETUP))
        change(data)
        self.put("state/setup.yaml", yaml.safe_dump(data, allow_unicode=True))
        with self.assertRaises(sh.SetupError) as cm:
            sh.load_setup()
        return str(cm.exception)

    def test_example_is_valid(self):
        os.environ[sh.SETUP_ENV] = str(EXAMPLE)
        setup = sh.load_setup()
        self.assertEqual({f["url_env"] for f in setup["folders"] if f["url_env"]},
                         {"MGMT_SHARE_URL_COMMON", "MGMT_SHARE_URL_KITA", "MGMT_SHARE_URL_MIDORI"})

    def test_missing_file_points_to_example_without_path(self):
        os.environ[sh.SETUP_ENV] = str(self.tmp / "none.yaml")
        self.assertEqual(self.main("--share"), 1)
        self.assertIn("example.yaml", self.err)
        self.assertNotIn(str(self.tmp), self.err)

    def test_private_folder_under_shared_one_is_refused(self):
        self.assertIn("share: false", self.broken(lambda d: d["folders"][2].update(share=False)))

    def test_other_mistakes_are_refused(self):
        for change in (
            lambda d: d.update(root_folder_name=""),
            lambda d: d.update(folders=[]),
            lambda d: d["folders"][0].update(share="false"),
            lambda d: d["folders"][0].update(path="../外"),
            lambda d: d["folders"][0].update(path="/絶対"),
            lambda d: d["folders"][1].update(key="common"),
            lambda d: d["folders"].pop(1),
            lambda d: d["folders"][0].update(url_env="OTHER_SECRET"),
            lambda d: d["folders"][3].update(url_env="MGMT_SHARE_URL_OPS"),
        ):
            self.broken(change)


class EnsureDirs(Base):
    def test_creates_once_and_keeps_existing_readme(self):
        self.drive_dir.mkdir(parents=True)
        self.assertEqual(self.main("--ensure-dirs"), 0)
        self.assertEqual(len(json.loads(self.out)["created"]), 4)
        readme = self.drive_dir / "架空の親/00_共通/README.txt"
        self.assertEqual(readme.read_text(encoding="utf-8"), "共通の資料\n")
        readme.write_text("手で直した", encoding="utf-8")
        self.assertEqual(self.main(), 0)
        self.assertEqual(json.loads(self.out)["created"], [])
        self.assertEqual(readme.read_text(encoding="utf-8"), "手で直した")

    def test_does_not_make_a_fake_drive(self):
        self.assertEqual(self.main("--ensure-dirs"), 1)
        self.assertFalse(self.drive_dir.exists())

    def test_new_folder_and_apply_waits_for_sync(self):
        self.drive_dir.mkdir(parents=True)
        drive = FakeDrive(FULL)
        self.assertEqual(self.main("--ensure-dirs", "--share", "--apply", drive=drive), 1)
        self.assertEqual((drive.created, drive.shared), ([], []))


class Share(Base):
    def test_dry_run_only_reads(self):
        before = self.files()
        drive = FakeDrive({("root", "架空の親"): ["R"], ("R", "00_共通"): ["C"]})
        self.assertEqual(self.main("--share", drive=drive), 0)
        rows = {r["key"]: r for r in json.loads(self.out)["folders"]}
        self.assertEqual((rows["common"]["folder"], rows["common"]["share"]), ("ある", "予定"))
        self.assertEqual((rows["prop"]["folder"], rows["ops"]["share"]), ("作る", "しない"))
        self.assertEqual((drive.created, drive.shared, self.files()), ([], [], before))

    def test_apply_shares_only_marked_folders(self):
        self.put("env", "A=1\n")
        drive = FakeDrive(FULL)
        self.assertEqual(self.main("--share", "--apply", drive=drive), 0)
        self.assertEqual(drive.created, [])
        self.assertEqual(drive.shared, [(i, "anyone", "reader") for i in ("C", "A", "X")])
        result = yaml.safe_load(sh.RESULT_PATH.read_text(encoding="utf-8"))
        self.assertEqual(result["folder_ids"], {"common": "C", "area": "A", "prop": "X", "ops": "O"})
        self.assertEqual(set(result["urls"]), {"common", "area", "prop"})
        self.assertEqual(json.loads(self.out)["env_updated"], ["MGMT_SHARE_URL_COMMON", "MGMT_SHARE_URL_KITA"])

    def test_apply_creates_missing_tree_under_its_parent(self):
        drive = FakeDrive()
        self.assertEqual(self.main("--share", "--apply", drive=drive), 0)
        self.assertEqual(drive.created, [("root", "架空の親"), ("new0", "00_共通"), ("new0", "10_架空"),
                                         ("new2", "物件'X"), ("new0", "90_メモ")])
        self.assertNotIn("new0", [s[0] for s in drive.shared])
        self.assertFalse(sh.ENV_PRIVATE.exists())
        self.assertIn("書き換えていません", self.err)

    def test_failed_share_is_reported_and_not_recorded(self):
        self.put("env", "MGMT_SHARE_URL_COMMON=old\n")
        self.assertEqual(self.main("--share", "--apply", drive=FakeDrive(FULL, fail=["C"])), 1)
        rows = {r["key"]: r["share"] for r in json.loads(self.out)["folders"]}
        self.assertEqual((rows["common"], rows["area"]), ("失敗（HttpError 403）", "済み"))
        self.assertIn("MGMT_SHARE_URL_COMMON=old\n", sh.ENV_PRIVATE.read_text(encoding="utf-8"))
        self.assertNotIn("secret-id", self.out + self.err)

    def test_wrong_account_or_duplicate_name_stops_before_writing(self):
        for drive in (FakeDrive(FULL, email="other.example.invalid"),
                      FakeDrive({**FULL, ("root", "架空の親"): ["R", "R2"]})):
            self.assertEqual(self.main("--share", "--apply", drive=drive), 1)
            self.assertEqual((drive.created, drive.shared), ([], []))
            self.assertNotIn(ACCOUNT, self.out + self.err)

    def test_unexpected_error_hides_its_text(self):
        with patch.object(sh, "drive_service", side_effect=HttpError(500)):
            self.assertEqual(self.main("--share"), 1)
        self.assertIn("HttpError 500", self.err)
        self.assertNotIn("secret-id", self.err)

    def test_apply_needs_share(self):
        with self.assertRaises(SystemExit) as cm:
            self.main("--apply")
        self.assertEqual(cm.exception.code, 2)


class EnvFile(Base):
    def test_only_url_lines_change_and_mode_is_kept(self):
        path = self.put("env", "KEEP='a b' # x\n# MGMT_SHARE_URL_COMMON=\nexport MGMT_SHARE_URL_KITA=old\nMGMT_SHARE_URL_COMMON=dup\nZ=9")
        path.chmod(0o600)
        names = sh.patch_env_urls({"MGMT_SHARE_URL_COMMON": "u1", "MGMT_SHARE_URL_KITA": "u2", "MGMT_SHARE_URL_NEW": "u3"})
        self.assertEqual(path.read_text(encoding="utf-8"),
                         "KEEP='a b' # x\nMGMT_SHARE_URL_COMMON=u1\nexport MGMT_SHARE_URL_KITA=u2\nZ=9\nMGMT_SHARE_URL_NEW=u3\n")
        self.assertEqual(len(names), 3)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_link_stays_a_link(self):
        real = self.put("real_env", "A=1\n")
        sh.ENV_PRIVATE.symlink_to(real)
        sh.patch_env_urls({"MGMT_SHARE_URL_COMMON": "u1"})
        self.assertTrue(sh.ENV_PRIVATE.is_symlink())
        self.assertIn("MGMT_SHARE_URL_COMMON=u1", real.read_text(encoding="utf-8"))


class CheckAndAuth(Base):
    def token(self, **over):
        self.put(f"manual/{sh.TOKEN_NAME}", json.dumps({"refresh_token": "dummy-refresh", "scopes": sh.SCOPES, **over}))

    def test_check_ok_shows_no_values(self):
        self.token()
        before = self.files()
        with patch.object(sh, "drive_service", side_effect=AssertionError("通信しない")):
            self.assertEqual(self.main("--check"), 0)
        self.assertEqual(self.files(), before)
        for secret in (ACCOUNT, "dummy-refresh", str(self.tmp), "架空"):
            self.assertNotIn(secret, self.out)

    def test_check_finds_missing_settings(self):
        self.assertEqual(self.main("--check"), 1)
        self.token(scopes=["other"])
        self.assertEqual(self.main("--check"), 1)
        self.token()
        os.environ.pop(sh.ACCOUNT_ENV)
        self.assertEqual(self.main("--check"), 1)
        self.assertIn(sh.ACCOUNT_ENV, self.out)

    def test_missing_token_stops_without_opening_a_browser(self):
        with patch.object(sh, "authorize", side_effect=AssertionError("認可を始めない")):
            self.assertEqual(self.main("--share"), 1)
        self.assertRegex(self.err, "--auth-console|ModuleNotFoundError")

    def test_auth_flags_only_authorize(self):
        for flag, opens in (("--auth-console", False), ("--force-auth", True)):
            with patch.object(sh, "authorize") as auth, patch.object(sh, "ensure_dirs") as dirs:
                self.assertEqual(self.main(flag), 0)
            auth.assert_called_once_with(open_browser=opens)
            dirs.assert_not_called()

    def test_source_has_no_personal_values_or_browser(self):
        src = Path(sh.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(src, r"[\w.-]+@[\w-]+\.\w+|/Users/\w")
        names = set()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add((node.module or "").split(".")[0])
        self.assertFalse(names & {"selenium", "playwright", "webbrowser"})


if __name__ == "__main__":
    unittest.main()
