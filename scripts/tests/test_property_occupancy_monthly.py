"""118 号室入居台帳: 送金明細での月の確定とメール予兆のぶれ対策（金額・名前は架空）。"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_property_occupancy_monthly as mon  # noqa: E402

TCELL_OCT = """家賃 共益費 町内会費
101 9月28日 ¥11,000 2026年10月 ¥10,000 ¥1,000 ¥11,000
102 9月30日 ¥11,000 2026年10月 ¥10,000 ¥1,000 ¥11,000
"""
TCELL_NOV = """101 10月28日 ¥9,000 2026年11月 ¥8,000 ¥1,000 ¥9,000 11月27日　退去
102 10月30日 ¥11,000 2026年11月 ¥10,000 ¥1,000 ¥11,000
(2026年11月分）
"""
TCELL_DEC = """101
102 11月30日 ¥11,000 2026年12月 ¥10,000 ¥1,000 ¥11,000
"""


def rows_for(text: str, folder: str) -> list[dict]:
    return mon.parse_tcell_status(text, "x.pdf", folder, "bldg-c")


class TcellParseTest(unittest.TestCase):
    def test_paid_moveout_blank(self) -> None:
        oct_rows = rows_for(TCELL_OCT, "2026-10-05")
        self.assertEqual({r["room"]: r["state"] for r in oct_rows}, {"101": "paid", "102": "paid"})
        self.assertEqual(oct_rows[0]["ym"], "2026-10")
        nov = {r["room"]: r for r in rows_for(TCELL_NOV, "2026-11-05")}
        self.assertEqual(nov["101"]["state"], "moveout")
        self.assertEqual(nov["101"]["moveout_on"], "2026-11-27")
        dec = {r["room"]: r for r in rows_for(TCELL_DEC, "2026-12-05")}
        self.assertEqual(dec["101"]["state"], "blank")
        self.assertEqual(dec["101"]["ym"], "2026-12")

    def test_header_month_with_mixed_brackets_wins_over_rows(self) -> None:
        # 行の年月が前の月に寄っていても、見出し（全角と半角の括弧が混ざる）の月を使う
        text = (
            "101 11月28日 ¥11,000 2026年11月 ¥11,000\n102 11月29日 ¥11,000 2026年11月 ¥11,000\n"
            "103 11月30日 ¥11,000 2026年11月 ¥11,000\n（2026年12月分)\n"
        )
        self.assertEqual({r["ym"] for r in rows_for(text, "2026-12-05")}, {"2026-12"})
        text_full = text.replace("（2026年12月分)", "（2026年12月分）")
        self.assertEqual({r["ym"] for r in rows_for(text_full, "2026-12-05")}, {"2026-12"})

    def test_tie_without_header_takes_newer_month_every_run(self) -> None:
        # 見出しが無く行の年月が同数の時は新しい月。起動ごとのハッシュの種で変わらないことを子プロセスで確かめる
        import subprocess

        text = "101 11月28日 ¥11,000 2026年11月 ¥11,000\n102 11月30日 ¥11,000 2026年12月 ¥11,000\n"
        self.assertEqual({r["ym"] for r in rows_for(text, "2026-12-05")}, {"2026-12"})
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); import jarvis_property_occupancy_monthly as m; "
            "print(m.parse_tcell_status(sys.argv[2], 'x.pdf', None, None)[0]['ym'])"
        )
        scripts = str(Path(__file__).resolve().parents[1])
        got = set()
        for seed in ("1", "2", "3", "4"):
            env = {"PYTHONHASHSEED": seed, "PATH": "/usr/bin:/bin"}
            out = subprocess.run([sys.executable, "-c", code, scripts, text], env=env, capture_output=True, text=True, check=True)
            got.add(out.stdout.strip())
        self.assertEqual(got, {"2026-12"})


class DecideTest(unittest.TestCase):
    def _all_rows(self) -> list[dict]:
        return rows_for(TCELL_OCT, "2026-10-05") + rows_for(TCELL_NOV, "2026-11-05") + rows_for(TCELL_DEC, "2026-12-05")

    def _rows(self, room: str, upto: str) -> list[dict]:
        return [r for r in self._all_rows() if r["room"] == room and r["ym"] <= upto]

    def test_actual_case_oct_nov_occupied_dec_vacant(self) -> None:
        # 10月: 入居のまま
        d = mon.decide_unit("bldg-c-101", self._rows("101", "2026-10"), "occupied", [], date(2026, 10, 20))
        self.assertEqual((d["action"], d["target"]), ("none", "occupied"))
        # 11月: 退去日前は退去月＝入居
        d = mon.decide_unit("bldg-c-101", self._rows("101", "2026-11"), "occupied", [], date(2026, 11, 10))
        self.assertEqual((d["action"], d["target"]), ("none", "occupied"))
        # 退去日を過ぎたら空室（明細の退去記載が根拠＝自動）
        d = mon.decide_unit("bldg-c-101", self._rows("101", "2026-11"), "occupied", [], date(2026, 11, 28))
        self.assertEqual((d["action"], d["target"]), ("apply", "vacant"))
        # 12月: 空欄＋前月の退去 → 空室（自動）
        d = mon.decide_unit("bldg-c-101", self._rows("101", "2026-12"), "occupied", [], date(2026, 12, 6))
        self.assertEqual((d["action"], d["target"]), ("apply", "vacant"))
        self.assertEqual(d["event_on"], "2026-11-27")
        # 他の部屋は入居のまま
        d = mon.decide_unit("bldg-c-102", self._rows("102", "2026-12"), "occupied", [], date(2026, 12, 6))
        self.assertEqual(d["action"], "none")

    def test_blank_without_evidence_goes_to_confirm(self) -> None:
        rows = [r for r in rows_for(TCELL_DEC, "2026-12-05") if r["room"] == "101"]
        d = mon.decide_unit("bldg-c-101", rows, "occupied", [], date(2026, 12, 6))
        self.assertEqual((d["action"], d["target"]), ("confirm", "vacant"))
        d = mon.decide_unit("bldg-c-101", rows, "occupied", ["2026-11-20"], date(2026, 12, 6))
        self.assertEqual(d["action"], "apply")

    def test_paid_after_vacant_means_moved_in(self) -> None:
        rows = [r for r in rows_for(TCELL_DEC, "2026-12-05") if r["room"] == "102"]
        d = mon.decide_unit("bldg-c-102", rows, "vacant", [], date(2026, 12, 6))
        self.assertEqual((d["action"], d["target"]), ("apply", "occupied"))

    def test_stale_statement_does_not_change(self) -> None:
        rows = [r for r in rows_for(TCELL_DEC, "2026-12-05") if r["room"] == "101"]
        d = mon.decide_unit("bldg-c-101", rows, "occupied", [], date(2027, 4, 1))
        self.assertEqual(d["action"], "stale")

    def test_decided_key_is_not_asked_again(self) -> None:
        units = [{"id": "bldg-c-101", "status": "occupied"}]
        rows = [r for r in rows_for(TCELL_DEC, "2026-12-05") if r["room"] == "101"]
        plan = mon.build_plan(units, rows, [], [{"key": "bldg-c-101|2026-12", "decision_id": "occ-1"}], date(2026, 12, 6))
        self.assertEqual(plan[0]["action"], "decided")


class OtherStatementsTest(unittest.TestCase):
    def test_leaf_rows(self) -> None:
        text = "2026/09105見本 10,000 1,000 11,000\n2026/09202見本 10,000 1,000 11,000\n"
        rows = mon.parse_leaf_status(text, "x.pdf", "2026-09", "bldg-a")
        self.assertEqual([(r["room"], r["state"]) for r in rows], [("105", "paid"), ("202", "paid")])

    def test_minitech_blocks(self) -> None:
        text = (
            "2026年 7月　　　◇◇　送金のご案内\n"
            "101 見本\n"
            "102 （ 家主様管理 ）\n"
            "103 見本 ２６.０７ 家賃 10,000\n"
            "105 （ 見本 ）\n"
            "201 空室\n"
        )
        rows = {r["room"]: r["state"] for r in mon.parse_minitech_status(text, "x.pdf", None, "bldg-a")}
        self.assertEqual(rows, {"101": "tenant_no_payment", "103": "paid", "201": "vacant_marked"})

    def test_photo_json(self) -> None:
        data = {"source": "homeplanner_photo", "ym": "2026-08", "property_id": "bldg-b",
                "rooms": [{"room": "101", "rent_yen": 10000}, {"room": "102", "rent_yen": None, "remark": "空室"}]}
        rows = {r["room"]: r["state"] for r in mon.photo_status(data, "p.json")}
        self.assertEqual(rows, {"101": "paid", "102": "vacant_marked"})


class MailSignalTest(unittest.TestCase):
    def setUp(self) -> None:
        import jarvis_property_occupancy_from_mail as mail

        self.mail = mail
        self.name_ii = mail.PROPERTY_PATTERNS[0][2]
        self.name_i = mail.PROPERTY_PATTERNS[1][2]

    def test_reply_dedupe_key(self) -> None:
        k1 = self.mail.signal_dedupe_key("a", "202", "vacant", "【件名】202号室 退去連絡")
        k2 = self.mail.signal_dedupe_key("a", "202", "vacant", "Re: RE: 【件名】202号室　退去連絡")
        self.assertEqual(k1, k2)

    def test_two_buildings_subject_rooms(self) -> None:
        subject = f"【{self.name_i}】202号室／【{self.name_ii}】205号室　募集状況のご連絡（審査中）"
        pairs = {(p, r) for p, _, r in self.mail.extract_room_property_pairs(subject)}
        self.assertEqual(pairs, {("grandole-i", "202"), ("grandole-ii", "205")})

    def test_screening_is_not_vacant(self) -> None:
        subject = f"【{self.name_i}】202号室　募集状況のご連絡（審査中）"
        body = f"{self.name_i} 202号室：現在1件、入居審査中です。ご案内・内見は歓迎です。"
        et, conf = self.mail.classify_event_for_room(subject, body, "grandole-i", "202")
        self.assertEqual(et, "applied")
        self.assertNotEqual(et, "vacant")


if __name__ == "__main__":
    unittest.main()
