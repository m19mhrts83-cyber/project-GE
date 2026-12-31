"""117 物件調査代行係（試運転）: 架空の入力と一時フォルダだけで、工程00〜12 の分岐・戻り・二重起動を確かめる。

本番 DB・Slack・ネットワークには触らない（ai-usage も呼ばず、保存済みの形を渡す）。
"""
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_property_research_117 as m  # noqa: E402

SUNDAY = "2026-12-06T10:00:00+09:00"  # 日曜＝Orca の日
MONDAY = "2026-12-07T10:00:00+09:00"  # 月曜＝ホークの日


def usage(f5=10, wk=20):
    return {"claude": {"five_hour": {"used_percent": f5}, "weekly": {"used_percent": wk}}}


def cell(v, url="https://example.com/public"):
    return {"value": v, "basis": "架空の根拠", "source_url": url if v != m.UNKNOWN else ""}


def good_fields():
    return {"price_man": cell(1000), "yield_pct": cell(12.0), "land_value_man": cell(1100),
            "land_ratio_pct": cell(110.0), "land_method": cell("路線価"), "hazard_flood": cell("なし"),
            "seismic": cell("新耐震"), "rebuild": cell(m.UNKNOWN), "urbanization": cell("市街化区域"),
            "road_access": cell(m.UNKNOWN)}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = patch.dict(os.environ, {"JARVIS_117_STATE_DIR": str(self.dir / "s"),
                                      "JARVIS_QUALITY_GATE_DIR": str(self.dir / "qg"),
                                      "JARVIS_117_NOW": SUNDAY})
        env.start()
        self.addCleanup(env.stop)
        self.usage_path = self.dir / "usage.json"
        self.usage_path.write_text(json.dumps(usage()))

    def candidates(self, items):
        p = self.dir / "s" / "input" / "candidates.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(items, ensure_ascii=False))

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = m.main(list(args))
        return code, out.getvalue() + err.getvalue()

    def prepare(self, who="orca", *extra):
        code, out = self.run_cli("prepare", "--as", who, "--usage-json", str(self.usage_path), *extra)
        rid = next((ln.split(": ", 1)[1] for ln in out.splitlines() if ln.startswith("run_id: ")), None)
        return code, out, rid

    def research(self, rid, keys, fields=None, source="orca"):
        p = self.dir / f"r-{len(list(self.dir.glob('r-*')))}.json"
        p.write_text(json.dumps({"run_id": rid, "researcher": "orca", "items": [
            {"target_key": k, "source": source, "annual_rent_man": 120, "fields": fields or good_fields()}
            for k in keys]}, ensure_ascii=False))
        return str(p)

    def keys(self, rid):
        return [t["target_key"] for t in m.load_run(rid)["targets"]]

    def ledger(self):
        return json.loads((self.dir / "s" / "ledger.json").read_text())


class HappyPath(Base):
    def test_two_targets_end_to_end(self):
        self.candidates([{"listing_url": f"https://example.com/l/{i}", "title": f"架空{i}"} for i in range(4)]
                        + [{"listing_url": "https://example.com/b", "kind": "inquiry_backlog"}])
        code, out, rid = self.prepare()
        self.assertEqual(code, 0, out)
        run = m.load_run(rid)
        self.assertEqual(len(run["targets"]), 2)  # 試運転の上限 2
        self.assertEqual(run["stages"]["n05"]["skipped"]["backlog"], 1)
        self.assertEqual(self.ledger()["active"]["run_id"], rid)
        code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)))
        self.assertEqual(code, 0, out)
        run = m.load_run(rid)
        self.assertEqual(run["final_status"], "正常")
        self.assertEqual(run["stages"]["n08"]["imported"], 2)
        self.assertEqual(run["counts"]["b_lane"], 2)  # 114 で必ず B
        self.assertIsNone(self.ledger()["active"])
        self.assertEqual([h["event"] for h in self.ledger()["history"]], ["claimed", "released"])
        rows = [json.loads(x) for x in (self.dir / "s" / "kurashift_deals_trial.jsonl").read_text().splitlines()]
        self.assertTrue(all(r["source"] == "orca" for r in rows))
        targets = {w["target"] for w in run["would_write"]}
        self.assertIn("KURASHIFT kurashift_re_deals", targets)
        daily = (self.dir / "s" / "daily_log.jsonl").read_text()
        self.assertNotIn("example.com", daily)  # 日次ログに URL・名前を書かない
        self.assertNotIn("架空", daily)
        self.assertTrue(list((self.dir / "qg" / "117").glob("*.jsonl")))
        # 2回目の finish は二重に処理しない
        code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, []))
        self.assertEqual(code, 3)
        # 次の回は同じ物件を選ばない（重複除去）
        code, out, rid2 = self.prepare()
        self.assertEqual(len(m.load_run(rid2)["targets"]), 2)
        self.assertFalse(set(self.keys(rid2)) & set(self.keys(rid)))

    def test_zero_targets_is_normal_end(self):
        self.candidates([])
        code, out, _ = self.prepare()
        self.assertEqual(code, 0, out)
        self.assertIn("正常0件", out)
        self.assertIsNone(self.ledger()["active"])


