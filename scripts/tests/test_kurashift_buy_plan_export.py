"""scripts/jarvis_kurashift_buy_plan_export.py のテスト。

本物の Supabase には触れない（偽のクライアントを渡す）。ブラウザ・画面・ログインも使わない。
書き出しは一時フォルダだけ。値はすべて仮のもの。
"""

from __future__ import annotations

import importlib.util
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_kurashift_buy_plan_export as bpe  # noqa: E402

HAS_OPENPYXL = importlib.util.find_spec("openpyxl") is not None


class _Res:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, rows):
        self._rows = rows

    def select(self, *_a, **_k):
        return self

    def eq(self, *_a, **_k):
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def execute(self):
        return _Res(self._rows)


class FakeClient:
    def __init__(self, tables):
        self.tables = tables
        self.called = []

    def table(self, name):
        self.called.append(name)
        return _Query(self.tables.get(name, []))


VERSION = {"id": "v1", "version_key": "test_v1", "label": "仮", "as_of": "2026-01-01"}
EVENT = {
    "memo": "仮メモ",
    "row_no": 1,
    "action": "購入",
    "extras": {"self_funds": 100},
    "event_date": "2027-04",
    "entity": "個人",
    "location": "A市",
    "structure": "木造",
    "built_year": 1990,
    "price_man": 500,
    "yield_pct": 15.0,
    "reno_man": 50,
    "cost_man": 30,
    "bank": "B銀行",
    "loan_man": 400,
    "down_man": 100,
    "rate_pct": 2.0,
    "loan_years": 10,
    "property_name": "仮物件",
    "sale_strategy": "保有",
}
CONSTRAINT = {k: f"c_{k}" for k in bpe.CONSTRAINT_KEYS}


def _client():
    return FakeClient(
        {
            "kurashift_buy_plan_versions": [VERSION],
            "kurashift_buy_plan_events": [EVENT, {"row_no": 2}],
            "kurashift_buy_plan_criteria": [{"raw_text": "条件1"}, {"raw_text": "条件2"}],
            "kurashift_buy_plan_constraints": [CONSTRAINT],
        }
    )


