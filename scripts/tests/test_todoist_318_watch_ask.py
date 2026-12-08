#!/usr/bin/env python3
"""318 答え待ちの番号選択 DM（jarvis_todoist_318_watch_ask）のテスト。ネットワーク不要。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "tests"))

import jarvis_todoist_313_weekly as w313  # noqa: E402
import jarvis_todoist_318_handoff as ho  # noqa: E402
import jarvis_todoist_318_triage as tr  # noqa: E402
import jarvis_todoist_318_watch_ask as wa  # noqa: E402
import jarvis_todoist_cleanup_bulk as cb  # noqa: E402
from test_todoist_318_triage import CRITERIA, NOW, TODAY, FakeReader, FakeSb, task  # noqa: E402

CFG = wa.load_config()
ASK = "どうするか決める"  # ② になる題（phase2 のテストと同じ）
USER = CFG["dm_user"]


class FakeDM:
    def __init__(self, scopes=("chat:write", "im:history", "im:write")):
        self._scopes = set(scopes)
        self.posts: list[dict] = []
        self.history_msgs: list[dict] = []
        self.thread: dict[str, list[dict]] = {}
        self.n = 0
        self.fail_read = False

    def scopes(self):
        return self._scopes

    def post(self, text, *, channel="", thread_ts=""):
        self.n += 1
        ts = f"1796{self.n:06d}.000100"
        self.posts.append({"text": text, "channel": channel, "thread_ts": thread_ts, "ts": ts})
        if not thread_ts:
            self.history_msgs.append({"ts": ts, "text": text, "bot_id": "B1"})
        return "D1", ts

    def history(self, channel, oldest):
        if self.fail_read:
            raise RuntimeError("missing_scope")
        out = []
        for m in self.history_msgs:
            if str(m["ts"]) >= oldest:
                out.append({**m, "reply_count": len(self.thread.get(m["ts"], []))})
        return out

    def replies(self, channel, ts):
        return list(self.thread.get(ts, []))

    # テスト用: 本人の返事
    def reply(self, qts, text, ts):
        self.thread.setdefault(qts, []).append({"ts": ts, "user": USER, "text": text, "thread_ts": qts})

    def top(self, text, ts):
        self.history_msgs.append({"ts": ts, "user": USER, "text": text})


class SbW(FakeSb):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.inserted: list[dict] = []

    def __call__(self, path, *, params=None, method="GET", body=None, prefer=""):
        if path == "owner_decisions" and method == "POST":
            self.inserted.append(body)
            return None
        return super().__call__(path, params=params, method=method, body=body, prefer=prefer)


class PureTest(unittest.TestCase):
    def test_config_has_marks_and_shape(self):
        raw = (REPO / "config" / "todoist_318_watch_ask.yaml").read_text(encoding="utf-8")
        for key in ("dm_user:", "per_day:", "token_env:", "hold_after_days:", "item_no:"):
            line = next(ln for ln in raw.splitlines() if ln.startswith(key))
            self.assertIn("【差し替え】", line)
        self.assertEqual(CFG["per_day"], 3)
        self.assertEqual([o["action"] for o in CFG["options"]], ["close", "defer", "drop"])

    def test_bad_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.yaml"
            p.write_text("enabled: true\ndm_user: someone\noptions: []\n", encoding="utf-8")
            with self.assertRaises(wa.ConfigError):
                wa.load_config(p)

    def test_parse_reply(self):
        L = ["A", "B", "C"]
        cases = {
            "1": (1, ""), "１": (1, ""), "一": (1, ""), "いち": (1, ""), "1番で": (1, ""), "2です。": (2, ""),
            "A 2": (2, "A"), "Bは残す": (2, "B"), "C:3": (3, "C"), "エー1": (1, "A"),
            "済みました": (1, ""), "やめる": (3, ""), "まだ終わってない": (2, ""), "いらない": (3, ""),
        }
        for text, (no, label) in cases.items():
            p = wa.parse_reply(text, CFG, L)
            self.assertEqual((p["no"], p["label"]), (no, label), text)
        free = wa.parse_reply("来週の会議で決める", CFG, L)
        self.assertEqual((free["no"], free["free"]), (None, True))
        self.assertEqual(wa.parse_reply("Done", CFG, L)["label"], "")

    def test_redact(self):
        self.assertNotIn("http", wa.redact("見る https://example.com/x 件", 40))
        self.assertIn("●●", wa.redact("振込先 1234567890", 40))
        self.assertIn("伏せ字", wa.redact("ログインのパスワードを変える", 40))
        self.assertIn("●", wa.redact("a@b.jp に送る", 40))

    def test_sweep(self):
        hist = {
            "gone": {"last_category": "2", "queue_state": "pending", "last_evaluated": "2026-11-20T10:30:00+09:00"},
            "late": {"last_category": "2", "queue_state": "pending", "last_evaluated": "2026-11-20T10:30:00+09:00"},
            "early": {"last_category": "2", "queue_state": "pending", "last_evaluated": "2026-11-22T10:30:00+09:00"},
            "none": {"last_category": "2", "queue_state": "pending", "last_evaluated": "2026-11-22T10:30:00+09:00"},
        }
        active = {k: task(k) for k in ("late", "early", "none")}
        answers = {"late": {"action": "defer", "decided_at": "2026-11-21T01:00:00+00:00", "decision_id": "d"},
                   "early": {"action": "defer", "decided_at": "2026-11-21T01:00:00+00:00", "decision_id": "e"}}
        n = wa.sweep_answers(hist, active, answers, TODAY)
        self.assertEqual(n, {"gone": 1, "answered": 1})
        self.assertEqual(hist["gone"]["queue_state"], "gone")
        self.assertEqual(hist["late"]["queue_state"], "answered")
        self.assertEqual(hist["late"]["recheck_on"], "2026-12-05")  # 答えた日から14日
        self.assertEqual(hist["early"]["queue_state"], "pending")  # 答えの後に分類し直した → 待ちのまま
        self.assertEqual(hist["none"]["queue_state"], "pending")

    def test_pick_order_and_exclusions(self):
        hist = {
            "new": {"last_category": "2", "queue_state": "pending", "pending_since": "2026-12-01T10:00:00+09:00"},
            "old": {"last_category": "2", "queue_state": "pending", "last_evaluated": "2026-11-23T10:00:00+09:00"},
            "asked": {"last_category": "2", "queue_state": "pending", "watch_ask": {"state": "hold"}},
            "313": {"last_category": "2", "queue_state": "pending"},
            "rec": {"last_category": "2", "queue_state": "pending"},
            "one": {"last_category": "1"},
        }
        active = {k: task(k) for k in hist}
        active["rec"]["due"] = {"date": "2026-11-20", "is_recurring": True}
        self.assertEqual(wa.pick_candidates(hist, active, {"313"}), ["old", "new"])

    def test_text_shape(self):
        t = task("a", content="家の鍵 https://x.example/a を探す", description="メモ 090-1234-5678", project_id="p1")
        row = {"last_reason": "318: お金の印", "pending_since": "2026-12-01T10:00:00+09:00"}
        text = wa.build_text(CFG, "A", t, row, wa.context_line(t, {"p1": "家族"}, {}), TODAY, 3)
        lines = text.splitlines()
        self.assertEqual(lines[0], "【318 Todoist消化係：A】答え待ち｜アイテム380｜番号で返信")
        self.assertIn("関係: 家族", text)
        self.assertIn("1 済み/閉じる", text)
        self.assertNotIn("http", text)
        self.assertNotIn("1234", text)
        self.assertLessEqual(len(lines), 10)


class FlowBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        self.paths = tr.Paths(self.state)
        (self.state / "todoist_313_judgments.json").write_text(json.dumps({"keep": {}}), encoding="utf-8")
        p = mock.patch.object(tr.ms, "T313_PENDING", self.state / "no_t313_pending.json")
        p.start()
        self.addCleanup(p.stop)
        self.env = {"TODOIST_API_TOKEN_OWNER": "dummy"}
        self.sb = SbW()
        self.dm = FakeDM()
        self.comments: list[tuple[str, str]] = []
        self.closed: list[str] = []
        self.deps = wa.Deps(dm=self.dm, sb=self.sb, comment=lambda tid, c: self.comments.append((tid, c)),
                            projects={"p1": "家族"})
        self.posts: list[tuple[str, str]] = []

    def tearDown(self):
        self.tmp.cleanup()

    def run_once(self, tasks, *, now=NOW, dry=False, **kw):
        kw.setdefault("sb", self.sb)
        kw.setdefault("poster", lambda ch, text: self.posts.append((ch, text)) or True)
        kw.setdefault("watch_deps", self.deps)
        kw.setdefault("send_slack", True)
        kw.setdefault("publish", True)
        kw.setdefault("watch_ask_send", True)
        opts = tr.RunOptions(dry_run=dry, **kw)
        return tr.execute(self.paths, CRITERIA, self.env, lambda _t: FakeReader(tasks), opts, now_fn=lambda: now)

    def hist(self):
        return json.loads(self.paths.history.read_text(encoding="utf-8"))["tasks"]

    def queue(self):
        return json.loads(self.paths.bulk_queue.read_text(encoding="utf-8"))

    def asks(self):
        return [p for p in self.dm.posts if not p["thread_ts"]]


class FlowTest(FlowBase):
    def tasks(self, n=4):
        return [task(f"t{i}", content=f"{ASK}{i}", project_id="p1", days_over=10 - i) for i in range(n)]

    def test_first_day_sends_three_and_keeps_them_off_bulk(self):
        ts = self.tasks()
        run = self.run_once(ts)
        self.assertEqual(run["result"], "success", run["errors"])
        self.assertEqual(run["counts"]["watch_sent"], 3)
        self.assertEqual([p["text"].splitlines()[0] for p in self.asks()],
                         [f"【318 Todoist消化係：{x}】答え待ち｜アイテム380｜番号で返信" for x in "ABC"])
        q = self.queue()
        self.assertEqual(len(q["cards"]), 1)  # 4件中3件は DM へ。/313/bulk に重ねない
        self.assertEqual(len(q["watch_ids"]), 3)
        self.assertEqual(ho.published_queue_ids(self.paths.bulk_queue), {c["id"] for c in q["cards"]} | set(q["watch_ids"]))
        hub = next(text for ch, text in self.posts if ch == "hub")
        self.assertTrue(hub.startswith("【318 Todoist消化係：手動の消化】🟢success｜アイテム380｜次 DMの返事待ち"))
        self.assertIn("DM 聞いた3", hub)
        # 翌日: 前に出した物は重ねて出さない（残り1件だけ）
        run = self.run_once(ts, now=NOW + timedelta(days=1))
        self.assertEqual(run["counts"]["watch_sent"], 1)
        self.assertEqual(len(self.asks()), 4)

    def test_answers_are_recorded_and_closed_via_reflect_route(self):
        ts = self.tasks(3)
        self.run_once(ts)
        a, b, c = self.asks()
        self.dm.reply(a["ts"], "1", "1797000001.000100")  # スレッドに番号
        self.dm.top("Bは残す", "1797000002.000100")  # 直下に記号＋言葉
        run = self.run_once(ts, now=NOW + timedelta(days=1))
        self.assertEqual(run["counts"]["watch_answered"], 2, run["errors"])
        rows = {r["target_id"]: r for r in self.sb.inserted}
        ha = self.hist()
        tid_a = next(t for t, r in ha.items() if (r.get("watch_ask") or {}).get("label") == "A")
        tid_b = next(t for t, r in ha.items() if (r.get("watch_ask") or {}).get("label") == "B")
        self.assertEqual(rows[tid_a]["action"], "close")
        self.assertEqual(rows[tid_a]["surface"], "todoist_313")
        self.assertTrue(rows[tid_a]["payload"]["bulk"])  # cleanup reflect が完了にする印
        self.assertEqual(rows[tid_a]["payload"]["origin"], "318_watch")
        self.assertEqual(rows[tid_b]["action"], "defer")
        self.assertNotIn("bulk", rows[tid_b]["payload"])
        self.assertEqual(ha[tid_a]["queue_state"], "answered")
        self.assertEqual(ha[tid_b]["recheck_on"], (TODAY + timedelta(days=15)).isoformat())
        self.assertEqual(len(self.comments), 2)
        self.assertTrue(all(c.startswith("【318】本人の答え") for _, c in self.comments))
        acks = [p["text"] for p in self.dm.posts if p["thread_ts"]]
        self.assertIn("受けました：1 済み/閉じる で進めます".replace(" で", "で"), acks)
        # 同じ返事は二度取り込まない
        run = self.run_once(ts, now=NOW + timedelta(days=2))
        self.assertEqual(run["counts"]["watch_answered"], 0)
        self.assertEqual(len(self.sb.inserted), 2)

    def test_no_answer_for_seven_days_is_held_and_never_reasked(self):
        ts = self.tasks(1)
        self.run_once(ts)
        run = self.run_once(ts, now=NOW + timedelta(days=7))
        self.assertEqual(run["counts"]["watch_held"], 1)
        self.assertEqual(self.hist()["t0"]["watch_ask"]["state"], "hold")
        self.assertEqual(self.queue()["cards"], [])
        self.assertEqual(self.queue()["watch_ids"], ["t0"])
        run = self.run_once(ts, now=NOW + timedelta(days=8))
        self.assertEqual(run["counts"]["watch_sent"], 0)
        self.assertEqual(len(self.asks()), 1)

    def test_unreadable_replies_do_not_hold(self):
        ts = self.tasks(1)
        self.run_once(ts)
        self.dm.fail_read = True
        run = self.run_once(ts, now=NOW + timedelta(days=8))
        self.assertEqual(run["counts"]["watch_held"], 0)
        self.assertEqual(self.hist()["t0"]["watch_ask"]["state"], "asked")
        self.assertEqual(run["result"], "partial")

    def test_ambiguous_top_level_asks_back(self):
        ts = self.tasks(2)
        self.run_once(ts)
        self.dm.top("1", "1797000003.000100")  # 問いが2つ開いているのに記号なし
        run = self.run_once(ts, now=NOW + timedelta(days=1))
        self.assertEqual(run["counts"]["watch_answered"], 0)
        self.assertEqual(run["watch_ask"]["ambiguous"], 1)
        self.assertTrue(any(p["text"].startswith("どの問いへの返事か分かりませんでした") for p in self.dm.posts))

    def test_free_answer_is_kept_without_action(self):
        ts = self.tasks(1)
        self.run_once(ts)
        self.dm.reply(self.asks()[0]["ts"], "来週の会議で決める", "1797000004.000100")
        run = self.run_once(ts, now=NOW + timedelta(days=1))
        self.assertEqual(run["watch_ask"]["free"], 1)
        self.assertEqual(self.sb.inserted, [])
        self.assertIn("自由回答", self.comments[0][1])
        self.assertEqual(self.hist()["t0"]["queue_state"], "answered_free")

    def test_missing_scope_does_not_send(self):
        self.dm._scopes = {"chat:write"}
        run = self.run_once(self.tasks(2))
        self.assertEqual(self.dm.posts, [])
        self.assertEqual(run["watch_ask"]["mode"], "preview")
        self.assertIn("im:history", run["watch_ask"]["why_off"])
        self.assertEqual(run["result"], "success")  # 設定待ちで毎朝 #ops を鳴らさない
        self.assertIn("DM 止め: Slack アプリの権限が足りない", next(text for ch, text in self.posts if ch == "hub"))
        self.assertEqual(len(run["watch_ask"]["drafts"]), 2)  # 出す予定は下書きに残る
        self.assertEqual(len(self.queue()["cards"]), 2)  # 聞いていないので /313/bulk のまま

    def test_manual_without_flag_and_dry_run_do_not_send(self):
        run = self.run_once(self.tasks(2), watch_ask_send=False)
        self.assertEqual(self.dm.posts, [])
        self.assertEqual(run["watch_ask"]["mode"], "preview")
        run = self.run_once(self.tasks(2), dry=True)
        self.assertEqual(self.dm.posts, [])
        self.assertTrue(list(self.paths.drafts.glob("*_watch.txt")))

    def test_disabled_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.yaml"
            raw = (REPO / "config" / "todoist_318_watch_ask.yaml").read_text(encoding="utf-8")
            p.write_text(raw.replace("enabled: true", "enabled: false"), encoding="utf-8")
            run = self.run_once(self.tasks(2), watch_cfg_path=p)
        self.assertEqual(self.dm.posts, [])
        self.assertEqual(run["watch_ask"]["mode"], "off")

    def test_strong_done_is_closed_first_not_asked(self):
        ts = self.tasks(2)
        ts[0]["added_at"] = "2026-11-01T00:00:00Z"
        pr = "https://github.com/o/r/pull/9"
        self.deps.task_comments = lambda tid: [{"content": f"PR {pr}", "posted_at": "2026-11-02T00:00:00Z"}] if tid == "t0" else []
        self.deps.resolve_links = lambda keys: {k: {"done": True, "at": "2026-11-05T00:00:00Z"} for k in keys}
        self.deps.w313_cfg = w313.load_config()
        self.deps.close_done = lambda tid, comment: self.closed.append(tid)
        ts[0]["content"] = "鍵の置き場を作る"  # 保留語の無い題（② にするため説明に印）
        ts[0]["description"] = "どうするか決める"
        run = self.run_once(ts)
        self.assertEqual(self.closed, ["t0"])
        self.assertEqual(run["counts"]["watch_closed"], 1)
        self.assertEqual(run["counts"]["watch_sent"], 1)
        self.assertEqual(self.hist()["t0"]["queue_state"], "closed_318")
        self.assertIn("先に閉じた1", next(text for ch, text in self.posts if ch == "hub"))

    def test_sweep_runs_even_without_slack(self):
        ts = self.tasks(2)
        self.run_once(ts, send_slack=False, publish=False)
        self.sb.decisions = [{"id": "d1", "action": "defer", "target_id": "t0",
                              "decided_at": (NOW + timedelta(hours=1)).isoformat()}]
        # t0 は毎日の確認に入らない（期限が先）ようにして、読み戻しの直しで拾われることを見る
        ts[0]["due"] = {"date": (TODAY + timedelta(days=30)).isoformat()}
        run = self.run_once(ts, now=NOW + timedelta(days=1), send_slack=False, publish=False)
        self.assertEqual(run["counts"]["sweep_answered"], 1)
        self.assertEqual(self.hist()["t0"]["queue_state"], "answered")


class Peers313Test(unittest.TestCase):
    def test_313_weekly_counts_watch_ids_as_318(self):
        doc = {"published": True, "generated_at": NOW.isoformat(), "cards": [{"id": "a"}], "watch_ids": ["b"]}
        sb = lambda *a, **k: [{"value": json.dumps(doc)}]  # noqa: E731
        self.assertEqual(w313.queue_318_ids(sb, NOW, 3), {"a", "b"})

    def test_reflect_closes_318_watch_drop_without_delete(self):
        calls = []

        class C:
            def todoist(self, path, method="GET", body=None):
                calls.append((method, path))

        with mock.patch.object(cb, "_io", lambda: C()):
            res = cb.apply_one({"target_id": "x", "action": "drop", "payload": {"origin": "318_watch", "bulk": True}}, dry=False)
        self.assertEqual(res, "ok")
        self.assertEqual(calls, [("POST", "tasks/x/close")])


if __name__ == "__main__":
    unittest.main()