class Branches(Base):
    def test_weekday_plan_confirmed_20261206(self):
        # 松野さん確定（2026-12-06）: ホーク=月金・番頭=水・117=火木土日
        owners = m.load_plan()["weekday_owner"]
        self.assertEqual([owners[i] for i in range(7)], ["hawk", "orca", "banto", "orca", "hawk", "orca", "orca"])

    def test_missing_candidates_file_is_reported_not_silent(self):
        code, out, _ = self.prepare()
        self.assertEqual(code, 1)
        self.assertIn("対象を取得できない", out)
        self.assertTrue(list((self.dir / "s" / "reports").glob("*.txt")))

    def test_hawk_day_orca_does_not_take_over_without_proof(self):
        os.environ["JARVIS_117_NOW"] = MONDAY
        self.candidates([{"listing_url": "https://example.com/x"}])
        code, out, rid = self.prepare()
        self.assertEqual(code, 0)
        self.assertIn("担当外", out)
        self.assertFalse((self.dir / "s" / "ledger.json").exists())

    def handoffs(self, rows):
        p = self.dir / "handoffs.json"
        p.write_text(json.dumps(rows, ensure_ascii=False))
        return str(p)

    def test_hawk_day_orca_takes_over_when_s1_shifted(self):
        # アイテム440: 611見張りが S1 をホーク→Orca へ振り替えた記録があれば、ホークの取込を待たずに代行する
        os.environ["JARVIS_117_NOW"] = MONDAY
        self.candidates([{"listing_url": "https://example.com/x"}])
        h = self.handoffs([{"kind": "handoff", "task": "S1", "from_agent": "ホーク", "to_agent": "Orca",
                            "result": "done", "reason": "ペース超過 使用70%", "happened_at": "2026-12-06T18:20:00+09:00"}])
        code, out, rid = self.prepare("orca", "--handoffs-json", h)
        self.assertEqual(code, 0, out)
        run = m.load_run(rid)
        self.assertIn("117 が代理", run["stages"]["n04"]["reason"])
        self.assertIn("振り替え中", run["stages"]["n03"]["health"]["hawk"]["why"])

    def test_hawk_shift_rules(self):
        now = m.datetime.fromisoformat(MONDAY)
        s1 = {"kind": "handoff", "task": "S1", "from_agent": "ホーク", "to_agent": "Orca", "result": "done",
              "happened_at": "2026-12-06T18:20:00+09:00"}
        back = {"kind": "presence", "from_agent": "ホーク", "result": "present", "happened_at": "2026-12-07T08:20:00+09:00"}
        absent = {"kind": "presence", "from_agent": "ホーク", "result": "absent",
                  "until_at": "2026-12-09T07:00:00+09:00", "happened_at": "2026-12-06T18:20:00+09:00"}
        f = m.hawk_shift_from_handoffs
        self.assertTrue(f([s1], now)["shifted"])
        self.assertFalse(f([s1, back], now)["shifted"])  # 回復の「在」で振り替えは終わり
        self.assertTrue(f([absent], now)["shifted"])
        self.assertFalse(f([dict(absent, until_at="2026-12-07T07:00:00+09:00")], now)["shifted"])
        self.assertFalse(f([dict(s1, is_test=True)], now)["shifted"])  # 試しの行は見ない
        self.assertFalse(f([dict(s1, happened_at="2026-11-29T18:20:00+09:00")], now)["shifted"])  # 8日前は効かない
        self.assertFalse(f([dict(s1, to_agent="番頭")], now)["shifted"])

    def test_hawk_day_shift_unreadable_stays_unjudged(self):
        os.environ["JARVIS_117_NOW"] = MONDAY
        self.candidates([{"listing_url": "https://example.com/x"}])
        bad = self.dir / "bad.json"
        bad.write_text("{")
        code, out, _ = self.prepare("orca", "--handoffs-json", str(bad))
        self.assertIn("担当外", out)  # 読めない＝振り替えなし、とはせず奪わない

    def test_stop_notice_lets_orca_take_over(self):
        os.environ["JARVIS_117_NOW"] = MONDAY
        self.candidates([{"listing_url": "https://example.com/x"}])
        code, out, rid = self.prepare("orca", "--trigger", "stop_notice")
        self.assertEqual(code, 0, out)
        run = m.load_run(rid)
        self.assertEqual(run["stages"]["n04"]["reselect"], 1)  # 代理は 117 だけ
        self.assertIn("117 が代理", run["stages"]["n04"]["reason"])

    def test_banto_day_and_orca_down_does_not_proxy(self):
        os.environ["JARVIS_117_NOW"] = "2026-12-09T10:00:00+09:00"  # 水曜＝番頭
        self.candidates([{"listing_url": "https://example.com/x"}])
        code, out, _ = self.prepare()
        self.assertIn("基本の担当は banto", out)
        self.usage_path.write_text(json.dumps(usage(f5=99)))
        os.environ["JARVIS_117_NOW"] = "2026-12-08T10:00:00+09:00"  # 火曜＝117 の日だが 117 が動けない
        code, out, _ = self.prepare()
        self.assertIn("代行しない", out)
        run = m.load_run(sorted((self.dir / "s" / "runs").glob("*.json"))[-1].stem)
        self.assertIn("Slack #ai-hub", {w["target"] for w in run["would_write"]})

    def test_usage_unreadable_goes_to_report(self):
        self.candidates([{"listing_url": "https://example.com/x"}])
        code, out = self.run_cli("prepare", "--as", "orca", "--no-usage")
        self.assertEqual(code, 1)
        self.assertIn("稼働を判定できない", out)

    def test_over_threshold_orca_stops(self):
        self.usage_path.write_text(json.dumps(usage(f5=95)))
        self.candidates([{"listing_url": "https://example.com/x"}])
        code, out, _ = self.prepare()
        self.assertIn("担当外", out)

    def test_second_claim_conflicts(self):
        self.candidates([{"listing_url": "https://example.com/x"}, {"listing_url": "https://example.com/y"}])
        _, _, rid = self.prepare()
        code, out, _ = self.prepare()
        self.assertEqual(code, 1)
        self.assertIn("失敗（担当を確保できない）", out)
        self.assertEqual(self.ledger()["active"]["run_id"], rid)  # 他者の担当権を解除しない

    def test_concurrent_start_is_refused(self):
        with m.file_lock("run.lock") as got:
            self.assertTrue(got)
            code, out, _ = self.prepare()
        self.assertEqual(code, 3)
        self.assertIn("重複起動", out)

    def test_expired_unfinished_run_is_marked_stopped(self):
        self.candidates([{"listing_url": "https://example.com/x"}, {"listing_url": "https://example.com/y"}])
        _, _, rid = self.prepare()
        os.environ["JARVIS_117_NOW"] = "2026-12-06T20:00:00+09:00"  # 期限（仮 6時間）切れ
        code, out, rid2 = self.prepare()
        self.assertEqual(code, 0, out)
        self.assertEqual(m.load_run(rid)["final_status"], "途中停止")
        events = [h["event"] for h in self.ledger()["history"]]
        self.assertIn("own_expired_reclaimed", events)


