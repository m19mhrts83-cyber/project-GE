"""714 apply（置き場・番号・見送り・二重・ブロック・題）。架空データだけ・通信なし。"""
from __future__ import annotations

import argparse
import io
import json
import stat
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

DEFAULT_REPORTS = curate.REPORTS_DIR  # setUp が差し替える前の値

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

    def test_many_bold_runs_are_split_not_cut(self):
        out = blocks.to_blocks("**a**b" * 80)
        runs = [r for b in out for r in b["paragraph"]["rich_text"]]
        self.assertEqual(("".join(r["text"]["content"] for r in runs), len(out)), ("ab" * 80, 2))
        with self.assertRaises(ValueError):
            blocks.to_blocks("| " + "**a**b" * 80 + " |")

    def test_over_1000_blocks_stops(self):
        body = "\n\n段落\n\n".join("\n".join(["| a |"] * 99) for _ in range(11))
        with self.assertRaisesRegex(ValueError, "limit 1000"):
            curate.page_plan(body, "m1", "", "題", "2030-01-10")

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

    def write_run(self, run_id, mids, status="waiting_approval", key="loan"):
        run = {"run_id": run_id, "meetings": [
            {"meeting_id": m, "status": status, "place": {"key": key}} for m in mids]}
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
        if args["ids"] and not args["run"] and not args["dry_run"] and "run" not in kw:
            args["run"] = "r1"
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

    def test_stops_when_approved_place_is_unreadable_or_gone(self):
        self.fail = {"page-loan"}
        rc, out = self.apply(ids=["mid-a"])
        self.assertEqual((rc, self.created), (2, []))
        self.assertIn("読めないので書かない", out)
        self.assertEqual(self.apply(ids=["mid-b"], place="loan")[0], 2)
        self.fail = set()
        self.write_run("r3", ["mid-a"], key="gone")
        rc, out = self.apply(select="1", run="r3")
        self.assertEqual((rc, self.created), (2, []))
        self.assertIn("一覧に無い", out)

    def test_uses_approved_place_even_if_terms_changed_and_prints_it(self):
        self.write_run("r3", ["mid-a"], key="inbox")  # 今の語なら loan に当たる
        rc, out = self.apply(select="1", run="r3")
        self.assertEqual(self.created[0]["parent"]["page_id"], curate._load_yaml()["inbox_page_id"])
        self.assertIn("place: inbox（承認した回の案）", out)

    def test_broken_list_writes_nothing_unless_inbox_is_chosen(self):
        self.places.write_text("{")
        self.write_run("r3", ["mid-a"], key=None)
        self.assertEqual(self.apply(select="1", run="r3")[0], 2)
        self.assertEqual(self.created, [])
        self.assertEqual(self.apply(ids=["mid-a"], run=None, place="inbox")[0], 0)

    def test_number_must_be_waiting_approval(self):
        for i, status in enumerate(("waiting_curate", "failed")):
            self.write_run(f"s{i}", ["mid-a"], status=status)
            for kw in ({"select": "1"}, {"ids": ["mid-a"]}):
                rc, out = self.apply(run=f"s{i}", **kw)
                self.assertEqual((rc, self.created), (2, []))
                self.assertIn(status, out)

    def test_empty_inbox_id_stops_before_any_write(self):
        self.write_run("r3", ["mid-a", "mid-b"])
        run = json.loads((self.root / "runs/r3/result.json").read_text())
        run["meetings"][1]["place"] = {"key": "inbox"}
        (self.root / "runs/r3/result.json").write_text(json.dumps(run))
        with patch.object(curate, "_load_yaml", lambda: {}):
            rc, out = self.apply(select="all", run="r3")
        self.assertEqual((rc, self.created), (2, []))
        self.assertIn("id が空", out)

    def test_rejected_write_is_recorded_failed_and_can_be_retried(self):
        def reject(**kw):
            raise SystemExit("Notion HTTP 400: validation_error")

        with patch.object(curate, "_create_notion_page", reject):
            self.assertEqual(self.apply(ids=["mid-a"])[0], 1)
        rec = self.state["notion_attempts"]["mid-a"]
        self.assertEqual(rec["status"], "failed")
        self.assertIn("400", rec["reason"])
        self.assertEqual(self.apply(ids=["mid-a"])[0], 0)

    def test_unknown_result_stays_saving(self):
        def boom(**kw):
            raise SystemExit("Notion HTTP 502: bad gateway")

        with patch.object(curate, "_create_notion_page", boom), self.assertRaises(SystemExit):
            self.apply(ids=["mid-a"])
        self.assertEqual(self.state["notion_attempts"]["mid-a"]["status"], "saving")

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

    def test_report_goes_to_private_state_and_keeps_earlier_lines(self):
        self.apply(ids=["mid-a"])
        self.apply(ids=["mid-b"])
        (path,) = (self.root / "reports").iterdir()
        self.assertEqual(path.read_text(encoding="utf-8").count("\n- "), 2)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_report_default_is_outside_the_checkout(self):
        self.assertEqual(DEFAULT_REPORTS, Path.home() / ".jarvis_state" / "714")
        self.assertFalse(DEFAULT_REPORTS.is_relative_to(curate.REPO))

    def test_dry_run_shows_plan_and_writes_nothing(self):
        rc, out = self.apply(select="1", dry_run=True)
        self.assertEqual((rc, self.created), (0, []))
        self.assertIn("place: loan", out)
        self.assertIn("table（2 列 × 2 行）", out)


if __name__ == "__main__":
    unittest.main()
