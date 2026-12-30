#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""318: 上限15件・古い物の拾い・②止まりの7日ごとの済み検出・済みらしい印（件119）."""
from __future__ import annotations

import json
import sys
import unittest
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_todoist_318_done as dn  # noqa: E402
import jarvis_todoist_318_triage as tr  # noqa: E402
import jarvis_todoist_318_work as wk  # noqa: E402
from test_todoist_318_triage import NOW, TODAY, Base, FakeReader, task  # noqa: E402

OLD = (TODAY - timedelta(days=45)).isoformat() + "T00:00:00Z"
RECENT = (TODAY - timedelta(days=3)).isoformat() + "T00:00:00Z"


def old_task(i, due=None, added=OLD, updated=OLD, **kw):
    t = task(i, **kw)
    t["due"] = due
    t["added_at"], t["updated_at"] = added, updated
    return t


class FakeSource:
    def __init__(self, name, docs=None, fail=False):
        self.name, self._docs, self._fail = name, docs or [], fail

    def fetch(self, now):
        if self._fail:
            raise RuntimeError("使えない")
        return self._docs


class LimitsTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(tr.MAX_TASKS, 15)
        self.assertEqual(wk.MAX_ITEMS, 15)
        self.assertGreaterEqual(tr.MAX_MINUTES, tr.WORK_MAX_MINUTES)
        self.assertEqual(tr.WORK_MAX_MINUTES, 60)


class PickOldTest(unittest.TestCase):
    def test_three_stale_and_three_nodue(self):
        ts = [old_task(f"s{i}", due={"date": (TODAY + timedelta(days=9)).isoformat()}) for i in range(5)]
        ts += [old_task(f"n{i}") for i in range(5)]
        ts += [old_task("fresh", added=RECENT, updated=RECENT)]
        got = tr.pick_old(ts, tr.UID if hasattr(tr, "UID") else "u1", TODAY, {}, set())
        kinds = [k for _, k in got]
        self.assertEqual(kinds.count("old_stale"), 3)
        self.assertEqual(kinds.count("old_nodue"), 3)
        self.assertNotIn("fresh", [t["id"] for t, _ in got])

    def test_rotates_by_last_examined_and_excludes_candidates(self):
        ts = [old_task(f"n{i}") for i in range(8)]
        hist = {f"n{i}": {"last_examined": f"2026-11-{10 + i:02d}"} for i in range(8)}
        a = [t["id"] for t, _ in tr.pick_old(ts, "u1", TODAY, hist, {"n0"})]
        self.assertNotIn("n0", a)
        self.assertEqual(a[:3], ["n1", "n2", "n3"])  # 最後に見た日が古い順

    def test_recent_evaluation_counts_as_change(self):
        t = old_task("x", due={"date": (TODAY + timedelta(days=9)).isoformat()})
        hist = {"x": {"last_evaluated": (NOW - timedelta(days=2)).isoformat()}}
        self.assertEqual(tr.pick_old([t], "u1", TODAY, hist, set()), [])


class RunPicksOldTest(Base):
    def test_old_picks_are_processed_beyond_candidate_cap(self):
        ts = [task(f"c{i}", days_over=i + 1) for i in range(16)]  # 候補が上限を超えても拾いは別枠
        ts += [old_task("n1"), old_task("n2")]
        run = self.run_once(FakeReader(ts), dry=True, slot_cfg_path=self.slot_off())
        self.assertEqual(run["counts"]["picked_old_nodue"], 2)
        ids = {e["task_id"] for e in run["tasks"] if e.get("pick")}
        self.assertEqual(ids, {"n1", "n2"})
        self.assertEqual(run["counts"]["carried_over"], 1)