class CheckAndRetry(Base):
    def test_check_item_rules(self):
        self.assertEqual(m.check_item({"source": "orca", "annual_rent_man": 120, "fields": good_fields()}), [])
        f = good_fields()
        f["land_ratio_pct"] = cell(150.0)
        f["price_man"] = {"value": 1000, "basis": "", "source_url": ""}
        del f["seismic"]
        bad = m.check_item({"source": "hawk", "fields": f})
        for code in ("source_not_orca", "calc:land_ratio_pct", "no_basis:price_man",
                     "no_source_url:price_man", "missing:seismic"):
            self.assertIn(code, bad)

    def test_failed_item_goes_back_once_then_held(self):
        self.candidates([{"listing_url": "https://example.com/x"}, {"listing_url": "https://example.com/y"}])
        _, _, rid = self.prepare()
        k1, k2 = self.keys(rid)
        bad = good_fields()
        bad["yield_pct"] = cell(30.0)  # 計算が合わない
        p = self.dir / "mixed.json"
        p.write_text(json.dumps({"run_id": rid, "items": [
            {"target_key": k1, "source": "orca", "annual_rent_man": 120, "fields": good_fields()},
            {"target_key": k2, "source": "orca", "annual_rent_man": 120, "fields": bad}]}))
        code, out = self.run_cli("finish", "--run-id", rid, "--research", str(p))
        self.assertIn("工程05 へ1回戻す", out)
        self.assertIsNone(m.load_run(rid)["final_status"])
        code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, [k2], bad))
        run = m.load_run(rid)
        self.assertEqual(run["final_status"], "一部")
        self.assertEqual((len(run["passed"]), len(run["held"])), (1, 1))

    def test_import_failure_is_kept_and_reimported_without_research(self):
        self.candidates([{"listing_url": "https://example.com/x"}])
        _, _, rid = self.prepare()
        (k,) = self.keys(rid)
        with patch.dict(os.environ, {"JARVIS_117_FAIL_IMPORT": k}):
            code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, [k]))
        self.assertEqual(m.load_run(rid)["final_status"], "失敗")
        self.assertEqual(len(json.loads((self.dir / "s" / "pending_imports.json").read_text())), 1)
        self.candidates([])
        code, out, rid2 = self.prepare()
        self.assertIsNotNone(rid2, out)  # 対象0件でも残件の再取込へ進む
        code, out = self.run_cli("finish", "--run-id", rid2)
        run2 = m.load_run(rid2)
        self.assertEqual(run2["stages"]["n08"]["imported"], 1)
        self.assertEqual(run2["stages"]["n08"]["from_pending"], 1)
        self.assertEqual(json.loads((self.dir / "s" / "pending_imports.json").read_text()), [])


class Weekly(Base):
    def test_weekly_shell_counts_only(self):
        self.candidates([])
        self.prepare()
        code, out = self.run_cli("weekly")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["runs"], 1)
        self.assertIn("器だけ", data["proposal"])
        self.assertIn("orca", data["by_owner"])


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- 本番の書き込み（--mode apply）と dry-run（2026-12-06 松野さん決定）


class _Resp:
    def __init__(self, data):
        self.data = data


def _match(got, want):
    if isinstance(want, tuple) and want[0] == "in":
        return str(got) in want[1]
    if isinstance(want, tuple) and want[0] == "gte":
        return got is not None and str(got) >= want[1]
    return str(got) == str(want)


class _Query:
    def __init__(self, db, table):
        self.db, self.table, self.filters, self.op, self.arg, self.kw = db, table, [], "select", None, {}
        self.rng = None

    def select(self, *_a, **_k):
        self.op = "select"
        return self

    def eq(self, k, v):
        self.filters.append((k, v))
        return self

    def in_(self, k, vs):
        self.filters.append((k, ("in", [str(v) for v in vs])))
        return self

    def gte(self, k, v):
        self.filters.append((k, ("gte", str(v))))
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a):
        return self

    def range(self, a, b):
        self.rng = (a, b)
        return self

    def insert(self, row):
        self.op, self.arg = "insert", row
        return self

    def update(self, patch):
        self.op, self.arg = "update", patch
        return self

    def upsert(self, rows, **kw):
        self.op, self.arg, self.kw = "upsert", rows, kw
        return self

    def execute(self):
        db = self.db
        db.calls.append((self.table, self.op, self.arg, self.kw))
        if self.table in db.fail_tables and self.op != "select":
            raise RuntimeError("書けない（テスト）")
        rows = db.tables.setdefault(self.table, [])
        if self.op == "select":
            hit = [r for r in rows if all(_match(r.get(k), v) for k, v in self.filters)]
            if self.rng:
                hit = hit[self.rng[0]:self.rng[1] + 1]
            return _Resp([dict(r) for r in hit])
        if self.op == "insert":
            new = {"id": f"deal-{len(rows) + 1}", **self.arg}
            rows.append(new)
            return _Resp([new])
        if self.op == "update":
            for r in rows:
                if all(str(r.get(k)) == str(v) for k, v in self.filters):
                    r.update(self.arg)
            return _Resp([])
        if self.op == "upsert":
            key = self.kw.get("on_conflict")
            for new in self.arg if isinstance(self.arg, list) else [self.arg]:
                rows[:] = [r for r in rows if r.get(key) != new.get(key)] + [new]
            return _Resp([])
        raise AssertionError(self.op)


