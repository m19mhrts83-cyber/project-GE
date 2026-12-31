#!/usr/bin/env python3
"""同意し直しの日が画面の写しの取得日と同じ日かそれより後なら、その写しの古い最終更新で止まり扱いにしない（アイテム827）。架空の値だけ。"""
from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "tests"))

import jarvis_zaim_bank_sync_check as chk  # noqa: E402
import jarvis_zaim_online_accounts as zo  # noqa: E402
from test_zaim_bank_sync_online import _bar, _row  # noqa: E402

JST = zo.JST
FETCHED = datetime(2026, 12, 31, 13, 46, 0, tzinfo=JST)  # 写しの取得（同意し直しの日の昼）


class AfterConsentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name) / "2026年度"
        base.mkdir()
        with (base / "Zaim.2026年度.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["日付", "支払元", "入金先"])
            w.writeheader()
            w.writerow({"日付": "2026-12-30", "支払元": "★テスト銀行B", "入金先": "-"})
        self.cfg = {
            "csv_base_dir": self.tmp.name,
            "default_stale_days": 14,
            "accounts": [{"id": "z", "label": "持株", "match": "テスト持株", "stale_days": 10}],
        }

    def online(self, updated="最終更新：2026年12月09日 14:28:26", fetched=FETCHED, **kw):
        rows = zo.parse_online_accounts_html(
            _bar("3日以内に更新予定") + "<table><tbody>" + _row("g", "テスト持株", "", updated, **kw) + "</tbody></table>"
        )
        return (rows, fetched, {"status": "ok", "fetched_at": fetched.isoformat()})

    def state(self, res):
        return {r["id"]: (r["status"], r["sync_state"]) for k in ("stale", "ok") for r in res[k]}

    def test_without_a_consent_day_an_old_update_is_stale_as_before(self):
        res = chk.evaluate(self.cfg, 2026, self.online(), {})
        self.assertEqual(self.state(res)["z"], ("stale", chk.SYNC_STOPPED))
        self.assertEqual(res["after_consent"], [])

    def test_consent_on_the_snapshot_day_or_later_is_not_stale(self):
        for day in (date(2026, 12, 31), date(2027, 1, 2)):
            res = chk.evaluate(self.cfg, 2026, self.online(), {"z": day})
            self.assertEqual(self.state(res)["z"], ("ok", chk.SYNC_AFTER_CONSENT), day)
            self.assertEqual((res["stale"], res["missing"], res["after_consent"]), ([], [], ["z"]))
            self.assertIn("同意し直し後の写し待ち 1件", res["summary"])
            self.assertIn("次の写しで判定する", res["detail"])
            self.assertNotIn("連携が止まっていそう", res["detail"])
            self.assertEqual(res["level"], "ok")

    def test_a_snapshot_taken_after_the_consent_day_is_judged_normally(self):
        fetched = datetime(2027, 1, 1, 9, 0, 0, tzinfo=JST)
        res = chk.evaluate(self.cfg, 2026, self.online(fetched=fetched), {"z": date(2026, 12, 31)})
        self.assertEqual(self.state(res)["z"], ("stale", chk.SYNC_STOPPED))  # 同意のあとに取った写しがまだ古い＝本当に止まり

    def test_a_reauth_or_error_display_is_never_hidden_by_the_consent_day(self):
        res = chk.evaluate(
            self.cfg, 2026,
            self.online("最終更新：2026年12月09日 14:28:26", notice="ログインの有効期限が切れました", faq="連携できない"),
            {"z": date(2026, 12, 31)},
        )
        self.assertEqual(self.state(res)["z"], ("stale", chk.SYNC_NEEDS_REAUTH))

    def test_a_fresh_update_is_normal_and_not_marked(self):
        res = chk.evaluate(self.cfg, 2026, self.online("最終更新：2026年12月31日 13:58:00"), {"z": date(2026, 12, 31)})
        self.assertEqual(self.state(res)["z"], ("ok", chk.SYNC_ALIVE))
        self.assertEqual(res["after_consent"], [])

    def test_consent_days_come_only_from_owner_or_bot_records(self):
        import jarvis_zaim_consent_ledger as L

        ledger = {"accounts": {
            "a": {"granted_at": "2026-12-31", "granted_by": "owner"},
            "b": {"granted_at": "2026-12-30", "granted_by": "bot"},
            "c": {"granted_at": "2026-12-29", "granted_by": "unknown"},
            "d": {"granted_at": None, "granted_by": "owner"},
        }}
        orig = L.load_ledger
        L.load_ledger = lambda *a, **k: ledger
        try:
            self.assertEqual(chk.load_consent_days(), {"a": date(2026, 12, 31), "b": date(2026, 12, 30)})
            L.load_ledger = lambda *a, **k: (_ for _ in ()).throw(L.LedgerError("ledger_unreadable"))
            self.assertEqual(chk.load_consent_days(), {})  # 台帳が読めなければ従来の判定
        finally:
            L.load_ledger = orig


if __name__ == "__main__":
    unittest.main()
