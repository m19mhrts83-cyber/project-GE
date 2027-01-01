"""scripts/jarvis_kurashift_loan_tracker_sync.py のテスト。

Supabase・Google Drive には繋がない（sb_client と load_drive_service は偽物か呼ばれないことを確かめる）。
loans.json は一時フォルダに作る架空のものだけ。ブラウザ・画面・ログイン・launchd も使わない。
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_kurashift_loan_tracker_sync as s  # noqa: E402

_ENV_KEYS = (
    "LOAN_TRACKER_JSON_PATH",
    "JARVIS_ONEDRIVE_ROOT",
    "LOAN_TRACKER_DRIVE_TOKEN_PATH",
    "LOAN_TRACKER_DRIVE_TOKEN_NAMES",
    "LOAN_TRACKER_DRIVE_TOKEN_DIR",
    "LOAN_TRACKER_APP_URL",
    "LOAN_TRACKER_GOOGLE_ACCOUNT",
    "LOAN_TRACKER_SHEET_ID",
    "LOAN_TRACKER_DRIVE_FOLDER_ID",
    "JARVIS_SUPABASE_URL",
    "JARVIS_SUPABASE_SERVICE_ROLE_KEY",
)

_SAMPLE = {
    "loans": [
        {
            "id": "L1",
            "name": "テスト借入A",
            "bank": "例示銀行",
            "tags": ["#不動産"],
            "balance": "1000",
            "principal": 2000,
            "rate": "1.5",
        },
        {"loanId": "L2", "title": "テスト借入B", "major": "プライベート", "remaining": None},
        "壊れた行",
    ]
}


def _fail(*_a, **_k):
    raise AssertionError("呼んではいけない（通信・書込）")


class _CleanEnv(unittest.TestCase):
    """実機の環境変数に左右されないよう、関係する変数を空にし、ホームも一時フォルダにする。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        patcher = mock.patch.dict(os.environ, {k: "" for k in _ENV_KEYS})
        patcher.start()
        self.addCleanup(patcher.stop)
        home = mock.patch.object(s.Path, "home", return_value=self.root / "home")
        home.start()
        self.addCleanup(home.stop)
        for name in ("sb_client", "load_drive_service", "download_file"):
            p = mock.patch.object(s, name, side_effect=_fail)
            p.start()
            self.addCleanup(p.stop)

    def write_json(self, rel: str, payload) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return p

    def run_main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = s.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class NormalizeTests(unittest.TestCase):
    def test_dict_with_loans_key(self) -> None:
        rows = s.normalize_loans(_SAMPLE)
        self.assertEqual([r["id"] for r in rows], ["L1", "L2"])
        a, b = rows
        self.assertEqual(a["lender"], "例示銀行")
        self.assertEqual(a["category_major"], "不動産")
        self.assertEqual(a["balance_jpy"], 1000.0)
        self.assertEqual(a["principal_jpy"], 2000.0)
        self.assertEqual(a["rate_pct"], 1.5)
        self.assertEqual(b["name"], "テスト借入B")
        self.assertEqual(b["category_major"], "プライベート")
        self.assertIsNone(b["balance_jpy"])

    def test_list_and_single_and_other(self) -> None:
        self.assertEqual(len(s.normalize_loans([{"name": "x"}, {"name": "y"}])), 2)
        self.assertEqual(s.normalize_loans({"name": "単独"})[0]["id"], "row-0")
        self.assertEqual(s.normalize_loans("文字"), [])


