"""318 Todoist消化係の flow.json が実装と食い違っていないか（AI・外部は呼ばない）。

2026-12-21 実物照合版（アイテム520）: 工程の実行者に書いた関数・スクリプトが実在すること、
未記入が残っていないこと、仮置きの工程・未決の項目が消えていないことを確かめる。
"""
import ast
import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FLOW = REPO / "docs/AIエージェントチーム/300_品質・タスク運用管理室/318_Todoist消化係/flow.json"
ACTORS = {"人", "AI", "プログラム", "外部サービス"}
FIELDS = ("executor", "trigger", "input", "output", "success", "failure", "implementation", "evidence")
REF = re.compile(r"(jarvis_todoist_318_[a-z_]+)\.(?!py\b|sh\b)([a-z_]+)")
SCRIPT = re.compile(r"((?:scripts|launchd)/[A-Za-z0-9_]+\.(?:py|sh))")


def defined_names(module):
    tree = ast.parse((REPO / "scripts" / (module + ".py")).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}


class Flow318Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.flow = json.loads(FLOW.read_text(encoding="utf-8"))
        cls.nodes = {n["id"]: n for n in cls.flow["nodes"]}

    def test_numbers_and_edges(self):
        self.assertEqual([n["number"] for n in self.flow["nodes"]], list(range(1, 17)))
        for e in self.flow["edges"]:
            self.assertIn(e["from"], self.nodes)
            self.assertIn(e["to"], self.nodes)
        # どの工程も線でつながっている
        touched = {e["from"] for e in self.flow["edges"]} | {e["to"] for e in self.flow["edges"]}
        self.assertEqual(touched, set(self.nodes))
        # 本人の答えは翌朝に読み戻す線がある（無条件の繰り返しにしない）
        nxt = [e for e in self.flow["edges"] if e["kind"] == "next_run"]
        self.assertTrue(nxt and all(e["condition"] for e in nxt))

    def test_every_node_filled(self):
        for n in self.flow["nodes"]:
            self.assertIn(n["actor"], ACTORS, n["id"])
            for k in FIELDS:
                self.assertTrue(n.get(k) and "未記入" not in n[k], (n["id"], k))

    def test_executor_refs_exist(self):
        cache = {}
        for n in self.flow["nodes"]:
            for mod, name in REF.findall(n["executor"]):
                names = cache.setdefault(mod, defined_names(mod))
                self.assertIn(name, names, (n["id"], mod, name))
            for path in SCRIPT.findall(n["executor"]):
                self.assertTrue((REPO / path).exists(), (n["id"], path))

    def test_provisional_and_open_items_stay_visible(self):
        # 2026-12-21 松野さんの答え（U2・U3・U6・U7 すべて A）で n13〜n15 は確定
        for i in ("n13", "n14", "n15"):
            self.assertIn("確定", self.nodes[i]["confirmed"])
        self.assertEqual(self.flow["state"], "draft")
        ids = {u["id"] for u in self.flow["unconfirmed"]}
        self.assertFalse({"U2", "U3", "U6", "U7"} & ids)
        self.assertIn("U8", ids)  # ラス隊長の Orca 定時の登録（大佐）
        self.assertTrue({"D1", "D2", "D3", "D5", "D6", "D7", "D8"} <= {d["id"] for d in self.flow["decided"]})
        self.assertEqual(self.flow["runtime_ai_nodes"], sum(1 for n in self.flow["nodes"] if n.get("runtime_ai")))

    def test_no_task_titles_or_secrets(self):
        text = FLOW.read_text(encoding="utf-8")
        self.assertNotRegex(text, r"wa-[0-9a-f]{8,}|6h[A-Za-z0-9]{12,}|xox[bp]-|sk-[A-Za-z0-9]{10,}")


if __name__ == "__main__":
    unittest.main()
