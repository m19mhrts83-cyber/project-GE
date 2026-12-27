import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_uiux_week as w  # noqa: E402

CARD = {
    "apps": [{"key": "dashboard"}, {"key": "kurashift"}, {"key": "loopware"}],
    "evaluations": [{"date": "2026-11-13", "improvements": {
        "dashboard": [{"axis": "focus", "gap": "g1", "next": "n1"},
                      {"axis": "clarity", "gap": "g2", "next": "n2", "status": "done", "done_on": "2026-12-01"}],
        "kurashift": [{"axis": "visual", "gap": "g3", "next": "n3"}],
        "loopware": [],
    }}],
}


class WeekTest(unittest.TestCase):
    def test_week_of_month(self):
        self.assertEqual(w.week_of_month(date(2026, 12, 1)), 1)
        self.assertEqual(w.week_of_month(date(2026, 12, 7)), 2)
        self.assertEqual(w.week_of_month(date(2026, 12, 14)), 3)
        self.assertEqual(w.week_of_month(date(2026, 12, 21)), 4)
        self.assertEqual(w.week_of_month(date(2026, 12, 28)), 5)

    def test_first_run_override_only_first_week(self):
        self.assertEqual(w.pick(date(2026, 12, 7), CARD)["app"], "dashboard")
        self.assertEqual(w.pick(date(2026, 12, 9), CARD)["app"], "dashboard")
        self.assertEqual(w.pick(date(2026, 12, 14), CARD)["app"], "loopware")

    def test_regular_weeks(self):
        self.assertEqual(w.pick(date(2027, 1, 4), CARD)["app"], "kurashift")  # 第2週
        self.assertEqual(w.pick(date(2027, 1, 11), CARD)["app"], "loopware")
        self.assertEqual(w.pick(date(2027, 1, 18), CARD)["mode"], "rescore")

    def test_pending_skips_done(self):
        r = w.pick(date(2026, 12, 7), CARD)
        self.assertEqual([p["axis"] for p in r["pending"]], ["focus"])
        self.assertEqual(r["pending"][0]["status"], "todo")

    def test_mark_done_and_cli(self):
        tmp = Path(__file__).parent / "_uiux_week_tmp.json"
        try:
            tmp.write_text(json.dumps(CARD, ensure_ascii=False), encoding="utf-8")
            rc = w.main(["mark", "--scorecard", str(tmp), "--app", "dashboard", "--axis", "focus",
                         "--status", "done", "--pr", "https://example.com/pr/1", "--date", "2026-12-10"])
            self.assertEqual(rc, 0)
            data = json.loads(tmp.read_text(encoding="utf-8"))
            m = data["evaluations"][0]["improvements"]["dashboard"][0]
            self.assertEqual((m["status"], m["done_on"], m["pr"]), ("done", "2026-12-10", "https://example.com/pr/1"))
            self.assertEqual(w.pending(data, "dashboard"), [])
        finally:
            tmp.unlink(missing_ok=True)

    def test_mark_unknown_axis(self):
        with self.assertRaises(SystemExit):
            w.mark(json.loads(json.dumps(CARD)), "dashboard", "nope", "done", None, "2026-12-10")

    def test_real_scorecard_pick(self):
        r = w.pick(date(2026, 12, 7), w.load())
        self.assertEqual(r["app"], "dashboard")
        self.assertTrue(r["pending"])


def daily_card() -> dict:
    scores = {r: {"focus": 5, "clarity": 4, "visual": 3} for r in ("world", "japan")}
    return {
        "apps": [{"key": "dashboard"}, {"key": "kurashift"}, {"key": "loopware"}],
        "axes": [{"key": "focus"}, {"key": "clarity"}, {"key": "visual"}],
        "evaluations": [{"date": "2026-11-13", "scores": {k: json.loads(json.dumps(scores)) for k in w.APP_DIRS},
                         "improvements": {"dashboard": [{"axis": "focus", "gap": "g1", "next": "n1"},
                                                        {"axis": "visual", "gap": "g2", "next": "n2"}],
                                          "kurashift": [], "loopware": []}}],
    }


