"""パートナーの用件（アイテム826）の判定・見張り・書く道具のテスト（ネットワークなし・値は架空）。"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
import unittest.mock
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_partner_matter as pm  # noqa: E402
import jarvis_record_health_watch as watch  # noqa: E402

JST = timezone(timedelta(hours=9))
FIX = json.loads((Path(__file__).resolve().parents[2] / "apps/jarvis-dashboard/tests/fixtures/partnerMatters.json").read_text())


class FakeQuery:
    def __init__(self, db, table):
        self.db, self.t, self.f, self.op, self.neg = db, table, [], None, False
        self.sort = None

    def select(self, *_a, **_k): return self
    def limit(self, *_a): return self
    def order(self, col, desc=False): self.sort = (col, desc); return self

    @property
    def not_(self): self.neg = True; return self

    def is_(self, col, _v):
        assert self.neg and col == "payload->matter"
        self.f.append(lambda r: bool((r.get("payload") or {}).get("matter"))); return self

    def eq(self, c, v): self.f.append(lambda r: r.get(c) == v); return self
    def in_(self, c, v): self.f.append(lambda r: r.get(c) in v); return self
    def update(self, p): self.op = ("update", p); return self
    def insert(self, p): self.op = ("insert", p); return self
    def upsert(self, p, on_conflict): self.op = ("upsert", p, on_conflict.split(",")); return self

    def execute(self):
        rows = self.db.setdefault(self.t, [])
        hit = [r for r in rows if all(f(r) for f in self.f)]
        if self.op:
            self.db["writes"].append((self.t, self.op[0]))
            if self.op[0] == "update":
                for r in hit: r.update(copy.deepcopy(self.op[1]))
            elif self.op[0] == "insert":
                rows += copy.deepcopy(self.op[1])
            else:
                for p in copy.deepcopy(self.op[1]):
                    old = next((r for r in rows if all(r.get(k) == p[k] for k in self.op[2])), None)
                    old.update(p) if old else rows.append({"id": len(rows) + 1, "fixed_at": None, **p})
        if self.sort:
            hit.sort(key=lambda r: str(r.get(self.sort[0])), reverse=self.sort[1])
        return type("R", (), {"data": copy.deepcopy(hit)})()


class FakeSB:
    def __init__(self, **tables): self.db = {"writes": [], **tables}
    def table(self, t): return FakeQuery(self.db, t)


def at(day: str) -> datetime:
    return datetime.fromisoformat(f"{day}T07:10:00+09:00")


def matter(**kw) -> dict:
    return {"id": "aaaaaaaa-0000-0000-0000-000000000001", "party_id": "partner:P901_架空商会", "category": "partner",
            "occurred_at": "2026-01-01T01:00:00+00:00", "work_status": "waiting", "due_on": "2026-01-10",
            "payload": {"other": 1, "matter": {"label": "架空の問い合わせ", "wait": "them", "owner": "架空の担当"}}, **kw}


def cli(argv, sb, d) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = pm.main(argv, sb=sb, now=at("2026-01-12"), state_dir=Path(d))
    return code, buf.getvalue()


class EvaluateTest(unittest.TestCase):
    def test_same_cases_as_dashboard(self):
        for c in FIX["cases"]:
            ev = pm.evaluate(c["row"], date.fromisoformat(FIX["today"]))
            self.assertEqual({k: ev[k] for k in c["expect"]}, c["expect"], c["name"])


class WatchTest(unittest.TestCase):
    def go(self, sb, day, **kw):
        return pm.watch(sb, at(day), apply=True, todoist=kw.get("todoist", lambda _t: False))

    def test_silent_then_once_then_one_reminder(self):
        sb = FakeSB(comm_items=[matter()])
        self.assertEqual(self.go(sb, "2026-01-10"), "")  # 期限の当日は黙って記録
        self.assertEqual(sb.db["integrity_checks"][0]["status"], "ok")
        self.assertIn("期限切れ", self.go(sb, "2026-01-11"))
        self.assertEqual(self.go(sb, "2026-01-11"), "")  # 同じ日の再実行
        self.assertEqual(self.go(sb, "2026-01-12"), "")
        self.assertIn("2回目で最後", self.go(sb, "2026-01-13"))
        for d in ("2026-01-14", "2026-01-20", "2026-02-20"):
            self.assertEqual(self.go(sb, d), "")

    def test_followup_stops_reminder_and_new_due_closes(self):
        sb = FakeSB(comm_items=[matter()])
        self.go(sb, "2026-01-11")
        with tempfile.TemporaryDirectory() as d:
            code, _ = cli(["followup", matter()["id"], "--by", "架空の担当", "--result", "返事を確かめた", "--due", "2026-01-31", "--apply"], sb, d)
        self.assertEqual(code, 0)
        self.assertEqual(self.go(sb, "2026-01-13"), "")
        rows = sb.db["integrity_checks"]
        self.assertEqual(rows[-1]["status"], "ok")
        self.assertTrue(rows[0]["fixed_at"])
        self.assertIn("期限切れ", self.go(sb, "2026-02-01"))  # 新しい期限を過ぎたら、また1回

    def test_followup_without_new_due_is_quiet(self):
        m = matter()
        sb = FakeSB(comm_items=[m])
        self.go(sb, "2026-01-11")
        m["payload"]["matter"]["followups"] = [{"at": "2026-01-12T09:00:00+09:00", "result": "確認中"}]
        self.assertEqual(self.go(sb, "2026-01-15"), "")

    def test_no_company_name_and_todoist_unreadable(self):
        def boom(_t): raise RuntimeError("404")
        sb = FakeSB(comm_items=[matter()], comm_links=[{"item_id": matter()["id"], "target_type": "todoist_task", "target_id": "abc1"}])
        self.go(sb, "2026-01-05", todoist=boom)
        row = sb.db["integrity_checks"][0]
        self.assertEqual(row["check_name"], "partner:901:aaaaaaaa")
        self.assertNotIn("架空商会", json.dumps(row, ensure_ascii=False))
        self.assertFalse(row["metrics"]["todoist"][0]["ok"])

    def test_todoist_token_comes_from_env_file_owner_first(self):
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.dict("os.environ", {}, clear=True):
            f = Path(d) / "env"
            f.write_text('TODOIST_API_TOKEN=a\nexport TODOIST_API_TOKEN_OWNER="b"\n')
            self.assertEqual(pm.todoist_token((f,)), "b")
            self.assertEqual(pm.todoist_token((Path(d) / "none",)), "")

    def test_dry_run_writes_nothing(self):
        sb = FakeSB(comm_items=[matter()])
        self.assertIn("期限切れ", pm.watch(sb, at("2026-01-11"), apply=False))
        self.assertEqual(sb.db["writes"], [])

    def test_partner_failure_does_not_raise(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(watch.partner_part(object(), at("2026-01-11"), apply=True), watch.RUN)
        self.assertIn("判定できない", buf.getvalue())


class CliTest(unittest.TestCase):
    def test_set_is_dry_run_and_keeps_other_payload(self):
        row = matter(payload={"other": 1}, work_status="done", due_on=None)
        sb = FakeSB(comm_items=[row])
        base = ["set", row["id"], "--label", "架空", "--status", "drafted", "--wait", "docs", "--due", "2026-01-20", "--todoist", "abc1"]
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(cli(base, sb, d)[0], 0)
            self.assertEqual(sb.db["writes"], [])
            code, out = cli([*base, "--apply"], sb, d)
            self.assertEqual((code, "一致" in out), (0, True))
            self.assertEqual(json.loads(next(Path(d).iterdir()).read_text())["work_status"], "done")
            cli([*base, "--apply"], sb, d)
        self.assertEqual((row["work_status"], row["due_on"], row["payload"]["other"]), ("drafted", "2026-01-20", 1))
        self.assertEqual(len(sb.db["comm_links"]), 1)  # 同じリンクを二重に作らない

    def test_trial_limit(self):
        rows = [matter(id=f"{i}aaaaaaa-0") for i in range(pm.POLICY["trialMaxMatters"])] + [matter(id="zzzzzzzz-9", payload={})]
        with tempfile.TemporaryDirectory() as d:
            sb = FakeSB(comm_items=rows)
            self.assertEqual(cli(["set", "zzzzzzzz-9", "--label", "x", "--apply"], sb, d)[0], 2)
        self.assertEqual(sb.db["writes"], [])

    def test_confirm_records_basis(self):
        row = matter()
        with tempfile.TemporaryDirectory() as d:
            cli(["confirm", row["id"], "--by", "架空の担当", "--basis", "返事の本文を読んだ", "--apply"], FakeSB(comm_items=[row]), d)
        self.assertEqual(pm.evaluate(row, date(2026, 1, 12))["state"], "done")


if __name__ == "__main__":
    unittest.main()
