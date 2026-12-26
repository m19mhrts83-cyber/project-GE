"""質問の KPI（アイテム650）の数え方。架空の値だけ。"""
import json
import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_kpi_question_weekly as q  # noqa: E402

WS = date(2030, 1, 5)  # 土曜
START, END = q.bounds(WS)


def t(day, h=12):
    """週の頭から day 日目の h 時"""
    return START + timedelta(days=day, hours=h)


def iso(x):
    return x.isoformat() if x else None


def ask(i, status="asked", key="k", created=None, answered=None, test=False, **o):
    return {"id": i, "theme": key, "target": "g", "qtype": "q", "status": status, "created_at": iso(created or t(-30)), "expires_at": iso(o.pop("expires", t(-30, 13))),
            "answer_due_at": iso(o.pop("due", None)), "answered_at": iso(answered), "valid_until": iso(o.pop("valid", None)), "hold_until": iso(o.pop("hold", None)),
            "cleared_by": o.pop("cleared", None), "is_test": test}


def send(i, at, kind="first", status="sent"):
    return {"id": i * 10 + (kind == "followup"), "ask_id": i, "kind": kind, "status": status, "started_at": iso(at), "finished_at": iso(at)}


def ledger(asks, sends, test=False):
    return {r["metric"]: r for r in q.ledger_rows(asks, sends, START, END, test)}


class Week(unittest.TestCase):
    def test_saturday_to_friday(self):
        self.assertEqual(q.week_of(date(2030, 1, 5)), WS)
        self.assertEqual(q.week_of(date(2030, 1, 11)), WS)
        self.assertEqual(q.week_of(date(2030, 1, 12)), date(2030, 1, 12))
        # 土曜の朝に、前日までの7日を数える
        self.assertEqual(q.last_closed_week(datetime(2030, 1, 12, 5, tzinfo=q.JST)), WS)
        self.assertEqual(q.last_closed_week(datetime(2030, 1, 11, 23, tzinfo=q.JST)), date(2029, 12, 29))


class Ledger(unittest.TestCase):
    def test_no_live_rows_is_unmeasured_not_zero(self):
        rows = ledger([ask(1, test=True)], [send(1, t(1))])
        self.assertTrue(all(r["state"] == "unmeasured" and r["numerator"] is None and r["value"] is None for r in rows.values()))
        self.assertEqual(ledger([ask(1, test=True)], [send(1, t(1))], test=True)["dup_delivered"]["denominator"], 1)

    def test_duplicates_and_exclusions(self):
        cases = [
            (ask(1, "answered", answered=t(0)), {}, 1),                                   # 無期限の答えがある
            (ask(1, "answered", answered=t(0), valid=t(5)), {}, 1),                       # 答えが期限内
            (ask(1, "answered", answered=t(0), valid=t(1)), {}, 0),                       # 答えの期限切れ＝条件が変わった再確認
            (ask(1, "answered", answered=t(0)), {"cleared": "taisa"}, 0),                 # 大佐が別の質問と決めた
            (ask(1, "waiting"), {}, 1),                                                   # 返事待ちの間にまた届いた
            (ask(1, "answered", answered=t(4)), {}, 1),                                   # 届いた時は、まだ返事待ちだった
            (ask(1, "hold_over", answered=t(0), hold=t(1)), {}, 0),                       # 保留明け
            (ask(1, "hold_over", answered=t(0), hold=t(5)), {}, 1),                       # 保留の間
            (ask(1, "waiting", key="other"), {}, 0),                                      # 鍵が違う
        ]
        for n, (prior, o, want) in enumerate(cases):
            with self.subTest(n):
                r = ledger([prior, ask(2, **o)], [send(1, t(-1)), send(2, t(2))])["dup_delivered"]
                self.assertEqual((r["numerator"], r["denominator"], r["state"]), (want, 1, "measured"))

    def test_followup_is_not_a_question_and_not_delivered_is_ignored(self):
        r = ledger([ask(1), ask(2, "claimed")], [send(1, t(1)), send(1, t(2), "followup"), send(2, t(1), status="not_sent")])["dup_delivered"]
        self.assertEqual((r["numerator"], r["denominator"]), (0, 1))
        r = ledger([ask(1, "sending")], [send(1, t(1), status="unknown")])["dup_delivered"]
        self.assertEqual((r["state"], r["reason"], r["denominator"], r["value"]), ("partial", "send_unknown", 0, None))

    def test_followup_overdue_as_of_week_end(self):
        asks = [ask(1), ask(2, "waiting"), ask(3, "answered", answered=t(2)), ask(4, "answered", answered=END + timedelta(hours=3)), ask(5)]
        sends = [send(1, t(4)), send(2, t(1)), send(2, t(2), "followup"), send(3, t(1)), send(4, t(1)), send(5, t(6))]
        r = ledger(asks, sends)["followup_overdue"]
        # 1: 5日目の8時から40時間。4: 週の後に答えた＝週末時点は未回答。5: 期限はまだ先。2: フォロー済み
        self.assertEqual((r["numerator"], r["denominator"], r["value"]), (2, 4, 112.0))

    def test_guards(self):
        asks = [ask(1, "expired", expires=t(1)), ask(2, "released", expires=t(1)), ask(3, due=t(5)), ask(4, "answered", answered=t(2, 18))]
        rows = ledger(asks, [send(3, t(2)), send(4, t(2))])
        self.assertEqual(rows["guard_expired_unasked"]["numerator"], 1)
        self.assertEqual((rows["guard_answer_overdue"]["numerator"], rows["guard_answer_overdue"]["value"]), (1, 36.0))
        self.assertEqual((rows["guard_answer_hours"]["numerator"], rows["guard_answer_hours"]["value"]), (1, 6.0))