class FakeSb:
    def __init__(self):
        self.tables, self.calls, self.fail_tables = {}, [], set()

    def table(self, name):
        return _Query(self, name)

    # 共通の表の追加だけの関数（第2段の二重書き）。claim_take の同日1件ルールだけ真似る
    rpc_fail = False
    rpc_calls = []
    claims = []

    def rpc(self, name, params):
        db = self

        class _R:
            def execute(_s):
                db.rpc_calls.append((name, params))
                if db.rpc_fail:
                    raise RuntimeError("関数を呼べない（テスト）")
                if name == "claim_take":
                    if any(c["date"] == params["p_claim_date"] and c["status"] == "held" for c in db.claims):
                        return _Resp([{"ok": False, "kind": "held"}])
                    db.claims.append({"id": len(db.claims) + 1, "date": params["p_claim_date"], "status": "held",
                                      "holder": params["p_agent"], "run_id": params["p_run_id"]})
                    return _Resp([{"ok": True, "claim_id": len(db.claims)}])
                if name == "claim_release":
                    for c in db.claims:
                        if c["status"] == "held" and c["holder"] == params["p_agent"] and c["run_id"] == params["p_run_id"]:
                            c["status"] = "released"
                            return _Resp([{"ok": True, "released": 1}])
                    return _Resp([{"ok": False, "kind": "not_holder"}])
                return _Resp([{"ok": True, "inserted": True, "id": 1}])
        return _R()


class DualWrite(Base):
    """第2段: 今の台帳に加えて、共通の表（claim_take／claim_release／run_insert）へも書く。"""

    def setUp(self):
        super().setUp()
        self.sb = FakeSb()
        self.sb.rpc_fail, self.sb.rpc_calls, self.sb.claims = False, [], []
        p = patch.object(m, "sb_connect", lambda: self.sb)
        p.start()
        self.addCleanup(p.stop)

    def log(self):
        f = self.dir / "s" / "new_tables.log.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.is_file() else []

    def one_target(self):
        self.candidates([{"listing_url": "https://example.com/l/0", "title": "架空0", "area": "架空市"}])
        code, out, rid = self.prepare("orca", "--mode", "apply")
        self.assertEqual(code, 0, out)
        return rid

    def test_apply_takes_claim_before_research_releases_and_inserts_run(self):
        rid = self.one_target()
        self.assertEqual([c[0] for c in self.sb.rpc_calls], ["claim_take"])  # 調べる前に取る
        self.assertEqual(self.sb.rpc_calls[0][1]["p_run_id"], rid)
        code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)),
                                 "--mode", "apply")
        self.assertEqual(code, 0, out)
        self.assertEqual([c[0] for c in self.sb.rpc_calls], ["claim_take", "claim_release", "run_insert"])
        ins = self.sb.rpc_calls[2][1]
        self.assertEqual((ins["p_run_id"], ins["p_agent"], ins["p_claim_id"], ins["p_result"]), (rid, "orca", 1, "success"))
        self.assertNotIn("架空", json.dumps(ins, ensure_ascii=False))  # 物件名・URL は送らない
        self.assertNotIn("example.com", json.dumps(ins, ensure_ascii=False))
        # 今の台帳への書込みは変わらない
        (led,) = self.sb.tables["property_research_117_runs"]
        self.assertEqual((led["run_id"], led["result"]), (rid, "success"))
        self.assertEqual(self.sb.claims[0]["status"], "released")

    def test_trial_and_dry_run_do_not_touch_new_tables(self):
        self.candidates([{"listing_url": "https://example.com/l/0", "title": "架空0", "area": "架空市"}])
        code, out, rid = self.prepare("orca")  # 既定は trial
        self.assertEqual(code, 0, out)
        self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)), "--mode", "dry-run")
        self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)))
        self.assertEqual(self.sb.rpc_calls, [])

    def test_new_table_failure_does_not_stop_main_work_and_is_logged(self):
        self.sb.rpc_fail = True
        rid = self.one_target()
        code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)),
                                 "--mode", "apply")
        self.assertEqual(code, 0, out)
        run = m.load_run(rid)
        self.assertEqual(run["final_status"], "正常")
        self.assertTrue(run["ledger"]["written"])  # 今の台帳は書けている
        self.assertEqual(len(self.sb.tables["property_research_117_runs"]), 1)
        self.assertEqual(len(self.sb.tables["kurashift_re_deals"]), 1)
        ops = [(x["op"], x["ok"]) for x in self.log()]
        self.assertIn(("claim_take", False), ops)
        self.assertIn(("run_insert", False), ops)
        self.assertNotIn("example.com", json.dumps(self.log(), ensure_ascii=False))

    def test_refused_claim_is_logged_but_main_work_continues(self):
        self.sb.claims.append({"id": 9, "date": "2026-12-06", "status": "held", "holder": "hawk", "run_id": "x"})
        rid = self.one_target()
        code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)),
                                 "--mode", "apply")
        self.assertEqual(code, 0, out)
        self.assertEqual([c[0] for c in self.sb.rpc_calls], ["claim_take", "run_insert"])  # 取れていないので返却しない
        self.assertIsNone(self.sb.rpc_calls[1][1]["p_claim_id"])
        self.assertIn(("claim_take", False), [(x["op"], x["ok"]) for x in self.log()])