class ResolveOutDirTest(unittest.TestCase):
    def test_cli_first(self):
        p = bpe.resolve_out_dir("/tmp/x", env={bpe.OUT_DIR_ENV: "/tmp/y"}, home=Path("/h"))
        self.assertEqual(p, Path("/tmp/x"))

    def test_env_second(self):
        p = bpe.resolve_out_dir(None, env={bpe.OUT_DIR_ENV: " /tmp/y "}, home=Path("/h"))
        self.assertEqual(p, Path("/tmp/y"))

    def test_env_tilde_expands(self):
        p = bpe.resolve_out_dir(None, env={bpe.OUT_DIR_ENV: "~/z"})
        self.assertEqual(p, Path.home() / "z")

    def test_default_is_home_based_onedrive(self):
        p = bpe.resolve_out_dir(None, env={}, home=Path("/h"))
        self.assertEqual(p, Path("/h") / bpe.ONEDRIVE_ROOT_DEFAULT / bpe.OUT_DIR_REL_DEFAULT)
        self.assertEqual(p.name, "exports")

    def test_blank_values_fall_back(self):
        p = bpe.resolve_out_dir("  ", env={bpe.OUT_DIR_ENV: ""}, home=Path("/h"))
        self.assertEqual(p, bpe.default_out_dir(Path("/h")))

    def test_no_absolute_home_in_source(self):
        src = (REPO / "scripts" / "jarvis_kurashift_buy_plan_export.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)


class EnvFileTest(unittest.TestCase):
    def test_parse_env_text(self):
        vals = bpe.parse_env_text(
            "# c\n\nexport A=1\nB='two'\nC=\"three\"\nnoeq\nD = four \n"
        )
        self.assertEqual(vals, {"A": "1", "B": "two", "C": "three", "D": "four"})

    def test_private_env_file_default_and_override(self):
        self.assertEqual(bpe.private_env_file({}), REPO / ".env.jarvis_private")
        self.assertEqual(bpe.private_env_file({"JARVIS_PRIVATE_ENV_FILE": "/tmp/e"}), Path("/tmp/e"))

    def test_load_fills_only_missing(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / ".env"
            f.write_text(
                "JARVIS_SUPABASE_URL=https://file.example\nJARVIS_SUPABASE_SERVICE_ROLE_KEY=file-key\n",
                encoding="utf-8",
            )
            env = {"JARVIS_SUPABASE_URL": "https://env.example"}
            self.assertTrue(bpe.load_supabase_env(f, env))
            self.assertEqual(env["JARVIS_SUPABASE_URL"], "https://env.example")
            self.assertEqual(env["JARVIS_SUPABASE_SERVICE_ROLE_KEY"], "file-key")

    def test_load_skips_when_all_set(self):
        env = {k: "x" for k in bpe.SUPABASE_KEYS}
        self.assertFalse(bpe.load_supabase_env(Path("/nonexistent"), env))

    def test_load_missing_file_is_quiet(self):
        env: dict = {}
        self.assertFalse(bpe.load_supabase_env(Path("/nonexistent/.env"), env))
        self.assertEqual(env, {})

    def test_sb_client_without_keys_exits(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SystemExit) as cm:
                bpe.sb_client()
        self.assertIn("JARVIS_SUPABASE_URL", str(cm.exception))


class RowsTest(unittest.TestCase):
    def test_headers_and_keys_align(self):
        self.assertEqual(len(bpe.HEADERS), len(bpe.EVENT_KEYS))
        self.assertEqual(len(bpe.CONSTRAINT_HEADERS), len(bpe.CONSTRAINT_KEYS))

    def test_event_row(self):
        row = bpe.event_row(EVENT)
        self.assertEqual(row[0], "仮メモ")
        self.assertEqual(row[1], 1)
        self.assertEqual(row[3], 100)  # extras.self_funds
        self.assertEqual(row[-1], "保有")
        self.assertEqual(len(row), len(bpe.HEADERS))

    def test_event_row_missing_fields(self):
        row = bpe.event_row({"row_no": 2, "extras": None})
        self.assertEqual(row[1], 2)
        self.assertEqual(sum(1 for v in row if v is not None), 1)

    def test_constraint_row(self):
        self.assertEqual(bpe.constraint_row(CONSTRAINT)[0], "c_updated_on")

    def test_output_path_and_title(self):
        p = bpe.output_path(Path("/o"), "k1", datetime(2026, 1, 2, 3, 4))
        self.assertEqual(p, Path("/o/KURASHIFT_STEP3export_k1_20260102_0304.xlsx"))
        self.assertEqual(bpe.title_line(VERSION), "export from KURASHIFT canonical=test_v1 as_of=2026-01-01")


class FetchTest(unittest.TestCase):
    def test_fetch_plan(self):
        c = _client()
        plan = bpe.fetch_plan(c)
        self.assertEqual(plan["version"]["version_key"], "test_v1")
        self.assertEqual(len(plan["events"]), 2)
        self.assertEqual(len(plan["criteria"]), 2)
        self.assertEqual(c.called[0], "kurashift_buy_plan_versions")

    def test_fetch_without_canonical_exits(self):
        with self.assertRaises(SystemExit) as cm:
            bpe.fetch_plan(FakeClient({}))
        self.assertIn("canonical", str(cm.exception))


class MainTest(unittest.TestCase):
    def test_dry_run_prints_settings_without_values(self):
        env = {bpe.OUT_DIR_ENV: "/tmp/dry", "JARVIS_SUPABASE_URL": "https://secret.example",
               "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "secret-key"}
        buf = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), redirect_stdout(buf):
            rc = bpe.main(["--dry-run"])
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("out_dir=/tmp/dry", out)
        self.assertIn("JARVIS_SUPABASE_SERVICE_ROLE_KEY=set", out)
        self.assertNotIn("secret", out)

    @unittest.skipUnless(HAS_OPENPYXL, "openpyxl が無い")
    def test_main_writes_workbook_headless(self):
        from openpyxl import load_workbook

        with tempfile.TemporaryDirectory() as d:
            buf = io.StringIO()
            with mock.patch.dict(os.environ, {}, clear=True), redirect_stdout(buf):
                rc = bpe.main(["--out-dir", str(Path(d) / "sub")], client=_client())
            self.assertEqual(rc, 0)
            files = list((Path(d) / "sub").glob("KURASHIFT_STEP3export_test_v1_*.xlsx"))
            self.assertEqual(len(files), 1)
            lines = buf.getvalue().splitlines()
            self.assertEqual(lines[0], f"📎 buy_plan_export: {files[0]}")
            self.assertEqual(lines[1], "  events=2 criteria=2")

            wb = load_workbook(files[0])
            self.assertEqual(wb.sheetnames, [bpe.STEP3[:31], "物件購入検討エリア・条件", "プランニング制約"])
            ws = wb[bpe.STEP3[:31]]
            self.assertEqual(ws.cell(1, 1).value, bpe.title_line(VERSION))
            self.assertEqual([c.value for c in ws[3]], bpe.HEADERS)
            self.assertEqual(ws.cell(4, 4).value, 100)
            self.assertEqual(ws.max_row, 5)
            self.assertEqual([r[0].value for r in wb["物件購入検討エリア・条件"].iter_rows()], ["条件1", "条件2"])
            ws3 = wb["プランニング制約"]
            self.assertEqual([c.value for c in ws3[1]], bpe.CONSTRAINT_HEADERS)
            self.assertEqual(ws3.cell(2, 1).value, "c_updated_on")

    def test_source_uses_no_browser_or_screen(self):
        # 画面・ブラウザ・画面操作の部品を使わない（ssh・launchd の画面なしでも同じに動く）
        src = (REPO / "scripts" / "jarvis_kurashift_buy_plan_export.py").read_text(encoding="utf-8")
        for mod in ("import selenium", "from selenium", "playwright", "pyautogui", "webbrowser"):
            self.assertNotIn(mod, src)

if __name__ == "__main__":
    unittest.main()
