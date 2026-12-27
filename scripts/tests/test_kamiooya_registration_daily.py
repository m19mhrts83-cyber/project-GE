"""神大家AIナビ: 登録人数の今日の件数の記録（kamiooya_registration_daily）。データは作り物、外へは出ない。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import kamiooya_application_sync as sync  # noqa: E402
import kamiooya_registration_daily as rd  # noqa: E402

KEY = sync.application_key


class FakeRaimo:
    def approved(self):
        return [{"role": "admin", "member_no": "1", "email": "a@example.test"},   # 管理者は止めない
                {"role": "user", "member_no": "2", "email": "b@example.test"},
                {"role": "user", "member_no": "3", "email": "c@example.test"}]

    def pending(self):
        return [{"role": "user", "member_no": "4", "email": "d@example.test"}]


class RecordTest(unittest.TestCase):
    def run_with(self, ready):
        sqls = []

        def q(sql):
            sqls.append(sql)
            if "to_regclass" in sql:
                return [{"t": ready}]
            if sql == rd.STOPPED_SQL:
                return [{"key_hash": KEY("1", "a@example.test")}, {"key_hash": KEY("3", "c@example.test")}]
            return []

        return rd.record(FakeRaimo(), q, KEY), sqls

    def test_counts_and_upserts_without_personal_data(self):
        line, sqls = self.run_with(True)
        self.assertEqual(line, "登録人数の記録: 全体 4・有効 2・承認待ち 1・停止中 1")
        self.assertIn(",4,2,1,1,now())", sqls[-1])
        self.assertIn("on conflict (day) do update", sqls[-1])
        self.assertNotIn("example.test", line + "".join(sqls))

    def test_without_table_writes_nothing(self):
        line, sqls = self.run_with(False)
        self.assertIn("表がまだ無い", line)
        self.assertEqual(len(sqls), 1)

    def test_failure_does_not_break_the_sync(self):
        class Aa:
            @staticmethod
            def Raimo(_):
                raise SystemExit("未設定")

        self.assertTrue(sync.record_registrations_safely(Aa, None).startswith("登録人数の記録 失敗"))


if __name__ == "__main__":
    unittest.main()
