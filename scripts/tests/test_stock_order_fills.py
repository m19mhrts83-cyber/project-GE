"""手動約定の記録が、前の約定を消さずに1件ずつ残ること（KPI「実売買の記録」の元）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jarvis_kurashift_stock_order import with_fill  # noqa: E402


def note(qty):
    return {"recorded_at": "t", "source": "test", "last_fill": {"side": "buy", "qty": qty, "price": 1}}


class WithFillTest(unittest.TestCase):
    def test_appends_each_fill_and_keeps_other_fields(self):
        first = with_fill(None, note(1))
        second = with_fill({**first, "broker": "b"}, note(2))
        self.assertEqual([f["qty"] for f in first["fills"]], [1])
        self.assertEqual([f["qty"] for f in second["fills"]], [1, 2])
        self.assertEqual((second["last_fill"]["qty"], second["broker"]), (2, "b"))


if __name__ == "__main__":
    unittest.main()
