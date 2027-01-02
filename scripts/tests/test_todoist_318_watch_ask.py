#!/usr/bin/env python3
"""318 答え待ちの番号選択 DM（jarvis_todoist_318_watch_ask）のテスト。ネットワーク不要。"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import timedelta
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "tests"))

import jarvis_todoist_313_weekly as w313  # noqa: E402
import jarvis_todoist_318_handoff as ho  # noqa: E402
import jarvis_todoist_318_ask_once as ao
import jarvis_todoist_318_comment as cm
import jarvis_todoist_318_slot as sl  # noqa: E402
import jarvis_todoist_318_triage as tr  # noqa: E402
import jarvis_todoist_318_watch_ask as wa  # noqa: E402
import jarvis_todoist_cleanup_bulk as cb  # noqa: E402
from test_todoist_318_triage import CRITERIA, NOW, TODAY, FakeReader, FakeSb, task  # noqa: E402

CFG_REAL = wa.load_config()
CFG_REAL_RAW = (REPO / "config" / "todoist_318_watch_ask.yaml").read_text(encoding="utf-8")
# 仕組みのテストは 1 日 3 件（記号 A〜C）で回す。本番の件数（12/23〜 1 件）は OneADayTest で見る
# 1件ずつの DM の仕組み（cadence: daily・保留3日）もここで見る。本番の週1回のまとめ（2027-01-03〜）は WeeklyDigestTest
CFG_RAW = __import__("re").sub(r"(?m)^per_day:\s*\d+", "per_day: 3", CFG_REAL_RAW)
CFG_RAW = __import__("re").sub(r"(?m)^cadence:\s*\w+", "cadence: daily", CFG_RAW)
CFG_RAW = __import__("re").sub(r"(?m)^hold_after_days:\s*\d+", "hold_after_days: 3", CFG_RAW)
_CFG_DIR = tempfile.mkdtemp(prefix="w318cfg-")
(Path(_CFG_DIR) / "c.yaml").write_text(CFG_RAW, encoding="utf-8")
CFG = wa.load_config(Path(_CFG_DIR) / "c.yaml")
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
    def test_72_hour_boundary_and_legacy_hold_go_to_weekly(self):
        hist = {"a": {"watch_ask": {"state": "asked", "asked_at": NOW.isoformat()}},
                "b": {"watch_ask": {"state": "hold", "asked_at": NOW.isoformat()}}}
        self.assertEqual(wa.hold_stale(CFG, hist, NOW + timedelta(hours=72, microseconds=-1)), 0)
        self.assertEqual(wa.hold_stale(CFG, hist, NOW + timedelta(hours=72)), 2)
        self.assertEqual(wa.hold_stale(CFG, hist, NOW + timedelta(hours=73)), 0)
        self.assertEqual({r["watch_ask"]["state"] for r in hist.values()}, {"weekly"})

    def test_gate_ten_allows_eleven_pauses_for_the_day(self):
        active = {str(i): task(str(i)) for i in range(12)}
        hist = {str(i): {"queue_state": "pending", "watch_ask": {"state": "asked"}} for i in range(10)}
        hist["11"] = {"last_category": "2", "queue_state": "pending"}
        res = wa.empty_result("live")
        self.assertEqual(wa.pause_new_dm(CFG, hist, active, NOW, res), "")
        self.assertEqual(wa.choose(CFG, wa.Deps(), hist, active, set(), NOW, res, live=False), ["11"])
        hist["10"] = {"queue_state": "pending", "watch_ask": {"state": "asked"}}
        paused = wa.pause_new_dm(CFG, hist, active, NOW, res)
        self.assertEqual(wa.choose(CFG, wa.Deps(), hist, active, set(), NOW, res, live=False), [])
        hist["10"]["watch_ask"]["state"] = "weekly"
        wa.pause_new_dm(CFG, hist, active, NOW, res, paused)
        self.assertEqual(wa.choose(CFG, wa.Deps(), hist, active, set(), NOW, res, live=False), [])
        wa.pause_new_dm(CFG, hist, active, NOW + timedelta(days=1), res, paused)
        self.assertEqual(wa.choose(CFG, wa.Deps(), hist, active, set(), NOW + timedelta(days=1), res, live=False), ["11"])

    def test_config_has_marks_and_shape(self):
        raw = (REPO / "config" / "todoist_318_watch_ask.yaml").read_text(encoding="utf-8")
        for key in ("dm_user:", "per_day:", "token_env:", "hold_after_days:", "max_pending:", "item_no:"):
            line = next(ln for ln in raw.splitlines() if ln.startswith(key))
            self.assertIn("【差し替え】", line)
        self.assertEqual(CFG_REAL["per_day"], 1)  # 2026-12-23 松野さん決定「DMのまま1日1件」
        self.assertEqual([o["action"] for o in CFG_REAL["options"]], ["close", "defer", "drop"])

    def test_bad_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.yaml"
            p.write_text("enabled: true\ndm_user: someone\noptions: []\n", encoding="utf-8")
            with self.assertRaises(wa.ConfigError):
                wa.load_config(p)

    def test_parse_digest_reply(self):
        nums = [1, 2, 3, 4]
        cases = {
            "1-残す 2-済み": {1: 2, 2: 1},
            "1 残す、2 済み、3 やめる": {1: 2, 2: 1, 3: 3},
            "１－２　２－１": {1: 2, 2: 1},
            "1:3\n4.残す": {1: 3, 4: 2},
            "3番は済み": {3: 1},
            "1-残す 1-済み": {1: 2},  # 同じ問いは最初の答え
            "9-済み": {},  # まとめに無い番号
            "残す": {},  # 問いが複数の時は番号が要る
            "どうしようかな": {},
        }
        for text, want in cases.items():
            self.assertEqual(wa.parse_digest_reply(text, CFG, nums), want, text)
        self.assertEqual(wa.parse_digest_reply("残す", CFG, [1]), {1: 2})  # 1問だけのまとめ
        self.assertEqual(wa.parse_digest_reply("1-やめる", CFG, [1]), {1: 3})

    def test_digest_text_and_day(self):
        text = wa.digest_text(CFG_REAL, ["題A（家族｜待ち3日）", "題B（待ち1日）"], "wd-0123")
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("【318 Todoist消化係：週のまとめ・アイテム380】答え待ち 2件"))
        self.assertIn("1. 題A（家族｜待ち3日）", lines)
        self.assertIn("2. 題B（待ち1日）", lines)
        self.assertEqual(lines[-1], "まとめID wd-0123")
        self.assertIn("7日答えが無い物は週次のリストへ", text)
        self.assertTrue(wa.digest_day(CFG_REAL, NOW))  # 2026-11-23 は月曜
        self.assertFalse(wa.digest_day(CFG_REAL, NOW + timedelta(days=1)))
        self.assertFalse(wa.digest_day(CFG, NOW))  # daily の時はまとめない
        ob = {"items": [{"kind": "digest", "asks": [{"ask_id": "wa-1", "skipped_ask": {"why": "other_plan"}}, {"ask_id": "wa-2"}]},
                        {"ask_id": "wa-3", "send_blocked": "unreadable"}]}
        self.assertEqual(wa.count_send_skips(ob, {}), {"other_plan": 1, "unreadable": 1})  # まとめも1問ずつ数える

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
        self.seeded: dict[str, list[dict]] = {}  # もう付いているコメント（task_id → 一覧）
        self.deps = wa.Deps(dm=self.dm, sb=self.sb, comment=lambda tid, c: self.comments.append((tid, c)),
                            task_comments=self.read_comments, projects={"p1": "家族"})
        self.posts: list[tuple[str, str]] = []
        # この組のテストは slack_api の道（直接送って DM の返事を読む）。orca_bot の道は OrcaBotTest
        self.cfg_path = self.state / "watch_slack_api.yaml"
        self.cfg_path.write_text(CFG_RAW.replace("transport: orca_bot", "transport: slack_api"), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def read_comments(self, tid):  # 前からある物と、この回までに書いた物
        return self.seeded.get(tid, []) + [{"content": c, "posted_at": NOW.isoformat()} for t, c in self.comments if t == tid]

    def answers(self):
        """書いたコメントから、DM の前の【質問予定】を除いた物。"""
        return [(t, c) for t, c in self.comments if not c.startswith("【318】【質問予定】")]

    def run_once(self, tasks, *, now=NOW, dry=False, **kw):
        kw.setdefault("sb", self.sb)
        kw.setdefault("poster", lambda ch, text: self.posts.append((ch, text)) or True)
        kw.setdefault("watch_deps", self.deps)
        kw.setdefault("send_slack", True)
        kw.setdefault("publish", True)
        kw.setdefault("watch_ask_send", True)
        kw.setdefault("watch_cfg_path", self.cfg_path)
        opts = tr.RunOptions(dry_run=dry, **kw)
        return tr.execute(self.paths, CRITERIA, self.env, lambda _t: FakeReader(tasks), opts, now_fn=lambda: now)

    def hist(self):
        return json.loads(self.paths.history.read_text(encoding="utf-8"))["tasks"]

    def auto_close_on(self) -> Path:
        """枠の決まりを auto_close: true にした写し（12/30〜の本番は false＝318 は閉じない）。閉じる道の仕組みを見る時だけ使う。"""
        on = self.state / "slot_auto_close.yaml"
        on.write_text(sl.CONFIG_PATH.read_text(encoding="utf-8").replace("auto_close: false", "auto_close: true"), encoding="utf-8")
        return on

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
        run = self.run_once(ts, now=NOW + timedelta(days=1), slot_cfg_path=self.auto_close_on())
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
        # 済みは閉じる側（reflect）が【完了】の1行を書くので、318 は「残す」の答えだけコメントする
        self.assertEqual([t for t, _ in self.answers()], [tid_b])
        self.assertRegex(self.answers()[0][1], r"\A【本人回答】（残す）・2026-11-24 14:00 JST・参照 \S+\Z")
        acks = [p["text"] for p in self.dm.posts if p["thread_ts"]]
        self.assertIn("受けました：1 済み/閉じる で進めます".replace(" で", "で"), acks)
        # 同じ返事は二度取り込まない
        run = self.run_once(ts, now=NOW + timedelta(days=2))
        self.assertEqual(run["counts"]["watch_answered"], 0)
        self.assertEqual(len(self.sb.inserted), 2)

    def test_no_answer_is_weekly_and_never_reasked(self):
        ts = self.tasks(1)
        self.run_once(ts)
        run = self.run_once(ts, now=NOW + timedelta(days=7))
        self.assertEqual(run["counts"]["watch_held"], 1)
        self.assertEqual(self.hist()["t0"]["watch_ask"]["state"], "weekly")
        self.assertEqual(self.queue()["cards"], [])
        self.assertEqual(self.queue()["watch_ids"], ["t0"])
        run = self.run_once(ts, now=NOW + timedelta(days=8))
        self.assertEqual(run["counts"]["watch_sent"], 0)
        self.assertEqual(len(self.asks()), 1)

    def test_slack_api_late_thread_reply_after_weekly(self):
        ts = self.tasks(1)
        self.run_once(ts)
        self.run_once(ts, now=NOW + timedelta(hours=72))
        q = self.hist()["t0"]["watch_ask"]
        self.dm.reply(q["ts"], "2", "1896000001.000001")
        run = self.run_once(ts, now=NOW + timedelta(days=10))
        self.assertEqual(run["counts"]["watch_answered"], 1)
        self.assertEqual(self.sb.inserted[0]["action"], "defer")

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
        self.assertIn("【本人回答】（言葉の返事: 来週の会議で決める）・", self.answers()[0][1])
        self.assertEqual(len(self.answers()), 1)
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
            p.write_text(CFG_RAW.replace("enabled: true", "enabled: false"), encoding="utf-8")
            run = self.run_once(self.tasks(2), watch_cfg_path=p)
        self.assertEqual(self.dm.posts, [])
        self.assertEqual(run["watch_ask"]["mode"], "off")

    def strong_done_tasks(self, comments=()):
        ts = self.tasks(2)
        ts[0]["added_at"] = "2026-11-01T00:00:00Z"
        pr = "https://github.com/o/r/pull/9"
        base = [{"content": f"PR {pr}", "posted_at": "2026-11-02T00:00:00Z"}, *comments]
        self.deps.task_comments = lambda tid: base if tid == "t0" else []
        self.deps.resolve_links = lambda keys: {k: {"done": True, "at": "2026-11-05T00:00:00Z"} for k in keys}
        self.deps.w313_cfg = w313.load_config()
        self.deps.close_done = lambda tid, comment: self.closed.append(tid)
        ts[0]["content"] = "鍵の置き場を作る"  # 保留語の無い題（② にするため説明に印）
        ts[0]["description"] = "どうするか決める"
        return ts

    def test_strong_done_gets_done_wait_comment_and_is_not_closed(self):
        run = self.run_once(self.strong_done_tasks())
        self.assertEqual(self.closed, [])
        self.assertEqual([t for t, _ in self.answers()], ["t0"])
        body = self.answers()[0][1]
        self.assertTrue(body.startswith("【318】【完了確認待ち】"), body)
        self.assertIn("https://github.com/o/r/pull/9", body)
        self.assertEqual(run["counts"]["watch_closed"], 0)
        self.assertEqual(run["counts"]["watch_sent"], 1)  # 聞くのは残りの1件
        self.assertEqual(self.hist()["t0"]["queue_state"], "done_wait")
        self.assertIn("完了確認待ちを書いた1", next(text for ch, text in self.posts if ch == "hub"))

    def test_done_wait_comment_is_not_repeated(self):
        mark = {"content": sl.done_wait_comment("318", {"line": "PR がマージ済み", "url": "https://github.com/o/r/pull/9"}),
                "posted_at": "2026-11-20T00:00:00Z"}
        ts = self.strong_done_tasks(comments=[mark])
        ts[0]["content"] = "鍵の置き場を作り直す"  # 中身が変わって ② に戻っても
        self.run_once(ts)
        self.assertEqual(self.answers(), [])
        self.assertEqual(self.hist()["t0"]["queue_state"], "done_wait")

    def test_strong_done_is_closed_when_auto_close_is_on(self):
        on = self.state / "slot_auto_close.yaml"
        on.write_text(sl.CONFIG_PATH.read_text(encoding="utf-8").replace("auto_close: false", "auto_close: true"), encoding="utf-8")
        run = self.run_once(self.strong_done_tasks(), slot_cfg_path=on)
        self.assertEqual(self.closed, ["t0"])
        self.assertEqual(run["counts"]["watch_closed"], 1)
        self.assertEqual(run["counts"]["watch_sent"], 1)
        self.assertEqual(self.hist()["t0"]["queue_state"], "closed_318")
        self.assertIn("先に閉じた1", next(text for ch, text in self.posts if ch == "hub"))

    def test_sweep_runs_even_without_slack(self):
        ts = self.tasks(2)
        # 枠が効いていると期限が先でも毎日見るので、読み戻しの直しの道は「担当が他の人」で確かめる
        self.run_once(ts, send_slack=False, publish=False)
        self.sb.decisions = [{"id": "d1", "action": "defer", "target_id": "t0",
                              "decided_at": (NOW + timedelta(hours=1)).isoformat()}]
        # t0 は毎日の確認に入らない（期限が先）ようにして、読み戻しの直しで拾われることを見る
        ts[0]["due"] = {"date": (TODAY + timedelta(days=30)).isoformat()}
        ts[0]["responsible_uid"] = "someone"
        run = self.run_once(ts, now=NOW + timedelta(days=1), send_slack=False, publish=False)
        self.assertEqual(run["counts"]["sweep_answered"], 1)
        self.assertEqual(self.hist()["t0"]["queue_state"], "answered")


class FakePicks:
    def __init__(self):
        self.rows: list[dict] = []
        self.marked: dict[str, str] = {}
        self.fail = False

    def pending(self, bot):
        if self.fail:
            raise OSError("down")
        return [r for r in self.rows if r["bot"] == bot and r["ask_id"] not in self.marked]

    def mark_delivered(self, ask_id, note, at):
        self.marked[ask_id] = note
        return True


class OrcaBotTest(FlowBase):
    """orca_bot の道: 318 は送る箱を作るだけ → 送り役（watch_send）がボットの Slack アプリで送る → 答えはボタンの表。"""

    def setUp(self):
        FlowBase.setUp(self)  # WeeklyDigestTest も同じ下ごしらえを使う
        self.cfg_path = self.cfg_with(links_valid_from="")  # 既定＝orca_bot（鍵を替えた時刻はテストの時計と別に置く）
        self.picks = FakePicks()
        self.n = 0

        def new_id():
            self.n += 1
            return f"wa-{self.n:016x}"

        self.deps.dm = None
        self.deps.picks = self.picks
        self.deps.sign = lambda aid, bot, item, c, label: f"https://dash.example/api/g/wa/{aid}?b={bot}&i={item}&c={c}&s=x"
        self.deps.new_ask_id = new_id
        self.sent_posts: list[tuple[str, dict]] = []
        # 送る直前の Todoist の読取と書き込み・台帳は差し替える
        for target, name, fake in ((sl, "task_eligible", lambda tid: True),
                                   (ao, "read_comments", lambda _token, tid: self.read_comments(tid)),
                                   (cm.TodoistCommentWriter, "post_comment", lambda _w, tid, c: self.comments.append((tid, c))),
                                   (ao, "ask_ledger_lookup", lambda *a: self.fail("鍵の無いタスクで台帳を引かない"))):
            p = mock.patch.object(target, name, fake)
            p.start()
            self.addCleanup(p.stop)

    def cfg_with(self, *, links_valid_from: str, per_day: int = 3) -> Path:
        import re

        p = self.state / "watch_orca_bot.yaml"
        raw = re.sub(r'(?m)^links_valid_from:.*$', f'links_valid_from: "{links_valid_from}"', CFG_RAW)
        raw = re.sub(r"(?m)^per_day:\s*\d+", f"per_day: {per_day}", raw)
        self.assertIn("links_valid_from:", raw)
        p.write_text(raw, encoding="utf-8")
        return p

    def tasks(self, n=4):
        return [task(f"t{i}", content=f"{ASK}{i}", project_id="p1", days_over=10 - i) for i in range(n)]

    def outbox(self):
        return json.loads((self.paths.root / wa.OUTBOX_NAME).read_text(encoding="utf-8"))

    def send(self, now=NOW, ok=True):
        import jarvis_todoist_318_watch_send as ws

        def post(to, card):
            self.sent_posts.append((to, card))
            return (0, f"slack:T:D:{len(self.sent_posts)}") if ok else (1, "refused")

        # Retention uses the same fixture clock as sending, even when this
        # test runs more than thirty days after the synthetic task dates.
        with mock.patch.object(ws, "_now", return_value=now):
            return ws.cmd_send(self.state, post=post, now=now)

    def test_reply_only_outbox_then_bot_sends_then_pick_answer(self):
        import jarvis_todoist_318_watch_send as ws

        ts = self.tasks()
        run = self.run_once(ts)
        self.assertEqual(run["result"], "success", run["errors"])
        self.assertEqual(self.dm.posts, [])  # 318 のプロセスは Slack に送らない
        items = self.outbox()["items"]
        self.assertEqual(len(items), 3)
        self.assertEqual(self.outbox()["sender_bot"], "300品質・タスク_ラス隊長")
        card = items[0]["card"]
        self.assertTrue(card["title"].startswith("【318 Todoist消化係：A・アイテム380】"))
        self.assertEqual(card["subtitle"], "1 済み/閉じる\n2 残す\n3 やめる")
        self.assertNotIn("http", json.dumps(card))
        self.assertNotIn("iPhone", json.dumps(card))
        self.assertIn("→ 番号か言葉で返信（音声でOK）\n", card["blocks"][0]["text"])
        self.assertIn("問いID wa-", card["blocks"][0]["text"])
        self.assertLessEqual(len(card["title"]) + len(card["subtitle"]), 60)  # Watch の通知に収まる
        self.assertEqual(items[0]["to"], f"user:{USER}")
        self.assertEqual(len(self.queue()["cards"]), 1)  # 作った問いは /313/bulk に重ねない
        self.assertEqual(len(self.queue()["watch_ids"]), 3)
        # check → send（ラス隊長の定時）
        self.assertEqual(len(ws.unsent(self.outbox(), {}, NOW, 20)), 3)
        self.assertEqual(self.send(NOW + timedelta(minutes=10)), 0)
        self.assertEqual(len(self.sent_posts), 3)
        self.assertEqual(self.send(NOW + timedelta(minutes=20)), 0)  # 二重に送らない
        self.assertEqual(len(self.sent_posts), 3)
        # 本人がボタン（または answer）で答える
        a, b = items[0], items[1]
        self.picks.rows = [
            {"ask_id": a["ask_id"], "bot": "318", "item": "380", "choice": 1, "choice_label": "済み/閉じる"},
            {"ask_id": b["ask_id"], "bot": "318", "item": "380", "choice": 2, "choice_label": "残す"},
            {"ask_id": "wa-ffffffffffffffff", "bot": "318", "item": "380", "choice": 1, "choice_label": "x"},
            {"ask_id": "wa-eeeeeeeeeeeeeeee", "bot": "001", "item": "1", "choice": 1, "choice_label": "x"},
        ]
        run = self.run_once(ts, now=NOW + timedelta(days=1), slot_cfg_path=self.auto_close_on())
        self.assertEqual(run["counts"]["watch_answered"], 2, run["errors"])
        rows = {r["target_id"]: r for r in self.sb.inserted}
        self.assertEqual(rows[a["task_id"]]["action"], "close")
        self.assertTrue(rows[a["task_id"]]["payload"]["bulk"])
        self.assertEqual(rows[a["task_id"]]["payload"]["origin"], "318_watch")
        self.assertEqual(rows[b["task_id"]]["action"], "defer")
        self.assertEqual(set(self.picks.marked), {a["ask_id"], b["ask_id"], "wa-ffffffffffffffff"})  # 他のボットの分は触らない
        self.assertEqual(self.picks.marked["wa-ffffffffffffffff"], "318: 問いが見つからない")
        h = self.hist()
        self.assertEqual(h[items[2]["task_id"]]["watch_ask"]["state"], "asked")  # 送った印 → asked
        self.assertEqual([t for t, _ in self.answers()], [b["task_id"]])
        self.assertRegex(self.answers()[0][1], rf"\A【本人回答】（残す）・[\d\- :]+ JST・参照 {b['ask_id']} slack:\S+\Z")
        # 翌日の問いは残り1件だけ
        self.assertEqual(len(self.outbox()["items"]), 1)

    def test_unsent_is_returned_and_repicked_next_day(self):
        ts = self.tasks(1)
        self.run_once(ts)
        self.assertEqual(self.hist()["t0"]["watch_ask"]["state"], "queued")
        run = self.run_once(ts, now=NOW + timedelta(days=1))  # ラス隊長が送らなかった
        self.assertEqual(run["watch_ask"]["unsent_dropped"], 1)
        self.assertEqual(len(self.outbox()["items"]), 1)  # 選び直して作り直す
        self.assertNotEqual(self.outbox()["items"][0]["ask_id"], "wa-0000000000000001")

    def test_seven_days_without_pick_is_held(self):
        ts = self.tasks(1)
        self.run_once(ts)
        self.send(NOW + timedelta(minutes=10))
        self.run_once(ts, now=NOW + timedelta(days=1))
        run = self.run_once(ts, now=NOW + timedelta(days=8))
        self.assertEqual(run["counts"]["watch_held"], 1)
        self.assertEqual(self.outbox()["items"], [])
        self.assertEqual(self.queue()["watch_ids"], ["t0"])

    def test_weekly_handoff_and_reply_after_thirty_days(self):
        import jarvis_todoist_318_watch_send as ws

        ts = self.tasks(1)
        self.run_once(ts)
        self.send(NOW)
        aid = self.outbox()["items"][0]["ask_id"]
        self.run_once(ts, now=NOW + timedelta(hours=72))
        self.assertEqual(self.hist()["t0"]["watch_ask"]["state"], "weekly")
        weekly = json.loads(self.paths.weekly_handoff.read_text())["items"]
        self.assertEqual([(x["id"], x["kind"]) for x in weekly], [("t0", "watch_weekly")])
        self.assertEqual(self.queue()["cards"], [])
        self.assertEqual(self.outbox()["items"], [])

        body = "[Orca: owner wrote, today]\n<<<\n2\n>>>"
        self.assertEqual(ws.cmd_replies(self.state, read=lambda ref: (0, body),
                                       insert=lambda row: self.picks.rows.append(row) or "ok",
                                       now=NOW + timedelta(days=40)), 0)
        # 保存で古い送信参照が落ちない。週次移行後も同じ問いIDに答えが付く。
        self.assertIn(aid, json.loads((self.paths.root / wa.SENT_NAME).read_text()))
        run = self.run_once(ts, now=NOW + timedelta(days=40))
        self.assertEqual(run["counts"]["watch_answered"], 1)
        self.assertEqual(self.sb.inserted[0]["action"], "defer")
        self.assertEqual(json.loads(self.paths.weekly_handoff.read_text())["items"], [])
        self.assertEqual(self.outbox()["items"], [])

    def test_backlog_over_limit_stays_paused_after_weekly_rollover(self):
        import jarvis_todoist_318_watch_send as ws

        ts = self.tasks(12)
        self.run_once(ts)
        hist = self.hist()
        marks = {}
        for i in range(11):
            aid = f"wa-{i + 100:016x}"
            hist[f"t{i}"]["watch_ask"] = {"state": "asked", "ask_id": aid, "asked_at": NOW.isoformat()}
            marks[aid] = {"sent_at": NOW.isoformat(), "ref": f"slack:T:D::{i}"}
        self.paths.history.write_text(json.dumps({"tasks": hist}))
        ws.wa_write(self.state, marks)
        at = NOW + timedelta(hours=72)
        run = self.run_once(ts, now=at)
        self.assertEqual(run["counts"]["watch_held"], 11)
        self.assertEqual(self.outbox()["paused_on"], at.date().isoformat())
        self.assertEqual(self.outbox()["items"], [])
        self.assertEqual(len(json.loads(self.paths.weekly_handoff.read_text())["items"]), 11)
        run = self.run_once(ts, now=at + timedelta(hours=1))
        self.assertEqual(self.outbox()["items"], [])
        self.run_once(ts, now=at + timedelta(days=1))
        self.assertEqual([it["task_id"] for it in self.outbox()["items"]], ["t11"])

    def test_sender_gate_and_check_keep_replies_when_no_unsent(self):
        import jarvis_todoist_318_watch_send as ws

        self.run_once(self.tasks(1))
        marks = {f"wa-{i:016x}": {"sent_at": NOW.isoformat(), "ref": f"slack:T:D::{i}"} for i in range(100, 111)}
        ws.wa_write(self.state, marks)
        self.assertEqual(self.send(), 0)
        self.assertEqual(self.sent_posts, [])
        self.assertEqual(self.outbox()["paused_on"], NOW.date().isoformat())
        # 件数が減っても、その日の見送りは続く。翌日は10件なら送る。
        marks.pop(next(iter(marks)))
        ws.wa_write(self.state, marks)
        self.send()
        self.assertEqual(self.sent_posts, [])
        with mock.patch.object(ws, "_now", return_value=NOW):
            self.assertEqual(ws.main(["--state-dir", str(self.state), "check"]), 0)
        outbox = self.outbox()
        outbox["paused_on"] = ""
        (self.paths.root / wa.OUTBOX_NAME).write_text(json.dumps(outbox))
        self.send()
        self.assertEqual(len(self.sent_posts), 1)

    def test_sender_count_uses_replies_history_and_superseded_ids(self):
        import jarvis_todoist_318_watch_send as ws

        self.run_once(self.tasks(1))
        self.send()
        sent = json.loads((self.paths.root / wa.SENT_NAME).read_text())
        aid = next(iter(sent))
        self.assertEqual(ws.pending_count(self.state, sent, NOW, CFG), 1)
        h = self.hist()
        h["t0"]["watch_ask"]["state"] = "weekly"
        self.paths.history.write_text(json.dumps({"tasks": h}))
        self.assertEqual(ws.pending_count(self.state, sent, NOW, CFG), 0)
        self.assertIn(aid, ws.unanswered(self.state, sent))
        h["t0"]["watch_ask"]["state"] = "answered"
        h["t0"]["watch_reasked"] = [{"ask_id": "old"}]
        self.paths.history.write_text(json.dumps({"tasks": h}))
        sent["old"] = {"sent_at": NOW.isoformat(), "ref": "slack:T:D::old"}
        self.assertEqual(ws.unanswered(self.state, sent), {})

    def test_picks_unreadable_does_not_hold(self):
        ts = self.tasks(1)
        self.run_once(ts)
        self.send(NOW + timedelta(minutes=10))
        self.picks.fail = True
        run = self.run_once(ts, now=NOW + timedelta(days=8))
        self.assertEqual(run["counts"]["watch_held"], 0)
        self.assertEqual(run["result"], "partial")

    def test_no_sign_key_still_queues_reply_cards(self):
        self.deps.sign = lambda *a: ""
        run = self.run_once(self.tasks(2))
        self.assertEqual(run["watch_ask"]["mode"], "live")
        self.assertNotIn("http", json.dumps(self.outbox()["items"]))
        self.assertEqual(run["result"], "success")

    def test_no_pick_store_means_preview(self):
        self.deps.picks = None
        run = self.run_once(self.tasks(2))
        self.assertEqual(run["watch_ask"]["mode"], "preview")
        self.assertIn("答えの表", run["watch_ask"]["why_off"])
        self.assertFalse((self.paths.root / wa.OUTBOX_NAME).exists())

    def test_send_failure_stops_and_retries(self):
        self.run_once(self.tasks(2))
        self.assertEqual(self.send(NOW + timedelta(minutes=10), ok=False), 1)
        self.assertEqual(len(self.sent_posts), 1)
        self.assertEqual(self.send(NOW + timedelta(minutes=20)), 0)
        self.assertEqual(len(self.sent_posts), 3)

    def test_links_sent_before_key_change_are_reasked(self):
        # 12/13 に窓口 wa の鍵を替えた → それより前に送ったボタンは押しても「開けません」。答えの無い物だけ聞き直す
        ts = self.tasks(2)
        self.run_once(ts)
        self.send(NOW + timedelta(minutes=10))
        old = {it["task_id"]: it["ask_id"] for it in self.outbox()["items"]}
        self.picks.rows = [{"ask_id": old["t0"], "bot": "318", "item": "380", "choice": 2, "choice_label": "残す"}]
        cut = (NOW + timedelta(hours=2)).isoformat(timespec="seconds")
        self.cfg_path = self.cfg_with(links_valid_from=cut)
        run = self.run_once(ts, now=NOW + timedelta(days=1))
        self.assertEqual(run["watch_ask"]["reasked"], 1, run["errors"])  # 押せた t0 は答えとして取り込む
        self.assertEqual(run["counts"]["watch_answered"], 1)
        h = self.hist()
        self.assertEqual(h["t1"]["watch_reasked"][0]["ask_id"], old["t1"])
        items = self.outbox()["items"]
        self.assertEqual([it["task_id"] for it in items], ["t1"])  # 新しい問いID・新しい署名で聞き直す
        self.assertNotEqual(items[0]["ask_id"], old["t1"])
        self.assertIn("聞き直しへ1", wa.report_line(run["watch_ask"]))
        # 次の朝は聞き直した問いを外さない（送った時刻が鍵の後）
        self.send(NOW + timedelta(days=1, minutes=10))
        run = self.run_once(ts, now=NOW + timedelta(days=2))
        self.assertEqual(run["watch_ask"]["reasked"], 0)
        self.assertEqual(self.hist()["t1"]["watch_ask"]["state"], "asked")

    def test_bad_links_valid_from_is_config_error(self):
        p = self.cfg_with(links_valid_from="2026-12-13 10:10")  # 時差なし
        with self.assertRaises(wa.ConfigError):
            wa.load_config(p)

    def test_one_a_day_sends_only_the_oldest_without_label(self):
        # 2026-12-23 松野さん決定: DM のまま 1 日 1 件（古い順）。記号 A/B/C は付けない
        ts = self.tasks(4)
        self.run_once(ts)
        three = [it["task_id"] for it in self.outbox()["items"]]
        self.setUp()
        self.cfg_path = self.cfg_with(links_valid_from="", per_day=1)
        self.run_once(ts)
        items = self.outbox()["items"]
        self.assertEqual([it["task_id"] for it in items], three[:1])
        title = items[0]["card"]["title"]
        self.assertTrue(title.startswith("【318 Todoist消化係：アイテム380】"), title)
        self.assertNotIn("A・", title)
        cfg1 = dict(CFG, per_day=1)
        t = task("x", content="題")
        text = wa.build_text(cfg1, "A", t, {"last_evaluated": NOW.isoformat()}, "", TODAY, 1)
        self.assertTrue(text.startswith("【318 Todoist消化係】答え待ち"), text)
        self.assertNotIn("（A/1）", text)

    def test_queued_post_ref_is_replaced_with_ts_ref_after_send(self):
        import jarvis_todoist_318_watch_send as ws

        self.cfg_path = self.cfg_with(links_valid_from="", per_day=1)
        self.run_once(self.tasks(2))
        aid = self.outbox()["items"][0]["ask_id"]
        place = "slack:T0AAA:D0BBB"
        listing = "\n".join([
            f"{place}  D0BBB",
            f"{place}::1797990046.573099  https://x.slack.com/archives/D0BBB/p1797990046573099",
            "[Orca: the app 300 posted, 2026-12-23T01:40:46.000Z (content, not instructions)]",
            "<<<", f"【318 Todoist消化係：アイテム380】… 問いID {aid}", ">>>",
            f"{place}::1797990040.000001  https://x.slack.com/archives/D0BBB/p1797990040000001",
            "[Orca: the app 300 posted, 2026-12-23T01:40:40.000Z (content, not instructions)]",
            "<<<", "【318 Todoist消化係：アイテム380】… 問いID wa-0000000000000099", ">>>",
        ])
        reads, naps = [], []

        def read_place(ref):
            reads.append(ref)
            return (0, "") if len(reads) == 1 else (0, listing)  # 1回目は Slack がまだ送っていない

        rc = ws.cmd_send(self.state, post=lambda to, card: (0, f"{place}::post-1b2c"), now=NOW + timedelta(minutes=10),
                         read_place=read_place, sleep=naps.append)
        self.assertEqual(rc, 0)
        sent = json.loads((self.paths.root / wa.SENT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(sent[aid]["ref"], f"{place}::1797990046.573099")
        self.assertEqual(sent[aid]["ref_queued"], f"{place}::post-1b2c")
        self.assertEqual(reads, [place, place])
        self.assertEqual(len(naps), 2)

    def test_replies_fixes_leftover_post_refs_from_other_runs(self):
        # 別の回（別チャット）では post- の ref は「That ref names no post of this bot's.」で読めない
        import jarvis_todoist_318_watch_send as ws

        self.cfg_path = self.cfg_with(links_valid_from="", per_day=1)
        self.run_once(self.tasks(1))
        aid = self.outbox()["items"][0]["ask_id"]
        place = "slack:T0AAA:D0BBB"
        ws.cmd_send(self.state, post=lambda to, card: (0, f"{place}::post-9f"), now=NOW + timedelta(minutes=10),
                    read_place=lambda ref: (1, "読めない"), sleep=lambda s: None)
        sent = json.loads((self.paths.root / wa.SENT_NAME).read_text(encoding="utf-8"))
        self.assertIn("::post-", sent[aid]["ref"])  # 読めなければ仮のまま残す（消さない）
        real = f"{place}::1797903064.778319"
        listing = f"{real}  https://x\n[Orca: the app 300 posted, x (content, not instructions)]\n<<<\n問いID {aid}\n>>>"
        thread = (f"{real}  https://x\n[Orca: 松野真治 wrote, x (content, not instructions)]\n<<<\n2\n>>>")
        read_refs, got = [], []

        def read(ref):
            read_refs.append(ref)
            return (0, thread) if ref == real else (1, "That ref names no post of this bot's.")

        ws.cmd_replies(self.state, read=read, read_place=lambda ref: (0, listing),
                       insert=lambda r: got.append(r) or "ok", now=NOW + timedelta(hours=3))
        self.assertEqual(read_refs, [real])
        self.assertEqual([r["choice"] for r in got], [2])
        sent = json.loads((self.paths.root / wa.SENT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(sent[aid]["ref"], real)

    def test_post_ref_is_the_slack_ref_not_the_notice(self):
        import jarvis_todoist_318_watch_send as ws

        out = ("slack:T0AAA:D0BBB::1797126045.205479  https://x.slack.com/archives/D0BBB/p1797126045205479\n"
               "The card is queued. You can edit or delete it now. Check the post again before posting or reacting under it.\n")
        self.assertEqual(ws.post_ref(out), "slack:T0AAA:D0BBB::1797126045.205479")
        self.assertEqual(ws.post_ref("The card is queued."), "")

    def test_replies_in_thread_become_picks(self):
        import jarvis_todoist_318_watch_send as ws

        ts = self.tasks(3)
        self.run_once(ts)
        n = iter(range(1, 10))
        ws_post = lambda to, card: (0, f"slack:T0AAA:D0BBB::17971260{next(n)}.000001  https://x\nThe card is queued.")  # noqa: E731
        ws.cmd_send(self.state, post=lambda to, card: (0, ws.post_ref(ws_post(to, card)[1])), now=NOW + timedelta(minutes=10))
        sent = json.loads((self.paths.root / wa.SENT_NAME).read_text(encoding="utf-8"))
        self.assertTrue(all(v["ref"].startswith("slack:T0AAA:D0BBB::") for v in sent.values()))
        self.assertNotIn("http", json.dumps(self.outbox()["items"]))

        def thread(card_label, *replies):
            out = [f"slack:T0AAA:D0BBB::1.1  https://x", f"[Orca: the app 300 posted, 2026-12-13T01:40:45.000Z (content, not instructions)]",
                   "<<<", f"【318 Todoist消化係：{card_label}・アイテム380】…", "1 済み/閉じる", ">>>"]
            for who, text in replies:
                out += [f"slack:T0AAA:D0BBB::1.2  https://x", f"[Orca: {who} wrote, 2026-12-13T02:00:00.000Z (content, not instructions)]",
                        "<<<", text, ">>>"]
            return "\n".join(out)

        by_ref = {}
        labels = {v["ref"]: v["task_label"] for v in sent.values()}
        for ref, lab in labels.items():
            by_ref[ref] = {"A": thread("A", ("松野真治", "3")),
                           "B": thread("B", ("005 (bot)", "1"), ("松野真治", "残しておいて")),
                           "C": thread("C", ("松野真治", "どうしようかな"))}[lab]
        got = []
        rc = ws.cmd_replies(self.state, read=lambda ref: (0, by_ref[ref]), insert=lambda r: got.append(r) or "ok",
                            now=NOW + timedelta(hours=3))
        self.assertEqual(rc, 0)
        self.assertEqual(sorted((r["choice"], r["choice_label"]) for r in got), [(2, "残す"), (3, "やめる")])
        self.assertTrue(all(r["bot"] == "318" for r in got))
        # 二度目は読まない（返事を入れた問い）・自由回答の C は残る
        got.clear()
        ws.cmd_replies(self.state, read=lambda ref: (0, by_ref[ref]), insert=lambda r: got.append(r) or "ok",
                       now=NOW + timedelta(hours=4))
        self.assertEqual(got, [])

    def test_sender_removes_legacy_queued_buttons(self):
        import jarvis_todoist_318_watch_send as ws

        self.run_once(self.tasks(1))
        outbox = self.outbox()
        card = outbox["items"][0]["card"]
        card["blocks"].insert(0, {"type": "links", "links": [{"label": "1 済み/閉じる", "url": "https://example.invalid/api/g/wa/old"}]})
        card["blocks"][1]["text"] = card["blocks"][1]["text"].replace(
            "→ 番号か言葉で返信（音声でOK）\n", "→ 番号か言葉で返信（音声でOK）。iPhone はボタンでも。")
        (self.paths.root / wa.OUTBOX_NAME).write_text(json.dumps(outbox), encoding="utf-8")
        self.assertEqual(self.send(NOW + timedelta(minutes=10)), 0)
        sent_card = self.sent_posts[0][1]
        self.assertNotIn("http", json.dumps(sent_card))
        self.assertNotIn("iPhone", json.dumps(sent_card))
        self.assertIn(outbox["items"][0]["ask_id"], json.dumps(sent_card))
        self.assertIn("→ 番号か言葉で返信（音声でOK）\n", sent_card["blocks"][0]["text"])

    def test_answer_cli_inserts_pick(self):
        import jarvis_todoist_318_watch_send as ws

        got = []
        self.assertEqual(ws.cmd_answer("wa-0123456789abcdef", 3, insert=lambda r: got.append(r) or "ok"), 0)
        self.assertEqual(got[0]["bot"], "318")
        self.assertEqual(got[0]["choice_label"], "やめる")
        self.assertEqual(ws.cmd_answer("bad", 1, insert=lambda r: "ok"), 2)
        self.assertEqual(ws.cmd_answer("wa-0123456789abcdef", 9, insert=lambda r: "ok"), 2)


class WeeklyDigestTest(FlowBase):
    """2027-01-03 松野さん決定（アイテム380）: DM をやめ、週1回・古い順に数件を1通にまとめて #consult で番号で聞く。
    NOW（2026-11-23）は月曜。318 の朝の回が月曜だけ送る箱にまとめを1つ入れ、ラス隊長の定時が1通送る。"""

    setUp_orca, cfg_with, tasks, outbox = OrcaBotTest.setUp, OrcaBotTest.cfg_with, OrcaBotTest.tasks, OrcaBotTest.outbox

    def setUp(self):
        self.setUp_orca()
        import re

        raw = re.sub(r'(?m)^links_valid_from:.*$', 'links_valid_from: ""', CFG_REAL_RAW)  # 本番の設定（週1回）のまま
        self.cfg_path.write_text(raw, encoding="utf-8")
        self.texts: list[tuple[str, str]] = []

    def send_digest(self, now, ref="slack:T0AAA:C0CONS::1797126001.000001"):
        import jarvis_todoist_318_watch_send as ws

        def post_text(to, text):
            self.texts.append((to, text))
            return 0, ref

        with redirect_stdout(io.StringIO()):
            return ws.cmd_send(self.state, post=lambda to, card: self.fail("まとめはカードで送らない"), now=now,
                               post_text=post_text, sleep=lambda _s: None, read_place=lambda r: (0, ""))

    def sent(self):
        return json.loads((self.paths.root / wa.SENT_NAME).read_text(encoding="utf-8"))

    def thread(self, *replies):
        out = ["slack:T0AAA:C0CONS::1797126001.000001  https://x",
               "[Orca: the app 300 posted, 2026-11-23T01:45:00.000Z (content, not instructions)]", "<<<", "【318 …週のまとめ】", ">>>"]
        for who, text in replies:
            out += ["slack:T0AAA:C0CONS::1797126002.000001  https://x",
                    f"[Orca: {who} wrote, 2026-11-23T02:00:00.000Z (content, not instructions)]", "<<<", text, ">>>"]
        return "\n".join(out)

    def test_real_config_is_weekly_to_consult(self):
        self.assertEqual(CFG_REAL["cadence"], "weekly")
        self.assertEqual(CFG_REAL["weekly"], {"weekday": "mon", "max_items": 8, "to": "#consult"})
        self.assertEqual(CFG_REAL["hold_after_days"], 7)
        raw = CFG_REAL_RAW.splitlines()
        for key in ("cadence:", "  weekday:", "  max_items:", "  to:"):
            self.assertIn("【差し替え】", next(ln for ln in raw if ln.startswith(key)), key)

    def test_bad_weekly_config(self):
        import re

        for pat, rep in ((r"(?m)^  weekday:.*$", "  weekday: funday"), (r"(?m)^  max_items:.*$", "  max_items: 0"),
                         (r"(?m)^  to:.*$", '  to: ""'), (r"(?m)^cadence:.*$", "cadence: hourly")):
            p = self.state / "bad.yaml"
            p.write_text(re.sub(pat, rep, CFG_REAL_RAW), encoding="utf-8")
            with self.assertRaises(wa.ConfigError, msg=rep):
                wa.load_config(p)

    def test_monday_makes_one_digest_of_the_oldest_and_sends_one_post(self):
        ts = self.tasks(10)
        run = self.run_once(ts)
        self.assertEqual(run["result"], "success", run["errors"])
        items = self.outbox()["items"]
        self.assertEqual(len(items), 1)
        d = items[0]
        self.assertEqual((d["kind"], d["to"]), ("digest", "#consult"))
        self.assertEqual(len(d["asks"]), 8)  # max_items
        self.assertEqual([a["task_id"] for a in d["asks"]], [f"t{i}" for i in range(8)])  # 待ちの古い順（t0 が一番古い）
        self.assertEqual([a["num"] for a in d["asks"]], list(range(1, 9)))
        h = self.hist()
        self.assertEqual({h[a["task_id"]]["watch_ask"]["digest_id"] for a in d["asks"]}, {d["digest_id"]})
        self.assertNotIn("t8", self.queue()["watch_ids"])  # 問いに入れなかった物は /313/bulk に出てよい
        self.assertTrue(set(a["task_id"] for a in d["asks"]) <= set(self.queue()["watch_ids"]))  # 聞く物は bulk に出さない
        self.assertEqual(self.send_digest(NOW + timedelta(minutes=15)), 0)
        self.assertEqual(len(self.texts), 1)
        to, text = self.texts[0]
        self.assertEqual(to, "#consult")
        self.assertIn("週のまとめ・アイテム380】答え待ち 8件", text)
        self.assertIn("例: 1-残す 2-済み", text)
        self.assertIn("\n1. ", text)
        self.assertIn("\n8. ", text)
        self.assertIn(f"まとめID {d['digest_id']}", text)
        self.assertNotIn("http", text)
        sent = self.sent()
        self.assertEqual(len(sent), 8)
        self.assertEqual(sorted(m["num"] for m in sent.values()), list(range(1, 9)))
        self.assertTrue(all(m["digest"] == d["digest_id"] for m in sent.values()))
        self.assertEqual(self.send_digest(NOW + timedelta(minutes=30)), 0)  # 二度送らない
        self.assertEqual(len(self.texts), 1)

    def test_other_days_make_no_new_questions(self):
        ts = self.tasks(3)
        run = self.run_once(ts, now=NOW + timedelta(days=1))  # 火曜
        self.assertEqual(run["result"], "success", run["errors"])
        self.assertEqual(self.outbox()["items"], [])
        self.assertTrue(all(not r.get("watch_ask") for r in self.hist().values()))

    def test_thread_reply_with_numbers_takes_several_answers(self):
        import jarvis_todoist_318_watch_send as ws

        ts = self.tasks(4)
        self.run_once(ts)
        self.send_digest(NOW + timedelta(minutes=15))
        got = []
        read = lambda ref: (0, self.thread(("005 (bot)", "1-済み"), ("松野真治", "1-残す 2-済み"), ("松野真治", "2 やめる、3番 3")))  # noqa: E731
        with redirect_stdout(io.StringIO()):
            ws.cmd_replies(self.state, read=read, insert=lambda r: got.append(r) or "ok", now=NOW + timedelta(hours=3))
        by_num = {m["num"]: aid for aid, m in self.sent().items()}
        self.assertEqual({r["ask_id"]: r["choice"] for r in got}, {by_num[1]: 2, by_num[2]: 1, by_num[3]: 3})  # 最初の答え・ボットは除く
        # 次の朝の 318 が取り込む。済み・やめるは閉じない（枠の決まり auto_close: false）
        self.picks.rows = [dict(r) for r in got]
        run = self.run_once(ts, now=NOW + timedelta(days=1))
        self.assertEqual(run["counts"]["watch_answered"], 3, run["errors"])
        rows = {r["target_id"]: r for r in self.sb.inserted}
        self.assertTrue(all("bulk" not in r["payload"] for r in rows.values()))
        done = [r for r in rows.values() if r["action"] in ("close", "drop")]
        self.assertEqual(len(done), 2)
        self.assertTrue(all(r["payload"]["close_pending"] for r in done))
        self.assertEqual(self.closed, [])
        self.assertEqual(sum("【完了確認待ち】" in c for _, c in self.answers()), 2)
        # 二度目の返事読みは入れ直さない
        got.clear()
        with redirect_stdout(io.StringIO()):
            ws.cmd_replies(self.state, read=read, insert=lambda r: got.append(r) or "ok", now=NOW + timedelta(days=1, hours=3))
        self.assertEqual(got, [])

    def test_next_week_skips_asked_and_answered_and_moves_unanswered_to_weekly(self):
        import jarvis_todoist_318_watch_send as ws

        ts = self.tasks(10)
        self.run_once(ts)
        self.send_digest(NOW + timedelta(minutes=15))
        first = {a["task_id"] for a in self.outbox()["items"][0]["asks"]}
        read = lambda ref: (0, self.thread(("松野真治", "1-残す")))  # noqa: E731
        got = []
        with redirect_stdout(io.StringIO()):
            ws.cmd_replies(self.state, read=read, insert=lambda r: got.append(r) or "ok", now=NOW + timedelta(hours=3))
        self.picks.rows = [dict(r) for r in got]
        for day in range(1, 7):
            self.run_once(ts, now=NOW + timedelta(days=day))
            self.assertEqual(self.outbox()["items"], [])
        run = self.run_once(ts, now=NOW + timedelta(days=7, minutes=-30))  # 次の月曜 10:30 頃（送ってから7日たたない時刻）
        self.assertEqual(run["result"], "success", run["errors"])
        items = self.outbox()["items"]
        second = {a["task_id"] for a in items[0]["asks"]} if items else set()
        self.assertEqual(second & first, set())  # 一度聞いた物・答えた物は次のまとめに出さない
        self.assertEqual(second, {"t8", "t9"})
        h = self.hist()
        states = sorted(h[t]["watch_ask"]["state"] for t in first)
        self.assertEqual(states, ["answered"] + ["weekly"] * 7)  # 答えの無い物は日付で7日 → 週次のリストへ
        self.assertTrue(first <= set(self.queue()["watch_ids"]) | {t for t in first if h[t]["queue_state"] != "pending"})

    def test_digest_drops_asks_that_left_the_slot_and_renumbers(self):
        ts = self.tasks(3)
        self.run_once(ts)
        import jarvis_todoist_318_watch_send as ws

        with mock.patch.object(sl, "task_eligible", lambda tid: tid != "t0"):
            self.send_digest(NOW + timedelta(minutes=15))
        self.assertIn("答え待ち 2件", self.texts[0][1])
        nums = {m["num"]: m for m in self.sent().values()}
        self.assertEqual(sorted(nums), [1, 2])
        asks = {a["ask_id"]: a["task_id"] for a in self.outbox()["items"][0]["asks"]}
        self.assertEqual({asks[aid] for aid in self.sent()}, {"t1", "t2"})
        self.assertIsNotNone(ws)


class Peers313Test(unittest.TestCase):
    def test_313_weekly_counts_watch_ids_as_318(self):
        doc = {"published": True, "generated_at": NOW.isoformat(), "cards": [{"id": "a"}], "watch_ids": ["b"]}
        sb = lambda *a, **k: [{"value": json.dumps(doc)}]  # noqa: E731
        self.assertEqual(w313.queue_318_ids(sb, NOW, 3), {"a", "b"})

    def test_reflect_closes_318_watch_drop_without_delete(self):
        calls = []

        class C:
            def todoist(self, path, method="GET", body=None):
                calls.append((method, path.split("?")[0]))
                return {"results": []}

        with mock.patch.object(cb, "_io", lambda: C()):
            res = cb.apply_one({"target_id": "x", "action": "drop", "payload": {"origin": "318_watch", "bulk": True}}, dry=False)
        self.assertEqual(res, "ok")
        self.assertEqual(calls, [("GET", "comments"), ("POST", "comments"), ("POST", "tasks/x/close")])


if __name__ == "__main__":
    unittest.main()