class ConfigTests(unittest.TestCase):
    def test_default_json_path_uses_onedrive_root(self) -> None:
        p = s.default_json_path({"JARVIS_ONEDRIVE_ROOT": "/tmp/od"})
        self.assertEqual(p, Path("/tmp/od/240_融資/loan_tracker_export/loans.json"))

    def test_default_json_path_uses_given_home(self) -> None:
        p = s.default_json_path({}, home=Path("/tmp/h"))
        self.assertEqual(
            p, Path("/tmp/h/Library/CloudStorage/OneDrive-個人用/240_融資/loan_tracker_export/loans.json")
        )

    def test_resolve_json_path_env_wins_and_missing_default_is_none(self) -> None:
        self.assertEqual(s.resolve_json_path({"LOAN_TRACKER_JSON_PATH": "/x/a.json"}), "/x/a.json")
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(s.resolve_json_path({}, home=Path(d)))

    def test_token_paths_from_env_only(self) -> None:
        self.assertEqual(s.token_paths({}), [])
        got = s.token_paths(
            {
                "LOAN_TRACKER_DRIVE_TOKEN_PATH": "/t/a.json, /t/a.json",
                "LOAN_TRACKER_DRIVE_TOKEN_DIR": "/d",
                "LOAN_TRACKER_DRIVE_TOKEN_NAMES": "b.json,c.json",
            }
        )
        self.assertEqual(got, [Path("/t/a.json"), Path("/d/b.json"), Path("/d/c.json")])

    def test_token_names_default_dir_is_repo_manual(self) -> None:
        got = s.token_paths({"LOAN_TRACKER_DRIVE_TOKEN_NAMES": "x.json"})
        self.assertEqual(got, [s.MANUAL / "x.json"])

    def test_labels(self) -> None:
        self.assertIsNone(s.app_url({}))
        self.assertEqual(s.app_url({"LOAN_TRACKER_APP_URL": "https://example.com/"}), "https://example.com/")
        self.assertEqual(s.account_label({"LOAN_TRACKER_GOOGLE_ACCOUNT": "仮の呼び名"}), "仮の呼び名")
        self.assertTrue(s.account_label({}))

    def test_redact_hides_secret_values(self) -> None:
        env = {"JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy-secret-123456"}
        self.assertEqual(
            s.redact("err dummy-secret-123456 end", env), "err <JARVIS_SUPABASE_SERVICE_ROLE_KEY> end"
        )
        self.assertEqual(s.redact("ok", {}), "ok")

    def test_no_home_absolute_path_in_source(self) -> None:
        src = (REPO / "scripts" / "jarvis_kurashift_loan_tracker_sync.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)


class MainTests(_CleanEnv):
    def test_dry_run_reads_json_without_keys_or_network(self) -> None:
        p = self.write_json("export/loans.json", _SAMPLE)
        os.environ["LOAN_TRACKER_JSON_PATH"] = str(p)
        code, out, _ = self.run_main("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("normalized loans=2", out)
        self.assertIn("dry-run", out)
        self.assertIn('"loan_count": 2', out)

    def test_no_args_is_dry_run(self) -> None:
        p = self.write_json("export/loans.json", _SAMPLE)
        os.environ["LOAN_TRACKER_JSON_PATH"] = str(p)
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("dry-run", out)

    def test_default_json_under_onedrive_root(self) -> None:
        self.write_json("od/240_融資/loan_tracker_export/loans.json", [{"name": "x"}])
        os.environ["JARVIS_ONEDRIVE_ROOT"] = str(self.root / "od")
        code, out, _ = self.run_main("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("normalized loans=1", out)
        self.assertNotIn("LOAN_TRACKER_JSON_PATH", {k for k, v in os.environ.items() if v})

    def test_nothing_found_returns_2_without_drive(self) -> None:
        code, out, err = self.run_main("--dry-run")
        self.assertEqual(code, 2)
        self.assertIn('"ok": false', out)
        self.assertIn("LOAN_TRACKER_DRIVE_TOKEN", err)

    def test_missing_json_path_returns_2_not_crash(self) -> None:
        os.environ["LOAN_TRACKER_JSON_PATH"] = str(self.root / "無い.json")
        code, _, err = self.run_main("--dry-run")
        self.assertEqual(code, 2)
        self.assertIn("取得失敗", err)

    def test_broken_json_returns_2(self) -> None:
        p = self.root / "broken.json"
        p.write_text("{壊れ", encoding="utf-8")
        os.environ["LOAN_TRACKER_JSON_PATH"] = str(p)
        code, _, err = self.run_main("--dry-run")
        self.assertEqual(code, 2)
        self.assertIn("JSON 読取失敗", err)

    def test_discover_only(self) -> None:
        p = self.write_json("export/loans.json", _SAMPLE)
        os.environ["LOAN_TRACKER_JSON_PATH"] = str(p)
        code, out, _ = self.run_main("--discover")
        self.assertEqual(code, 0)
        self.assertIn("discover 完了", out)
        self.assertNotIn("normalized", out)

    def test_dry_run_and_apply_together_is_error(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            s.main(["--dry-run", "--apply"])

    def test_apply_uses_fake_client(self) -> None:
        p = self.write_json("export/loans.json", _SAMPLE)
        os.environ["LOAN_TRACKER_JSON_PATH"] = str(p)
        fake = mock.MagicMock()
        with mock.patch.object(s, "sb_client", return_value=fake):
            code, out, _ = self.run_main("--apply")
        self.assertEqual(code, 0)
        self.assertIn('"upserted": 2', out)
        fake.table.assert_called_with("kurashift_loan_tracker_loans")
        self.assertEqual(fake.table.return_value.upsert.call_count, 2)

    def test_drive_fallback_with_fake_service(self) -> None:
        tok = self.root / "tok.json"
        tok.write_text("{}", encoding="utf-8")
        os.environ["LOAN_TRACKER_DRIVE_TOKEN_PATH"] = str(tok)
        svc = object()
        with mock.patch.object(s, "load_drive_service", return_value=svc), mock.patch.object(
            s, "drive_search", side_effect=[[{"id": "F1", "name": "loans.json"}], []]
        ), mock.patch.object(
            s, "download_file", return_value=json.dumps(_SAMPLE).encode("utf-8")
        ) as dl:
            code, out, _ = self.run_main("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("normalized loans=2", out)
        dl.assert_called_once_with(svc, "F1")

    def test_default_source_is_json(self) -> None:
        self.assertEqual(s.DEFAULT_SOURCE, "json")
        p = self.write_json("export/loans.json", _SAMPLE)
        os.environ["LOAN_TRACKER_JSON_PATH"] = str(p)
        with mock.patch.object(s, "run_imazan_preview") as preview:
            code, out, _ = self.run_main("--dry-run")
        self.assertEqual(code, 0)
        preview.assert_not_called()
        self.assertIn("normalized loans=2", out)

    def test_imazan_source_refuses_apply(self) -> None:
        fake = mock.MagicMock()
        with mock.patch.object(s, "sb_client", return_value=fake), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                s.main(["--source", "imazan", "--apply"])
        self.assertEqual(cm.exception.code, 2)
        fake.table.assert_not_called()

    def test_imazan_source_preview_writes_nothing(self) -> None:
        import jarvis_imazan_source as im

        payload = {"version": 1, "loans": [{"id": "x1", "name": "架空", "principal": 100, "startDate": "2030-01-01",
                   "firstPaymentDate": "2030-02-01", "paymentDay": 1, "totalPayments": 2,
                   "repaymentType": "equal_principal", "ratePeriods": [{"effectiveFrom": "2030-01-01", "annualRatePercent": 1.0}]}]}
        fake = mock.MagicMock()
        with mock.patch.object(im, "load_payload", return_value=({"ok": True, "sha256": "0" * 64}, payload, 0)), \
                mock.patch.object(s, "sb_client", return_value=fake):
            out = io.StringIO()
            with redirect_stdout(out):
                code = s.main(["--source", "imazan"])
        self.assertEqual(code, 0)
        self.assertIn('"preview": 1', out.getvalue())
        self.assertIn("対応表に無い", out.getvalue())
        fake.table.assert_not_called()


if __name__ == "__main__":
    unittest.main()