class MatchTest(unittest.TestCase):
    def test_two_terms_and_done_hint(self):
        doc = {"source": "slack", "url": "u", "text": "NURO光の請求書を確認して支払いました"}
        self.assertTrue(dn.match_doc("NURO光 請求書 確認", doc))
        self.assertFalse(dn.match_doc("NURO光 解約", doc))  # 特徴語が1つしか合わない（2語の題）
        self.assertFalse(dn.match_doc("NURO光 請求書", {**doc, "text": "NURO光の請求書について相談"}))  # 完了の手がかり無し

    def test_github_pr_number_and_merged_is_strong(self):
        doc = {"source": "github", "url": "g", "text": "x", "number": 696, "strong_done": True}
        self.assertTrue(dn.match_doc("PR #696 を確認", doc))
        self.assertTrue(dn.match_doc("分類基準 聞く基準", {**doc, "text": "318: 分類基準を聞く基準へ", "number": 1}))

    def test_digest_and_own_posts_and_scattered_words_do_not_match(self):
        digest = {"source": "slack", "url": "u", "text": "【ホークアイ · 判断待ち夜まとめ】NURO光 請求書 支払いました"}
        self.assertFalse(dn.match_doc("NURO光 請求書 確認", digest))
        own = {"source": "slack", "url": "u", "text": "【相談】318 Todoist消化 NURO光 請求書 支払いました"}
        self.assertFalse(dn.match_doc("NURO光 請求書 確認", own))
        far = {"source": "slack", "url": "u", "text": "NURO光 の話。" + "あ" * 200 + "請求書 は支払いました"}
        self.assertFalse(dn.match_doc("NURO光 請求書 確認", far))  # 特徴語が完了の手がかりの近くに揃っていない

    def test_generic_words_only_do_not_match(self):
        self.assertEqual(dn.terms_of("確認 対応 連絡"), [])
        self.assertFalse(dn.match_doc("確認する", {"source": "slack", "url": "u", "text": "確認 完了"}))


class DoneDetectionTest(Base):
    def docs(self):
        return [FakeSource("slack", [{"source": "slack", "url": "https://s/1", "when": "2026-11-20", "text": "NURO光 請求書 支払いました"}]),
                FakeSource("github"), FakeSource("gmail", fail=True)]

    def test_marks_likely_with_link_and_never_closes(self):
        ts = [task("a", content="NURO光 請求書 支払い確認", added_at=OLD)]
        run = self.run_once(FakeReader(ts), detect_done=True, done_sources=self.docs())
        self.assertEqual(run["counts"]["done_likely"], 1)
        e = [x for x in run["tasks"] if x["task_id"] == "a" and x.get("done_likely")][0]
        self.assertIn("済みらしい", e["comment_draft"])
        self.assertIn("https://s/1", e["comment_draft"])
        self.assertTrue(e["comment_draft"].startswith("【318】"))
        self.assertEqual(run["done"]["unavailable"], {"gmail": "RuntimeError:使えない"})
        self.assertEqual(run["writes"]["todoist"], 0)
        lst = json.loads((self.paths.root / "done_likely.json").read_text(encoding="utf-8"))
        self.assertEqual([r["task_id"] for r in lst["items"]], ["a"])
        self.assertIn("https://s/1", (self.paths.root / "done_likely.md").read_text(encoding="utf-8"))

    def test_all_sources_down_is_not_no_evidence(self):
        ts = [task("a", content="NURO光 請求書 支払い確認")]
        run = self.run_once(FakeReader(ts), detect_done=True, done_sources=[FakeSource("slack", fail=True)])
        self.assertEqual(run["result"], "partial")
        self.assertNotIn("done_check", json.loads(self.paths.history.read_text())["tasks"]["a"])

    def test_stuck_owner_rechecked_every_7_days_only(self):
        ts = [task("a", content="NURO光 請求書 支払い確認", added_at=OLD)]
        r1 = self.run_once(FakeReader(ts), detect_done=True, done_sources=[FakeSource("slack")])
        self.assertEqual(r1["counts"]["done_checked"], 1)
        # 2回目（変化なし・6日後）: 当て直さない
        t6 = NOW + timedelta(days=6)
        opts = tr.RunOptions(dry_run=False, sb=self.sb, poster=self.poster, detect_done=True, done_sources=[FakeSource("slack")])
        r2 = tr.execute(self.paths, tr.REPO / "config" / "todoist_318_criteria.yaml", self.env, lambda _t: FakeReader(ts), opts, now_fn=lambda: t6)
        self.assertEqual(r2["counts"]["done_checked"], 0)
        # 7日後に根拠が出れば、② で止まっている物にも印を付ける
        hist = json.loads(self.paths.history.read_text())
        hist["tasks"]["a"]["queue_state"] = "pending"
        self.paths.history.write_text(json.dumps(hist), encoding="utf-8")
        t7 = NOW + timedelta(days=7)
        src = [FakeSource("slack", [{"source": "slack", "url": "https://s/2", "when": "2026-11-28",
                                     "text": "NURO光 請求書 支払いました"}])]
        opts = tr.RunOptions(dry_run=False, sb=self.sb, poster=self.poster, detect_done=True, done_sources=src)
        r3 = tr.execute(self.paths, tr.REPO / "config" / "todoist_318_criteria.yaml", self.env, lambda _t: FakeReader(ts), opts, now_fn=lambda: t7)
        self.assertEqual(r3["counts"]["done_stuck_rechecked"], 1)
        self.assertEqual(r3["counts"]["done_likely"], 1)

    def test_default_is_off_in_runoptions(self):
        self.assertFalse(tr.RunOptions().detect_done)


