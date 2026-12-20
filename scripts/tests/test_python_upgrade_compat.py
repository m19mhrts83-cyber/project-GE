"""Python 3.9 → 3.14/3.15 の移行で壊れる書き方が戻ってこないかを見る（アイテム570）。

- argparse の help に裸の % があると 3.14 以降は add_argument の時点で ValueError（3.9 でも --help で落ちる）。
- 年の無い書式（%m/%d など）の strptime は 3.15 から ValueError。
- ai_usage_cli の ISO 日時の読みは 3.9 の fromisoformat が受けない Z・小数秒の桁でも読めること。
"""
import ast
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

SCAN_DIRS = ("scripts", "launchd", "ProgramCode", "215_kamiooya")
# %% か %(name)s 型だけを許す
_OK_PCT = re.compile(r"%(%|\([A-Za-z_]+\)[-#0 +]*\d*(\.\d+)?[diouxXeEfFgGcrsa])")


def _py_files():
    for d in SCAN_DIRS:
        base = ROOT / d
        if base.is_dir():
            yield from base.rglob("*.py")


def _trees():
    for p in _py_files():
        try:
            yield p, ast.parse(p.read_bytes())
        except (SyntaxError, ValueError):
            continue


class PythonUpgradeCompatTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trees = list(_trees())

    def test_argparse_help_has_no_stray_percent(self):
        bad = []
        for p, tree in self.trees:
            for n in ast.walk(tree):
                if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "add_argument":
                    for k in n.keywords:
                        if k.arg != "help":
                            continue
                        for s in ast.walk(k.value):
                            if isinstance(s, ast.Constant) and isinstance(s.value, str) and "%" in _OK_PCT.sub("", s.value):
                                bad.append(f"{p.relative_to(ROOT)}:{s.lineno}")
        self.assertEqual(bad, [], "help の % は %% と書く")

    def test_strptime_constant_format_has_year_with_day(self):
        bad = []
        for p, tree in self.trees:
            for n in ast.walk(tree):
                if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "strptime" and len(n.args) >= 2:
                    fmt = n.args[1]
                    if isinstance(fmt, ast.Constant) and isinstance(fmt.value, str):
                        if "%d" in fmt.value and not any(y in fmt.value for y in ("%Y", "%y", "%G")):
                            bad.append(f"{p.relative_to(ROOT)}:{n.lineno}")
        self.assertEqual(bad, [], "年を付けてから strptime する（3.15 から ValueError）")

    def test_ai_usage_iso_parse_works_on_old_python(self):
        import ai_usage_cli as c

        base = c._parse_ts("2026-12-01T22:00:00+00:00")
        self.assertIsInstance(base, float)
        for s, delta in [
            ("2026-12-01T22:00:00Z", 0),
            ("2026-12-01T22:00:00.5+00:00", 0.5),
            ("2026-12-01T22:00:00.123Z", 0.123),
            ("2026-12-01T22:00:00.1234567+00:00", 0.123456),
        ]:
            self.assertAlmostEqual(c._parse_ts(s), base + delta, places=5, msg=s)
        self.assertIsNone(c._parse_ts("not a date"))


if __name__ == "__main__":
    unittest.main()
