"""319 アプリ安全点検係の試運転と flow.json の照合（AI・外部・gh は呼ばない）。"""
import ast
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_app_security_319 as m  # noqa: E402

FLOW = REPO / "docs/AIエージェントチーム/300_品質・タスク運用管理室/319_アプリ安全点検係/flow.json"
ACTORS = {"人", "AI", "プログラム", "外部サービス"}
FIELDS = ("executor", "trigger", "input", "output", "success", "failure", "implementation", "evidence")


def fake_weekly(findings, counts=None, conclusion="success"):
    def fetch():
        return {"run": {"databaseId": 1, "createdAt": "2026-12-21T00:00:00Z", "conclusion": conclusion},
                "result": {"counts": counts or {}, "findings": findings}}
    return fetch


def broken_fetch():
    raise RuntimeError("gh_failed")


class AppRepo:
    """一時ディレクトリに小さなアプリを作る。"""

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        app = root / "apps/trade-desk"
        (app / "app/api/x").mkdir(parents=True)
        (app / "node_modules/y").mkdir(parents=True)
        (app / "package.json").write_text(json.dumps({"dependencies": {"a": "1", "b": "1"}, "devDependencies": {"c": "1"}}))
        (app / "app/api/x/route.ts").write_text("export {}")
        (app / "app/page.tsx").write_text("export {}")
        (app / "middleware.ts").write_text("export {}")
        (app / "node_modules/y/route.ts").write_text("export {}")  # 数えない
        (app / ".env.example").write_text("# c\nA=\nB=xyz\n")
        return root

    def __exit__(self, *a):
        self.tmp.cleanup()


class Run319Test(unittest.TestCase):
    def test_dry_run_writes_nothing_outside_state_and_holds_save(self):
        with AppRepo() as root, tempfile.TemporaryDirectory() as st:
            rec = m.run("light", "kurashift", dry_run=True, state_dir=Path(st), env={}, repo=root,
                        fetch=fake_weekly([{"level": "注意", "key": "osv:KURASHIFT:other", "msg": "KURASHIFT: x"}],
                                          {"要対応": 0, "注意": 1, "未実施": 0}),
                        decisions=root / "none.json")
            self.assertEqual(rec["mode"], "dry")
            self.assertEqual(set(rec["writes"].values()), {0})
            by = {s["node"]: s for s in rec["steps"]}
            self.assertEqual([s["node"] for s in rec["steps"]], [f"n{i:02d}" for i in range(1, 16)])
            self.assertEqual(by["n10"]["status"], "hold")          # 置き場未決 → 保存しない
            self.assertEqual(by["n14"]["adopted"], None)          # 読めない写しを 0 件にしない
            self.assertEqual(rec["result"], "partial")
            self.assertTrue((Path(st) / "latest.json").is_file())
            self.assertIn("🟡途中", rec["report_text"])

    def test_inventory_counts_without_node_modules_and_no_values(self):
        with AppRepo() as root:
            s = m.inventory(root / "apps/trade-desk")
            c = s["counts"]
            self.assertEqual((c["api_routes"], c["pages"], c["dependencies"], c["dev_dependencies"]), (1, 1, 2, 1))
            self.assertTrue(c["middleware"])
            self.assertEqual(c["env_example_keys"], 2)
            self.assertNotIn("xyz", json.dumps(s, ensure_ascii=False))

    def test_weekly_unreadable_is_not_zero(self):
        s = m.light_check("KURASHIFT", broken_fetch, "apps/trade-desk")
        self.assertEqual(s["status"], "partial")
        self.assertIsNone(s["weekly"])
        self.assertIsNone(m.urgent_candidates(s)["urgent"])

    def test_weekly_counts_match_app_by_name_or_path(self):
        f = [{"level": "要対応", "key": "secret:x:apps/trade-desk/a.ts", "msg": "鍵の形（x）: apps/trade-desk/a.ts の 1 行目"},
             {"level": "要対応", "key": "osv:ループウェア:high", "msg": "ループウェア: 1件"},
             {"level": "注意", "key": "osv:KURASHIFT:other", "msg": "KURASHIFT: 2件"}]
        s = m.light_check("KURASHIFT", fake_weekly(f, {"要対応": 2, "注意": 1}), "apps/trade-desk")
        self.assertEqual(s["weekly"]["counts_app"], {"要対応": 1, "注意": 1, "未実施": 0})
        self.assertEqual(m.urgent_candidates(s)["urgent"], 1)
        # 記録には件数だけ（場所・行番号は持たない）
        self.assertNotIn("a.ts", json.dumps(s, ensure_ascii=False))

    def test_missing_target_fails(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as st:
            rec = m.run("light", "kurashift", dry_run=True, state_dir=Path(st), env={}, repo=Path(root),
                        fetch=broken_fetch, write=False)
            self.assertEqual(rec["result"], "failed")
            self.assertIn("🔴", rec["report_text"])

    def test_live_is_refused(self):
        self.assertEqual(m.main(["run"]), 2)

    def test_standards_read(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            p.write_text(json.dumps({"status": "error", "by_agent": {}}))
            self.assertIsNone(m.load_standards(p)["adopted"])
            p.write_text(json.dumps({"status": "ok", "read_at": "2026-12-06", "by_agent": {"319": [{"decision_id": "d1"}]}}))
            s = m.load_standards(p)
            self.assertEqual((s["adopted"], s["decision_ids"]), (1, ["d1"]))


class Flow319Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.flow = json.loads(FLOW.read_text(encoding="utf-8"))
        cls.nodes = {n["id"]: n for n in cls.flow["nodes"]}

    def test_numbers_and_edges(self):
        self.assertEqual([n["number"] for n in self.flow["nodes"]], list(range(1, 16)))
        touched = {e["from"] for e in self.flow["edges"]} | {e["to"] for e in self.flow["edges"]}
        self.assertEqual(touched, set(self.nodes))
        for e in self.flow["edges"]:
            if e["kind"] in ("retry", "next_run"):
                self.assertTrue(e["condition"], e)  # 無条件の繰り返しにしない

    def test_every_node_filled(self):
        for n in self.flow["nodes"]:
            self.assertIn(n["actor"], ACTORS, n["id"])
            for k in FIELDS:
                self.assertTrue(n.get(k) and "未記入" not in n[k], (n["id"], k))

    def test_executor_refs_exist(self):
        names = {x.name for x in ast.walk(ast.parse((REPO / "scripts/jarvis_app_security_319.py").read_text(encoding="utf-8")))
                 if isinstance(x, ast.FunctionDef)}
        for n in self.flow["nodes"]:
            for fn in re.findall(r"jarvis_app_security_319\.(?!py\b)([a-z_]+)", n["executor"]):
                self.assertIn(fn, names, (n["id"], fn))

    def test_open_items_stay_visible(self):
        self.assertEqual(self.flow["state"], "draft")
        ids = {u["id"] for u in self.flow["unconfirmed"]}
        self.assertTrue({"U1", "U2", "U3", "U4", "U5", "U6"} <= ids)
        for i in ("n01", "n10", "n11", "n14"):
            self.assertRegex(self.nodes[i]["confirmed"], "未決|仮置き", i)
        self.assertEqual(self.flow["runtime_ai_nodes"], sum(1 for n in self.flow["nodes"] if n.get("runtime_ai")))

    def test_no_secrets_or_private_details(self):
        text = FLOW.read_text(encoding="utf-8")
        self.assertNotRegex(text, r"xox[bp]-|sk-[A-Za-z0-9]{10,}|eyJ[A-Za-z0-9_-]{20,}")


if __name__ == "__main__":
    unittest.main()
