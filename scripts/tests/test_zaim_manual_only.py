#!/usr/bin/env python3
"""手動更新だけの口座（自動取得非対応）の選び方と、更新後の判定。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_zaim_online_accounts as oa  # noqa: E402

START = "2026-12-08T20:00:00+0900"


def row(website, *, auto_unsupported=True, notice=None, last_updated=None):
    return {
        "website": website,
        "account": "",
        "auto_unsupported": auto_unsupported,
        "notice": notice,
        "last_updated": last_updated,
    }


class ManualOnlyTest(unittest.TestCase):
    def test_select(self):
        press, held = oa.select_manual_only(
            [
                row("ポイントA"),
                row("銀行B", auto_unsupported=False),
                row("モバイルSuica（JRE ID 非対応）"),
                row("決済C", notice="追加の入力が必要です。"),
            ]
        )
        self.assertEqual([a["website"] for a in press], ["ポイントA"])
        self.assertEqual([a["reason"] for a in held], ["captcha_service", "notice"])

    def test_result(self):
        def judge(**kw):
            return oa.manual_update_result(row("x", **kw), started_at=START)

        self.assertEqual(judge(last_updated="2026-12-08T20:01:00+0900"), "updated")
        self.assertEqual(judge(last_updated="2026-09-01T00:00:00+0900"), "pending")
        self.assertEqual(judge(notice="ログイン項目をご確認ください。"), "needs_human")
        self.assertEqual(oa.manual_update_result(None, started_at=START), "pending")


if __name__ == "__main__":
    unittest.main()
