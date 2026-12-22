"""scripts/jarvis_kurashift_lenders_sync.py のテスト。

Supabase には繋がない（urllib.request.urlopen と _req は偽物）。YAML・セミナー md・融資フォルダ・.env は
一時フォルダに作る架空のものだけ。ブラウザ・画面・ログイン・launchd も使わない。
"""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_kurashift_lenders_sync as s  # noqa: E402

_YAML = """\
version: 1
source_xlsx: 99_テスト/10_融資/一覧.xlsx
lenders:
- code: T0001
  name: テスト銀行
  category: bank
  approach: 'yes'
  notes: 架空のメモ
- name: サンプル
  category: shinkin
  notes: 後回しの架空メモ
- name: 例示名古屋銀行
  category: bank
  approach: maybe
  region_tags: [sendai]
"""

_NO_KEYS = {
    "JARVIS_SUPABASE_URL": "",
    "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "",
    "SUPABASE_URL": "",
    "SUPABASE_SERVICE_ROLE_KEY": "",
}


def _no_network(*_a, **_k):
    raise AssertionError("通信してはいけない")


class PureFunctionTests(unittest.TestCase):
    def test_slug_prefers_code(self) -> None:
        self.assertEqual(s._slug("テスト銀行", "T0001"), "t0001")

    def test_slug_without_code_is_stable_ascii(self) -> None:
        a = s._slug("テスト銀行", None)
        self.assertEqual(a, s._slug("テスト銀行", None))
        self.assertRegex(a, r"^[a-z0-9_]+$")
        self.assertLessEqual(len(a), 48)

    def test_display_name_shinkin(self) -> None:
        self.assertEqual(s._display_name("サンプル", "shinkin"), "サンプル信用金庫")
        self.assertEqual(s._display_name("サンプル信用金庫", "shinkin"), "サンプル信用金庫")
        self.assertEqual(s._display_name("テスト銀行", "bank"), "テスト銀行")

    def test_build_lender_rows(self) -> None:
        import yaml

        raw = yaml.safe_load(_YAML)["lenders"]
        rows = s.build_lender_rows(raw, today=date(2026, 1, 2))
        self.assertEqual(len(rows), 3)
        a, b, c = rows
        self.assertEqual(a["id"], "t0001")
        self.assertEqual(a["approach"], "yes")
        self.assertEqual(a["region_tags"], [])
        self.assertEqual(a["updated_at"], "2026-01-02T00:00:00+09:00")
        self.assertEqual(a["source_xlsx"], s.SOURCE_XLSX_LABEL)
        # 既定 yes ＋「後回し」→ deferred、信金は tokai
        self.assertEqual(b["approach"], "deferred")
        self.assertEqual(b["display_name"], "サンプル信用金庫")
        self.assertEqual(b["region_tags"], ["tokai"])
        # 明示の region_tags が優先、maybe は後回しでも変えない
        self.assertEqual(c["approach"], "maybe")
        self.assertEqual(c["region_tags"], ["sendai"])

    def test_intel_targets_share_ids(self) -> None:
        import yaml

        rows = s.build_lender_rows(yaml.safe_load(_YAML)["lenders"])
        targets = s.intel_targets(rows)
        self.assertEqual([t["id"] for t in targets], [r["id"] for r in rows])
        self.assertEqual(targets[0]["matsuno_notes"], "架空のメモ")


