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


class FakeTable:
    def __init__(self, store, fail=False):
        self.store, self.fail = store, fail

    def upsert(self, row, on_conflict=None):
        if self.fail:
            raise RuntimeError("relation does not exist")
        self.store.append((row, on_conflict))
        return self

    def execute(self):
        return self


class FakeSb:
    def __init__(self, fail=False):
        self.rows, self.fail = [], fail

    def table(self, name):
        assert name == "app_security_319_runs"
        return FakeTable(self.rows, self.fail)


GOOD = {"findings": [
    {"category": "認可", "location": "apps/trade-desk/app/api/x/route.ts:12", "severity": "high"},
    {"category": "設定", "location": "apps/trade-desk/next.config.js", "severity": "low"}],
    "unconfirmed": ["Vercel の設定"]}


def write_json(d, obj):
    p = Path(d) / "f.json"
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return p


class Run319Test(unittest.TestCase):
    def run319(self, root, st, **kw):
        kw.setdefault("fetch", fake_weekly([{"level": "注意", "key": "osv:KURASHIFT:other", "msg": "KURASHIFT: x"}],
                                           {"要対応": 0, "注意": 1, "未実施": 0}))
        kw.setdefault("env", {})
        kw.setdefault("decisions", root / "none.json")
        return m.run(kw.pop("kind", "deep"), "kurashift", state_dir=Path(st), repo=root, **kw)

    def test_dry_run_writes_nothing_and_pending_deep_is_not_zero(self):
        with AppRepo() as root, tempfile.TemporaryDirectory() as st:
            sb = FakeSb()
            rec = self.run319(root, st, dry_run=True, sb=sb)
            self.assertEqual(rec["mode"], "dry")
            self.assertEqual(set(rec["writes"].values()), {0})
            self.assertEqual(sb.rows, [])
            by = {s["node"]: s for s in rec["steps"]}
            self.assertEqual([s["node"] for s in rec["steps"]], [f"n{i:02d}" for i in range(1, 16)])
            self.assertEqual(by["n07"]["status"], "manual")      # 結果待ち＝未実施
            self.assertEqual(by["n04"]["unconfirmed"], ["Vercel の設定", "Supabase の表の権限"])
            self.assertIsNone(by["n14"]["adopted"])               # 読めない写しを 0 件にしない
            self.assertEqual(rec["result"], "partial")
            self.assertIsNone(m.record_row(rec)["findings_total"])  # 0件と区別
            self.assertIn("未確認", rec["report_text"])
            self.assertTrue((Path(st) / "latest.json").is_file())

    def test_deep_record_writes_one_row_counts_only(self):
        with AppRepo() as root, tempfile.TemporaryDirectory() as st:
            sb = FakeSb()
            env = {v: "set" for v in m.ENTRIES.values()}
            dec = Path(st) / "dec.json"
            dec.write_text(json.dumps({"status": "ok", "read_at": "2026-12-21", "by_agent": {}}))
            rec = self.run319(root, st, dry_run=False, sb=sb, env=env, findings=write_json(st, GOOD), decisions=dec)
            self.assertEqual(rec["writes"]["supabase"], 1)
            row, key = sb.rows[0]
            self.assertEqual(key, "run_id")
            self.assertEqual((row["findings_total"], row["high"], row["low"]), (2, 1, 1))
            self.assertEqual(set(row["findings"][0]), {"id", "category", "location", "severity"})
            self.assertEqual(row["unconfirmed"], ["Vercel の設定"])
            self.assertEqual(rec["result"], "partial")            # 見られなかった所があれば成功にしない
            by = {s["node"]: s for s in rec["steps"]}
            self.assertEqual(by["n11"]["status"], "ok")           # 深い点検の時だけ1行（U6=A）
            self.assertNotIn("set", json.dumps(row, ensure_ascii=False))

    def test_deep_all_seen_is_success(self):
        with AppRepo() as root, tempfile.TemporaryDirectory() as st:
            dec = Path(st) / "dec.json"
            dec.write_text(json.dumps({"status": "ok", "read_at": "2026-12-21", "by_agent": {}}))
            env = {v: "set" for v in m.ENTRIES.values()}
            rec = self.run319(root, st, dry_run=False, sb=FakeSb(), env=env, decisions=dec,
                              findings=write_json(st, {"findings": GOOD["findings"]}))
            self.assertEqual(rec["result"], "success")

    def test_light_record_does_not_report(self):
        with AppRepo() as root, tempfile.TemporaryDirectory() as st:
            rec = self.run319(root, st, kind="light", dry_run=False, sb=FakeSb())
            self.assertEqual({s["node"]: s for s in rec["steps"]}["n11"]["status"], "skip")

    def test_table_missing_is_failed(self):
        with AppRepo() as root, tempfile.TemporaryDirectory() as st:
            rec = self.run319(root, st, dry_run=False, sb=FakeSb(fail=True), findings=write_json(st, GOOD))
            self.assertEqual(rec["result"], "failed")
            self.assertEqual(rec["writes"]["supabase"], 0)

    def test_findings_reject_secrets_and_text(self):
        bad = [{"category": "秘密", "location": "https://x.example/a", "severity": "high"},
               {"category": "秘密", "location": "/Users/me/.env", "severity": "high"},
               {"category": "秘密", "location": "sk-abcdefghijklmnop", "severity": "high"},
               {"category": "感想", "location": "a.ts", "severity": "high"},
               {"category": "認可", "location": "a.ts", "severity": "urgent"}]
        for f in bad:
            found, errors = m.validate_findings({"findings": [f]})
            self.assertEqual(found, [], f)
            self.assertTrue(errors, f)
        found, errors = m.validate_findings({"findings": [{**GOOD["findings"][0], "note": "本文"}]})
        self.assertEqual(errors, [])
        self.assertNotIn("note", found[0])

    def test_bad_findings_file_fails(self):
        with AppRepo() as root, tempfile.TemporaryDirectory() as st:
            rec = self.run319(root, st, dry_run=True, findings=write_json(st, {"findings": [{"category": "x"}]}))
            self.assertEqual(rec["result"], "failed")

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
        self.assertIsNone(m.urgent_candidates(s, {"findings": None})["urgent"])

    def test_weekly_counts_match_app_by_name_or_path(self):
        f = [{"level": "要対応", "key": "secret:x:apps/trade-desk/a.ts", "msg": "鍵の形（x）: apps/trade-desk/a.ts の 1 行目"},
             {"level": "要対応", "key": "osv:ループウェア:high", "msg": "ループウェア: 1件"},
             {"level": "注意", "key": "osv:KURASHIFT:other", "msg": "KURASHIFT: 2件"}]
        s = m.light_check("KURASHIFT", fake_weekly(f, {"要対応": 2, "注意": 1}), "apps/trade-desk")
        self.assertEqual(s["weekly"]["counts_app"], {"要対応": 1, "注意": 1, "未実施": 0})
        self.assertEqual(m.urgent_candidates(s, {"findings": None})["urgent"], 1)
        self.assertNotIn("a.ts", json.dumps(s, ensure_ascii=False))

    def test_missing_target_fails(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as st:
            rec = m.run("deep", "kurashift", dry_run=True, state_dir=Path(st), env={}, repo=Path(root),
                        fetch=broken_fetch, write=False)
            self.assertEqual(rec["result"], "failed")
            self.assertIn("🔴", rec["report_text"])

    def test_standards_read(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            p.write_text(json.dumps({"status": "error", "by_agent": {}}))
            self.assertIsNone(m.load_standards(p)["adopted"])
            p.write_text(json.dumps({"status": "ok", "read_at": "2026-12-06", "by_agent": {"319": [{"decision_id": "d1"}]}}))
            s = m.load_standards(p)
            self.assertEqual((s["adopted"], s["decision_ids"]), (1, ["d1"]))

    def test_answer_rows_owner_words_no_reason(self):
        rows = m.answer_rows()
        self.assertEqual(len(rows), 6)
        for r in rows:
            # 既存の判断ログと同じく source は粗い経路、本人は source_detail=owner
            self.assertEqual((r["surface"], r["payload"]["source_detail"], r["employee"], r["note"]), ("slack", "owner", "319", None))
            self.assertEqual(r["payload"]["item"], "520")
            self.assertEqual(r["final_text"], m.ANSWER_TEXT)
        self.assertEqual(len({r["payload"]["idem_key"] for r in rows}), 6)
        self.assertEqual([r["payload"]["flow_u"] for r in rows], ["U1", "U2", "U3", "U4", "U5", "U6"])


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
        self.assertTrue({"U7", "U8", "U9"} <= ids)
        self.assertTrue({"D5", "D6", "D7", "D8", "D9", "D10"} <= {x["id"] for x in self.flow["decided"]})
        self.assertIn("未決", self.nodes["n04"]["confirmed"])     # 読み取り専用の入口の鍵（U8）
        for i in ("n01", "n10", "n11", "n14"):
            self.assertIn("確定", self.nodes[i]["confirmed"], i)
        self.assertIn("app_security_319_runs", self.nodes["n10"]["output"])
        self.assertEqual(self.flow["runtime_ai_nodes"], sum(1 for n in self.flow["nodes"] if n.get("runtime_ai")))

    def test_no_secrets_or_private_details(self):
        text = FLOW.read_text(encoding="utf-8")
        self.assertNotRegex(text, r"xox[bp]-|sk-[A-Za-z0-9]{10,}|eyJ[A-Za-z0-9_-]{20,}")


if __name__ == "__main__":
    unittest.main()
