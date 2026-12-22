"""115 修繕進捗要約係の試運転と flow.json の照合。

本物のやり取り・OneDrive・Slack・Gmail には触れない（架空の名前の一時フォルダだけ）。
"""
import ast
import json
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_repair_summary_115 as m  # noqa: E402

TODAY = date(2026, 12, 23)
ACTORS = {"人", "AI", "プログラム", "外部サービス"}
FIELDS = ("executor", "trigger", "input", "process", "output", "success", "failure", "implementation", "evidence")

PARTNER_MD = """# 架空工務店 やり取りメモ

## やり取り（時系列）

### 2026/12/20 10:00｜架空工務店｜自分から送信｜屋根の補修の見積をお願いします
本文です。

### 2026/12/10 09:00｜架空工務店｜相手から返信｜見積を送ります
修繕の件です。

### 2026/10/01 09:00｜架空工務店｜相手から返信｜古い連絡（期間外）の工事
### 2026/12/21 09:00｜架空工務店｜自分から送信｜入居者募集の相談
空室の話だけです。
"""
PROPERTY_MD = """# A9 架空物件 — 修繕やり取り

## スレッド索引（時系列）

| 日付 | 相手 | 状態 | 備考 |
|---|---|---|---|
| 2026-12-01 | 架空工務店 | 見積待ち | 架空 |
| （今後） | 未開拓 | - | - |

## 新規スレッド

### 2026/12/01 架空
"""


def make_tree(root: Path, partner=PARTNER_MD, prop=PROPERTY_MD) -> Path:
    base = root / "base"
    (base / "P900_架空工務店").mkdir(parents=True)
    (base / "P900_架空工務店" / "5.やり取り.md").write_text(partner, encoding="utf-8")
    (base / "A9_架空物件").mkdir()
    (base / "A9_架空物件" / "5.やり取り_修繕.md").write_text(prop, encoding="utf-8")
    return base


def decisions_ok(root: Path, n: int = 0) -> Path:
    p = root / "decisions.json"
    p.write_text(json.dumps({"status": "ok", "by_agent": {"115": [{"decision_id": f"x{i}"} for i in range(n)]}}), encoding="utf-8")
    return p