def fake_repo(root: Path) -> Path:
    for app_dir in w.APP_DIRS.values():
        for rel in ("page.tsx", "tax/page.tsx", "themes/[id]/page.tsx", "(g)/mail/page.tsx",
                    "login/page.tsx", "api/x/page.tsx"):
            f = root / app_dir / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("", encoding="utf-8")
    return root


class DailyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = fake_repo(Path(tmp.name))

    def test_weekday_table(self):
        got = [w.today_theme(date(2026, 12, d), daily_card(), self.root) for d in range(7, 14)]
        self.assertEqual([g["app"] for g in got],
                         ["dashboard", "kurashift", "loopware", "dashboard", "kurashift", "loopware", None])
        self.assertEqual(got[-1]["mode"], "rescore")

    def test_pages_skip_login_api_and_route_groups(self):
        self.assertEqual(w.app_pages("kurashift", self.root), ["/", "/mail", "/tax", "/themes/[id]"])

    def test_candidates_low_axis_first_then_unpolished_pages(self):
        data = daily_card()
        w.score(data, "dashboard", "clarity", 5, 5, "n", "2026-12-07", page="/tax", repo=self.root)
        c = w.today_theme(date(2026, 12, 10), data, self.root)["candidates"]
        self.assertEqual([x["axis"] for x in c if x["type"] == "improvement"], ["visual", "focus"])
        self.assertEqual([(x["page"], x["last_polished"]) for x in c if x["type"] == "page"],
                         [("/", None), ("/mail", None), ("/themes/[id]", None), ("/tax", "2026-12-07")])

    def test_score_appends_and_keeps_past(self):
        data = daily_card()
        before = json.loads(json.dumps(data["evaluations"][0]))
        w.score(data, "dashboard", "focus", 6, 7, "a", "2026-12-07", pr="https://example.com/pr/1", repo=self.root)
        w.score(data, "dashboard", "visual", 4, 5, "b", "2026-12-07", repo=self.root)
        w.score(data, "dashboard", "focus", 7, 8, "c", "2026-12-07", repo=self.root)
        self.assertEqual(data["evaluations"][0], before)
        self.assertEqual(len(data["evaluations"]), 2)
        ev = data["evaluations"][1]
        self.assertEqual(ev["scores"]["dashboard"]["japan"], {"focus": 8, "clarity": 4, "visual": 5})
        self.assertEqual(ev["scores"]["loopware"], before["scores"]["loopware"])
        self.assertEqual([(r["axis"], r["note"]) for r in ev["rescored"]], [("visual", "b"), ("focus", "c")])
        self.assertEqual(len(w.pending(data, "dashboard")), 2)

    def test_score_rejects_bad_input(self):
        base = {"app": "dashboard", "axis": "focus", "world": 5, "japan": 5, "note": "n",
                "on": "2026-12-07", "repo": self.root}
        for bad in ({"app": "x"}, {"axis": "x"}, {"world": 11}, {"japan": -1}, {"page": "/nope"},
                    {"on": "2026-11-12"}, {"on": "2026-11-13"}):
            data = daily_card()
            with self.assertRaises(SystemExit, msg=bad):
                w.score(data, **{**base, **bad})
            self.assertEqual(data, daily_card())

    def test_score_then_trend_cli(self):
        path = self.root / "card.json"
        path.write_text(json.dumps(daily_card()), encoding="utf-8")
        rc = w.main(["score", "--scorecard", str(path), "--app", "loopware", "--axis", "visual",
                     "--world", "6", "--japan", "6", "--note", "n", "--date", "2026-12-09"])
        self.assertEqual(rc, 0)
        rows = w.trend(w.load(path), "loopware")
        self.assertEqual([r["date"] for r in rows], ["2026-11-13", "2026-12-09"])
        self.assertEqual([r["apps"]["loopware"]["japan"]["total"] for r in rows], [40, 50])
        self.assertEqual(rows[-1]["average"], {"world": 50.0, "japan": 50.0})
        self.assertIn("2026-12-09\t50/50\t50.0/50.0", w.trend_table(rows))

    def test_page_score_does_not_move_app_scores(self):
        data = daily_card()
        before = json.loads(json.dumps(data["evaluations"][0]))
        r = w.score(data, "dashboard", "clarity", 9, 9, "p", "2026-12-07", page="/tax", repo=self.root)
        self.assertEqual(r["scope"], "/tax")
        # アプリ全体の評価は増えず・変わらず、ページの評価が別に1件できる
        self.assertEqual(w.app_evals(data), [before])
        self.assertEqual(w.latest_eval(data), before)
        pe = w.page_evals(data, "dashboard", "/tax")
        self.assertEqual(len(pe), 1)
        self.assertEqual(pe[0]["scores"]["dashboard"]["japan"], {"clarity": 9})
        # 同じ日・同じページはまとめ、別ページは別の評価
        w.score(data, "dashboard", "focus", 6, 6, "p2", "2026-12-07", page="/tax", repo=self.root)
        w.score(data, "dashboard", "focus", 7, 7, "p3", "2026-12-07", page="/mail", repo=self.root)
        self.assertEqual(len(w.page_evals(data, "dashboard", "/tax")), 1)
        self.assertEqual(len(w.page_evals(data, "dashboard")), 2)
        self.assertEqual(w.app_evals(data), [before])
        # 磨いた日はページの記録から読める
        self.assertEqual(w.polished_pages(data, "dashboard"), {"/tax": "2026-12-07", "/mail": "2026-12-07"})

    def test_score_without_page_moves_app_scores(self):
        data = daily_card()
        w.score(data, "dashboard", "clarity", 9, 8, "a", "2026-12-07", repo=self.root)
        ev = w.latest_eval(data)
        self.assertEqual(ev["date"], "2026-12-07")
        self.assertEqual(ev["scores"]["dashboard"]["japan"]["clarity"], 8)
        self.assertEqual(w.scope_of(ev), "app")

    def test_trend_and_pending_read_app_scope_only(self):
        data = daily_card()
        w.score(data, "dashboard", "clarity", 9, 9, "p", "2026-12-08", page="/tax", repo=self.root)
        rows = w.trend(data)
        self.assertEqual([r["date"] for r in rows], ["2026-11-13"])
        self.assertEqual(rows[0]["apps"]["dashboard"]["japan"]["total"], 40)
        self.assertEqual(len(w.pending(data, "dashboard")), 2)
        prow = w.pages_trend(data, "dashboard")
        self.assertEqual([(r["date"], r["page"], r["scores"]["japan"]) for r in prow],
                         [("2026-12-08", "/tax", {"clarity": 9})])
        self.assertIn("/tax", w.pages_table(prow))

    def test_page_score_cli_and_trend_pages(self):
        path = self.root / "card2.json"
        path.write_text(json.dumps(daily_card()), encoding="utf-8")
        self.assertEqual(w.main(["score", "--scorecard", str(path), "--app", "kurashift", "--axis", "visual",
                                 "--world", "6", "--japan", "6", "--note", "n", "--page", "/tax",
                                 "--date", "2026-12-09"]), 0)
        data = w.load(path)
        self.assertEqual(len(w.app_evals(data)), 1)
        self.assertEqual(w.main(["trend", "--scorecard", str(path), "--pages", "--table"]), 0)

    def test_real_scorecard_sunday_full_rescore_marked(self):
        data = w.load()
        e = [x for x in data["evaluations"] if x["date"] == "2026-12-27"][0]
        self.assertIn("日曜の全軸採点", e["method"])
        self.assertEqual(w.scope_of(e), "app")

    def test_real_repo_pages_and_themes(self):
        data = w.load()
        for app in w.APP_DIRS:
            self.assertIn("/", w.app_pages(app))
        for d in range(7, 13):
            self.assertTrue(w.today_theme(date(2026, 12, d), data)["theme"])


if __name__ == "__main__":
    unittest.main()
