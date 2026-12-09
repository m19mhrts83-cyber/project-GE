#!/usr/bin/env python3
"""Zaim 口座設定ページの表示・非表示（アイテム366）。架空の HTML だけ。ネットワーク・Playwright 不要。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_zaim_online_accounts as zo  # noqa: E402


def _row(name: str, restore: bool = False) -> str:
    action = '<form action="/accounts/1/restore"><input type="submit" value="復元"></form>' if restore else '<a href="/accounts/1">編集</a>'
    return f"<tr>\n<td>\n{name}\n</td>\n<td class=\"action\">{action}</td>\n</tr>"


HTML = (
    "<table><tbody><tr><th>名称</th><th>操作</th></tr>"
    + _row("★架空銀行A 本店")
    + _row("架空カードB プラチナ")
    + _row("架空長い名前のカード プレミ...")
    + _row("架空ポイント")
    + "</tbody></table>"
    + '<div id="hidden_categories" style="display: none;"><table><tbody>'
    + _row("架空銀行E(廃止)", True)
    + _row("架空カードB 旧カード", True)
    + _row("架空ポイント", True)
    + "</tbody></table></div>"
)


def acc(website: str, account: str = "") -> dict:
    return {"website": website, "account": account}


class VisibilityTest(unittest.TestCase):
    def test_parse(self):
        v = zo.parse_accounts_visibility(HTML)
        self.assertEqual(v["visible"], ["★架空銀行A 本店", "架空カードB プラチナ", "架空長い名前のカード プレミ...", "架空ポイント"])
        self.assertEqual(v["hidden"], ["架空銀行E(廃止)", "架空カードB 旧カード", "架空ポイント"])

    def test_unreadable_without_hidden_section(self):
        self.assertIsNone(zo.parse_accounts_visibility("<table><tr><td>x</td></tr></table>"))
        self.assertIsNone(zo.parse_accounts_visibility(""))
        rows = [acc("架空銀行E", "架空銀行E(廃止)")]
        check = zo.apply_visibility(rows, None)
        self.assertEqual(check["status"], "unreadable")
        self.assertNotIn("hidden", rows[0])  # 読めない時は印を付けない（非表示0件と区別する）

    def test_apply(self):
        rows = [
            acc("架空銀行A", "★架空銀行A 本店"),
            acc("架空銀行E", "架空銀行E(廃止)"),
            acc("架空カードB", "架空カードB 旧カードほか2件"),
            acc("架空ポイント"),  # 表示中と非表示の両方に同じ名前 → 表示中を優先
            acc("架空長い", "架空長い名前のカード プレミアム会員"),
        ]
        check = zo.apply_visibility(rows, zo.parse_accounts_visibility(HTML))
        self.assertEqual(check["status"], "ok")
        self.assertEqual(check["hidden_accounts"], 1)
        self.assertEqual([r["hidden"] for r in rows], [False, True, False, False, False])
        self.assertEqual([r["hidden_partial"] for r in rows], [False, False, True, False, False])


class EnsureVisibilityTest(unittest.TestCase):
    def test_fills_from_saved_page(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "accounts_latest.html"
            p.write_text(HTML, encoding="utf-8")
            snap = {"status": "ok", "accounts": [acc("架空銀行E", "架空銀行E(廃止)"), acc("架空銀行A", "★架空銀行A 本店")]}
            out = zo.ensure_visibility(snap, p)
            self.assertEqual(out["hidden_check"]["status"], "ok")
            self.assertEqual(out["hidden_check"]["source"], "saved_accounts_page")
            self.assertEqual([a["hidden"] for a in out["accounts"]], [True, False])

    def test_keeps_existing_check_and_missing_file(self):
        snap = {"status": "ok", "accounts": [acc("x", "x")], "hidden_check": {"status": "ok"}}
        self.assertIs(zo.ensure_visibility(snap, Path("/nonexistent")), snap)
        snap2 = {"status": "ok", "accounts": [acc("x", "x")]}
        out = zo.ensure_visibility(snap2, Path("/nonexistent/a.html"))
        self.assertNotIn("hidden_check", out)
        self.assertNotIn("hidden", out["accounts"][0])


if __name__ == "__main__":
    unittest.main()
