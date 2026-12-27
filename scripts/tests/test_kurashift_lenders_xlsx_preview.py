import hashlib
import importlib.util
import tempfile
import unittest
from pathlib import Path

import openpyxl

spec = importlib.util.spec_from_file_location("xlsx_preview", Path(__file__).resolve().parents[1] / "kurashift_lenders_xlsx_preview.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class PreviewTest(unittest.TestCase):
    def workbook(self, path):
        w = openpyxl.Workbook()
        s = w.active
        s.title = "Sheet1"
        s.append(["銀行"])
        s.append(["金融機関", "銀行名等", "店舗情報", None, "東海2件以上"])
        s.append(["コード", None, None, "アプローチ検討", "融資事例報告あり"])
        s.append(["bc0000", "見本金融機関A", None, "○", "○", "見本メモ"])
        s.append(["信用金庫"])
        s.append(["9000", "見本", None, None])
        w.save(path)
        w.close()

    def test_parse_and_preserve_source(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sample.xlsx"
            self.workbook(p)
            before = hashlib.sha256(p.read_bytes()).hexdigest()
            rows = module.read_rows(p)
            self.assertEqual([r["approach"] for r in rows], ["yes", "watch"])
            self.assertEqual(rows[1]["display_name"], "見本信用金庫")
            self.assertTrue(rows[0]["case_report"])
            self.assertEqual(rows[0]["matsuno_notes"], "見本メモ")
            self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), before)

    def test_unknown_mark_and_duplicate_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sample.xlsx"
            self.workbook(p)
            w = openpyxl.load_workbook(p)
            w["Sheet1"].cell(4, 4).value = "unknown"
            w.save(p)
            with self.assertRaises(ValueError):
                module.read_rows(p)
            w["Sheet1"].cell(4, 4).value = "○"
            w["Sheet1"].cell(6, 1).value = "bc0000"
            w.save(p)
            w.close()
            with self.assertRaises(ValueError):
                module.read_rows(p)


if __name__ == "__main__":
    unittest.main()