class WriteModes(Base):
    def setUp(self):
        super().setUp()
        self.sb = FakeSb()
        p = patch.object(m, "sb_connect", lambda: self.sb)
        p.start()
        self.addCleanup(p.stop)

    def two_targets(self):
        self.candidates([{"listing_url": f"https://example.com/l/{i}", "title": f"架空{i}", "area": "架空市"}
                         for i in range(2)])
        code, out, rid = self.prepare()
        self.assertEqual(code, 0, out)
        return rid

    def dry_lines(self, out):
        return [json.loads(ln[len("DRY_RUN:"):]) for ln in out.splitlines() if ln.startswith("DRY_RUN:")]

    def test_dry_run_writes_nothing_and_shows_payloads(self):
        rid = self.two_targets()
        with patch.dict(os.environ, {"JARVIS_SUPABASE_URL": "", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": ""}):
            code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)),
                                     "--mode", "dry-run")
        self.assertEqual(code, 0, out)
        lines = self.dry_lines(out)
        ups = [x for x in lines if x["kind"] == "kurashift_upsert"]
        led = [x for x in lines if x["kind"] == "ledger_upsert"]
        self.assertEqual(len(ups), 2)
        self.assertEqual({u["op"] for u in ups}, {"upsert"})  # 環境変数が無ければ照合しない
        p = ups[0]["payload"]
        self.assertEqual(p["source"], "other")
        self.assertEqual(p["summary_json"]["source"], "orca")
        self.assertTrue(p["title"].startswith("[117調査]"))
        self.assertEqual(len(led), 1)
        row = led[0]["row"]
        self.assertEqual((row["result"], row["holder"], row["is_proxy"], row["b_lane"]), ("success", "orca", False, 2))
        self.assertEqual(led[0]["on_conflict"], "run_id")
        # 何も書いていない: Supabase・回の記録・重複除去・試運転ファイル
        self.assertEqual(self.sb.calls, [])
        self.assertIsNone(m.load_run(rid)["final_status"])
        self.assertFalse((self.dir / "s" / "seen.json").exists())
        self.assertFalse((self.dir / "s" / "kurashift_deals_trial.jsonl").exists())
        # 同じ回をそのまま apply で仕上げられる
        code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)),
                                 "--mode", "apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.sb.tables["kurashift_re_deals"]), 2)

    def test_dry_run_with_db_tells_insert_or_update(self):
        rid = self.two_targets()
        k1, _ = self.keys(rid)
        self.sb.tables["kurashift_re_deals"] = [{"id": "old-1", "title": "既存", "property_fingerprint": k1,
                                                 "source": "mail_grok", "summary_json": {}}]
        with patch.dict(os.environ, {"JARVIS_SUPABASE_URL": "x", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "y"}):
            code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)),
                                     "--mode", "dry-run")
        ops = sorted(x["op"] for x in self.dry_lines(out) if x["kind"] == "kurashift_upsert")
        self.assertEqual(ops, ["insert", "update"])
        self.assertTrue(all(c[1] == "select" for c in self.sb.calls))  # 読むだけ

    def test_apply_upserts_by_fingerprint_and_writes_one_ledger_row(self):
        rid = self.two_targets()
        k1, k2 = self.keys(rid)
        self.sb.tables["kurashift_re_deals"] = [{"id": "old-1", "title": "既存", "property_fingerprint": k1,
                                                 "source": "mail_grok", "summary_json": {"keep": 1}}]
        code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)),
                                 "--mode", "apply")
        self.assertEqual(code, 0, out)
        deals = {d["id"]: d for d in self.sb.tables["kurashift_re_deals"]}
        self.assertEqual(len(deals), 2)  # 既存は update、新しい物件だけ insert（重複を作らない）
        old = deals["old-1"]
        self.assertEqual((old["source"], old["title"]), ("mail_grok", "既存"))  # 題名・列 source は変えない
        self.assertEqual(old["summary_json"]["keep"], 1)
        self.assertEqual(old["summary_json"]["research_source"], "orca")
        new = next(d for d in deals.values() if d["id"] != "old-1")
        self.assertEqual((new["source"], new["property_fingerprint"]), ("other", k2))
        self.assertEqual(new["summary_json"]["research_117"]["run_id"], rid)
        run = m.load_run(rid)
        self.assertEqual(run["final_status"], "正常")
        self.assertEqual((run["stages"]["n08"]["inserted"], run["stages"]["n08"]["updated"]), (1, 1))
        self.assertEqual(run["counts"]["b_lane"], 2)  # 114 の振分で必ず B（source=orca）
        events = [c[2]["event_type"] for c in self.sb.calls if c[0] == "kurashift_re_deal_events"]
        self.assertEqual(sorted(events), ["created", "note"])
        (led,) = self.sb.tables["property_research_117_runs"]
        self.assertEqual((led["run_id"], led["result"], led["inserted"], led["updated"], led["mode"]),
                         (rid, "success", 1, 1, "apply"))
        self.assertNotIn("example.com", json.dumps(led, ensure_ascii=False))  # 台帳に URL・名前を書かない
        self.assertNotIn("架空", json.dumps(led, ensure_ascii=False))
        self.assertTrue(run["ledger"]["written"])
        self.assertFalse((self.dir / "s" / "kurashift_deals_trial.jsonl").exists())

    def test_apply_same_result_again_is_not_duplicated(self):
        rid = self.two_targets()
        self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)), "--mode", "apply")
        row = m.deal_row(m.load_run(rid)["targets"][0],
                         {"fields": good_fields(), "researcher": "orca"}, rid)
        idx = m.fingerprint_index(self.sb)
        res = m.kurashift_upsert(self.sb, row, idx, dry_run=False)
        self.assertEqual(res["op"], "same")
        self.assertEqual(len(self.sb.tables["kurashift_re_deals"]), 2)

    def test_apply_connect_failure_keeps_rows_for_next_time(self):
        rid = self.two_targets()
        with patch.object(m, "sb_connect", side_effect=SystemExit("env なし")):
            code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)),
                                     "--mode", "apply")
        run = m.load_run(rid)
        self.assertEqual(run["final_status"], "失敗")
        self.assertEqual(len(json.loads((self.dir / "s" / "pending_imports.json").read_text())), 2)
        self.assertFalse(run["ledger"]["written"])
        self.assertEqual(run["ledger"]["queued"], 1)  # 台帳も書けない → 待ち行列に残す
        # 次の apply の回で、待っていた台帳の行も一緒に書く
        self.candidates([])
        code, out, rid2 = self.prepare("orca", "--mode", "apply")
        self.run_cli("finish", "--run-id", rid2)
        ids = {r["run_id"] for r in self.sb.tables["property_research_117_runs"]}
        self.assertEqual(ids, {rid, rid2})
        self.assertFalse((self.dir / "s" / "ledger_pending.jsonl").exists())
        self.assertEqual(len(self.sb.tables["kurashift_re_deals"]), 2)  # 再調査せず再取込

    def test_proxy_day_is_marked_in_ledger(self):
        os.environ["JARVIS_117_NOW"] = MONDAY
        self.candidates([])
        code, out, _ = self.prepare("orca", "--trigger", "stop_notice", "--mode", "apply", "--is-test")
        self.assertEqual(code, 0, out)
        (led,) = self.sb.tables["property_research_117_runs"]
        self.assertEqual((led["planned_owner"], led["holder"], led["is_proxy"], led["result"], led["is_test"]),
                         ("hawk", "orca", True, "success", True))
        self.assertEqual(led["final_status"], "正常0件")

    def test_trial_mode_never_touches_supabase(self):
        rid = self.two_targets()
        self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)))
        self.assertEqual(self.sb.calls, [])
        self.assertFalse(m.load_run(rid)["ledger"]["written"])

    def test_ledger_result_words(self):
        self.assertEqual([m.ledger_result(x) for x in ("正常", "正常0件", "担当外", "一部", "失敗", "異常（114 の振分）",
                                                       "途中停止", None)],
                         ["success"] * 3 + ["partial"] + ["failed"] * 4)

    def test_apply_insert_gets_match_score_like_s1_rows(self):
        # KURASHIFT 千三つの一覧は match_score 順。S1 の [Grok調査] 行と同じ計算で付ける（2026-12-06）
        import types

        calls = {}

        def score_text(text, blob):
            calls["text"], calls["blob"] = text, blob
            return 7.0, ["戸建"]

        def grok_match_score(grok, base):
            calls["grok"] = grok
            return base + 0.5

        fake = types.SimpleNamespace(score_text=score_text, grok_match_score=grok_match_score,
                                     load_criteria_blob=lambda sb: "条件")
        rid = self.two_targets()
        with patch.dict(sys.modules, {"jarvis_kurashift_property_mail_match": fake}):
            code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)),
                                     "--mode", "apply")
        self.assertEqual(code, 0, out)
        scores = [d.get("match_score") for d in self.sb.tables["kurashift_re_deals"]]
        self.assertEqual(scores, [7.5, 7.5])
        self.assertEqual(calls["blob"], "条件")
        self.assertIn("表面利回り 12", calls["text"])
        self.assertEqual(calls["grok"]["land_method"], "路線価")
        self.assertEqual(calls["grok"]["hazard_flood"], "")  # 「なし」は該当にしない

    def test_match_score_is_left_out_when_parts_unreadable(self):
        row = m.deal_row({"target_key": "k", "title": "架空", "area": "架空市"},
                         {"fields": good_fields(), "researcher": "orca"}, "r")
        self.assertNotIn("match_score", m.kurashift_insert_payload(row, None))
        with patch.dict(sys.modules, {"jarvis_kurashift_property_mail_match": None}):  # import できない
            self.assertIsNone(m.deal_match_score(row, "条件"))

    def test_report_words_follow_mode(self):
        rid = self.two_targets()
        code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)),
                                 "--mode", "apply")
        self.assertEqual(code, 0, out)
        text = (self.dir / "s" / "reports" / f"{rid}.txt").read_text()
        self.assertNotIn("試運転", text)
        self.assertNotIn("取込(試)", text)
        self.assertIn("【報告】117 物件調査代行\n", text)
        self.assertIn("取込 2", text)
        run = {"mode": "trial", "stages": {}, "counts": {}, "targets": [], "claim": {}}
        self.assertIn("試運転", m.report_text(run, "正常0件"))


