"""室ごとの台帳（review_log と段階の変化から作る）の決まりを確かめる。AI・Git は呼ばない（PR は差し替え）。"""
import json
import tempfile
import unittest
from pathlib import Path

from scripts import agent_team_room_ledger as rl

ORG = {
    "lead": {"code": "000", "name": "シャア大佐"},
    "rooms": [
        {"id": "100", "name": "見守り室", "has_folder": True, "captain": {"code": "100", "name": "い隊長"}},
        {"id": "200", "name": "文面室", "has_folder": True, "captain": None},
        {"id": "400", "name": "止め室", "has_folder": True, "captain": None},
    ],
}
TEAM = {"departments": [{"id": "100"}, {"id": "200"}, {"id": "400", "status": "停止", "moved_to": "000"}]}
CHANGES = {
    "weeks": [
        {"week_start": "2026-11-30", "week_end": "2026-12-06", "changes": [
            {"kind": "created", "id": "117", "name": "調査係", "from": "", "to": "設計中"},
            {"kind": "stopped", "id": "411", "name": "取込係", "from": "候補", "to": "停止", "reason": "000へ統合"},
        ]},
    ]
}


def flow(room, member, name, log):
    return {"room": room, "member": member, "member_name": name, "path": f"docs/x/{member}/flow.json", "review_log": log}


def no_pr(path, change):
    return ""


class LedgerTest(unittest.TestCase):
    def build(self, flows, prev=None, pr_lookup=no_pr):
        return rl.build(flows, CHANGES, ORG, TEAM, {"117": "100", "411": "400"}, prev or {}, set(), pr_lookup=pr_lookup, repo="https://github.com/o/r")

    def room(self, data, rid):
        return next(r for r in data["rooms"] if r["id"] == rid)

    def test_full_row_and_order(self):
        flows = [flow("100", "117", "調査係", [
            {"date": "2026-12-06", "change": "主体を埋めた", "decided_by": "松野さん", "why": "規則で決めた"},
            {"date": "2026-12-06", "change": "設計v3を反映", "decided_by": "松野さん", "why": "チャッピーと話して決めた", "pr": "867"},
        ])]
        r100 = self.room(self.build(flows), "100")
        # 同じ日なら見直しの行が先、後から書いた行が先
        self.assertEqual(r100["rows"][0]["change"], "設計v3を反映")
        self.assertEqual(r100["rows"][0]["pr"], "867")
        self.assertEqual(r100["rows"][2]["kind"], "stage")
        self.assertEqual(r100["counts"]["missing"], 0)
        self.assertEqual(r100["watcher"], "隊長 い隊長")

    def test_missing_counted(self):
        flows = [flow("200", "211", "文面係", [{"date": "2026-12-01", "change": "直した", "by": "Claude"}])]
        r200 = self.room(self.build(flows), "200")
        self.assertEqual(r200["counts"]["missing"], 1)
        self.assertEqual(r200["missing"][0]["lack"], ["誰の決定で", "なぜ"])
        self.assertIn("大佐", r200["watcher"])

    def test_stopped_room_is_out_of_scope(self):
        flows = [flow("400", "412", "止め係", [{"date": "2026-11-01", "change": "直した"}])]
        r400 = self.room(self.build(flows), "400")
        self.assertTrue(r400["stopped"])
        self.assertEqual(r400["counts"]["missing"], 0)
        self.assertIn("対象外", r400["watcher"])
        self.assertIn("止めた", r400["rows"][0]["change"] + r400["rows"][1]["change"])

    def test_sensitive_rows_hidden(self):
        flows = [flow("100", "117", "調査係", [
            {"date": "2026-12-02", "change": "価格 3,000万円 の物件で試した", "decided_by": "松野さん", "why": "x"},
            {"date": "2026-12-03", "change": "連絡先 090-3829-4617 を使う", "decided_by": "松野さん", "why": "x"},  # public-ok: 隠すことを確かめる架空の番号
        ])]
        r100 = self.room(self.build(flows), "100")
        self.assertEqual(len(r100["hidden"]), 2)
        self.assertFalse(any(r["kind"] == "review" for r in r100["rows"]))
        md = rl.render_md(r100, "https://github.com/o/r")
        self.assertNotIn("3,000万円", md)
        self.assertNotIn("3829", md)

    def test_unreadable_flow_reported(self):
        f = flow("100", "118", "台帳係", None)
        r100 = self.room(self.build([f]), "100")
        self.assertEqual(r100["unreadable"][0]["member"], "118")

    def test_pr_lookup_and_url(self):
        flows = [flow("100", "117", "調査係", [{"date": "2026-12-06", "change": "設計v3", "decided_by": "a", "why": "b"}])]
        r100 = self.room(self.build(flows, pr_lookup=lambda p, c: "867"), "100")
        md = rl.render_md(r100, "https://github.com/o/r")
        self.assertIn("[#867](https://github.com/o/r/pull/867)", md)
        self.assertIn(rl.BEGIN, md)
        self.assertIn("手で直さない", md)
        self.assertEqual(rl.pr_number("https://github.com/o/r/pull/12"), "12")
        self.assertEqual(rl.pr_number("#5"), "5")
        self.assertEqual(rl.pr_number(""), "")

    def test_stage_rows_kept_from_previous(self):
        prev = {"rooms": [{"id": "100", "rows": [{"member": "113", "member_name": "古係", "kind": "stage", "stage": "up", "date": "2026-08-02",
                                                  "week_start": "2026-07-27", "change": "段階: 格上げ（候補→設計中）", "decided_by": "", "why": "", "by": "", "pr": "", "missing": []}]}]}
        r100 = self.room(self.build([], prev=prev), "100")
        self.assertTrue(any(r["member"] == "113" for r in r100["rows"]))

    def test_deterministic(self):
        flows = [flow("100", "117", "調査係", [{"date": "2026-12-06", "change": "a", "decided_by": "b", "why": "c"}])]
        a, b = self.build(flows), self.build(flows)
        self.assertEqual(rl.render_json(a), rl.render_json(b))
        prev = json.loads(rl.render_json(a))
        self.assertEqual(rl.render_json(self.build(flows, prev=prev)), rl.render_json(a))

    def test_scan_flows_reads_folders(self):
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td) / "docs" / "AIエージェントチーム"
            m = hub / "100_見守り室" / "117_調査係"
            m.mkdir(parents=True)
            (m / "flow.json").write_text(json.dumps({"review_log": [{"date": "2026-12-06", "change": "x"}]}), encoding="utf-8")
            bad = hub / "100_見守り室" / "118_台帳係"
            bad.mkdir()
            (bad / "flow.json").write_text("{", encoding="utf-8")
            got = rl.scan_flows(hub)
            self.assertEqual([g["member"] for g in got], ["117", "118"])
            self.assertIsNone(got[1]["review_log"])


if __name__ == "__main__":
    unittest.main()