class Run115Test(unittest.TestCase):
    def go(self, root, base, **kw):
        kw.setdefault("decisions", decisions_ok(root))
        return m.run(TODAY, dry_run=True, base=base, state_dir=root / "state", out_dir=root / "out", **kw)

    def test_dry_run_reads_fake_tree_and_writes_only_state_and_output(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            base = make_tree(root)
            before = {p: p.read_bytes() for p in base.rglob("*") if p.is_file()}
            rec = self.go(root, base)
            self.assertEqual({p: p.read_bytes() for p in base.rglob("*") if p.is_file()}, before)  # 読むだけ
            self.assertEqual(set(rec["writes"].values()), {0})
            by = {s["node"]: s for s in rec["steps"]}
            self.assertEqual([s["node"] for s in rec["steps"]], [f"n{i:02d}" for i in range(1, 11)])
            self.assertEqual(by["n02"]["repair"], 2)             # 期間外・修繕でない連絡は数えない
            self.assertEqual(by["n02"]["entries"], 3)
            self.assertEqual(by["n03"]["index_rows"], 1)          # 『（今後）』の行は数えない
            self.assertEqual(by["n04"]["matched"], 2)
            self.assertEqual(by["n05"]["waiting"], 1)              # 12/20 に送って3日・返事なし
            self.assertEqual(by["n07"]["status"], "manual")
            self.assertEqual(by["n08"]["status"], "skip")
            self.assertEqual(rec["result"], "partial")
            self.assertTrue((root / "state/latest.json").is_file())
            self.assertTrue((root / "out/dryrun_20261223_summary.md").is_file())
            self.assertIn("送っていません", (root / "out/dryrun_20261223_slack_draft.txt").read_text(encoding="utf-8"))
            # 実行記録に相手の名前は書かない
            self.assertNotIn("架空工務店", (root / "state/latest.json").read_text(encoding="utf-8"))

    def test_waiting_only_when_last_repair_message_is_sent_and_old_enough(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            base = make_tree(root)
            for wait, want in ((3, 1), (4, 0)):
                by = {s["node"]: s for s in self.go(root, base, wait_days=wait)["steps"]}
                self.assertEqual(by["n05"]["waiting"], want)
            # 最後の修繕の連絡が相手の返信なら返信待ちにしない
            md = PARTNER_MD.replace("2026/12/10 09:00｜架空工務店｜相手から返信", "2026/12/22 09:00｜架空工務店｜相手から返信")
            base2 = make_tree(root / "b", partner=md)
            by = {s["node"]: s for s in self.go(root, base2)["steps"]}
            self.assertEqual(by["n05"]["waiting"], 0)

    def test_missing_base_is_failed_not_zero(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            rec = self.go(root, root / "nope")
            by = {s["node"]: s for s in rec["steps"]}
            self.assertEqual(rec["result"], "failed")
            self.assertEqual(by["n02"]["status"], "failed")
            self.assertIsNone(by["n02"]["repair"])
            self.assertEqual(by["n05"]["status"], "failed")
            self.assertFalse((root / "out").exists())             # 読めない物の要約は残さない
            self.assertIn("読めなかった", m.slack_draft(TODAY, [], [], True))

    def test_unreadable_file_is_partial_and_empty_base_is_not_zero(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            base = make_tree(root)
            (base / "P901_壊れ").mkdir()
            (base / "P901_壊れ" / "5.やり取り.md").write_bytes(b"\xff\xfe\x00bad")
            by = {s["node"]: s for s in self.go(root, base)["steps"]}
            self.assertEqual(by["n02"]["status"], "partial")
            self.assertEqual(by["n02"]["unreadable"], 1)
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "base").mkdir()
            by = {s["node"]: s for s in self.go(root, root / "base")["steps"]}
            self.assertEqual(by["n02"]["status"], "partial")
            self.assertEqual(by["n03"]["status"], "partial")

    def test_unreadable_decisions_are_partial_not_zero(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            n10 = m.load_standards(root / "none.json")
            self.assertEqual(n10["status"], "partial")
            self.assertIsNone(n10["decisions"])
            (root / "d.json").write_text(json.dumps({"status": "error"}))
            self.assertIsNone(m.load_standards(root / "d.json")["decisions"])
            self.assertEqual(m.load_standards(decisions_ok(root, 2))["decisions"], 2)

    def test_real_run_is_refused(self):
        with self.assertRaises(SystemExit):
            m.run(TODAY, dry_run=False)

    def test_base_dir_prefers_env(self):
        self.assertEqual(m.base_dir({"YORITOORI_BASE_PATH": "/x/y"}), Path("/x/y"))
        self.assertTrue(str(m.base_dir({"JARVIS_ONEDRIVE_ROOT": "/r"})).startswith("/r/"))

    def test_module_has_no_network_or_process_calls(self):
        tree = ast.parse(Path(m.__file__).read_text(encoding="utf-8"))
        names = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                names |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                names.add((n.module or "").split(".")[0])
        self.assertFalse(names & {"requests", "urllib", "subprocess", "http", "socket", "supabase", "smtplib", "googleapiclient"})

    def test_secret_like_text_is_not_written(self):
        with tempfile.TemporaryDirectory() as t:
            n06, n09 = m.write_outputs("x sk-abcdefghijklmnop", "ok", TODAY, Path(t) / "out", True)
            self.assertEqual((n06["status"], n09["status"]), ("failed", "failed"))
            self.assertFalse((Path(t) / "out").exists())


class FlowJsonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.flow = json.loads(m.FLOW.read_text(encoding="utf-8"))

    def test_nodes_are_filled_and_numbered(self):
        nodes = self.flow["nodes"]
        self.assertEqual([n["number"] for n in nodes], list(range(1, len(nodes) + 1)))
        self.assertEqual({n["id"] for n in nodes}, {f"n{i:02d}" for i in range(1, 11)})
        for n in nodes:
            self.assertIn(n["actor"], ACTORS)
            for f in FIELDS:
                self.assertTrue(str(n.get(f, "")).strip(), f"{n['id']} {f}")
                self.assertNotEqual(str(n[f]).strip(), "未記入", f"{n['id']} {f}")
            self.assertRegex(n["confirmed"], r"^(確定|仮置き|未決)", n["id"])

    def test_edges_point_to_real_nodes_and_basic_is_read_before_use(self):
        ids = {n["id"] for n in self.flow["nodes"]}
        pairs = {(e["from"], e["to"]) for e in self.flow["edges"]}
        for e in self.flow["edges"]:
            self.assertIn(e["from"], ids)
            self.assertIn(e["to"], ids)
            self.assertIn(e["status"], ("確定", "仮置き", "未決"))
        self.assertNotIn(("n01", "n02"), pairs)                   # 基準を読む工程を必ず通る
        self.assertIn(("n10", "n02"), pairs)
        kinds = {e["kind"] for e in self.flow["edges"]}
        self.assertTrue({"retry", "next_run"} <= kinds)
        for e in self.flow["edges"]:
            if e["kind"] in ("retry", "branch", "next_run"):
                self.assertTrue(e["condition"], e)               # 無条件の戻りは付けない

    def test_every_undecided_node_names_a_question_that_exists(self):
        qs = {u["id"] for u in self.flow["unconfirmed"]}
        self.assertTrue({f"U{i}" for i in range(1, 8)} <= qs)
        for n in self.flow["nodes"]:
            refs = set(re.findall(r"U\d+", n["confirmed"] + n["decision"]))
            self.assertLessEqual(refs, qs, n["id"])
            if n["confirmed"].startswith("未決"):
                self.assertTrue(refs, n["id"])
        for u in self.flow["unconfirmed"]:
            if u["id"].startswith("U"):
                self.assertRegex(u["note"], r"A .*B .*")        # 選択肢つき

    def test_state_is_draft_and_review_html_marks_colors(self):
        self.assertEqual(self.flow["state"], "draft")
        h = m.review_html(self.flow)
        self.assertIn(m.COLORS["未決"][0], h)
        self.assertIn(m.COLORS["仮置き"][0], h)
        self.assertIn("U7", h)

    def test_no_secret_or_private_names_in_flow(self):
        body = m.FLOW.read_text(encoding="utf-8")
        self.assertIsNone(m.SECRET_RE.search(body))
        self.assertNotIn("/Users/", body)

    def test_dashboard_copy_matches(self):
        out = REPO / "apps/jarvis-dashboard/data/agentFlows/115.json"
        copy = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(len(copy["flow"]["nodes"]), len(self.flow["nodes"]))


if __name__ == "__main__":
    unittest.main()