def _deal(i, **kw):
    """架空の deal。first_seen_at は SUNDAY（2026-12-06 10:00 JST）から days 日前。"""
    from datetime import datetime, timedelta, timezone
    days = kw.pop("days", 1)
    at = (datetime.fromisoformat(SUNDAY) - timedelta(days=days)).astimezone(timezone.utc).isoformat()
    row = {"id": f"d{i}", "title": f"架空物件{i}", "status": "viewing", "source": "mail_admin", "area": "愛知県架空市",
           "structure": "", "price_man": 300, "yield_pct": None, "match_score": 5, "first_seen_at": at,
           "inquiry_status": "none", "property_fingerprint": f"fp{i}", "summary_json": {"snippet": "架空の抜粋"}}
    row.update(kw)
    return row


class AutoCandidates(Base):
    """候補の自動作成（2026-12-08 松野さん決定: apply・1日5件・紹介フォーム由来も含める）。"""

    SECRET = "紹介文ひみつ会員メモ"

    def setUp(self):
        super().setUp()
        self.sb = FakeSb()
        self.sb.rpc_fail, self.sb.rpc_calls, self.sb.claims = False, [], []
        p = patch.object(m, "sb_connect", lambda: self.sb)
        p.start()
        self.addCleanup(p.stop)
        deals = [
            _deal(1, match_score=20),                                         # 良い（点数高）
            _deal(2, match_score=9, summary_json={"snippet": "掲載 https://example.com/p/2 です"}),  # URL あり
            _deal(3, area=None, match_score=30),                              # 所在不明（除かない）
            _deal(4, match_score=1),
            _deal(5, match_score=2, days=13),
            _deal(6, match_score=3, title="【神大家】物件紹介", area=None,
                  summary_json={"kamiooya_intro": True, "snippet": self.SECRET + " https://forms.gle/x"}),
            _deal(7, match_score=0),                                          # 6件目以降は上限で外れる
            # 除く物
            _deal(10, summary_json={"grok": {"x": 1}}),                       # ホーク調査済み
            _deal(11, summary_json={"research_source": "orca"}),              # 117 調査済み
            _deal(12, days=20),                                               # 古い
            _deal(13, status="passed"),                                       # 見送り
            _deal(14, source="mail_grok", property_fingerprint="fp14"),
            _deal(15, property_fingerprint="twin"),                           # ホークの同じ指紋あり
            _deal(16),                                                        # 調査欄（grok）あり
            _deal(17),                                                        # ループウェア依頼あり
            _deal(18),                                                        # 共通の表の回で調べた
            _deal(19, inquiry_status="awaiting_reply"),                       # 問合せ済み
            _deal(20, area="東京都架空区"),                                   # ふるい: 地域外
            _deal(21, title="架空 再建築不可"),                               # ふるい: 語
            _deal(22, yield_pct=5.0),                                         # ふるい: 利回り
        ]
        self.sb.tables["kurashift_re_deals"] = deals + [
            {"id": "g1", "source": "mail_grok", "status": "archived", "property_fingerprint": "twin",
             "first_seen_at": "2026-01-01T00:00:00+00:00"}]
        self.sb.tables["kurashift_re_deal_field_values"] = [{"deal_id": "d16", "source_type": "grok"}]
        self.sb.tables["loopware_deal_requests"] = [{"deal_id": "d17", "kind": "deep_research"}]
        self.sb.tables["property_research_runs"] = [{"run_date": "2026-12-01", "deals_ref": ["d18"]}]

    def deal_writes(self):
        return [c for c in self.sb.calls if c[0] == "kurashift_re_deals" and c[1] != "select"]

    def test_dry_run_picks_unresearched_in_order_up_to_daily_limit(self):
        code, out, rid = self.prepare("orca", "--mode", "dry-run")
        self.assertEqual(code, 0, out)
        run = m.load_run(rid)
        got = [t["deal_id"] for t in run["targets"]]
        self.assertEqual(len(got), 5)  # dry-run／apply は daily_limit（試運転の2件ではない）
        self.assertEqual(got[:2], ["d2", "d1"])  # 地域が合う＋公開URL あり → 地域が合う・点数順
        self.assertEqual(set(got), {"d1", "d2", "d4", "d5", "d7"})  # 所在不明・紹介フォームは地域加点なし
        self.assertNotIn("d3", got[:2])
        n05 = run["stages"]["n05"]
        self.assertEqual(n05["from_deals"]["found"], 7)
        self.assertEqual(n05["from_deals"]["skipped"]["researched"], 6)  # 10,11,15,16,17,18（14 は元から対象外）
        self.assertEqual(n05["from_deals"]["skipped"]["sieve"], 3)
        self.assertEqual(n05["from_deals"]["skipped"]["inquired"], 1)
        self.assertEqual(self.deal_writes(), [])  # deals へは書かない
        self.assertFalse((self.dir / "s" / "seen.json").exists())

    def test_intro_form_is_included_without_its_text(self):
        # 上限を広げて紹介フォーム由来が入ることを確かめる
        p = self.dir / "plan.yaml"
        txt = m.WEEK_PLAN.read_text(encoding="utf-8").replace("daily_limit: 5", "daily_limit: 9")
        p.write_text(txt, encoding="utf-8")
        code, out, rid2 = self.prepare("orca", "--mode", "dry-run", "--plan", str(p))
        self.assertEqual(code, 0, out)
        intro = [t for t in m.load_run(rid2)["targets"] if t.get("origin") == "intro_form"]
        self.assertEqual(len(intro), 1)
        self.assertIsNone(intro[0]["listing_url"])  # 紹介メールの URL（フォーム等）は持たせない
        blob = "".join(f.read_text(encoding="utf-8") for f in (self.dir / "s").rglob("*.json")) + out
        self.assertNotIn(self.SECRET, blob)
        self.assertNotIn("forms.gle", blob)
        req = json.loads(next((self.dir / "s" / "research").glob(f"{rid2}.request.json")).read_text())
        self.assertTrue(any("intro_form" in r for r in req["rules"]))

    def test_intro_form_can_be_turned_off(self):
        p = self.dir / "plan.yaml"
        txt = m.WEEK_PLAN.read_text(encoding="utf-8").replace("daily_limit: 5", "daily_limit: 9") \
            .replace("include_intro_form: true", "include_intro_form: false")
        p.write_text(txt, encoding="utf-8")
        code, out, rid = self.prepare("orca", "--mode", "dry-run", "--plan", str(p))
        run = m.load_run(rid)
        self.assertFalse([t for t in run["targets"] if t.get("origin") == "intro_form"])
        self.assertEqual(run["stages"]["n05"]["from_deals"]["skipped"]["intro_off"], 1)

    def test_trial_never_reads_deals(self):
        code, out, _ = self.prepare("orca")  # 既定 trial・候補ファイルなし
        self.assertEqual(code, 1)
        self.assertEqual([c for c in self.sb.calls if c[0] == "kurashift_re_deals"], [])

    def test_unreadable_source_is_failure_and_ledger_says_failed(self):
        with patch.object(m, "fetch_candidate_deals", side_effect=RuntimeError("読めない")):
            code, out, _ = self.prepare("orca", "--mode", "apply")
        self.assertEqual(code, 1)
        self.assertIn("対象を取得できない", out)
        (led,) = self.sb.tables["property_research_117_runs"]
        self.assertEqual((led["result"], led["final_status"]), ("failed", "失敗（対象を取得できない）"))
        self.assertNotEqual(led["final_status"], "正常0件")
        self.assertIn("読めない", led["reason"])

    def test_zero_candidates_day_is_kept_in_ledger_on_apply(self):
        self.sb.tables["kurashift_re_deals"] = [_deal(1, summary_json={"grok": {"x": 1}})]
        code, out, _ = self.prepare("orca", "--mode", "apply")
        self.assertEqual(code, 0, out)
        self.assertIn("正常0件", out)
        (led,) = self.sb.tables["property_research_117_runs"]
        self.assertEqual((led["result"], led["final_status"], led["targets"]), ("success", "正常0件", 0))
        self.assertIn("run_insert", [c[0] for c in self.sb.rpc_calls])

    def test_apply_adds_to_the_same_row_and_records_deals_ref(self):
        self.sb.tables["kurashift_re_deals"] = [_deal(1, match_score=20)]
        code, out, rid = self.prepare("orca", "--mode", "apply")
        self.assertEqual(code, 0, out)
        code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)),
                                 "--mode", "dry-run")
        self.assertIn('"op": "update"', out)
        code, out = self.run_cli("finish", "--run-id", rid, "--research", self.research(rid, self.keys(rid)),
                                 "--mode", "apply")
        self.assertEqual(code, 0, out)
        rows = self.sb.tables["kurashift_re_deals"]
        self.assertEqual(len(rows), 1)  # 新しい行は増えない
        self.assertEqual(rows[0]["summary_json"]["research_source"], "orca")
        self.assertEqual(rows[0]["summary_json"]["research_117"]["run_id"], rid)
        self.assertEqual(rows[0]["title"], "架空物件1")  # 題名・状態は変えない
        ins = [p for n, p in self.sb.rpc_calls if n == "run_insert"][0]
        self.assertEqual(ins["p_deals_ref"], ["d1"])
        # 次の回では調べた印で除かれる
        os.environ["JARVIS_117_NOW"] = "2026-12-06T12:00:00+09:00"
        code, out, _ = self.prepare("orca", "--mode", "apply")
        self.assertIn("正常0件", out)


