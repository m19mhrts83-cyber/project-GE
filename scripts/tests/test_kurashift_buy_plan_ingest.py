"""scripts/jarvis_kurashift_buy_plan_ingest.py のテスト。

本物の Supabase・OneDrive には触れない（偽のシート・偽のクライアント・一時フォルダ）。
ブラウザ・画面・ログインも使わない。値はすべて仮のもの。
"""

from __future__ import annotations

import importlib.util
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_kurashift_buy_plan_ingest as bpi  # noqa: E402

HAS_OPENPYXL = importlib.util.find_spec("openpyxl") is not None


class _Cell:
    def __init__(self, value):
        self.value = value


class _Sheet:
    """openpyxl の Worksheet の代わり（cell(r, c).value と max_row だけ）。"""

    def __init__(self, cells: dict[tuple[int, int], object]):
        self._cells = cells
        self.max_row = max((r for r, _ in cells), default=1)

    def cell(self, r: int, c: int) -> _Cell:
        return _Cell(self._cells.get((r, c)))


class TestPaths(unittest.TestCase):
    def test_default_is_under_home(self):
        home = Path("/tmp/fakehome")
        got = bpi.resolve_buy_dir(None, env={}, home=home)
        self.assertEqual(got, home / bpi.ONEDRIVE_ROOT_DEFAULT / bpi.BUY_DIR_REL_DEFAULT)

    def test_env_overrides_default(self):
        got = bpi.resolve_buy_dir(None, env={bpi.DIR_ENV: "/tmp/plans"}, home=Path("/x"))
        self.assertEqual(got, Path("/tmp/plans"))

    def test_cli_wins_over_env(self):
        got = bpi.resolve_buy_dir("/tmp/cli", env={bpi.DIR_ENV: "/tmp/env"})
        self.assertEqual(got, Path("/tmp/cli"))

    def test_blank_values_fall_back(self):
        home = Path("/tmp/fakehome")
        got = bpi.resolve_buy_dir("  ", env={bpi.DIR_ENV: "  "}, home=home)
        self.assertEqual(got, bpi.default_buy_dir(home))

    def test_tilde_expands(self):
        got = bpi.resolve_buy_dir(None, env={bpi.DIR_ENV: "~/plans"})
        self.assertEqual(got, Path.home() / "plans")

    def test_no_absolute_home_in_source(self):
        src = (REPO / "scripts" / "jarvis_kurashift_buy_plan_ingest.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)


class TestSettings(unittest.TestCase):
    def test_canonical_default(self):
        self.assertEqual(bpi.resolve_canonical_key({}), "251124")

    def test_canonical_env(self):
        self.assertEqual(bpi.resolve_canonical_key({bpi.CANONICAL_ENV: "260101"}), "260101")

    def test_canonical_env_invalid_uses_default(self):
        self.assertEqual(bpi.resolve_canonical_key({bpi.CANONICAL_ENV: "abc"}), "251124")

    def test_note_words_default(self):
        words = bpi.resolve_note_sheet_words({})
        self.assertEqual(words, ("さんコメント",))
        self.assertTrue(bpi.is_note_sheet("仮名さんコメント", words))
        self.assertFalse(bpi.is_note_sheet("プランニング制約", words))

    def test_note_words_env(self):
        words = bpi.resolve_note_sheet_words({bpi.NOTE_SHEETS_ENV: " メモ , 講評 ,"})
        self.assertEqual(words, ("メモ", "講評"))
        self.assertTrue(bpi.is_note_sheet("講評シート", words))


class TestEnvFile(unittest.TestCase):
    def test_parse_env_text(self):
        text = "# c\n\nexport JARVIS_SUPABASE_URL='https://x.example.invalid'\nA=\"b\"\nbad line\n"
        got = bpi.parse_env_text(text)
        self.assertEqual(got["JARVIS_SUPABASE_URL"], "https://x.example.invalid")
        self.assertEqual(got["A"], "b")
        self.assertNotIn("bad line", got)

    def test_load_fills_only_missing(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "p.env"
            f.write_text(
                "JARVIS_SUPABASE_URL=https://file.example.invalid\nJARVIS_SUPABASE_SERVICE_ROLE_KEY=filekey\n",
                encoding="utf-8",
            )
            env = {"JARVIS_SUPABASE_URL": "https://env.example.invalid"}
            self.assertTrue(bpi.load_supabase_env(f, env))
            self.assertEqual(env["JARVIS_SUPABASE_URL"], "https://env.example.invalid")
            self.assertEqual(env["JARVIS_SUPABASE_SERVICE_ROLE_KEY"], "filekey")

    def test_load_skips_when_present(self):
        env = {k: "v" for k in bpi.SUPABASE_KEYS}
        self.assertFalse(bpi.load_supabase_env(Path("/nonexistent"), env))

    def test_private_env_file_env(self):
        self.assertEqual(bpi.private_env_file({"JARVIS_PRIVATE_ENV_FILE": "/tmp/a.env"}), Path("/tmp/a.env"))
        self.assertEqual(bpi.private_env_file({}), bpi.REPO / ".env.jarvis_private")


class TestConvert(unittest.TestCase):
    def test_version_key_and_as_of(self):
        self.assertEqual(bpi.version_key_from_name("★251124(CF)仮.xlsx"), "251124")
        self.assertIsNone(bpi.version_key_from_name("plan.xlsx"))
        self.assertEqual(bpi.as_of_from_key("240301"), date(2024, 3, 1))

    def test_excel_to_date(self):
        self.assertEqual(bpi.excel_to_date(45000), date(2023, 3, 15))
        self.assertEqual(bpi.excel_to_date(datetime(2025, 1, 2, 3, 4)), date(2025, 1, 2))
        self.assertIsNone(bpi.excel_to_date("文字"))
        self.assertIsNone(bpi.excel_to_date(None))

    def test_cell_num_and_str(self):
        self.assertEqual(bpi.cell_num("1,234"), 1234.0)
        self.assertEqual(bpi.cell_num("8%"), 8.0)
        self.assertIsNone(bpi.cell_num("x"))
        self.assertEqual(bpi.cell_str(" a\nb "), "a b")
        self.assertIsNone(bpi.cell_str("  "))

    def test_pick_step3_sheet(self):
        self.assertEqual(
            bpi.pick_step3_sheet(["STEP3 SAMPLE", "STEP3 夢を叶えるプランニングシート（ver2.0)"]),
            "STEP3 夢を叶えるプランニングシート（ver2.0)",
        )
        self.assertEqual(bpi.pick_step3_sheet(["STEP3 サンプル", "STEP3 新版"]), "STEP3 新版")
        self.assertIsNone(bpi.pick_step3_sheet(["STEP3 SAMPLE", "他"]))

    def test_parse_step3(self):
        ws = _Sheet(
            {
                (9, 2): 1, (9, 3): "購入", (9, 5): 45000, (9, 6): "法人", (9, 7): "仮市",
                (9, 10): 3000, (9, 11): 8.5, (9, 19): 2.0, (9, 38): "仮物件",
                (10, 3): "説明",  # No・立地とも空 → 飛ばす
                (11, 3): "売却", (11, 11): 0.07,
            }
        )
        rows = bpi.parse_step3(ws)
        self.assertEqual(len(rows), 2)
        r0 = rows[0]
        self.assertEqual(r0["row_no"], 1)
        self.assertAlmostEqual(r0["yield_pct"], 0.085)
        self.assertAlmostEqual(r0["rate_pct"], 0.02)
        self.assertEqual(r0["price_man"], 3000.0)
        self.assertEqual(r0["event_date"], date(2023, 3, 15))
        self.assertEqual(r0["property_name"], "仮物件")
        self.assertEqual(rows[1]["row_no"], 11)
        self.assertAlmostEqual(rows[1]["yield_pct"], 0.07)

    def test_parse_area_kinds(self):
        ws = _Sheet({(1, 1): "希望エリア", (2, 1): "仮県", (3, 1): "購入希望条件", (4, 1): "築浅"})
        got = bpi.parse_area(ws)
        self.assertEqual([g["kind"] for g in got], ["area", "area", "purchase_rule", "purchase_rule"])

    def test_parse_constraints(self):
        ws = _Sheet({(1, 4): "見出し", (2, 1): 45000, (2, 2): "共担", (2, 4): "仮銀行", (3, 5): "x"})
        got = bpi.parse_constraints(ws)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["lender"], "仮銀行")
        self.assertEqual(got[0]["updated_on"], date(2023, 3, 15))

    def test_parse_notes(self):
        ws = _Sheet({(1, 1): "a", (1, 3): "b", (3, 2): "c"})
        got = bpi.parse_notes(ws, "仮名さんコメント")
        self.assertEqual(got["payload"]["lines"], ["a | b", "c"])
        self.assertEqual(got["payload"]["line_count"], 2)


class TestListAndMain(unittest.TestCase):
    def _touch(self, d: Path, *names: str) -> None:
        for n in names:
            (d / n).write_bytes(b"")

    def test_list_xlsx_filters(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self._touch(d, "240301仮.xlsx", "★251124仮.xlsx", "~$251124仮.xlsx", "nodate.xlsx", "250101.csv")
            names = [p.name for p in bpi.list_xlsx(d, canonical_only=False)]
            self.assertEqual(names, ["240301仮.xlsx", "★251124仮.xlsx"])
            only = bpi.list_xlsx(d, canonical_only=True)
            self.assertEqual([p.name for p in only], ["★251124仮.xlsx"])
            only2 = bpi.list_xlsx(d, canonical_only=True, canonical_key="240301")
            self.assertEqual([p.name for p in only2], ["240301仮.xlsx"])

    def test_main_missing_dir_exits(self):
        with self.assertRaises(SystemExit) as cm:
            bpi.main(["--dir", "/nonexistent/buy_plan", "--dry-run"])
        self.assertIn("買い進めフォルダが無い", str(cm.exception.code))

    def test_main_empty_dir_exits(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(SystemExit) as cm:
                bpi.main(["--dir", td, "--dry-run"])
            self.assertEqual(cm.exception.code, "対象 xlsx なし")

    def test_main_dry_run_no_supabase(self):
        with tempfile.TemporaryDirectory() as td:
            self._touch(Path(td), "240301仮.xlsx", "★251124仮.xlsx")
            seen = []

            def fake_upsert(sb, p, **kw):
                seen.append((sb, p.name, kw))
                return {"events": 2}

            buf = io.StringIO()
            with mock.patch.object(bpi, "upsert_version", fake_upsert), mock.patch.object(
                bpi, "sb_client", side_effect=AssertionError("dry-run で接続しない")
            ), mock.patch.dict(os.environ, {bpi.CANONICAL_ENV: "", bpi.NOTE_SHEETS_ENV: ""}), redirect_stdout(buf):
                rc = bpi.main(["--dir", td, "--dry-run", "--canonical-only"])
            self.assertEqual(rc, 0)
            self.assertEqual(len(seen), 1)
            self.assertIsNone(seen[0][0])
            self.assertTrue(seen[0][2]["dry_run"])
            self.assertEqual(seen[0][2]["canonical_key"], "251124")
            self.assertIn("📎 buy_plan_ingest: files=1 events=2", buf.getvalue())


@unittest.skipUnless(HAS_OPENPYXL, "openpyxl が無い環境では実ファイルの取込を飛ばす")
class TestUpsertDryRun(unittest.TestCase):
    def test_dry_run_reads_workbook(self):
        from openpyxl import Workbook

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "★251124仮.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = bpi.STEP3_NAME
            ws.cell(9, 2, 1)
            ws.cell(9, 3, "購入")
            ws.cell(9, 7, "仮市")
            ws2 = wb.create_sheet(bpi.CONSTRAINT_NAME)
            ws2.cell(2, 4, "仮銀行")
            ws3 = wb.create_sheet("仮名さんコメント")
            ws3.cell(1, 1, "仮コメント")
            wb.save(p)
            buf = io.StringIO()
            with redirect_stdout(buf):
                s = bpi.upsert_version(None, p, dry_run=True)
            self.assertEqual(
                s,
                {"key": "251124", "events": 1, "criteria": 0, "constraints": 1, "notes": 1, "canonical": True},
            )
            self.assertIn("# dry-run", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
