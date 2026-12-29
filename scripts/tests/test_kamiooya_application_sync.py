"""python3 -m unittest scripts/tests/test_kamiooya_application_sync.py
申込シートの取り込みの設定・読み取り・判定・--check（アイテム570）。自動承認の判定は test_kamiooya_application_auto_approve.py。
通信・Google のライブラリ・本物の .env は使わない。値はすべて架空。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import kamiooya_application_auto_approve as aa  # noqa: E402
import kamiooya_application_runner as runner  # noqa: E402
import kamiooya_application_sync as sync  # noqa: E402
import kamiooya_qa_release as rel  # noqa: E402
import kamiooya_registration_daily as rd  # noqa: E402

SHEET_ID = "dummy-sheet-id"
SECRET = "dummy-gateway-secret-" + "x" * 20
CONF = {"paid": ["支払い済み"], "unpaid": ["滞納"], "withdrawn": ["退会"]}
HEAD = ["登録日時", "会員番号", "氏名", "メールアドレス", "ステータス"]
NAME = "見本 太郎"


def mail(n):
    return f"member{n}@example.test"


def rows(n, status="支払い済み"):
    return [HEAD] + [["2026/12/09 13:07:00", f"A{i:03d}", NAME, mail(i), status] for i in range(n)]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.env_file = self.dir / "private.env"
        self.write_env(KAMIOOYA_APPLICATION_SHEET_ID=SHEET_ID, SUPABASE_ACCESS_TOKEN="dummy-access",
                       RAIMO_AUTH_GATEWAY_SECRET=SECRET)
        for p in (
            mock.patch.dict(os.environ, {"HOME": str(self.dir), "JARVIS_PRIVATE_ENV_FILE": str(self.env_file)}, clear=True),
            mock.patch.object(rel, "ENV_FILE", self.dir / "missing.env"),
            mock.patch("urllib.request.urlopen", side_effect=AssertionError("通信してはいけない")),
        ):
            p.start()
            self.addCleanup(p.stop)

    def write_env(self, **values):
        self.env_file.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")

    def run_main(self, *argv):
        """(終了コードか SystemExit の文, 画面の出力)"""
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["sync", *argv]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            try:
                code = sync.main()
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()


class ParseTests(unittest.TestCase):
    def test_normalizes_member_no_email_and_status(self):
        self.assertEqual(sync.normalize_member_no(" ００１２-3 "), "123")
        self.assertEqual(sync.normalize_member_no("Ａ-０1"), "a01")
        self.assertEqual(sync.application_key("0012", " MEMBER1@EXAMPLE.TEST "), sync.application_key("12", mail(1)))
        self.assertEqual(sync.classify(" 支払い 済み　", CONF), "paid")
        self.assertEqual(sync.classify("滞納", CONF), "unpaid")
        self.assertEqual(sync.classify("退会", CONF), "withdrawn")
        self.assertEqual(sync.classify("", CONF), "unknown")
        self.assertEqual(sync.classify("保留", CONF), "unknown")

    def test_applied_on(self):
        self.assertEqual(sync.applied_on("2026/1/9 3:07:00"), "2026-01-09")
        self.assertEqual(sync.applied_on("２０２６年12月9日"), "2026-12-09")
        self.assertIsNone(sync.applied_on("昨日"))
        self.assertIsNone(sync.applied_on(None))

    def test_entries_keep_last_row_and_count_skipped(self):
        data = [["案内の行"], HEAD,
                ["2026/12/01", "001", NAME, mail(1), ""],
                ["2026/12/02", "1", NAME, mail(1), "支払い済み"],  # 同じ人の新しい申込
                ["2026/12/03", "", NAME, mail(2), "支払い済み"],  # 番号なし
                ["2026/12/03", "3", NAME, "メールなし", ""],
                [], ["", "", ""],
                ["2026/12/04", "4", NAME, mail(4)]]  # ステータス列まで値が無い短い行
        r = sync.entries_from_rows(data, CONF)
        self.assertEqual(r["skipped"], 2)
        self.assertEqual([(e["state"], e["applied_on"]) for e in r["entries"]],
                         [("paid", "2026-12-02"), ("unknown", "2026-12-04")])
        self.assertNotIn(NAME, json.dumps(r, ensure_ascii=False))
        self.assertNotIn("example.test", json.dumps(r))

    def test_changed_sheet_shape_stops(self):
        for data in ([], [["番号", "メール"]], [["会員番号", "氏名", "ステータス"]]):
            with self.assertRaises(SystemExit):
                sync.entries_from_rows(data, CONF)

    def test_drop_guard(self):
        for prev, now, want in ((9, 0, False), (10, 8, False), (10, 7, True), (100, 79, True), (0, 5, False)):
            self.assertEqual(sync.dropped_too_much(prev, now), want, (prev, now))

    def test_sql_escapes_label_and_rejects_bad_key(self):
        e = {"key_hash": "a" * 64, "state": "unknown", "status_label": "x'); drop", "applied_on": None}
        self.assertIn("'x''); drop'", sync.sync_sql([e]))
        with self.assertRaises(AssertionError):
            sync.sync_sql([{**e, "key_hash": "x' or 1=1"}])


class SettingTests(Base):
    def test_environment_wins_over_env_file(self):
        os.environ["KAMIOOYA_APPLICATION_SHEET_ID"] = "from-environment"
        sync.load_private_env(rel)
        self.assertEqual(sync.env("KAMIOOYA_APPLICATION_SHEET_ID"), "from-environment")
        self.assertEqual(sync.env("RAIMO_AUTH_GATEWAY_SECRET"), SECRET)

    def test_default_env_file_and_missing_message_hides_path(self):
        del os.environ["JARVIS_PRIVATE_ENV_FILE"]
        with self.assertRaises(SystemExit) as cm:
            sync.load_private_env(rel)
        self.assertNotIn(str(self.dir), str(cm.exception))
        rel.ENV_FILE = self.env_file
        sync.load_private_env(rel)
        self.assertEqual(sync.env("KAMIOOYA_APPLICATION_SHEET_ID"), SHEET_ID)

    def test_status_config_override(self):
        self.assertEqual(sync.load_status_config()["paid"], ["支払い済み"])
        p = self.dir / "status.json"
        p.write_text(json.dumps({"paid": ["OK"]}), encoding="utf-8")
        os.environ["KAMIOOYA_APPLICATION_STATUS_CONFIG"] = str(p)
        self.assertEqual(sync.load_status_config(), {"paid": ["OK"], "unpaid": [], "withdrawn": []})


class HttpError(Exception):
    def __init__(self, status):
        super().__init__(f"https://sheets.example.test/{SHEET_ID}")
        self.resp = types.SimpleNamespace(status=status)


class GoogleTests(Base):
    """本物の google_workspace_auth.py を、偽の Google ライブラリで動かす。"""

    def setUp(self):
        super().setUp()
        self.creds_cls, self.flow, self.build = mock.MagicMock(), mock.MagicMock(), mock.MagicMock()

        def module(name, **attrs):
            m = types.ModuleType(name)
            m.__dict__.update(attrs)
            return m

        fakes = {
            "google": module("google"), "google.auth": module("google.auth"),
            "google.auth.transport": module("google.auth.transport"),
            "google.auth.transport.requests": module("google.auth.transport.requests", Request=mock.MagicMock()),
            "google.oauth2": module("google.oauth2"),
            "google.oauth2.credentials": module("google.oauth2.credentials", Credentials=self.creds_cls),
            "google_auth_oauthlib": module("google_auth_oauthlib"),
            "google_auth_oauthlib.flow": module("google_auth_oauthlib.flow", InstalledAppFlow=self.flow),
            "googleapiclient": module("googleapiclient"),
            "googleapiclient.discovery": module("googleapiclient.discovery", build=self.build),
            "googleapiclient.errors": module("googleapiclient.errors", HttpError=HttpError),
        }
        for p in (mock.patch.dict(sys.modules, fakes), mock.patch.object(sys, "path", list(sys.path))):
            p.start()
            self.addCleanup(p.stop)
        sys.modules.pop("google_workspace_auth", None)
        self.gwa = sync.google_auth_module()
        # 認可用の client はある状態（＝止めなければ同意画面へ進む）にして、置き場は一時フォルダに閉じる
        (self.dir / "credentials.json").write_text('{"installed": {}}', encoding="utf-8")
        for name, value in (("CREDENTIALS_PATH", self.dir / "credentials.json"),
                            ("TOKEN_PATH", self.dir / self.gwa.TOKEN_PATH.name),
                            ("MANUAL_ONEDRIVE", self.dir / "none")):
            setattr(self.gwa, name, value)
        self.token = self.gwa.TOKEN_PATH
        self.token.write_text('{"client_id": "dummy", "refresh_token": "dummy"}', encoding="utf-8")
        self.creds = self.creds_cls.from_authorized_user_info.return_value
        self.creds.expired, self.creds.valid = False, True

    def test_valid_token_is_used_without_browser(self):
        self.assertIs(sync.load_google_credentials(), self.creds)
        self.flow.from_client_secrets_file.assert_not_called()

    def test_expired_token_is_refreshed_and_saved(self):
        self.creds.expired = True
        self.creds.to_json.return_value = '{"token": "new"}'
        with contextlib.redirect_stderr(io.StringIO()):
            sync.load_google_credentials()
        self.creds.refresh.assert_called_once()
        self.assertEqual(self.token.read_text(encoding="utf-8"), '{"token": "new"}')

    def test_unusable_token_fails_instead_of_opening_browser(self):
        self.creds.expired = True
        self.creds.refresh.side_effect = RuntimeError("invalid_grant")
        before = self.token.read_text(encoding="utf-8")
        with self.assertRaises(SystemExit) as cm:
            sync.load_google_credentials()
        self.assertIn("認可", str(cm.exception))
        self.flow.from_client_secrets_file.assert_not_called()
        self.assertIs(self.gwa.InstalledAppFlow, self.flow)  # 共通部品は元に戻す
        self.assertEqual(self.token.read_text(encoding="utf-8"), before)

    def test_token_dir_setting(self):
        other = self.dir / "tokens"
        os.environ["KURASHIFT_MAIL_TOKEN_DIR"] = str(other)
        self.assertEqual(sync.google_token_path(self.gwa), other / self.token.name)
        with self.assertRaises(SystemExit) as cm:
            sync.load_google_credentials()
        self.assertNotIn(str(self.dir), str(cm.exception))

    def test_read_sheet_first_tab_and_http_error_hides_id(self):
        os.environ["KAMIOOYA_APPLICATION_SHEET_ID"] = SHEET_ID
        api = self.build.return_value.spreadsheets.return_value
        api.get.return_value.execute.return_value = {"sheets": [{"properties": {"title": "見本's"}}]}
        api.values.return_value.get.return_value.execute.return_value = {"values": [HEAD]}
        self.assertEqual(sync.read_sheet(), [HEAD])
        api.values.return_value.get.assert_called_once_with(spreadsheetId=SHEET_ID, range="'見本''s'!A1:Z")
        api.get.return_value.execute.side_effect = HttpError(403)
        with self.assertRaises(SystemExit) as cm:
            sync.read_sheet()
        self.assertEqual(str(cm.exception), "申込シートを読めません（HTTP 403）")

    def test_read_sheet_requires_id(self):
        with self.assertRaises(SystemExit) as cm:
            sync.read_sheet()
        self.assertIn("KAMIOOYA_APPLICATION_SHEET_ID", str(cm.exception))
        self.build.assert_not_called()

    def test_check_ok_shows_no_values_and_does_not_connect(self):
        code, out = self.run_main("--check")
        self.assertEqual(code, 0, out)
        for hidden in (SHEET_ID, SECRET, "dummy-access", str(self.dir)):
            self.assertNotIn(hidden, out)
        self.build.assert_not_called()
        self.creds_cls.from_authorized_user_info.assert_not_called()

    def test_check_reports_each_shortage(self):
        self.write_env(RAIMO_AUTH_GATEWAY_SECRET="short", KAMIOOYA_APPLICATION_AUTO_APPROVE="maybe")
        self.token.write_text("{}", encoding="utf-8")
        code, out = self.run_main("--check")
        self.assertEqual(code, 1)
        ng = [line.split(":")[0] for line in out.splitlines() if line.startswith("NG")]
        self.assertEqual(ng, ["NG KAMIOOYA_APPLICATION_SHEET_ID", "NG SUPABASE_ACCESS_TOKEN",
                              "NG RAIMO_AUTH_GATEWAY_SECRET", "NG 自動承認のモード", "NG " + self.token.name])
        self.env_file.unlink()
        self.assertIn("NG 秘密の .env", self.run_main("--check")[1])

    def test_check_refuses_other_options(self):
        self.assertEqual(self.run_main("--check", "--dry-run")[0], 2)


class MainTests(Base):
    def setUp(self):
        super().setUp()
        self.sql = []
        self.prev = 0
        self.approve = mock.Mock(return_value="自動承認（試し・承認もメールもしない）: 承認待ち 0 人")
        self.record = mock.Mock(return_value="登録人数の記録: 全体 0")
        for p in (mock.patch.object(rel, "mgmt_query", self.query), mock.patch.object(aa, "run", self.approve),
                  mock.patch.object(rd, "record", self.record)):
            p.start()
            self.addCleanup(p.stop)

    def query(self, sql):
        self.sql.append(sql)
        if sql.startswith("select row_count"):
            return [{"row_count": self.prev}]
        if sql.startswith("select stage"):
            return [{"stage": "all"}]
        return [{"added": 1, "kept": 2, "removed": 0, "newly_paid": 1}]

    def sheet(self, data):
        return mock.patch.object(sync, "read_sheet", return_value=data)

    def test_dry_run_only_reads_even_when_mode_is_on(self):
        os.environ["KAMIOOYA_APPLICATION_AUTO_APPROVE"] = "on"
        with self.sheet(rows(3)):
            code, out = self.run_main("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("申込シート: 3 件", out)
        self.assertTrue(all(q.startswith("select ") for q in self.sql), self.sql)
        self.assertEqual(self.approve.call_args.args[0], "dry-run")
        self.assertIsNone(self.approve.call_args.args[4])  # DB の口を渡さない
        self.record.assert_not_called()

    def test_real_run_output_is_what_the_runner_reads(self):
        with self.sheet(rows(3)):
            code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"(?m)^申込シート: [0-9]+ 件")
        self.assertIn("反映しました", out)
        self.assertRegex(out, r"(?m)^自動承認")
        self.assertRegex(out, r"(?m)^登録人数の記録")
        self.assertFalse(runner.auto_failed(out))
        self.assertNotIn(NAME, out)
        self.assertNotIn("example.test", out)

    def test_follow_up_failures_do_not_fail_the_import(self):
        self.approve.side_effect = RuntimeError("Raimo GET admin: HTTP 500")
        self.record.side_effect = RuntimeError("HTTP 500")
        with self.sheet(rows(3)):
            code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertTrue(runner.auto_failed(out))
        self.assertIn("登録人数の記録 失敗", out)

    def test_large_drop_writes_nothing_unless_allowed(self):
        self.prev = 10
        with self.sheet(rows(7)):
            code, out = self.run_main()
            self.assertIn("反映しません", str(code))
            self.assertEqual(len(self.sql), 1)
            self.approve.assert_not_called()
            self.assertEqual(self.run_main("--allow-drop")[0], 0)
        self.assertTrue(any("insert into public.qa_application_entries" in q for q in self.sql))

    def test_changed_sheet_writes_nothing(self):
        with self.sheet([["別の表"]]):
            code, _ = self.run_main()
        self.assertIn("見出し", str(code))
        self.assertEqual(self.sql, [])

    def test_bad_mode_stops_before_writing(self):
        os.environ["KAMIOOYA_APPLICATION_AUTO_APPROVE"] = "maybe"
        with self.sheet(rows(3)):
            code, _ = self.run_main()
        self.assertIn("モード", str(code))
        self.assertEqual(self.sql, [])


if __name__ == "__main__":
    unittest.main()