class Outside(unittest.TestCase):
    def counts(self, at, answered=(), closed=()):
        g = q.Asked()
        g.at, g.answered, g.closed = list(at), list(answered), list(closed)
        return q.outside_counts({"k": g}, START, END)

    def test_one_followup_next_morning_is_not_duplicate(self):
        c = self.counts([t(1), t(2, 9)])
        self.assertEqual((c["delivered"], c["dup"], len(c["late"])), (1, 0, 0))
        c = self.counts([t(1), t(1, 15)])  # 同じ日にもう1回
        self.assertEqual((c["delivered"], c["dup"]), (2, 1))
        c = self.counts([t(1), t(2, 9), t(3, 9)])  # フォローは1回だけ
        self.assertEqual((c["delivered"], c["dup"]), (2, 1))
        c = self.counts([t(1), t(3)], answered=[t(2)])  # 答えた後
        self.assertEqual((c["delivered"], c["dup"], c["open"], q.hours(c["late"][0])), (2, 1, 1, 64.0))  # 聞き直した時から数える

    def test_open_and_late(self):
        c = self.counts([t(1)])
        self.assertEqual((c["open"], q.hours(c["late"][0])), (1, 112.0))
        self.assertEqual(self.counts([t(1)], closed=[t(2)])["open"], 0)
        self.assertEqual(self.counts([t(1)], answered=[END + timedelta(hours=1)])["open"], 1)
        self.assertEqual(self.counts([END])["delivered"], 0)

    def test_text_key(self):
        a = q.text_key("1", "進めて よいですか？", ["はい", "いいえ"])
        self.assertEqual(a, q.text_key("1", "進めてよいですか?", ["はい", "いいえ"]))
        self.assertNotEqual(a, q.text_key("2", "進めてよいですか?", ["はい", "いいえ"]))
        self.assertNotIn("進めて", a)
        self.assertEqual(q.text_key("1", "質問ID＝１２ 進めますか", []), "ask:12")
        self.assertEqual(q.ask_ids("質問3つ・質問12・質問ID 7・質問ID:8"), {7, 8})

    def test_watch_counts_only_delivered_and_closes_with_item(self):
        s = lambda a, item, queued=False: {"ask_id": a, "event": "sent", "item": item, "question": "Q" + a, "options": ["x"], "queued": queued, "posted_at": t(1).strftime("%Y-%m-%dT%H:%M:%S%z")}  # noqa: E731
        recs = [s("a", "5"), s("b", "6", True), {"ask_id": "b", "event": "withdrawn", "at": iso(t(1, 13))}, s("c", "7", True),
                {"ask_id": "c", "event": "digested", "at": iso(t(1, 13))}, s("d", "test"), s("e", "8")]
        shown = [({"number": 5, "status": "done", "closedAt": t(2).timestamp() * 1000}, []), ({"number": 7, "status": "needs_you"}, [])]
        g = q.watch_groups(recs, shown, set())
        c = q.outside_counts(g[False], START, END)
        self.assertEqual((c["delivered"], c["open"]), (3, 1))  # b は届いていない。a は閉じた・e は前に閉じたアイテム
        self.assertEqual(len(g[True]), 1)

    def test_orca_same_question_again(self):
        def ev(i, at, prompts):
            return {"id": f"e{i}", "at": int(at.timestamp() * 1000), "kind": "commented", "actor": {"kind": "bot"},
                    "data": {"ask": {"questions": [{"prompt": p, "options": [{"label": "はい"}]} for p in prompts]}}}
        item = {"number": 9, "status": "needs_you", "owner": {"name": "b"}}
        g = q.orca_groups([(item, [ev(1, t(1), ["A", "B"]), ev(2, t(1, 14), ["A"])])], int(END.timestamp() * 1000), set())[False]
        c = q.outside_counts(g, START, END)
        self.assertEqual((c["delivered"], c["dup"], c["open"]), (3, 1, 1))  # B は次の問いに置き換わって終わり
        # 答えの前に数分で差し替えた札は、届いたのは1回
        g = q.orca_groups([(item, [ev(1, t(1), ["A"]), ev(2, t(1) + timedelta(minutes=4), ["A"])])], int(END.timestamp() * 1000), set())[False]
        self.assertEqual(q.outside_counts(g, START, END)["delivered"], 1)

    def test_weekly_question_is_not_duplicate(self):
        for gap, want in ((7, 0), (1, 1)):
            g = q.Asked("今週の時間は？")
            g.at, g.answered = [t(4 - gap), t(4)], [t(4 - gap, 13)]
            self.assertEqual(q.outside_counts({"k": g}, START, END)["dup"], want)