class SettingTests(unittest.TestCase):
    def test_finance_dir_env_wins(self) -> None:
        env = {"KURASHIFT_LENDERS_FINANCE_DIR": "/tmp/x", "JARVIS_ONEDRIVE_ROOT": "/tmp/od"}
        self.assertEqual(s.finance_dir({"source_xlsx": "a/b.xlsx"}, env), Path("/tmp/x"))

    def test_finance_dir_from_onedrive_root_and_yaml(self) -> None:
        env = {"JARVIS_ONEDRIVE_ROOT": "/tmp/od"}
        got = s.finance_dir({"source_xlsx": "99_テスト/10_融資/一覧.xlsx"}, env)
        self.assertEqual(got, Path("/tmp/od/99_テスト/10_融資"))

    def test_finance_dir_default_home(self) -> None:
        got = s.finance_dir({"source_xlsx": "a/b.xlsx"}, {})
        self.assertEqual(got, Path.home() / "Library" / "CloudStorage" / "OneDrive-個人用" / "a")

    def test_finance_dir_none_without_folder(self) -> None:
        self.assertIsNone(s.finance_dir({}, {}))
        self.assertIsNone(s.finance_dir({"source_xlsx": "b.xlsx"}, {}))

    def test_kamiooya_env_candidates_order(self) -> None:
        env = {"KURASHIFT_LENDERS_KAMIOOYA_ENV": "/tmp/k.env", "JARVIS_ONEDRIVE_ROOT": "/tmp/od"}
        got = s.kamiooya_env_candidates(env)
        self.assertEqual(got[0], Path("/tmp/k.env"))
        self.assertTrue(str(got[1]).startswith(str(s.REPO)))
        self.assertTrue(str(got[2]).startswith("/tmp/od/"))

    def test_load_kamiooya_env_reads_only_two_keys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / ".env"
            f.write_text(
                "# comment\nSUPABASE_URL='https://example.invalid'\n"
                "export SUPABASE_SERVICE_ROLE_KEY=dummy\nOTHER=nope\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {**_NO_KEYS, "OTHER": ""}):
                out = io.StringIO()
                with redirect_stdout(out), redirect_stderr(out):
                    used = s._load_kamiooya_env([Path(td) / "missing.env", f])
                self.assertEqual(used, f)
                self.assertEqual(os.environ["SUPABASE_URL"], "https://example.invalid")
                self.assertEqual(os.environ["SUPABASE_SERVICE_ROLE_KEY"], "dummy")
                self.assertEqual(os.environ["OTHER"], "")
                self.assertNotIn("dummy", out.getvalue())

    def test_load_kamiooya_env_skips_when_set(self) -> None:
        with mock.patch.dict(os.environ, {"SUPABASE_URL": "https://already.invalid"}):
            self.assertIsNone(s._load_kamiooya_env([Path("/nonexistent")]))


class SourceTests(unittest.TestCase):
    def test_seminar_snippets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            md = Path(td) / "seminar.md"
            md.write_text("前置き\nテスト銀行は架空\n続き1\n続き2\n", encoding="utf-8")
            got = s._seminar_snippets("テスト銀行", [md, Path(td) / "none.md"])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["source_kind"], "seminar")
        self.assertEqual(got[0]["source_ref"], "seminar.md")  # リポ外は名前だけ
        self.assertIn("テスト銀行は架空", got[0]["summary"])

    def test_onedrive_refs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "sub").mkdir()
            (d / "sub" / "テスト_資料.pdf").write_bytes(b"")
            (d / "無関係.pdf").write_bytes(b"")
            got = s._onedrive_file_refs("テスト銀行", d)
        self.assertEqual([r["source_excerpt"] for r in got], ["テスト_資料.pdf"])
        self.assertEqual(s._onedrive_file_refs("テスト銀行", None), [])
        self.assertEqual(s._onedrive_file_refs("テスト銀行", Path("/nonexistent")), [])


class MainTests(unittest.TestCase):
    def _yaml(self, td: str) -> Path:
        p = Path(td) / "lenders.yaml"
        p.write_text(_YAML, encoding="utf-8")
        return p

    def test_requires_exactly_one_mode(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(s.main([]), 2)
            self.assertEqual(s.main(["--dry-run", "--apply"]), 2)

    def test_dry_run_needs_no_keys_and_no_network(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = {**_NO_KEYS, "KURASHIFT_LENDERS_FINANCE_DIR": str(Path(td) / "none")}
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, env), mock.patch.object(
                s.urllib.request, "urlopen", side_effect=_no_network
            ), redirect_stdout(out), redirect_stderr(err):
                rc = s.main(["--dry-run", "--yaml", str(self._yaml(td))])
        self.assertEqual(rc, 0)
        self.assertIn('"dry_run_lenders": 3', out.getvalue())
        self.assertIn('"dry_run_intel"', out.getvalue())
        self.assertIn("融資フォルダ: なし", err.getvalue())

    def test_apply_without_keys_stops(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, _NO_KEYS), mock.patch.object(
                s.urllib.request, "urlopen", side_effect=_no_network
            ), redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    s.main(["--apply", "--yaml", str(self._yaml(td))])
        self.assertIn("未設定", str(cm.exception))

    def test_apply_calls(self) -> None:
        calls: list[tuple] = []

        def fake_req(method, url, key, path, body=None, *, prefer=None):
            calls.append((method, path, body, prefer))
            return None

        env = {
            **_NO_KEYS,
            "JARVIS_SUPABASE_URL": "https://example.invalid/",
            "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy",
        }
        with tempfile.TemporaryDirectory() as td:
            env["KURASHIFT_LENDERS_FINANCE_DIR"] = str(Path(td) / "none")
            with mock.patch.dict(os.environ, env), mock.patch.object(s, "_req", fake_req), mock.patch.object(
                s, "SEMINAR_FILES", []
            ), redirect_stdout(io.StringIO()):
                rc = s.main(["--apply", "--yaml", str(self._yaml(td))])
        self.assertEqual(rc, 0)
        methods = [c[0] for c in calls]
        self.assertEqual(methods[0], "POST")
        self.assertEqual(calls[0][1], "/rest/v1/kurashift_lenders?on_conflict=id")
        self.assertEqual(len(calls[0][2]), 3)
        deletes = [c for c in calls if c[0] == "DELETE"]
        self.assertEqual(len(deletes), 3)
        for d in deletes:
            self.assertIn("source_kind=in.(seminar,kamiooya_qa,onedrive,xlsx)", d[1])  # manual は消さない
        inserts = [c for c in calls if c[1] == "/rest/v1/kurashift_lender_intel"]
        self.assertEqual(len(inserts), 1)
        # notes がある2行だけ xlsx の intel になる
        self.assertEqual(len(inserts[0][2]), 2)
        self.assertTrue(all(r["source_kind"] == "xlsx" for r in inserts[0][2]))


if __name__ == "__main__":
    unittest.main()
