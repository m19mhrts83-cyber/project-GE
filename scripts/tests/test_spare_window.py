"""余り枠の窓（spare_window）と社員の待ち行列（employee_buildout）。架空の値だけ・AI も外部も呼ばない。"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import employee_buildout as eb  # noqa: E402
import spare_window as sw  # noqa: E402

JST = sw.JST


def usage(engine, used, reset, age=1):
    data = {e: {"weekly": {"used_percent": 10, "resets_at_ts": (reset + timedelta(days=3)).timestamp()}, "age_min": 1}
            for e in sw.ENGINES}
    data[engine] = {"weekly": {"used_percent": used, "resets_at_ts": reset.timestamp()}, "age_min": age}
    return json.dumps(data)


class WindowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.reset = datetime(2026, 12, 16, 6, 59, tzinfo=JST)

    def ev(self, used, now, engine="claude", reset=None, **kw):
        return sw.evaluate(engine, usage(engine, used, reset or self.reset), now=now, root=self.root, **kw)

    def test_open_inside_width_and_closed_before(self):
        self.assertFalse(self.ev(50, self.reset - timedelta(hours=25), record=False)["open"])
        r = self.ev(50, self.reset - timedelta(hours=23), record=False)
        self.assertTrue(r["open"])
        self.assertEqual(r["reason"], "window_open")

    def test_closed_at_cap_per_engine(self):
        now = self.reset - timedelta(hours=5)
        self.assertFalse(self.ev(95, now, record=False)["open"])
        self.assertTrue(self.ev(94.9, now, record=False)["open"])
        self.assertFalse(self.ev(90, now, engine="codex", record=False)["open"])
        self.assertTrue(self.ev(89, now, engine="codex", record=False)["open"])

    def test_minimum_line_is_midnight_before_recovery(self):
        sw.write_json(self.root / "config.json", {"width_hours": {"claude": 1}})
        # 幅1時間でも、回復日の 0:00 JST（回復の前夜）から開く
        self.assertTrue(self.ev(10, datetime(2026, 12, 16, 0, 5, tzinfo=JST), record=False)["open"])
        self.assertFalse(self.ev(10, datetime(2026, 12, 15, 23, 55, tzinfo=JST), record=False)["open"])

    def test_stale_or_unavailable_usage_is_closed(self):
        raw = usage("claude", 10, self.reset, age=40)
        r = sw.evaluate("claude", raw, now=self.reset - timedelta(hours=2), root=self.root, record=False)
        self.assertFalse(r["open"])
        self.assertIn("usage_unavailable", r["reason"])

    def test_japanese_text_form(self):
        raw = "claude  5時間枠 9%（12/15 02:59 回復） / 週枠 89%（12/16 06:59 回復） ※1分前の値\n"
        r = sw.evaluate("claude", raw, now=datetime(2026, 12, 15, 12, 0, tzinfo=JST), root=self.root, record=False)
        self.assertTrue(r["open"])

    def test_recovery_widens_when_underused(self):
        self.ev(80, self.reset - timedelta(hours=10))
        nxt = self.reset + timedelta(days=7)
        r = self.ev(1, self.reset + timedelta(hours=1), reset=nxt)
        self.assertEqual(r["adjusted"]["new_width_hours"], 30)
        self.assertEqual(sw.load_config(self.root)["width_hours"]["claude"], 30)
        line = json.loads((self.root / "history.jsonl").read_text().splitlines()[0])
        self.assertEqual((line["engine"], line["last_used_percent"], line["width_hours"]), ("claude", 80, 24))
        self.assertIn("underused", line["reason"])

    def test_no_adjustment_without_recovery_or_when_used_up(self):
        self.ev(94, self.reset - timedelta(hours=10))
        r = self.ev(94, self.reset - timedelta(hours=9))  # 同じ回復時刻（ゆれ）では記録しない
        self.assertNotIn("adjusted", r)
        self.assertFalse((self.root / "history.jsonl").exists())
        r = self.ev(1, self.reset + timedelta(hours=1), reset=self.reset + timedelta(days=7))
        self.assertEqual(r["adjusted"]["new_width_hours"], 24)  # 94% は使い切れた
        self.assertIn("kept", r["adjusted"]["reason"])

    def test_cap_reached_early_narrows_to_floor(self):
        self.ev(96, self.reset - timedelta(hours=10))   # 回復の10時間前に上限へ
        self.ev(97, self.reset - timedelta(hours=1))
        r = self.ev(1, self.reset + timedelta(hours=1), reset=self.reset + timedelta(days=7))
        self.assertEqual(r["adjusted"]["new_width_hours"], 21)
        self.assertIn("cap_hit_early", r["adjusted"]["reason"])

    def test_cap_reached_late_is_not_narrowed(self):
        self.ev(96, self.reset - timedelta(hours=2))
        r = self.ev(1, self.reset + timedelta(hours=1), reset=self.reset + timedelta(days=7))
        self.assertEqual(r["adjusted"]["new_width_hours"], 24)

    def test_width_bounds(self):
        self.assertEqual(sw.adjust_width(70, 10, None, self.reset, 7)[0], 72)
        self.assertEqual(sw.adjust_width(72, 10, None, self.reset, 7)[0], 72)
        cap = self.reset - timedelta(hours=9)
        self.assertEqual(sw.adjust_width(8, 99, cap, self.reset, 7)[0], 7)  # 最低線より狭くしない
        self.assertAlmostEqual(sw.floor_hours(self.reset), 6 + 59 / 60, places=2)

    def test_engines_are_independent(self):
        self.ev(80, self.reset - timedelta(hours=10), engine="codex")
        self.ev(1, self.reset + timedelta(hours=1), engine="claude", reset=self.reset + timedelta(days=7))
        self.assertFalse((self.root / "history.jsonl").exists())

    def test_five_hour_boundaries_and_weekly_cap(self):
        now = self.reset - timedelta(days=3)
        for engine in sw.ENGINES:
            for minutes, used, weekly, expected in (
                    (60, 49.9, 40, True), (60.01, 10, 40, False),
                    (1, 50, 40, False), (0, 10, 40, False), (-1, 10, 40, False),
                    (1, 10, sw.DEFAULT_MAX_USED[engine], False)):
                with self.subTest(engine=engine, minutes=minutes, used=used, weekly=weekly):
                    data = json.loads(usage(engine, weekly, self.reset))
                    data[engine]["five_hour"] = {"used_percent": used,
                                                  "resets_at_ts": (now + timedelta(minutes=minutes)).timestamp()}
                    result = sw.evaluate(engine, json.dumps(data), now=now, root=self.root, record=False)
                    self.assertEqual(result["open"], expected)
                    if expected:
                        self.assertEqual(result["open_windows"], ["five_hour"])
                        self.assertEqual(result["reason"], "five_hour_window_open")
                        self.assertFalse(result["weekly_open"])

    def test_five_hour_invalid_stale_missing_and_both_windows(self):
        now = self.reset - timedelta(hours=2)
        data = json.loads(usage("claude", 40, self.reset))
        data["claude"]["five_hour"] = {"used_percent": 10, "resets_at_ts": (now + timedelta(minutes=30)).timestamp()}
        result = sw.evaluate("claude", json.dumps(data), now=now, root=self.root, record=False)
        self.assertEqual(result["open_windows"], ["weekly", "five_hour"])
        data["claude"]["five_hour"]["used_percent"] = float("nan")
        result = sw.evaluate("claude", json.dumps(data), now=now, root=self.root, record=False)
        self.assertEqual(result["open_windows"], ["weekly"])
        data["claude"]["age_min"] = 16
        self.assertFalse(sw.evaluate("claude", json.dumps(data), now=now, root=self.root, record=False)["open"])

    def test_existing_prechecks_accept_only_five_hour_window(self):
        import yt_knowledge as yt
        now = self.reset - timedelta(days=3)
        data = json.loads(usage("claude", 40, self.reset))
        data["claude"]["five_hour"] = {"used_percent": 10, "resets_at_ts": (now + timedelta(minutes=30)).timestamp()}
        raw = json.dumps(data)
        window = sw.evaluate("claude", raw, now=now, root=self.root, record=False)
        qpath = self.root / "queue.json"
        sw.write_json(qpath, {"items": [{"id": "synthetic", "stage": "pending"}]})
        self.assertTrue(eb.precheck(window=window, path=qpath)["open"])
        result = yt.usage_window(raw, now=now, root=self.root, record=False)
        self.assertTrue(result["open"])
        self.assertEqual(result["reason"], "eligible_five_hour_window")
        self.assertEqual(result["open_windows"], ["five_hour"])
        # 短期枠だけは読めても、週枠が読めない場合は進めない。
        del data["claude"]["weekly"]
        data["claude"]["age_min"] = 1
        self.assertFalse(sw.evaluate("claude", json.dumps(data), now=now, root=self.root, record=False)["open"])


def agent(i, name, status, dept="100", **kw):
    base = {"id": i, "name": name, "status": status, "department_id": dept, "department_name": "室" + dept,
            "path": "{}_室/{}_{}".format(dept, i, name), "schedule": "毎日" if status in eb.RUNNING else "",
            "trigger": "時間", "report": "report", "tool_assigned": "gha", "summary": "材料を整える", "permissions": {}}
    base.update(kw)
    return base


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "repo"
        self.qpath = Path(self.tmp.name) / "queue.json"

    def flow(self, agent, nodes=5, confirmed=True, unconfirmed=()):
        d = self.repo / eb.DOCS / agent["path"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "flow.json").write_text(json.dumps({
            "nodes": [{}] * nodes, "confirmed_by": "本人" if confirmed else "", "unconfirmed": list(unconfirmed)}))

    def team(self, agents):
        for a in agents:
            if a.get("flow", True):
                self.flow(a)
        (self.repo / "apps/jarvis-dashboard/data").mkdir(parents=True, exist_ok=True)
        (self.repo / eb.TEAM_JSON).write_text(json.dumps({
            "agents": agents,
            "departments": [{"id": "100", "lead": {"kind": "orca_bot"}}, {"id": "200", "lead": {"kind": "pending"}}]}))

    def test_priority_order_and_filter(self):
        money = agent("131", "資金移動係", "設計中", summary="送金の準備")
        send = agent("132", "返信係", "設計中", summary="返信を送信する")
        safe_bare = agent("133", "整理係", "設計中", dept="200")
        safe_good = agent("134", "確認係", "設計中", dept="200")
        safe_captain = agent("135", "見張り係", "候補")
        for a in (money, send, safe_bare, safe_good, safe_captain):
            self.flow(a, nodes=2, confirmed=False, unconfirmed=["x"])
        self.flow(safe_good)  # 固まった流れ図（上書き）
        running = agent("111", "動いている係", "運用")
        stopped = agent("112", "止めた係", "停止")
        self.flow(running)
        self.flow(stopped)
        (self.repo / "apps/jarvis-dashboard/data").mkdir(parents=True, exist_ok=True)
        (self.repo / eb.TEAM_JSON).write_text(json.dumps({
            "agents": [money, send, safe_bare, safe_good, safe_captain, running, stopped],
            "departments": [{"id": "100", "lead": {"kind": "orca_bot"}}, {"id": "200", "lead": {"kind": "pending"}}]}))
        queue = eb.refresh(repo=self.repo, path=self.qpath)
        ids = [i["id"] for i in queue["items"]]
        # お金・送信に触れない物が先／その中で流れ図が固い物／隊長のいる室
        self.assertEqual(ids, ["134", "135", "133", "132", "131"])
        self.assertNotIn("111", ids)
        self.assertNotIn("112", ids)
        self.assertEqual([i["risk"] for i in queue["items"]], [0, 0, 0, 1, 2])

    def test_negated_send_is_safe(self):
        a = agent("141", "材料係", "設計中", summary="差分を要約（送信はしない）", permissions={"can_do": "送信は人"})
        self.assertEqual(eb.risk_of(a, None)[0], 0)

    def test_peers_prefer_same_room_and_running(self):
        target = agent("151", "新しい係", "設計中")
        near = agent("152", "近い係", "運用確認")
        far = agent("253", "別室の係", "運用", dept="200", trigger="人依頼", report="ops", tool_assigned="jarvis")
        similar = agent("254", "同じ型の別室係", "運用", dept="200")
        self.team([target, near, far, similar])
        item = eb.build_items(json.loads((self.repo / eb.TEAM_JSON).read_text()), self.repo)[0]
        peers = [p["id"] for p in item["model_peers"]]
        self.assertEqual(peers, ["152", "254"])
        self.assertTrue(1 <= len(peers) <= 2)

    def test_one_at_a_time_when_max_active_is_1(self):
        self.team([agent("161", "甲係", "設計中"), agent("162", "乙係", "設計中")])
        q = eb.refresh(repo=self.repo, path=self.qpath)
        self.assertEqual(eb.next_item(q, max_active=1)["id"], "161")
        eb.mark(q, "161", "trial", "試運転開始", max_active=1)
        self.assertEqual(eb.next_item(q, max_active=1)["id"], "161")  # 空きが無ければ途中の物を返す
        with self.assertRaises(ValueError):
            eb.mark(q, "162", "drafted", "", max_active=1)           # 上限1なら2体目は断る
        eb.mark(q, "161", "skipped", "見送り", max_active=1)
        self.assertEqual(eb.next_item(q, max_active=1)["id"], "162")
        eb.mark(q, "162", "operational", "", max_active=1)
        self.assertIsNone(eb.next_item(q, max_active=1))
        with self.assertRaises(ValueError):
            eb.mark(q, "999", "trial", "")
        with self.assertRaises(ValueError):
            eb.mark(q, "161", "bogus", "")

    def test_default_max_active_is_3_and_next_returns_head(self):
        self.assertEqual(eb.MAX_ACTIVE, 3)
        self.team([agent(str(160 + n), "係" + str(n), "設計中") for n in range(1, 6)])
        q = eb.refresh(repo=self.repo, path=self.qpath)
        for i in ("161", "162", "163"):
            # 空きがある間は、次に新しく始める pending の先頭1件を返す
            self.assertEqual(eb.next_item(q)["id"], i)
            eb.mark(q, i, "drafted", "")
        self.assertEqual([i["id"] for i in eb.active_items(q)], ["161", "162", "163"])
        # 空きが無ければ進行中の先頭（優先順）を返す
        self.assertEqual(eb.next_item(q)["id"], "161")
        with self.assertRaises(ValueError):
            eb.mark(q, "164", "drafted", "")                         # 4体目は断る
        eb.mark(q, "162", "bugfix", "直し中")                         # 進行中どうしの段階替えは通る
        eb.mark(q, "162", "operational", "")
        self.assertEqual(eb.next_item(q)["id"], "164")               # 空いたら次の pending
        eb.mark(q, "164", "trial", "")
        eb.mark(q, "165", "drafted", "", max_active=4)               # 上限は引数で変えられる
        self.assertEqual(len(eb.active_items(q)), 4)

    def test_cli_max_active_and_active_command(self):
        import contextlib, io
        self.team([agent(str(160 + n), "係" + str(n), "設計中") for n in range(1, 4)])
        eb.refresh(repo=self.repo, path=self.qpath)
        orig = eb.queue_path
        eb.queue_path = lambda: self.qpath
        self.addCleanup(setattr, eb, "queue_path", orig)
        self.assertEqual(eb.main(["mark", "--id", "161", "--stage", "drafted"]), 0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(eb.main(["--max-active", "1", "mark", "--id", "162", "--stage", "drafted"]), 2)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(eb.main(["active"]), 0)
        data = json.loads(out.getvalue())
        self.assertEqual((data["max_active"], data["slots_left"], [a["id"] for a in data["active"]]), (3, 2, ["161"]))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            eb.main(["next"])
        self.assertEqual(json.loads(out.getvalue())["id"], "162")

    def test_refresh_keeps_stage_and_history(self):
        self.team([agent("171", "甲係", "設計中"), agent("172", "乙係", "設計中")])
        q = eb.refresh(repo=self.repo, path=self.qpath)
        eb.mark(q, "171", "bugfix", "直し中")
        sw.write_json(self.qpath, q)
        q2 = eb.refresh(repo=self.repo, path=self.qpath)
        item = next(i for i in q2["items"] if i["id"] == "171")
        self.assertEqual((item["stage"], item["note"], len(item["history"])), ("bugfix", "直し中", 1))

    def test_precheck_needs_window_and_work(self):
        self.team([agent("181", "甲係", "設計中")])
        closed = {"open": False, "reason": "before_window"}
        self.assertFalse(eb.precheck(window=closed, path=self.qpath)["open"])
        opened = {"open": True, "reason": "window_open"}
        # 登記は REPO を使うので、先に待ち行列を作っておく
        q = eb.refresh(repo=self.repo, path=self.qpath)
        r = eb.precheck(window=opened, path=self.qpath)
        self.assertTrue(r["open"])
        self.assertEqual(r["next"]["id"], "181")
        eb.mark(q, "181", "skipped", "")
        sw.write_json(self.qpath, q)
        self.assertEqual(eb.precheck(window=opened, path=self.qpath)["reason"], "queue_empty")


if __name__ == "__main__":
    unittest.main()
