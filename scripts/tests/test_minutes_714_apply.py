"""714 apply（置き場・番号・見送り・二重・ブロック・題）。架空データだけ・通信なし。"""
from __future__ import annotations

import argparse
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_meeting_minutes_curate as curate  # noqa: E402
import jarvis_minutes_714_blocks as blocks  # noqa: E402
import jarvis_minutes_714_dup as dup  # noqa: E402

BODY = """# 架空の打ち合わせ 2030-01-10
## ひとことで
**見本**を進める
## 決まったこと
- 見本を確認する
  - 細目
## ToDo
| 誰が | 何を |
|---|---|
| 本人A | 確認 |
## 次回
1. 未定

---
## 参考：議題ごとのメモ
### 1. 見本
- 要旨
"""


class BlockTests(unittest.TestCase):
    def test_title_is_the_body_heading_and_recording_title_stays(self):
        title, children = curate.page_plan(BODY, "m1", "", "録音の架空の題", "2030-01-10")
        self.assertEqual(title, "架空の打ち合わせ 2030-01-10")
        self.assertIn("録音の題: 録音の架空の題", children[0]["paragraph"]["rich_text"][0]["text"]["content"])
        self.assertNotIn("heading_1", [c["type"] for c in children])

    def test_without_heading_falls_back_to_recording_title(self):
        self.assertEqual(curate.page_plan("本文", "m1", "", "題", "2030-01-10")[0], "[SB] 2030-01-10 題")

    def test_table_list_toggle_bold_and_divider(self):
        out = blocks.to_blocks(blocks.split_title(BODY)[1])
        by = {b["type"]: b for b in out}
        table = by["table"]["table"]
        self.assertEqual((table["table_width"], table["has_column_header"], len(table["children"])), (2, True, 2))
        self.assertEqual(by["bulleted_list_item"]["bulleted_list_item"]["children"][0]["type"],
                         "bulleted_list_item")
        self.assertIn("numbered_list_item", by)
        self.assertIn("divider", by)
        self.assertEqual([c["type"] for c in by["toggle"]["toggle"]["children"]],
                         ["heading_3", "bulleted_list_item"])
        bold = by["paragraph"]["paragraph"]["rich_text"][0]
        self.assertEqual((bold["text"]["content"], bold["annotations"]), ("見本", {"bold": True}))
        self.assertNotIn("| ", json.dumps(out, ensure_ascii=False))

    def test_uneven_and_long_tables_keep_all_rows(self):
        lines = ["| a | b |", "|---|---|"] + [f"| {i} |" for i in range(150)]
        tables = blocks.to_blocks("\n".join(lines))
        self.assertEqual([len(t["table"]["children"]) for t in tables], [100, 52])


class ApplyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = {"saved": {}, "proposals": [
            {"meeting_id": m, "title": f"架空の会 {m}", "created": "2030-01-10"} for m in ("mid-x", "mid-a", "mid-b")]}
        self.places = self.root / "places.json"
        self.places.write_text(json.dumps({"places": [
            {"key": "loan", "page_id": "page-loan", "terms": ["打ち合わせ"]},
            {"key": "db", "page_id": "db-1", "parent_type": "database", "terms": []}]}))
        self.write_run("r1", ["mid-a", "mid-b"])
        self.fail: set[str] = set()
        self.search: list = []
        self.created: list = []
        art = {"body": BODY, "candidates": []}
        for target, name, new in (
                (curate, "_load_state", lambda: self.state), (curate, "_save_state", lambda s: None),
                (curate, "_create_notion_page", self.create), (curate, "_append_obsidian_index", lambda x: None),
                (curate.mt, "load_json", lambda p, d=None: art), (curate.mt, "prepared", lambda d, m: art),
                (curate.mt, "enqueue", lambda *a: None), (curate.mt, "dispatch", lambda **k: None),
                (curate, "REPORTS_DIR", self.root / "reports")):
            p = patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)
        p = patch.dict("os.environ", {"JARVIS_MEETING_MINUTES_CURATE_DISABLE": ""})
        p.start()
        self.addCleanup(p.stop)

    def write_run(self, run_id, mids):
        run = {"run_id": run_id, "meetings": [{"meeting_id": m, "status": "waiting_approval"} for m in mids]}
        d = self.root / "runs" / run_id
        d.mkdir(parents=True)
        (d / "result.json").write_text(json.dumps(run))
        (self.root / "latest.json").write_text(json.dumps(run))

    def create(self, **kw):
        self.created.append(kw)
        return {"id": f"p{len(self.created)}", "url": "https://example.invalid/p"}

    def reader(self, method, path, body=None):
        if path == "/search":
            return {"results": self.search}
        pid = path.split("/")[2]
        if pid in self.fail:
            raise dup.Unreadable("http_404")
        if path == "/databases/db-1":
            return {"properties": {"名前": {"type": "title"}}}
        return {"results": []}

    def apply(self, **kw):
        args = {"select": "", "ids": [], "run": None, "dry_run": False, "no_voice_fix": True,
                "state_dir": self.root, "places": self.places, "reader": self.reader, **kw}
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            rc = curate.cmd_apply(argparse.Namespace(**args))
        return rc, out.getvalue()

    def test_writes_to_proposed_place_with_body_heading(self):
        self.assertEqual(self.apply(select="2", run="r1")[0], 0)
        (kw,) = self.created
        self.assertEqual((kw["meeting_id"], kw["parent"]), ("mid-b", {"page_id": "page-loan"}))  # 試運転の番号
        self.assertEqual(kw["title"], "架空の打ち合わせ 2030-01-10")
        self.assertEqual(self.state["saved"]["mid-b"]["place"], "loan")

    def test_inbox_only_when_proposal_missing_or_unreadable(self):
        self.fail = {"page-loan"}
        self.apply(ids=["mid-a"])
        self.assertEqual(self.created[0]["parent"]["page_id"], curate._load_yaml()["inbox_page_id"])
        rc, _ = self.apply(ids=["mid-b"], place="loan")  # 本人が選んだ先は勝手に変えない
        self.assertEqual((rc, len(self.created)), (2, 1))

    def test_database_place_uses_its_title_property(self):
        self.apply(ids=["mid-a"], place="db")
        self.assertEqual((self.created[0]["parent"], self.created[0]["title_prop"]), ({"database_id": "db-1"}, "名前"))

    def test_numbers_need_run_id_when_writing(self):
        rc, out = self.apply(select="1")
        self.assertEqual((rc, self.created), (2, []))
        self.assertIn("--run", out)
        self.write_run("r2", ["mid-x"])  # 後の試運転があっても、承認した回の番号を指す
        self.apply(select="1", run="r1")
        self.assertEqual(self.created[0]["meeting_id"], "mid-a")

    def test_skipped_and_strong_duplicate_are_excluded_from_all(self):
        (self.root / "skipped.json").write_text(json.dumps({"skipped": {"mid-a": {}}}))
        self.search = [{"id": "old", "properties": {"n": {"type": "title", "title": [{"plain_text": "架空の会 mid-b"}]}}}]
        rc, out = self.apply(select="all", run="r1")
        self.assertEqual((rc, self.created), (2, []))
        self.assertIn("見送りの控え", out)
        self.assertIn("二重の恐れが強い", out)

    def test_broken_skip_record_stops(self):
        (self.root / "skipped.json").write_text("{")
        self.assertEqual(self.apply(ids=["mid-a"])[0], 2)
        self.assertEqual(self.created, [])

    def test_dry_run_shows_plan_and_writes_nothing(self):
        rc, out = self.apply(select="1", dry_run=True)
        self.assertEqual((rc, self.created), (0, []))
        self.assertIn("place: loan", out)
        self.assertIn("table（2 列 × 2 行）", out)


if __name__ == "__main__":
    unittest.main()