class StaleEvidenceTest(Base):
    """2026-12-30 の回の形: 作った翌日のタスクに、作る前の一覧・依頼・送信メールが根拠として当たった。"""

    ADDED = "2026-11-22T05:00:00Z"  # NOW（11/23 14:00 JST）の前日に作成
    AFTER = "2026-11-23T09:00:00+09:00"  # 作成より後

    def slack(self, when, text="NURO光 請求書 支払いました", url="https://s/1"):
        return {"source": "slack", "url": url, "when": when, "text": text}

    def mail(self, when):
        return {"source": "gmail", "url": "https://m/1", "when": when, "text": "NURO光 請求書 支払いの件", "strong_done": True}

    def detect(self, docs, comments=None, added=ADDED, content="NURO光 請求書 支払い確認", **kw):
        t = task("a", content=content, **({"added_at": added} if added else {}))
        src = [FakeSource("slack", [d for d in docs if d["source"] != "gmail"]),
               FakeSource("gmail", [d for d in docs if d["source"] == "gmail"])]
        return self.run_once(FakeReader([t], {"a": comments or []}), detect_done=True, done_sources=src, **kw)

    def likely(self, *a, **kw):
        run = self.detect(*a, **kw)
        self.assertEqual(run["result"], "success", run["errors"])
        return run["counts"]["done_likely"]

    def comment(self, body, at):
        return {"id": "c", "content": body, "posted_at": at}

    def test_evidence_before_the_task_does_not_count(self):
        docs = [self.slack("2026-10-31T20:21:10+09:00"), self.slack("2026-11-08T22:03:48+09:00", url="https://s/2"),
                self.mail("Sun, 15 Nov 2026 08:44:47 -0500")]
        remaining = [self.comment("【寿限無】残作業があります", "2026-11-23T06:30:00+09:00")]
        run = self.detect(docs, remaining)
        self.assertEqual(run["counts"]["done_likely"], 0)
        self.assertFalse([e for e in run["tasks"] if "済みらしい" in str(e.get("comment_draft"))])
        self.assertEqual(json.loads((self.paths.root / "done_likely.json").read_text(encoding="utf-8"))["items"], [])

    def test_later_evidence_counts_and_the_text_names_the_closer(self):
        run = self.detect([self.mail("Mon, 23 Nov 2026 09:00:00 +0900"), self.slack("2026-10-31T00:00:00+09:00")])
        e = [x for x in run["tasks"] if x.get("done_likely")][0]
        self.assertIn("gmail 2026-11-23 https://m/1", e["comment_draft"])
        self.assertNotIn("https://s/1", e["comment_draft"])  # 作成前の根拠は並べない
        self.assertIn("寿限無が確かめて閉じる", e["comment_draft"])
        md = (self.paths.root / "done_likely.md").read_text(encoding="utf-8")
        self.assertIn("寿限無", md)
        self.assertNotIn("大佐", md + e["comment_draft"])

    def test_undated_evidence_or_unknown_created_time_does_not_count(self):
        self.assertEqual(self.likely([self.slack("")]), 0)
        self.assertEqual(self.likely([self.slack("いつか")]), 0)
        self.assertEqual(self.likely([self.slack(self.AFTER)], added=None), 0)

    def test_later_comment_by_a_person_or_other_bot_blocks(self):
        docs = [self.slack(self.AFTER)]
        for body in ("まだ残っています", "【寿限無】残作業: 提出", "【FRIDAY】確認中"):
            self.assertEqual(self.likely(docs, [self.comment(body, "2026-11-23T10:00:00+09:00")]), 0, body)

    def test_own_and_receipt_comments_and_earlier_comments_do_not_block(self):
        docs = [self.slack(self.AFTER)]
        comments = [self.comment("前のメモ", "2026-11-23T08:00:00+09:00"),
                    self.comment("【318】要判断", "2026-11-23T10:00:00+09:00"),
                    self.comment("【AIチーム】見たよ（受けた）\n引用: …", "2026-11-23T11:00:00+09:00")]
        self.assertEqual(self.likely(docs, comments), 1)

    def test_unreadable_comments_leave_the_record_for_next_time(self):
        t = task("a", content="NURO光 請求書 支払い確認", added_at=self.ADDED, note_count=1)
        self.run_once(FakeReader([t]))  # 先に分類して、コメント数が同じなら読まない状態にする
        run = self.run_once(FakeReader([t], fail_comments=("a",)), detect_done=True,
                            done_sources=[FakeSource("slack", [self.slack(self.AFTER)])])
        self.assertEqual(run["counts"]["done_likely"], 0)
        self.assertIn("done_comments", [e["where"] for e in run["errors"]])
        self.assertNotIn("done_check", json.loads(self.paths.history.read_text(encoding="utf-8"))["tasks"]["a"])

    def test_old_rule_record_is_rechecked_and_not_listed(self):
        self.detect([self.slack(self.AFTER)])
        hist = json.loads(self.paths.history.read_text(encoding="utf-8"))
        dc = hist["tasks"]["a"]["done_check"]
        dc.pop("rule")  # 直す前の判定で付いた記録
        self.assertTrue(dn.due_for_check(hist["tasks"]["a"], dc["checked_on"], changed=False))
        t = {"a": {"content": "x"}}
        self.assertEqual(dn.write_list(self.paths.root, hist["tasks"], t, NOW)["items"], [])

    def test_same_evidence_already_on_the_task_is_not_written_again(self):
        posted = self.comment("【318】済みらしい\n根拠:\n- slack 2026-11-23 https://s/1", "2026-11-23T10:00:00+09:00")
        run = self.detect([self.slack(self.AFTER)], [posted])
        self.assertEqual(run["counts"]["done_likely"], 1)
        self.assertFalse([e for e in run["tasks"] if "済みらしい" in str(e.get("comment_draft"))])


