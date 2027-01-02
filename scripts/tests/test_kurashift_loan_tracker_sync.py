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
        code, out, _ = self.run_main("--source", "json", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("normalized loans=2", out)
        self.assertIn("dry-run", out)
        self.assertIn('"loan_count": 2', out)

    def test_no_args_is_dry_run(self) -> None:
        p = self.write_json("export/loans.json", _SAMPLE)
        os.environ["LOAN_TRACKER_JSON_PATH"] = str(p)
        code, out, _ = self.run_main("--source", "json")
        self.assertEqual(code, 0)
        self.assertIn("dry-run", out)

    def test_default_json_under_onedrive_root(self) -> None:
        self.write_json("od/240_融資/loan_tracker_export/loans.json", [{"name": "x"}])
        os.environ["JARVIS_ONEDRIVE_ROOT"] = str(self.root / "od")
        code, out, _ = self.run_main("--source", "json", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("normalized loans=1", out)
        self.assertNotIn("LOAN_TRACKER_JSON_PATH", {k for k, v in os.environ.items() if v})

    def test_nothing_found_returns_2_without_drive(self) -> None:
        code, out, err = self.run_main("--source", "json", "--dry-run")
        self.assertEqual(code, 2)
        self.assertIn('"ok": false', out)
        self.assertIn("LOAN_TRACKER_DRIVE_TOKEN", err)

    def test_missing_json_path_returns_2_not_crash(self) -> None:
        os.environ["LOAN_TRACKER_JSON_PATH"] = str(self.root / "無い.json")
        code, _, err = self.run_main("--source", "json", "--dry-run")
        self.assertEqual(code, 2)
        self.assertIn("取得失敗", err)

    def test_broken_json_returns_2(self) -> None:
        p = self.root / "broken.json"
        p.write_text("{壊れ", encoding="utf-8")
        os.environ["LOAN_TRACKER_JSON_PATH"] = str(p)
        code, _, err = self.run_main("--source", "json", "--dry-run")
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
            code, out, _ = self.run_main("--source", "json", "--apply")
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
            code, out, _ = self.run_main("--source", "json", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("normalized loans=2", out)
        dl.assert_called_once_with(svc, "F1")

    def test_default_source_is_imazan(self) -> None:
        self.assertEqual(s.DEFAULT_SOURCE, "imazan")
        with mock.patch.object(s, "run_imazan", return_value=0) as run:
            code, _, _ = self.run_main()
        self.assertEqual(code, 0)
        run.assert_called_once()

    def test_discover_still_looks_for_old_json(self) -> None:
        with mock.patch.object(s, "run_imazan") as run:
            self.run_main("--discover")
        run.assert_not_called()



# ---- イマザンからの同期（架空のデータだけ） ---------------------------------------------------------
def _imazan_payload() -> dict:
    def loan(i: str, name: str, **kw) -> dict:
        base = {
            "id": i, "name": name, "bankName": "架空銀行", "principal": 1_000_000, "startDate": "2030-01-10",
            "firstPaymentDate": "2030-02-10", "paymentDay": 10, "totalPayments": 24, "repaymentType": "equal_payment",
            "rateType": "fixed", "ratePeriods": [{"effectiveFrom": "2030-01-10", "annualRatePercent": 1.5}],
            "standardMonthlyPayment": 42_320, "actualPayments": [],
        }
        base.update(kw)
        return base

    return {"version": 1, "loans": [
        loan("im-a", "架空ローンA（新しい名前）"),
        loan("im-b", "架空ローンB", bankName="架空信金"),
        loan("im-new", "イマザンにだけある架空ローン"),
    ]}


def _table_rows() -> list:
    def row(i: str, name: str, **kw) -> dict:
        base = {
            "id": i, "name": name, "lender": "架空銀行", "category_major": "架空の区分", "tags": ["架空"],
            "principal_jpy": 1_000_000, "balance_jpy": 900_000, "monthly_payment_jpy": 42_320,
            "annual_payment_jpy": 507_840, "rate_pct": 1.5, "rate_type": "固定（架空の注記）", "start_date": "2030-01-10",
            "payoff_date": None, "synced_at": "2030-01-01T00:00:00Z",
            "payload": {"name": name, "note": "架空の根拠", "source": {"doc": "架空の資料"}, "balanceIsEstimate": True,
                        "rateHistory": [{"from": "2030-01-10", "rate": 1.5, "memo": "架空の注記"}]},
        }
        base.update(kw)
        return base

    return [
        row("fixed-a", "架空ローンA"),
        row("im-b", "架空ローンB", lender="架空信金"),
        row("policy-x", "架空の契約者貸付"),
        row("only-table", "対応表に無い架空の行"),
    ]


_ID_MAP = {"version": 1, "entries": [
    {"table_id": "fixed-a", "imazan_id": "im-a"},
    {"table_id": "im-b", "imazan_id": "im-b"},
    {"table_id": "policy-x", "imazan_id": None, "scope": "asset_side"},
]}


class ImazanSyncTests(_CleanEnv):
    def setUp(self) -> None:
        super().setUp()
        raw = json.dumps(_imazan_payload(), ensure_ascii=False).encode("utf-8")
        self.snap = self.root / "snaps" / "20300105T000000Z_fake.json"
        self.snap.parent.mkdir(parents=True)
        self.snap.write_bytes(raw)
        import hashlib

        self.sha = hashlib.sha256(raw).hexdigest()
        self.table = self.write_json("table.json", _table_rows())
        id_map = self.write_json("map.json", _ID_MAP)
        env = mock.patch.dict(os.environ, {"IMAZAN_ID_MAP_PATH": str(id_map), "IMAZAN_SNAPSHOT_DIR": str(self.root / "snaps")})
        env.start()
        self.addCleanup(env.stop)

    def test_preview_shows_before_after_and_writes_nothing(self) -> None:
        code, out, _ = self.run_main("--snapshot", str(self.snap), "--table-json", str(self.table))
        self.assertEqual(code, 0, out)
        self.assertIn("name: 架空ローンA → 架空ローンA（新しい名前）", out)
        self.assertIn("payoff_date: （空） → 2032-01-10", out)
        self.assertIn("イマザンにだけある借入（書かない", out)
        self.assertIn("触らない: policy-x", out)
        self.assertIn("触らない: only-table", out)
        self.assertIn(f"--confirm-sha {self.sha}", out)
        self.assertEqual(list((self.root / "snaps").glob("table_backup_*")), [])

    def test_apply_needs_confirm_sha(self) -> None:
        code, _, err = self.run_main("--snapshot", str(self.snap), "--apply")
        self.assertEqual(code, 2)
        self.assertIn("--confirm-sha", err)

    def test_apply_rejects_table_json(self) -> None:
        code, _, err = self.run_main("--snapshot", str(self.snap), "--apply", "--confirm-sha", self.sha, "--table-json", str(self.table))
        self.assertEqual(code, 2)
        self.assertIn("--table-json", err)

    def test_apply_stops_when_sha_differs(self) -> None:
        fake = mock.MagicMock()
        with mock.patch.object(s, "sb_client", return_value=fake):
            code, out, err = self.run_main("--snapshot", str(self.snap), "--apply", "--confirm-sha", "0" * 64)
        self.assertEqual(code, 4)
        self.assertIn("下見と違う", err)
        fake.table.assert_not_called()

    def test_apply_writes_only_mapped_rows_keeps_kurashift_fields_and_backs_up(self) -> None:
        import jarvis_imazan_source as im

        fake = mock.MagicMock()
        rows = _table_rows()
        with mock.patch.object(s, "sb_client", return_value=fake), mock.patch.object(im, "read_table_rows", return_value=rows):
            code, out, _ = self.run_main("--snapshot", str(self.snap), "--apply", "--confirm-sha", self.sha[:12],
                                         "--as-of", "2030-10-01")
        self.assertEqual(code, 0, out)
        upd = fake.table.return_value.update
        eq_ids = [c.args[1] for c in upd.return_value.eq.call_args_list]
        self.assertEqual(eq_ids, ["fixed-a", "im-b"])  # 対応表で結んだ行だけ。asset_side・対応表に無い行は触らない
        fake.table.return_value.upsert.assert_not_called()
        fake.table.return_value.delete.assert_not_called()
        values = upd.call_args_list[0].args[0]
        self.assertEqual(values["name"], "架空ローンA（新しい名前）")
        # 残高は画面と同じ計算の「2030-10-01 までの残高」。payload にも同じ値と印
        self.assertEqual(values["balance_jpy"], values["payload"]["balance"])
        self.assertLess(values["balance_jpy"], 1_000_000)
        self.assertEqual(values["payload"]["asOf"], "2030-10-01")
        self.assertEqual(values["payload"]["sync"]["balance"]["source"], "imazan_calc")
        self.assertEqual(values["payload"]["sync"]["balance"]["as_of"], "2030-10-01")
        self.assertNotIn("category_major", values)
        self.assertNotIn("tags", values)
        pl = values["payload"]
        self.assertEqual(pl["note"], "架空の根拠")
        self.assertEqual(pl["source"], {"doc": "架空の資料"})
        self.assertTrue(pl["balanceIsEstimate"])
        self.assertEqual(pl["rateHistory"], [{"from": "2030-01-10", "rate": 1.5, "memo": "架空の注記"}])
        self.assertEqual(pl["termMonths"], 24)
        self.assertEqual(pl["sync"]["source"], "imazan")
        self.assertEqual(pl["sync"]["sha256"], self.sha)
        self.assertEqual(pl["sync"]["fetched_at"], "2030-01-05T00:00:00Z")
        self.assertNotEqual(values["synced_at"], "2030-01-01T00:00:00Z")
        backups = list((self.root / "snaps").glob("table_backup_*.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].stat().st_mode & 0o777, 0o600)
        saved = json.loads(backups[0].read_text(encoding="utf-8"))["rows"]
        self.assertEqual([r["id"] for r in saved], ["fixed-a", "im-b"])
        self.assertEqual(saved[0]["name"], "架空ローンA")

    def test_hold_balance_keeps_the_balance_column(self) -> None:
        import jarvis_imazan_source as im

        fake = mock.MagicMock()
        with mock.patch.object(s, "sb_client", return_value=fake), mock.patch.object(im, "read_table_rows", return_value=_table_rows()):
            code, out, _ = self.run_main("--snapshot", str(self.snap), "--apply", "--confirm-sha", self.sha[:12],
                                         "--as-of", "2030-10-01", "--hold-balance", "fixed-a")
        self.assertEqual(code, 0, out)
        values = fake.table.return_value.update.call_args_list[0].args[0]
        self.assertNotIn("balance_jpy", values)
        self.assertEqual(values["payload"]["sync"]["balance"]["source"], "kurashift_kept")
        self.assertIn("残高を書かない", out)

    def test_bad_as_of_is_error(self) -> None:
        code, _, err = self.run_main("--snapshot", str(self.snap), "--as-of", "2030/10/01")
        self.assertEqual(code, 2)
        self.assertIn("--as-of", err)

    def test_restore_preview_then_apply(self) -> None:
        backup = s.backup_rows(_table_rows()[:2], self.root / "snaps", stamp="20300106T000000Z")
        fake = mock.MagicMock()
        with mock.patch.object(s, "sb_client", return_value=fake):
            code, out, _ = self.run_main("--restore", str(backup))
            self.assertEqual(code, 0)
            self.assertIn("下見・書かない", out)
            fake.table.assert_not_called()
            code, out, _ = self.run_main("--restore", str(backup), "--apply")
        self.assertEqual(code, 0)
        upd = fake.table.return_value.update
        self.assertEqual(upd.call_count, 2)
        self.assertEqual(upd.call_args_list[0].args[0]["name"], "架空ローンA")
        self.assertNotIn("id", upd.call_args_list[0].args[0])

    def test_missing_id_map_stops(self) -> None:
        with mock.patch.dict(os.environ, {"IMAZAN_ID_MAP_PATH": ""}):
            code, _, err = self.run_main("--snapshot", str(self.snap), "--table-json", str(self.table))
        self.assertEqual(code, 2)
        self.assertIn("IMAZAN_ID_MAP_PATH", err)

    def test_shape_changed_snapshot_stops(self) -> None:
        broken = self.write_json("broken.json", {"version": 1, "items": []})
        code, _, _ = self.run_main("--snapshot", str(broken), "--table-json", str(self.table))
        self.assertEqual(code, 3)


if __name__ == "__main__":
    unittest.main()
