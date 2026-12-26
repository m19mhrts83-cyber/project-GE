"""アイテム649 トークン消費の集計（scripts/jarvis_ai_token_kpi.py）。値はテスト用の架空の数だけ。"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_ai_token_kpi as k  # noqa: E402

SINCE = datetime(2026, 12, 13, tzinfo=k.JST)
UNTIL = datetime(2026, 12, 27, tzinfo=k.JST)


def asst(mid, ts, sid, cwd, out=20, side=False, model="claude-opus-5-5"):
    return {"type": "assistant", "timestamp": ts, "sessionId": sid, "cwd": cwd, "isSidechain": side,
            "message": {"id": mid, "model": model, "content": [{"type": "text", "text": "本文は読まない"}],
                        "usage": {"input_tokens": 3, "output_tokens": out, "cache_creation_input_tokens": 100,
                                  "cache_read_input_tokens": 1000, "output_tokens_details": {"thinking_tokens": 7}}}}


def write_jsonl(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def fake_orca_db(path: Path, rows):
    con = sqlite3.connect(path)
    con.executescript("""create table tasks (id text, task_title text, display_name text, spec text);
                         create table dispatch_contexts (id text, task_id text);
                         create table worker_dispatches (dispatch_id text, worktree_id text, start_options text, created_at text);""")
    for i, (wt, created, title, spec) in enumerate(rows):
        con.execute("insert into tasks values (?,?,?,?)", (f"t{i}", title, None, spec))
        con.execute("insert into dispatch_contexts values (?,?)", (f"d{i}", f"t{i}"))
        con.execute("insert into worker_dispatches values (?,?,?,?)", (f"d{i}", f"repo::{wt}", "{}", created))
    con.commit()
    con.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bots = self.root / "bots"
        self.ws = self.root / "workspaces"
        p1 = mock.patch.object(k, "BOTS_DIR", self.bots)
        p2 = mock.patch.object(k, "WORKSPACES", self.ws)
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)
        self.addCleanup(self.tmp.cleanup)
        self.wt = str(self.ws / "git-repos" / "anemone-2")
        db = self.root / "orca.db"
        fake_orca_db(db, [
            (self.wt, "2026-12-20 00:00:00", "日本語で作業・報告してください。アイテム649。", "# アイテム649 トークンの KPI\n本文"),
            (str(self.ws / "git-repos" / "isopod"), "2026-12-20 00:00:00", "調べるだけ: なにか", "本文"),
        ])
        self.lk = k.Links(dispatches=k.load_dispatches(db), bot_home_code={"001": "000"}, bot_names={"000": "シャア大佐"})


class ResolveTests(Base):
    def test_worker_item_from_task_spec_and_title_cleanup(self):
        u = k.resolve(self.wt + "/apps", None, "s", datetime(2026, 12, 21, tzinfo=k.JST).timestamp(), self.lk)
        self.assertEqual((u.lane, u.kind, u.id), ("worker", "item", "649"))
        self.assertEqual(u.label, "アイテム649 トークンの KPI")

    def test_worker_without_item_is_task(self):
        u = k.resolve(str(self.ws / "git-repos" / "isopod"), None, "s", datetime(2026, 12, 21, tzinfo=k.JST).timestamp(), self.lk)
        self.assertEqual((u.kind, u.label), ("task", "調べるだけ: なにか"))

    def test_bot_home_automation_by_title_else_chat(self):
        u = k.resolve(str(self.bots / "001"), "判断の両側そろえ（5分おき） run 1751", "s", 0, self.lk)
        self.assertEqual((u.lane, u.id, u.bot), ("automation", "判断の両側そろえ（5分おき）", "000"))
        c = k.resolve(str(self.bots / "001"), "ふつうの題名", "s", 0, self.lk)
        self.assertEqual((c.lane, c.kind, c.id), ("bot_chat", "bot", "000"))
        self.assertIn("タスク未特定", c.label)

    def test_run_history_wins_and_other_places(self):
        self.lk.run_sessions["sid-1"] = "YouTube の箱"
        self.assertEqual(k.resolve(str(self.bots / "001"), None, "sid-1", 0, self.lk).id, "YouTube の箱")
        t = k.resolve("/private/tmp/yt_codex_run24/b3", None, "x", 0, self.lk)
        self.assertEqual((t.lane, t.id), ("other", "tmp:yt_codex_run"))
        self.assertIn("推測", t.label)


class ClaudeTests(Base):
    def test_dedupe_across_files_subagent_and_title(self):
        proj = self.root / "claude"
        cwd = str(self.bots / "001")
        write_jsonl(proj / "p" / "s1.jsonl", [
            {"type": "custom-title", "customTitle": "見張り（5分おき） run 3", "sessionId": "s1"},
            asst("m1", "2026-12-21T01:00:00Z", "s1", cwd),
            asst("m1", "2026-12-21T01:00:00Z", "s1", cwd),  # 同じ応答の別の行
            asst("m2", "2026-12-12T01:00:00Z", "s1", cwd),  # 範囲の外
        ])
        write_jsonl(proj / "p" / "s1" / "subagents" / "agent-a.jsonl", [asst("m3", "2026-12-21T02:00:00Z", "s1", cwd, out=5, side=True, model="claude-haiku-5-5")])
        write_jsonl(proj / "q" / "fork.jsonl", [asst("m1", "2026-12-21T01:00:00Z", "s9", cwd)])  # 分岐で写った同じ応答（後から書かれる）
        os.utime(proj / "p" / "s1.jsonl", (1_800_000_000, 1_800_000_000))
        os.utime(proj / "q" / "fork.jsonl", (1_800_000_100, 1_800_000_100))
        out = k.Collected()
        k.collect_claude(SINCE, UNTIL, self.lk, out, root=proj)
        rows = k.rows_of(out)
        self.assertEqual(len(rows), 2)
        opus = next(r for r in rows if r["model"] == "claude-opus-5-5")
        self.assertEqual((opus["lane"], opus["unit_id"], opus["requests"]), ("automation", "見張り（5分おき）", 1))
        self.assertEqual((opus["input_new"], opus["cache_write"], opus["cache_read"], opus["output"], opus["reasoning"]), (3, 100, 1000, 20, 7))
        haiku = next(r for r in rows if r["model"] == "claude-haiku-5-5")
        self.assertEqual((haiku["unit_id"], haiku["sub_requests"], haiku["day"]), ("見張り（5分おき）", 1, "2026-12-21"))
        self.assertGreaterEqual(out.dup["claude"], 2)


class CodexTests(Base):
    def test_new_input_excludes_cache_and_dedupes_repeats(self):
        f = self.root / "codex" / "2026" / "12" / "21" / "rollout-x.jsonl"

        def tc(ts, total, inp, cached, out):
            return {"type": "event_msg", "timestamp": ts, "payload": {"type": "token_count", "info": {
                "total_token_usage": {"total_tokens": total},
                "last_token_usage": {"input_tokens": inp, "cached_input_tokens": cached, "cache_write_input_tokens": 0, "output_tokens": out, "reasoning_output_tokens": 1}},
                "rate_limits": {"plan_type": "plus"}}}
        write_jsonl(f, [
            {"type": "session_meta", "timestamp": "2026-12-21T00:00:00Z", "payload": {"id": "c1", "cwd": self.wt}},
            {"type": "turn_context", "timestamp": "2026-12-21T00:00:01Z", "payload": {"model": "gpt-6.1-sol", "cwd": self.wt}},
            tc("2026-12-21T00:00:02Z", 110, 100, 60, 10),
            tc("2026-12-21T00:00:03Z", 110, 100, 60, 10),  # 同じ累計の知らせが2回
            tc("2026-12-21T00:00:04Z", 330, 200, 150, 20),
        ])
        out = k.Collected()
        k.collect_codex(SINCE, UNTIL, self.lk, out, dirs=[self.root / "codex"])
        [r] = k.rows_of(out)
        self.assertEqual((r["contract"], r["model"], r["unit_kind"], r["unit_id"], r["requests"]), ("chatgpt_plus", "gpt-6.1-sol", "item", "649", 2))
        self.assertEqual((r["input_new"], r["cache_read"], r["output"], r["reasoning"]), (90, 210, 30, 2))


class PushAndViewTests(unittest.TestCase):
    def rows(self):
        base = {"provider": "claude_code", "contract": "claude_max", "model": "m", "lane": "worker", "unit_kind": "item", "unit_id": "649",
                "unit_label": "アイテム649", "bot": "", "measure": "measured", "requests": 1, "sessions": 1, "sub_requests": 0,
                "input_new": 10, "cache_write": 100, "cache_read": 1000, "output": 20, "reasoning": 0}
        return [dict(base, day="2026-12-21"), dict(base, day="2026-12-23", provider="codex", contract="chatgpt_plus")]

    def test_push_replaces_every_day_in_range_including_empty_days(self):
        cl = mock.MagicMock()
        self.assertTrue(k.push(self.rows(), {"x": 1}, "2026-12-21", "2026-12-23", client=cl))
        days = [c.args[1]["p_day"] for c in cl.rpc.call_args_list]
        self.assertEqual(days, ["2026-12-21", "2026-12-22", "2026-12-23"])
        self.assertEqual(cl.rpc.call_args_list[1].args[1]["p_rows"], [])  # 記録の無い日も置き換える（古い行を残さない）
        meta = cl.table.return_value.upsert.call_args.args[0]
        self.assertEqual((meta["key"], json.loads(meta["value"])), ("ai_token_kpi", {"x": 1}))

    def test_push_stops_and_reports_on_failure(self):
        cl = mock.MagicMock()
        cl.rpc.return_value.execute.side_effect = [None, RuntimeError("boom")]
        self.assertFalse(k.push(self.rows(), {}, "2026-12-21", "2026-12-23", client=cl))
        cl.table.assert_not_called()

    def test_views_match_sql_weights(self):
        w = k.view_weekly(self.rows())
        self.assertEqual([(x["week_start"], x["provider"], x["weight"]) for x in w],
                         [("2026-12-21", "claude_code", 335), ("2026-12-21", "codex", 370)])
        u = k.view_units(self.rows())
        self.assertEqual([(x["contract"], x["top_model"], x["weight"]) for x in u], [("chatgpt_plus", "m", 370), ("claude_max", "m", 335)])

    def test_coverage_never_zero_fills(self):
        measures = {c["measure"] for c in k.COVERAGE}
        self.assertEqual(measures, {"measured", "pct_only", "unavailable"})
        self.assertTrue(all("0" not in c["link"] or "%" in c["link"] for c in k.COVERAGE))


if __name__ == "__main__":
    unittest.main()