class Contacts(unittest.TestCase):
    def test_mail(self):
        m = lambda at, body, frm="run:x": {"created_at": iso(at), "subject": "", "body": body, "from_handle": frm}  # noqa: E731
        ms = [m(t(-9), "古い"), m(t(1), "質問ID=3 の件"), m(t(2), "別件"), m(t(2), "知らせ 質問ID=3", "orca:items"), m(END, "質問ID=3")]
        week = q.mail_week(ms, START, END)
        self.assertEqual(len(week), 2)
        self.assertEqual(q.link(week, {3}), {3: 1})
        self.assertIsNone(q.mail_week(ms[1:], START, END))  # 週の頭まで記録が無い

    def test_hub_thread(self):
        th = [[(t(-1), "質問ID=3"), (t(1), "a"), (t(2), "b")], [(t(1), "c")]]
        self.assertEqual(q.hub_week(th, {3}, START, END), (3, {3: 2}))

    def test_hub_empty_is_not_zero(self):
        empty = lambda m, p: {"ok": True, "messages": []}  # noqa: E731
        with self.assertRaises(RuntimeError):
            q.slack_threads(empty, "C", START, END)
        self.assertEqual(q.slack_threads(empty, "C", START, END, busy=False), [])
        with self.assertRaises(RuntimeError):
            q.slack_pages(lambda m, p: {"ok": True, "messages": [{}], "has_more": True}, "x", {})

    def test_total_needs_every_route(self):
        rows = {r["route"]: r for r in q.contact_rows(False, {3, 4}, {3: 2, 4: 1}, {3: 4}, {})}
        self.assertEqual((rows["all"]["numerator"], rows["all"]["denominator"], rows["all"]["value"]), (7, 2, 3.5))
        rows = {r["route"]: r for r in q.contact_rows(False, {3}, {3: 2}, {3: 4}, "slack_unreadable")}
        self.assertEqual((rows["all"]["state"], rows["ai_hub"]["state"], rows["orca_mail"]["numerator"]), ("unmeasured", "unmeasured", 4))
        self.assertTrue(all(r["state"] == "unmeasured" for r in q.contact_rows(False, set(), {}, {}, {})))
        self.assertEqual(q.contact_rows(True, set(), {}, {}, {}) + q.ledger_rows([], [], START, END, True), [])


