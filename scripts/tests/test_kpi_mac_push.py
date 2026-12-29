#!/usr/bin/env python3
"""KPI タブの Mac 写し（アイテム366）: プロジェクト進捗の数え方。架空のアイテムだけ。Orca 不要。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kpi_mac_push as m  # noqa: E402

NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=m.JST)
MS = int(NOW.timestamp() * 1000)
DAY = 86_400_000


def it(no, status, title, closed=None, act=None):
    return {"uid": str(no), "number": no, "status": status, "title": title, "description": "",
            "closedAt": closed, "lastActivityAt": act or MS - 5 * DAY}


class LineHealthTest(unittest.TestCase):
    def test_rate_uses_same_base_as_counts(self):
        import json, tempfile
        d = {"textual_rate_pct": 0.0, "decode_seen": 30, "decode_textual": 8, "decode_rate_base": 3,
             "total_placeholder_blocks": 0}
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "h.json"
            f.write_text(json.dumps(d))
            self.assertEqual(m.line_health(f)["textual_rate_pct"], 26.7)
            self.assertEqual(m.line_health(f)["missing_blocks"], 0)


class SpeakerUnsureTest(unittest.TestCase):
    def test_counts_only_and_late(self):
        import json, os, tempfile
        old = {"rows": 200, "named_pct": 60.0, "unsure_pct": 10.0, "unknown_pct": 10.0, "none_pct": 20.0}
        recs = {
            "recNew": {"status": "done", "out": "/x/2030-01-03_0900_recNew.md", "stats": {"rows": 50, "judged": 40, "unsure": 4}},
            "recOld": {"status": "done", "out": "/x/2030-01-02_0900_recOld.md", "stats": old},
            "recBad": {"status": "failed"},
        }
        with tempfile.TemporaryDirectory() as t:
            p, src = Path(t) / "state.json", Path(t) / "src"
            p.write_text(json.dumps({"recordings": recs}))
            for rid, age_h in (("recLate", 48), ("recFresh", 2)):
                (src / rid).mkdir(parents=True)
                for ext in (".opus", ".transcript.jsonl"):
                    f = src / rid / (rid + ext)
                    f.write_text("")
                    ts = NOW.timestamp() - age_h * 3600
                    os.utime(f, (ts, ts))
            r = m.speaker_unsure(p, src, NOW.timestamp())
            self.assertEqual(r["recordings"], [{"day": "2030-01-02", "judged": 160, "unsure": 20},
                                               {"day": "2030-01-03", "judged": 40, "unsure": 4}])
            self.assertEqual((r["total"], r["not_done"], r["late"]), (2, 1, 1))
            self.assertNotIn("rec", json.dumps(r["recordings"]))
            p.write_text("{")
            self.assertIn("error", m.speaker_unsure(p, src))
            self.assertIn("error", m.speaker_unsure(Path(t) / "none.json", src))


class ProjectProgressTest(unittest.TestCase):
    def test_counts(self):
        items = [
            it(900, "in_progress", "入口：架空の台帳"),
            it(901, "done", "アイテム900 の下準備", closed=MS - 3 * DAY),
            it(902, "done", "アイテム900 の古い作業", closed=MS - 30 * DAY),
            it(903, "waiting", "アイテム900 の残り", act=MS - DAY),
            it(904, "canceled", "アイテム900 の取りやめ"),
            it(905, "planned", "関係ない"),
        ]
        p = m.project_progress({"id": "x", "name": "架空", "anchor_item": 900, "match": ["アイテム900"]}, items, NOW)
        self.assertTrue(p["anchor_found"])
        self.assertEqual((p["remaining"], p["done"], p["done_14d"]), (1, 2, 1))
        self.assertEqual(p["item_numbers"], [900, 901, 902, 903])
        self.assertTrue(p["last_moved_at"].startswith("2026-12-07"))

    def test_missing_anchor(self):
        p = m.project_progress({"id": "x", "anchor_item": 1, "match": ["無い言葉"]}, [], NOW)
        self.assertFalse(p["anchor_found"])
        self.assertIsNone(p["last_moved_at"])

    def test_line_health_missing_file(self):
        self.assertIn("error", m.line_health(Path("/nonexistent/x.json")))



class OwnerWaitAllTest(unittest.TestCase):
    """判断待ちの合算（Orca＋デスク）。架空の行だけ。"""

    def desk(self, **o):
        r = {"id": "t1", "lane": "general", "kind": "mail", "subject": "Re: 架空の件", "from_email": "x@example.com",
             "original_body": "", "payload": {}, "created_at": "2026-12-06T12:00:00+09:00"}
        r.update(o)
        return r

    def test_desk_worthy_same_as_screen(self):
        self.assertTrue(m.desk_worthy(self.desk(lane="partner", subject="お知らせ")))
        self.assertTrue(m.desk_worthy(self.desk()))  # Re: で始まる
        self.assertFalse(m.desk_worthy(self.desk(subject="【架空】お知らせ", from_email="info@example.com")))
        self.assertFalse(m.desk_worthy(self.desk(kind="skim", subject="お知らせ")))
        self.assertTrue(m.desk_worthy(self.desk(kind="skim", subject="お支払いエラーのお知らせ")))

    def test_desk_days_skip_vendor_and_bulk(self):
        rows = [self.desk(), self.desk(id="re-vendor-1"), self.desk(payload={"re_vendor_reply": True}),
                self.desk(subject="【架空】お知らせ", from_email="info@example.com"), self.desk(created_at="壊れた")]
        self.assertEqual(m.desk_wait_days(rows, NOW), [2.0])

    def test_desk_days_short_fraction(self):
        # 小数秒が5桁（末尾0が省かれた）行も落とさない（Python 3.9 で手動実行した時）
        rows = [self.desk(created_at="2026-12-06T03:00:00.68633+00:00"), self.desk(created_at="2026-12-06T03:00:00Z")]
        self.assertEqual(m.desk_wait_days(rows, NOW), [2.0, 2.0])

    def test_desk_days_twin_counted_once(self):
        # 取込の経路が違う同じメールは1件。先に届いた方の日数を使う（画面の deskWaitRows と同じ）
        o = {"kind": "mail", "subject": "RE: 募集のご案内", "received_at": "2026/12/05 10:17",
             "original_body": "お世話になります。ご質問の件、ご教示いただきありがとうございました。引き続き募集いたします。"}
        rows = [self.desk(id="b", created_at="2026-12-07T03:00:00Z", **o),
                self.desk(id="a", created_at="2026-12-06T03:00:00Z", **o)]
        self.assertEqual(m.desk_wait_days(rows, NOW), [2.0])

    def test_combined_median(self):
        cw = m.combined_wait([0.5, 4.0], [2.0, 9.0])
        self.assertEqual((cw["value"], cw["n"], cw["over3"], cw["orca_n"], cw["desk_n"]), (3.0, 4, 2, 2, 2))
        self.assertEqual(m.combined_wait([], [])["value"], 0)
        self.assertEqual(m.median([1.0, 2.0]), 1.5)
        self.assertEqual(m.WAIT_ALL_METRIC, "kpi_wait_median_all_days")


if __name__ == "__main__":
    unittest.main()