class WeakEvidenceTest(unittest.TestCase):
    def doc(self, text):
        return {"source": "slack", "url": "u", "text": text}

    def test_digest_and_consult_posts_are_not_evidence(self):
        for head in ("【大佐｜夜の総まとめ】", "番頭さんの夜まとめ", "相談です（依頼）"):
            self.assertFalse(dn.match_doc("NURO光 請求書 確認", self.doc(f"{head} NURO光 請求書 支払いました")), head)

    def test_name_with_number_is_one_term(self):
        self.assertIn("ミカン205", dn.terms_of("ミカン205｜募集図面"))
        self.assertNotIn("205", dn.terms_of("ミカン205｜募集図面"))
        self.assertFalse(dn.match_doc("ミカン205", self.doc("ミカン205の返信は送信しました")))  # 名前だけでは当てない
        self.assertTrue(dn.match_doc("ミカン205｜募集図面", self.doc("ミカン205の募集図面が完了しました")))
        self.assertFalse(dn.match_doc("ミカン205｜募集図面", self.doc("ミカン205の返信は送信しました")))

    def test_orca_done_carries_its_completion_time(self):
        def fake(argv):
            if "run-list" in argv:
                return json.dumps({"result": {"runs": [{"id": "run_1"}]}})
            self.assertIn("--full", argv)
            return json.dumps({"result": {"tasks": [
                {"id": "t1", "status": "completed", "task_title": "請求書 支払い", "completed_at": "2026-11-23T01:00:00.000Z"}]}})

        d = dn.OrcaSource(runner=fake).fetch(NOW)[0]
        self.assertEqual((d["title"], d["when"]), ("請求書 支払い", "2026-11-23T01:00:00.000Z"))


if __name__ == "__main__":
    unittest.main()