def post(at, users=("U1",), name="repeat", bot=True, text="", who="番頭"):
    return {"ts": f"{at.timestamp():.6f}", "text": text, "reactions": [{"name": name, "users": list(users), "count": len(users)}],
            **({"bot_id": "B1", "username": who} if bot else {"user": "U9"})}


class Signal(unittest.TestCase):
    def rows(self, found, marks=(), live=frozenset({3}), old=None):
        return {(r["metric"], r["route"]): r for r in q.signal_rows(found, marks if marks is None else list(marks), live, START, END, old)}

    def mark(self, at, ask_id=None, place="direct_chat", test=False):
        return {"id": 1, "ask_id": ask_id, "place": place, "said_at": iso(at), "is_test": test}

    def test_only_owner_repeat_on_bot_posts_and_no_text(self):
        th = [[post(t(1), text="質問ID=3 秘密の文"), post(t(1, 13), users=("U2",)), post(t(1, 14), name="one"), post(t(1, 15), bot=False)], [post(t(2), users=("U2", "U1"))]]
        got = q.signals("hub", th, "U1")
        self.assertEqual([(x["channel"], x["at"], x["bot"], x["ids"]) for x in got], [("hub", t(1), "番頭", {3}), ("hub", t(2), "番頭", set())])
        self.assertNotIn("秘密", str(got))
        r = self.rows(got)
        self.assertEqual((r[("dup_signal", "all")]["numerator"], r[("dup_signal_unlogged", "all")]["numerator"]), (2, 1))
        self.assertEqual(r[("dup_signal", "all")]["reason"], "signal_routes_missing")
        # 台帳に無い番号・試しの番号が書いてあっても「記録あり」にしない
        self.assertEqual(self.rows(got, live={9})[("dup_signal_unlogged", "slack_channel")]["numerator"], 2)

    def test_docs_table_matches_phrases(self):
        doc = next((Path(q.__file__).parents[1] / "docs/AIエージェントチーム").glob("81_*.md")).read_text(encoding="utf-8")
        table = doc.split("| 数える | 数えない |\n|---|---|\n")[1].split("\n\n")[0]
        rows = [[c.strip() for c in ln.strip("|").split("|")] for ln in table.splitlines()]
        self.assertGreaterEqual(len(rows), 10)
        for yes, no in rows:
            self.assertTrue(q.says_dup(yes), yes)
            self.assertFalse(q.says_dup(no), no)

    def test_reply_text_edges(self):
        self.assertTrue(q.says_dup("<@U1> 前にも\n聞いた"))
        for x in ("", None, "前にも聞いた" + "あ" * 80, "&gt; 前にも聞いた\n了解", "【番頭より】前にも聞いた件です", "重複しています *使用して送信されました* Cursor"):
            self.assertFalse(q.says_dup(x), x)

    def test_reply_points_to_the_bot_post_just_before(self):
        def p(at, text, **o):
            return {"ts": f"{at.timestamp():.6f}", "text": text, **o}
        bot = lambda at, text, who: p(at, text, bot_id="B", username=who)  # noqa: E731
        th = [bot(t(1), "質問ID=3", "番頭"), p(t(1, 13), "了解", user="U1"), bot(t(1, 14), "秘密の文", "隊長"), p(t(1, 15), "前にも聞いた", user="U1"), p(t(1, 16), "重複", user="U1")]
        got = q.signals("hub", [th], "U1")
        self.assertEqual([(x["at"], x["bot"], x["ids"], x["how"]) for x in got], [(t(1, 14), "隊長", {3}, "返事")])
        self.assertNotIn("秘密", str(got))
        self.assertNotIn("前にも", str(got))
        # 🔁 と返事の両方でも1件。本人以外・ボットの投稿が前に無い・ボットの文は数えない
        both = [{**post(t(1)), "text": ""}, p(t(1, 13), "重複", user="U1")]
        self.assertEqual([x["how"] for x in q.signals("hub", [both], "U1")], ["🔁"])
        for th in ([bot(t(1), "", "x"), p(t(2), "重複", user="U2")], [p(t(1), "重複", user="U1"), bot(t(2), "", "x")], [bot(t(1), "", "x"), p(t(2), "重複", user="U1", bot_id="B2")]):
            self.assertEqual(q.signals("hub", [th], "U1"), [])

    def test_unread_routes_are_unmeasured_not_zero(self):
        r = self.rows([])
        self.assertEqual(r[("dup_signal", "slack_channel")]["numerator"], 0)
        for route, why in (("watch_dm", "dm_not_readable"), ("direct_chat", "no_mark_yet")):
            self.assertEqual((r[("dup_signal", route)]["state"], r[("dup_signal", route)]["reason"]), ("unmeasured", why))
        self.assertTrue(all(x["state"] == "unmeasured" for x in self.rows(None, None, None).values()))
        # 台帳に本番の質問が無い間は「決まりの漏れ」を数えない
        r = self.rows([{"channel": "hub", "at": t(1), "bot": "x", "ids": set()}], live=set())
        self.assertEqual((r[("dup_signal", "all")]["numerator"], r[("dup_signal_unlogged", "all")]["reason"]), (1, "ledger_not_live"))

    def test_marks(self):
        r = self.rows([], [self.mark(t(1), 3), self.mark(t(2)), self.mark(t(1), test=True), self.mark(END)])
        self.assertEqual((r[("dup_signal", "direct_chat")]["numerator"], r[("dup_signal_unlogged", "direct_chat")]["numerator"]), (2, 1))
        self.assertEqual(self.rows([], [self.mark(t(1), test=True)])[("dup_signal", "direct_chat")]["state"], "unmeasured")
        # 印を書き始めた後の週は、0件と数える
        self.assertEqual(self.rows([], [self.mark(t(-9))])[("dup_signal", "direct_chat")]["numerator"], 0)

    def test_recount_adds_late_signals_and_never_reduces(self):
        x = lambda *a: [{"channel": "hub", "at": t(d), "bot": "x", "ids": set()} for d in a]  # noqa: E731
        old = {q.ident(r): r for r in q.signal_rows(x(1, 2), [], {3}, START, END)}
        self.assertEqual(self.rows(x(1), old=old)[("dup_signal", "all")]["numerator"], 2)
        self.assertEqual(self.rows(None, old=old)[("dup_signal_unlogged", "slack_channel")]["numerator"], 2)
        self.assertEqual(self.rows(x(1, 2, 3), old=old)[("dup_signal", "all")]["numerator"], 3)

    def test_report_puts_unmeasured_routes_apart(self):
        rows = [{**r, "week_start": WS.isoformat()} for r in q.signal_rows([], [], {3}, START, END)]
        top, apart = q.report(WS, rows).split("■ 未計測（経路別。0件ではない）")
        self.assertIn("合図で見つかった重複／合計: 0件", top)
        self.assertNotIn("未計測 ←", top)
        self.assertIn("合図で見つかった重複／各AIとの直接の会話: 未計測", apart)
        self.assertNotIn("台帳に記録なし", apart)

    def test_channels_are_configured_and_db_times_are_read(self):
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("yaml なし")
        self.assertTrue(all(q.channel_id(c).startswith("C") for c in q.SIGNAL_CHANNELS))

    def test_db_time_with_odd_digits(self):
        self.assertEqual(q.parse_ts("2030-01-05T03:00:00.12345+00:00").microsecond, 123450)
        self.assertEqual(q.parse_ts("2030-01-05T03:00:00+0000"), q.parse_ts("2030-01-05T03:00:00Z"))