class CandidatesSkipNotListing(AutoCandidates):
    """2026-12-10: 取込済みの「自分たちの問合せ依頼の控え」「紹介できる物件はない返信」を候補から外す。"""

    def test_handoff_copy_and_no_listing_reply_are_not_candidates(self):
        self.sb.tables["kurashift_re_deals"] = [
            _deal(1, match_score=30, title="[KURASHIFT問合せ依頼] [Grok調査] 架空市 500万",
                  summary_json={"snippet": "KURASHIFT からの物件第一問合せ依頼です。\r\ndeal_id: x"}),
            _deal(2, match_score=30, title="RE: お問い合わせメール",
                  summary_json={"snippet": "現時点ではご希望の条件に合う物件のご紹\r\n介が難しい状況です。"}),
            _deal(3, match_score=1),
            _deal(4, match_score=1, title="【神大家】物件紹介", area=None,
                  summary_json={"kamiooya_intro": True, "snippet": "ご紹介が難しい物件ですが特別に"}),
        ]
        code, out, rid = self.prepare("orca", "--mode", "dry-run")
        self.assertEqual(code, 0, out)
        run = m.load_run(rid)
        self.assertEqual(sorted(t["deal_id"] for t in run["targets"]), ["d3", "d4"])  # 紹介フォーム由来は残す
        self.assertEqual(run["stages"]["n05"]["from_deals"]["skipped"]["not_listing"], 2)

    def test_inquiry_receipt_and_vendor_directory_are_skipped_without_changing_rows(self):
        import copy
        rows = [
            _deal(1, title="ホームページの『お問い合わせ』より送信", summary_json={"snippet": "架空ホームページの『お問い合わせ』よりメールがありました。戸建を探しています。予算700万円です。"}),
            _deal(2, title="お問い合わせ内容のご確認", summary_json={"snippet":
                  "お問い合わせをいただき誠にありがとうございます。自動返信メールです。お問い合わせ内容：戸建を探しています。"}),
            _deal(3, title="[Grok修繕候補] 架空市 内装", summary_json={"snippet": "架空工務店A・架空修理店Bをまとめました。"}),
            _deal(4, title="架空市の戸建紹介", summary_json={"snippet": "所在地：架空市。価格700万円。土地100㎡。"}),
        ]
        self.sb.tables["kurashift_re_deals"] = rows
        rows.append(_deal(5, title="値下げ＆新着物件（7件）", summary_json={"snippet": "複数の物件のお知らせ"}))
        before = copy.deepcopy(rows)
        code, out, rid = self.prepare("orca", "--mode", "dry-run")
        self.assertEqual(code, 0, out)
        run = m.load_run(rid)
        self.assertEqual([t["deal_id"] for t in run["targets"]], ["d4"])
        self.assertEqual(run["stages"]["n05"]["from_deals"]["skipped"]["not_listing"], 4)
        self.assertEqual(self.sb.tables["kurashift_re_deals"], before)


class CandidatesSkipGrokCopy(Base):
    """2026-12-10: 自分あての [Grok調査] の写し（調査済み）は候補にしない。取込の行は変えない。"""

    def setUp(self):
        super().setUp()
        self.sb = FakeSb()
        self.sb.rpc_fail, self.sb.rpc_calls, self.sb.claims = False, [], []
        p = patch.object(m, "sb_connect", lambda: self.sb)
        p.start()
        self.addCleanup(p.stop)

    def test_grok_report_copy_is_not_a_candidate(self):
        self.sb.tables["kurashift_re_deals"] = [
            _deal(1, match_score=30, title="[Grok調査] 架空市 架空町 500万（土地100㎡）"),
            _deal(2, match_score=1),
        ]
        code, out, rid = self.prepare("orca", "--mode", "dry-run")
        self.assertEqual(code, 0, out)
        run = m.load_run(rid)
        self.assertEqual([t["deal_id"] for t in run["targets"]], ["d2"])
        self.assertEqual(run["stages"]["n05"]["from_deals"]["skipped"]["grok_copy"], 1)
        self.assertEqual([c for c in self.sb.calls if c[0] == "kurashift_re_deals" and c[1] != "select"], [])
