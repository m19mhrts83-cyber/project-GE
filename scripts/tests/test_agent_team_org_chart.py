"""組織図の骨組み（社員フォルダ・registry・Orca のボット一覧から作る）の決まりを確かめる。AI・Git は呼ばない。"""
import json
import tempfile
import unittest
from pathlib import Path

from scripts import agent_team_org_chart as oc

REGISTRY = {
    "team_lead": {"id": "000", "name": "大佐", "role": "束ね"},
    "departments": {"100": {"name": "見守り室"}, "200": {"name": "文面室"}},
    "agents": {"111": {"name": "A係", "status": "運用確認"}, "112": {"name": "B係"}, "211": {"name": "C係"}},
}
ORCA = {
    "bots": [
        {"code": "100", "nickname": "い隊長", "kind": "captain", "room": "100"},
        {"code": "000", "nickname": "大佐", "kind": "team_lead", "room": ""},
        {"code": "001", "nickname": "専門A", "kind": "specialist", "area": "教育"},
    ]
}
ADVISORS = [{"id": "banto", "name": "番頭", "tool": "Muse", "role": "相談役"}]


def make_hub(root: Path, layout: dict[str, list[str]]) -> Path:
    hub = root / "hub"
    for room, members in layout.items():
        (hub / room).mkdir(parents=True)
        (hub / room / "00_状態ボード.md").write_text("x", encoding="utf-8")
        for m in members:
            (hub / room / m).mkdir()
    return hub


class OrgChartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.hub = make_hub(Path(self.tmp.name), {"100_見守り室": ["111_A係", "112_B係", "docs"], "200_文面室": ["211_C係"]})

    def org(self, hub=None, registry=REGISTRY, orca=ORCA):
        return oc.build_org(oc.scan_folders(hub or self.hub), registry, orca, ADVISORS)

    def test_scan_counts_only_member_folders(self):
        f = oc.scan_folders(self.hub)
        self.assertEqual(sorted(f), ["100", "200"])
        self.assertEqual(sorted(f["100"]["members"]), ["111", "112"])  # docs・00_ のファイルは社員ではない

    def test_layers_from_sources(self):
        org = self.org()
        self.assertEqual(org["lead"]["name"], "大佐")
        self.assertEqual([s["code"] for s in org["specialists"]], ["001"])
        self.assertEqual(org["advisors"][0]["name"], "番頭")
        r100, r200 = org["rooms"]
        self.assertEqual(r100["captain"], {"code": "100", "name": "い隊長"})
        self.assertIsNone(r200["captain"])
        self.assertEqual([m["name"] for m in r100["members"]], ["A係", "B係"])
        self.assertEqual(org["counts"], {"rooms": 2, "members": 3, "captains": 1, "specialists": 1, "advisors": 1})
        # 段階（status）は骨組みに入れない（画面が agentTeam.json から重ねる）
        self.assertNotIn("運用確認", json.dumps(org, ensure_ascii=False))

    def test_same_sources_same_output(self):
        self.assertEqual(oc.render(self.org(), []), oc.render(self.org(), []))

    def test_added_and_removed_make_one_line(self):
        prev = self.org()
        hub2 = make_hub(Path(self.tmp.name) / "b", {"100_見守り室": ["111_A係", "113_新係"], "200_文面室": ["211_C係"]})
        reg2 = {**REGISTRY, "agents": {**REGISTRY["agents"], "113": {"name": "D係"}}}
        orca2 = {"bots": ORCA["bots"] + [{"code": "002", "nickname": "専門B", "kind": "specialist"}]}
        cur = self.org(hub2, reg2, orca2)
        d = oc.diff_roster(prev, cur)
        self.assertEqual([(r["kind"], r["id"]) for r in d["added"]], [("member", "113"), ("specialist", "002")])
        self.assertEqual([(r["kind"], r["id"]) for r in d["removed"]], [("member", "112")])
        line = oc.change_line(d)
        self.assertEqual(line, "組織図の増減: 社員 +1（113 D係）／−1（112 B係）／スペシャリスト +1（002 専門B）")
        self.assertNotIn("\n", line)

    def test_no_change_is_no_line(self):
        d = oc.diff_roster(self.org(), self.org())
        self.assertFalse(oc.has_change(d))
        self.assertEqual(oc.change_line(d), "")

    def test_status_change_is_not_a_change(self):
        reg2 = {**REGISTRY, "agents": {**REGISTRY["agents"], "111": {"name": "A係", "status": "運用"}}}
        self.assertFalse(oc.has_change(oc.diff_roster(self.org(), self.org(registry=reg2))))

    def test_move_and_rename(self):
        hub2 = make_hub(Path(self.tmp.name) / "c", {"100_見守り室": ["111_A係"], "200_文面室": ["211_C係", "112_B係"]})
        reg2 = {**REGISTRY, "agents": {**REGISTRY["agents"], "211": {"name": "C係（改）"}}}
        d = oc.diff_roster(self.org(), self.org(hub2, reg2))
        self.assertEqual([(r["id"], r["from"], r["to"]) for r in d["moved"]], [("112", "100", "200")])
        self.assertEqual([(r["id"], r["from"]) for r in d["renamed"]], [("211", "C係")])
        self.assertIn("移動 112 B係（100→200）", oc.change_line(d))

    def test_folder_without_registry_is_kept_and_flagged(self):
        hub2 = make_hub(Path(self.tmp.name) / "d", {"100_見守り室": ["111_A係", "112_B係", "119_まだ登録なし係"], "200_文面室": ["211_C係"]})
        org = self.org(hub2)
        m = [x for x in org["rooms"][0]["members"] if x["id"] == "119"][0]
        self.assertEqual((m["name"], m["registered"]), ("まだ登録なし係", False))
        self.assertEqual(org["mismatch"]["folder_only"], ["119"])
        reg2 = {**REGISTRY, "agents": {**REGISTRY["agents"], "299": {"name": "フォルダなし係"}}}
        self.assertEqual(self.org(registry=reg2)["mismatch"]["registry_only"], ["299"])


if __name__ == "__main__":
    unittest.main()