class Runs(unittest.TestCase):
    """聞く前の照会の照合（実行の種類ごと）"""

    def look(self, at, kind="morning_brief", cand=None, action="ask_ok", late=False, agent="banto", test=False):
        return {"agent": agent, "run_kind": kind, "candidate_id": cand, "action": action, "after_send": late, "is_test": test, "at": iso(at)}

    def rows(self, lookups, listed=(), asks=(), sends=(), groups=(), test=False):
        got = q.run_rows(lookups, None if listed is None else list(listed), None if asks is None else (list(asks), list(sends)),
                         None if groups is None else [dict(g) for g in groups], START, END, test)
        return {(r["metric"], r["route"]): r for r in got}

    def group(self, *keys, at=None):
        out = {}
        for k in keys:
            out[k] = q.Asked()
            out[k].at = [at or t(2)]
        return out

    def test_unmeasured_none_and_zero_are_different(self):
        runs = [{"at": iso(t(1)), "run_kind": "morning_brief", "candidates": ["a", "b", "c", "d"]}, {"at": iso(t(1)), "run_kind": "patrol", "candidates": []}]
        looks = [self.look(t(1), cand="a"), self.look(t(1), cand="a"), self.look(t(1), cand="b", action="wait"), self.look(t(1), cand="c", action="use_previous"),
                 self.look(t(1), cand="d", action="unknown_key"), self.look(t(1), cand="zz"), self.look(t(1), "adhoc")]
        r = self.rows(looks, runs)
        x = r[("run_looked", "morning_brief")]
        self.assertEqual((x["numerator"], x["denominator"], x["value"]), (3, 4, 0.75))  # 待つ・前の答えも成功。引けない鍵は数えない
        self.assertEqual((r[("run_candidates", "patrol")]["numerator"], r[("run_looked", "patrol")]["value"]), (0, None))
        self.assertEqual((r[("run_candidates", "adhoc")]["state"], r[("run_looked", "adhoc")]["numerator"], r[("run_looked", "adhoc")]["value"]), ("unmeasured", 1, None))
        self.assertEqual(r[("run_candidates", "all")]["state"], "unmeasured")  # 一覧の無い種類があるので合計は出さない
        lines = q.run_lines({q.ident(v): v for v in r.values()}, False)
        self.assertIn("候補 4件・送信前の照会 3件", lines[0])
        self.assertIn("照会率75%", lines[0])
        self.assertIn("候補 対象なし", lines[1])
        self.assertIn("候補 未計測", lines[3])

    def test_unreadable_or_no_record_is_not_zero(self):
        for looks, why in ((None, "lookups_unreadable"), ([], "no_lookup_yet"), ([self.look(t(1), test=True)], "no_lookup_yet")):
            r = self.rows(looks)
            self.assertEqual({r[(m, k)]["reason"] for m in ("run_looked", "run_late") for k in (*q.RUN_LABEL, "all")}, {why})
        r = self.rows([self.look(t(1))], groups=None)
        self.assertEqual(r[("run_sent", "all")]["reason"], "route_missing")
        self.assertEqual(self.rows([], test=True), {})

    def test_late_registration_is_apart(self):
        a = {**ask(3), "holder": "banto", "request_id": "x"}
        r = self.rows([self.look(t(1), cand="u", late=True), self.look(t(3), cand="x")], asks=[a], sends=[send(3, t(2))])
        self.assertEqual((r[("run_looked", "morning_brief")]["numerator"], r[("run_late", "morning_brief")]["numerator"]), (0, 1))  # x は送った後に引いた
        r = self.rows([self.look(t(1), cand="x")], asks=[a], sends=[send(3, t(2))])
        self.assertEqual(r[("run_looked", "morning_brief")]["numerator"], 1)

    def test_sent_is_joined_through_question_id(self):
        asks = [{**ask(3), "holder": "banto", "request_id": "x"}, {**ask(4), "holder": "banto", "request_id": "nolook"}, {**ask(5), "holder": "banto", "request_id": "y"}]
        looks = [self.look(t(1), cand="x"), self.look(t(1), "patrol", "y")]
        g = [self.group("ask:3", "text:1"), self.group("ask:3", "ask:4", "ask:5"), self.group("text:2", at=t(-1))]
        r = self.rows(looks, asks=asks, sends=[send(3, t(2)), send(4, t(2)), send(5, t(2), status="unknown")], groups=g)
        got = {k: (r[("run_sent", k)]["numerator"], r[("run_matched", k)]["numerator"]) for k in ("morning_brief", "patrol", "unknown", "all")}
        self.assertEqual(got, {"morning_brief": (1, 1), "patrol": (1, 0), "unknown": (2, 1), "all": (4, 2)})

    def test_candidates_file(self):
        self.assertEqual(q.read_candidates(Path("/nonexistent/x.jsonl")), [])


