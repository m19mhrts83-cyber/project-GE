"""513 需給・ペルソナ材料係（試運転）: 架空のノートと一時フォルダだけ。ネット・Supabase・Slack には触れない。"""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_demand_persona_trial_513 as m  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 26, 9, 0, tzinfo=JST)
ID_A = "00000000-0000-4000-8000-000000000001"
KEYS = {"JARVIS_SUPABASE_URL": "u", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "k"}

NOTE = """---
type: s3_supply
verdict: go
address: 架空県見本市1丁目
deal_id: {deal}
s5_line: "年代=30代 / 間取り=2LDK / 家賃帯=5-6万 / 駐車場=要 / 層=ファミリー"
rent_conservative_man: 5.0
updated: {updated}
---
## 供給その1
## 需要_統計
## 家賃妥当性
## 内見で確かめること
1. 架空の確認
## ヒアリング確認リスト
1. 架空の質問
"""


class Base(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.pick = self.tmp / "pick"
        self.pick.mkdir()
        self.state = self.tmp / "state"

    def note(self, name="2026-12-20_見本市_見本_S3.md", deal=ID_A, updated="2026-12-20"):
        p = self.pick / name
        p.write_text(NOTE.format(deal=deal, updated=updated), encoding="utf-8")
        return p

    def run_it(self, rows=None, env=KEYS, **kw):
        kw.setdefault("fetch", None if rows is None else (lambda: rows))
        return m.run_trial(self.state, NOW, dict(env), pick_dir=self.pick, **kw)


def deal(stage="viewing", s3=None, id_=ID_A):
    return {"id": id_, "title": "見本", "status": "viewing", "stage": stage,
            "summary_json": {"s3_investigation": s3} if s3 else {}}


S3_SAME = {"source_file": "2026-12-20_見本市_見本_S3.md", "verdict": "go",
           "updated_at": "2026-12-20", "rent_conservative_man": 5.0}


class Trial(Base):
    def test_complete_and_reflected(self):
        self.note()
        r = self.run_it([deal(s3=S3_SAME)])
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["summary"]["notes_with_gaps"], 0)
        self.assertEqual(r["summary"]["reflected"], 1)

    def test_saved_but_not_reflected(self):
        p = self.note()
        before = p.read_bytes()
        rows = [deal()]
        r = self.run_it(rows)
        self.assertEqual(r["summary"]["unreflected"], 1)
        self.assertEqual(rows, [deal()])  # 書かない
        self.assertEqual(p.read_bytes(), before)

    def test_changed_note_is_stale(self):
        self.note()
        r = self.run_it([deal(s3={**S3_SAME, "verdict": "hold"})])
        self.assertEqual(r["summary"]["stale"], 1)

    def test_need_without_material(self):
        self.note()
        r = self.run_it([deal(s3=S3_SAME), deal("replied", id_="x"), deal("candidate", id_="y")])
        self.assertEqual((r["summary"]["need"], r["summary"]["missing_material"]), (2, 1))

    def test_gaps_counted_and_old(self):
        (self.pick / "2026-01-01_見本市_欠け_S3.md").write_text(
            "---\ntype: s3_supply\nupdated: 2026-01-01\n---\n本文\n", encoding="utf-8")
        r = self.run_it(use_db=False)
        gaps = {k: v for s in r["steps"] if s["step"] in ("n03", "n04", "n05") for k, v in s["gaps"].items()}
        self.assertIn("供給の件数", gaps)
        self.assertIn("古い(90日超)", gaps)
        self.assertIn("ペルソナの行なし", gaps)

    def test_unparsed_heading_is_separated_from_missing(self):
        p = self.note()
        p.write_text(p.read_text(encoding="utf-8").replace("## ヒアリング確認リスト", "### ヒアリング確認（仲介向け）"),
                     encoding="utf-8")
        r = self.run_it(use_db=False)
        n04 = next(s for s in r["steps"] if s["step"] == "n04")
        self.assertEqual(n04["gaps"], {"ヒアリング質問が台帳に写らない形": 1})

    def test_no_db_is_partial_not_zero(self):
        self.note()
        r = self.run_it(env={})
        self.assertEqual(r["status"], "partial")
        self.assertIsNone(r["summary"]["unreflected"])
        self.assertIn("未確認", r["steps"][-1]["text"])

    def test_zero_notes_is_failed(self):
        r = self.run_it([deal()])
        self.assertEqual(r["status"], "failed")
        self.assertEqual(r["steps"][-1]["would_post"], "#ops")

    def test_db_error_is_failed(self):
        self.note()

        def boom():
            raise RuntimeError("down")

        r = self.run_it(fetch=boom)
        self.assertEqual(r["status"], "failed")
        self.assertIsNone(r["summary"]["missing_material"])

    def test_stop_switch(self):
        r = self.run_it(env={"JARVIS_DEMAND_PERSONA_513_DISABLE": "1"})
        self.assertEqual(r["status"], "skipped_disabled")

    def test_sample_and_logs(self):
        code = m.main(["trial", "--sample", "--state-dir", str(self.state), "--now", NOW.isoformat()])
        self.assertEqual(code, 0)
        runs = list((self.state / "runs").glob("*.json"))
        self.assertEqual(len(runs), 1)
        self.assertFalse((self.state / "latest.json").exists())
        data = json.loads(runs[0].read_text(encoding="utf-8"))
        self.assertEqual(data["summary"]["missing_material"], 1)

    def test_summary_has_no_property_names(self):
        self.note()
        r = self.run_it([deal()])
        self.assertNotIn("見本市", m.format_summary(r))
        self.assertNotIn("見本市", r["steps"][-1]["text"])


if __name__ == "__main__":
    unittest.main()