class Build(unittest.TestCase):
    def rows(self, **o):
        args = {"ledger": ([ask(1, test=True)], []), "shown": [], "watch": [], "mail": [{"created_at": iso(t(-9))}], "hub": [[(t(1), "")]], "now_ms": int(END.timestamp() * 1000), "found": [], "marks": [], "lookups": [], "listed": [], **o}
        return q.build(WS, **args)

    def test_shape_matches_table(self):
        sql = (Path(q.__file__).parents[1] / "apps/jarvis-dashboard/supabase/migrations/20261228_kpi_weekly_counts.sql").read_text(encoding="utf-8")
        for rows in (self.rows(), self.rows(ledger=None, shown=None, watch=None, mail=None, hub=None, found=None, marks=None, lookups=None, listed=None)):
            keys = [q.ident(r) for r in rows]
            self.assertEqual(len(keys), len(set(keys)))
            for r in rows:
                self.assertIn(r["metric"], {**q.METRIC_LABEL, **q.RUN_METRIC})
                self.assertIn(r["route"], {**q.ROUTE_LABEL, **q.RUN_LABEL})
                self.assertEqual(r["state"] == "unmeasured", r["numerator"] is None)
                self.assertTrue(r["state"] == "measured" or r["note"])
                self.assertLessEqual(len(r["note"] or ""), 120)
                for k in r:
                    self.assertRegex(sql, rf"(?m)^  {k} ")
        self.assertTrue(all(r["state"] == "unmeasured" for r in rows))  # 全部読めない時、0 は1つも無い

    def test_due_and_keep(self):
        ok = self.rows()
        self.assertTrue(q.is_due([]))
        self.assertFalse(q.is_due(ok))
        bad = self.rows(hub=None)
        self.assertTrue(q.is_due(bad))
        kept = {q.ident(r) for r in q.to_write(bad, ok)}
        self.assertNotIn(("ai_msgs_total", "ai_hub", False), kept)  # 取れていた数を未計測で消さない
        missed = {**q.row("guard_missed_check", "review", False, 0), "week_start": WS.isoformat()}
        self.assertNotIn(q.ident(missed), {q.ident(r) for r in q.to_write(ok, [missed])})


class Verdict(unittest.TestCase):
    def week(self, dup, hrs, missed):
        rows = [q.row("dup_delivered", "ledger", False, dup, 10, dup / 10), q.row("guard_answer_hours", "ledger", False, 5, None, hrs),
                q.row("guard_missed_check", "review", False, missed) if missed is not None else q.row("guard_missed_check", "review", False, unmeasured="needs_person")]
        return {q.ident(r): r for r in rows}

    def v(self, cur, prev):
        return q.verdict("dup_delivered", "ledger", cur, prev)

    def test_guards_decide(self):
        self.assertEqual(self.v(self.week(1, 5, 0), self.week(3, 5, 0)), "改善")
        self.assertIn("改善と数えない", self.v(self.week(1, 6, 0), self.week(3, 5, 0)))
        self.assertIn("改善と数えない", self.v(self.week(1, 5, 1), self.week(3, 5, 0)))
        self.assertIn("決めない", self.v(self.week(1, 5, None), self.week(3, 5, 0)))
        self.assertEqual(self.v(self.week(3, 5, 0), self.week(1, 5, 0)), "増えた")
        self.assertEqual(self.v(self.week(3, 5, 0), {}), "比べられない")

    def test_report_has_no_zero_for_unmeasured(self):
        rows = [{**r, "week_start": WS.isoformat()} for r in self.week(1, 5, None).values()]
        out = q.report(WS, json.loads(json.dumps(rows)))
        self.assertIn("聞くべきだったのに聞かなかった／土曜の見直し: 未計測", out)
        self.assertIn("0件ではない", q.report(WS, []))


if __name__ == "__main__":
    unittest.main()
