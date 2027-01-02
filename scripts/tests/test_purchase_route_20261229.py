"""購入の返信 → #物件購入 のスレッド（アイテム740 PR3）。偽の DB・Slack だけ。会社・物件・番号は架空。

スレッドの台帳（jarvis_purchase_thread・PR2）が要るテストは、その部品がある時だけ動く。
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_grok_slack_report_apply as relay  # noqa: E402
import jarvis_mail_action_slack_post as ma  # noqa: E402
import jarvis_purchase_route as pr  # noqa: E402
import jarvis_vendor_reply_slack_post as vr  # noqa: E402

HAS_BOOK = importlib.util.find_spec("jarvis_purchase_thread") is not None
needs_book = unittest.skipUnless(HAS_BOOK, "PR2（jarvis_purchase_thread）が入ってから動く")
NOW = datetime.now(timezone.utc)
ON = mock.patch.dict(os.environ, {pr.CHANNEL_ENV: "CBUY", "SLACK_OWNER_USER_ID": "UOWNER", "SLACK_CHANNEL_MGMT": ""})
OFF = mock.patch.dict(os.environ, {pr.CHANNEL_ENV: "", "SLACK_CHANNEL_MGMT": ""})
URL = "https://portal.example.com/kodate/"


def ago(hours):
    return (NOW - timedelta(hours=hours)).isoformat()


def vendor(tid="re-vendor-1", **kw):
    pl = {"re_vendor_reply": True, "message_id_header": f"<{tid}@agent.example.jp>", **kw.pop("payload", {})}
    return {"id": tid, "status": "pending", "kind": "mail", "subject": "Re: 見本", "original_body": "はじめまして。",
            "from_email": "担当 <tanto@agent.example.jp>", "partner": "見本不動産", "draft_text": "ありがとうございます。",
            "gmail_thread_id": "g1", "received_at": "2026/12/29 09:00", "created_at": ago(1), "payload": pl, **kw}


def mail(tid="mail-0001", **kw):
    pl = {"original_body_complete": True, **kw.pop("payload", {})}
    return {**vendor(tid), "payload": pl, **kw}


def ctx(**kw):
    return pr.Context(**{"channel": "CBUY", "linked": {"g1"}, "heartbeat": NOW, **kw})


class DestinationTest(unittest.TestCase):
    def dest(self, row, c=None, alive=True):
        return pr.destination(row, c or ctx(), worker_alive=alive, now=NOW)

    def test_what_goes_to_purchase(self):
        self.assertEqual(self.dest(vendor(gmail_thread_id="")), "purchase")
        self.assertEqual(self.dest(mail(payload={"inquiry_reminder": {"deal_id": "a"}}, original_body="", gmail_thread_id="")), "purchase")
        self.assertEqual(self.dest(mail()), "purchase")
        self.assertEqual(self.dest(mail(gmail_thread_id="other")), "consult")
        self.assertEqual(self.dest(mail(kind="chat")), "consult")

    def test_unsafe_cases_stay_on_consult(self):
        self.assertEqual(self.dest(vendor(), alive=False), "consult")
        self.assertEqual(pr.destination(vendor(), None, worker_alive=True), "consult")
        self.assertEqual(self.dest(vendor(created_at=ago(30))), "consult")
        self.assertEqual(self.dest(mail(payload={"original_body_complete": False})), "consult")
        self.assertEqual(self.dest(mail(payload={"slack_ma_pending": {"channel": "C"}})), "consult")
        self.assertEqual(self.dest(mail(payload={"mgmt_route": {"status": "requested"}})), "consult")
        self.assertEqual(self.dest({**mail(), "_reply_wait": True}), "consult")

    def test_one_state_per_mail(self):
        def at(status, h=1, **row):
            return self.dest(vendor(payload={pr.ROUTE_KEY: {"status": status, "at": ago(h)}}, **row))

        for s in ("fallback", "returned"):
            self.assertEqual(at(s), "consult")
        for s in ("posting", "waiting", "posted", "excluded"):
            self.assertEqual(at(s, created_at=ago(99)), "purchase")  # 古くなっても #consult に重ねて出さない
        self.assertEqual((at("requested"), at("requested", 30)), ("purchase", "consult"))


class OffTest(unittest.TestCase):
    def test_empty_channel_is_old_behaviour_and_reads_nothing(self):
        sb = mock.Mock()
        with OFF:
            self.assertIsNone(pr.router(sb))
            self.assertIsNone(ma.channel_router(sb))
            self.assertEqual(pr.intake(sb, dry_run=False), {})
            self.assertEqual((pr.move_buttons(vendor()), ma.purchase_move_buttons(mail())), ([], []))
            card = json.dumps(vr.build_payload(vendor(), url_mode=False), ensure_ascii=False)
        self.assertNotIn("pr:", card)
        sb.table.assert_not_called()

    def test_unreadable_book_stays_on_consult(self):
        with ON, mock.patch.object(pr, "load_context", side_effect=ImportError), contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(pr.router(None))
            self.assertRaises(ImportError, pr.router, None, route="purchase")

    def test_posters_leave_rows_only_while_worker_lives(self):
        for beat, want in ((NOW, "purchase"), (NOW - timedelta(hours=13), "consult"), (None, "consult")):
            with ON, mock.patch.object(pr, "load_context", return_value=ctx(heartbeat=beat)):
                self.assertEqual(ma.channel_router(None)(mail()), want)

    def test_purchase_comes_before_mgmt(self):
        with mock.patch.object(pr, "router", return_value=lambda r: "purchase" if r["id"] == "a" else "consult"), \
                mock.patch.object(ma, "mgmt_router", return_value=lambda r: "mgmt"):
            route = ma.channel_router(None)
        self.assertEqual([route({"id": i}) for i in "ab"], ["purchase", "mgmt"])

    def test_consult_card_gets_move_button_when_on(self):
        with ON:
            self.assertIn("pr:move:re-vendor-1", json.dumps(vr.build_payload(vendor(), url_mode=False)))
            self.assertEqual(ma.purchase_move_buttons(mail())[0]["value"], "pr:move:mail-0001")
            self.assertEqual(pr.move_buttons({**mail(), "_reply_wait": True}), [])


class RelayTest(unittest.TestCase):
    def send(self, meta, **kw):
        with mock.patch.object(relay, "post_slack", side_effect=lambda ch, text, dry_run, **opts: {"ok": True, "channel": ch}), \
             mock.patch('jarvis_quiet_report.record', return_value=True):
            return relay.deliver({'notification_kind': 'approval', **meta}, "見本の経過", "a.md", dry_run=False, **kw)

    def test_off_or_without_deal_goes_to_consult(self):
        with OFF:
            self.assertEqual(self.send({"channel": "purchase", "deal_id": "a"})["channel"], "consult")
            self.assertEqual(self.send({"channel": "deal"})["channel"], "deal")
        with ON:
            for ch in ("purchase", "deal"):
                self.assertEqual(self.send({"channel": ch})["purchase_fallback"], "no_deal_id")
            self.assertEqual(self.send({"channel": "report"})["channel"], "report")

    def test_on_goes_to_the_property_and_falls_back(self):
        import jarvis_mail_action_dio as dio

        with ON, mock.patch.object(dio, "client"), mock.patch('jarvis_quiet_report.record', return_value=True), mock.patch.object(pr, "post_note", return_value="1.2") as note:
            self.assertEqual(self.send({"channel": "deal", "deal_id": "a", "notification_kind": "approval"})["channel"], "purchase")
            self.assertEqual(note.call_args.args[1], "a")
            note.side_effect = pr.Refused("not_in_channel")
            self.assertEqual(self.send({"channel": "purchase", "deal_id": "a", "notification_kind": "approval"})["channel"], "consult")

    def test_normal_property_progress_is_recorded_without_a_post(self):
        import jarvis_mail_action_dio as dio
        with ON, mock.patch.object(dio, 'client') as client, \
             mock.patch('jarvis_notification_policy.preference', return_value=None), \
             mock.patch('jarvis_notification_policy.log_event', return_value=True):
            result = self.send({'channel': 'purchase', 'deal_id': 'a', 'notification_kind': 'normal'})
            self.assertTrue(result['ok'])
            self.assertTrue(result['suppressed'])
            client.assert_not_called()

    def test_normal_missing_property_does_not_become_consult_approval(self):
        with OFF, mock.patch('jarvis_notification_policy.preference', return_value=None), \
             mock.patch('jarvis_notification_policy.log_event', return_value=True):
            result = self.send({'channel': 'purchase', 'notification_kind': 'normal'})
            self.assertTrue(result['suppressed'])


class Duplicate(Exception):
    code = "23505"


class DB:
    def __init__(self, *rows):
        self.rows = {r["id"]: json.loads(json.dumps(r)) for r in rows}
        self.meta = {}

    def table(self, name):
        return Q(self, name)

    def route(self, tid):
        return self.rows[tid]["payload"].get(pr.ROUTE_KEY, {})


class Q:
    def __init__(self, db, name):
        self.db, self.name, self.op, self.arg, self.where = db, name, "select", None, {}

    def __getattr__(self, _):
        return lambda *a, **k: self

    def _set(self, op, arg=None):
        self.op, self.arg = op, arg
        return self

    def insert(self, r):
        return self._set("insert", r)

    def upsert(self, r, **_):
        return self._set("upsert", r)

    def update(self, r):
        return self._set("update", r)

    def delete(self):
        return self._set("delete")

    def eq(self, k, v):
        self.where[k] = v
        return self

    def execute(self):
        if self.name == "sync_meta":
            m = self.db.meta
            if self.op in ("insert", "upsert"):
                if self.op == "insert" and self.arg["key"] in m:
                    raise Duplicate()
                m[self.arg["key"]] = {"updated_at": f"2030-01-01T00:00:{len(m):02d}+00:00", **self.arg}
            elif self.op == "delete":
                m.pop(self.where["key"])
            elif self.op == "update":
                m[self.where["key"]].update(self.arg)
            return SimpleNamespace(data=[dict(r) for r in m.values()])
        hit = [r for r in self.db.rows.values() if r["id"] == self.where.get("id", r["id"])]
        if self.op == "update":
            for r in hit:
                r.update(json.loads(json.dumps(self.arg)))
        return SimpleNamespace(data=json.loads(json.dumps(hit)))


def deal(i, n, **kw):
    sj = {"listing_url": f"{URL}{n}", **kw.pop("sj", {})}
    return {"id": i, "title": f"見本{n}", "status": "viewing", "price_man": 500.0, "inquiry_status": "awaiting_reply",
            "first_seen_at": "2030-01-01T00:00:00+00:00", "summary_json": sj, **kw}


@needs_book
class PostTest(unittest.TestCase):
    def setUp(self):
        import jarvis_purchase_thread as pt

        self.pt = pt
        props = pt.group_deals([deal("a", 1), deal("b", 2)])
        self.book = pr.Book(props, {"a": {"ga"}, "b": set()}, {})
        self.posts, self.refuse_at, self.error = [], None, pr.Refused("x")
        for p in (ON, mock.patch.object(pr, "slack_post", self.slack), mock.patch.object(pr.time, "sleep"),
                  mock.patch.object(ma, "mark_gmail_read_after_slack"), mock.patch.object(ma, "mark_posted"),
                  contextlib.redirect_stderr(io.StringIO())):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def slack(self, ch, thread_ts, text, blocks, **_):
        if self.refuse_at == len(self.posts):
            raise self.error
        self.posts.append((thread_ts, json.dumps(blocks, ensure_ascii=False)))
        return f"{len(self.posts)}.0"

    def run_one(self, row, db=None):
        db = db or DB(row)
        return pr.handle(db, ctx(), db.rows[row["id"]], self.book), db

    def test_one_property_one_thread(self):
        res, db = self.run_one(vendor(gmail_thread_id="ga"))
        self.assertEqual(res, "posted")
        self.assertEqual([t for t, _ in self.posts], ["", "1.0", "1.0"])  # 親 → 原文 → 判断
        self.assertIn("<@UOWNER>", self.posts[-1][1])
        self.assertIn("vr:send:re-vendor-1", self.posts[-1][1])
        self.assertIn("pr:back:re-vendor-1", self.posts[-1][1])
        r = db.route("re-vendor-1")
        self.assertEqual((r["status"], r["thread"]), ("posted", "a"))
        self.assertEqual(db.rows["re-vendor-1"]["payload"]["slack_vr_posted_at"], r["mark"])
        # 別の業者から同じ物件の返信 → 同じ親
        db.rows["re-vendor-2"] = vendor("re-vendor-2", gmail_thread_id="", original_body=f"{URL}1", from_email="x@other.example")
        self.assertEqual(self.run_one(db.rows["re-vendor-2"], db)[0], "posted")
        self.assertEqual([t for t, _ in self.posts[3:]], ["1.0", "1.0"])

    def test_same_mail_in_two_boxes_is_posted_once(self):
        _, db = self.run_one(vendor(gmail_thread_id="ga"))
        n = len(self.posts)
        twin = vendor("re-vendor-2", gmail_thread_id="ga", payload={"message_id_header": "<re-vendor-1@agent.example.jp>"})
        db.rows["re-vendor-2"] = twin
        self.assertEqual(self.run_one(twin, db)[0], "excluded")
        self.assertEqual(len(self.posts), n)

    def test_unknown_property_goes_to_vendor_thread(self):
        _, db = self.run_one(vendor())
        self.assertIn("業者：見本不動産", self.posts[0][1])
        self.assertEqual(db.route("re-vendor-1")["thread"], "v:domain:agent.example.jp")

    def test_candidate_buttons_then_choice_is_remembered(self):
        row = vendor(gmail_thread_id="ga", original_body=f"{URL}2")  # 前の物件のスレッドに、別の物件の紹介
        _, db = self.run_one(row)
        self.assertIn("pr:this:a:re-vendor-1", self.posts[-1][1])
        self.assertIn("pr:this:b:re-vendor-1", self.posts[-1][1])
        db.rows["re-vendor-1"]["payload"] = {
            **row["payload"], pr.ROUTE_KEY: {"status": "requested", "at": ago(0), "deal_id": "b"}}
        self.assertEqual(self.run_one(row, db)[0], "posted")
        self.assertEqual(db.route("re-vendor-1")["thread"], "b")
        self.assertEqual(db.meta["purchase_choice:ga"]["value"], "b")

    def test_several_properties_original_once_and_excerpts(self):
        body = f"はじめに\n\n1つめ {URL}1\n\n2つめ {URL}2"
        res, db = self.run_one(vendor(original_body=body, gmail_thread_id=""))
        self.assertEqual((res, db.route("re-vendor-1")["split"], db.route("re-vendor-1")["split_failed"]), ("posted", 2, 0))
        text = [b for _, b in self.posts]
        self.assertEqual(sum("はじめに" in b for b in text), 1)
        self.assertEqual(sum("vr:send" in b for b in text), 1)
        one = next(b for b in text if "この物件の分" in b and "1つめ" in b)
        self.assertNotIn("2つめ", one)

    def test_refused_parent_gives_the_seat_back(self):
        self.refuse_at = 0
        res, db = self.run_one(vendor(gmail_thread_id="ga"))
        self.assertEqual(res, "fallback")
        self.assertEqual(db.meta, {})

    def test_unknown_parent_keeps_the_seat(self):
        self.refuse_at, self.error = 0, pr.Unknown("timeout")
        res, db = self.run_one(vendor(gmail_thread_id="ga"))
        self.assertEqual((res, len(db.meta)), ("fallback", 1))  # 立ったかもしれない。突き合わせで人に知らせる

    def test_busy_waits_then_falls_back(self):
        db = DB(vendor(gmail_thread_id="ga"))
        self.pt.claim_thread(db, "a")
        got = [self.run_one(db.rows["re-vendor-1"], db)[0] for _ in range(3)]
        self.assertEqual(got, ["waiting", "waiting", "fallback"])
        self.assertEqual(self.posts, [])

    def test_stopped_half_way_is_not_continued(self):
        row = vendor(payload={pr.ROUTE_KEY: {"status": "posting"}})
        self.assertEqual(self.run_one(row)[0], "fallback")
        self.assertEqual(self.posts, [])

    def test_existing_parent_in_the_same_channel_is_reused(self):
        for ch, first in (("CBUY", "9.9"), ("COLD", "")):
            self.posts.clear()
            self.book.props.deals["a"]["summary_json"][self.pt.DEAL_ACTIVE_KEY] = {"ts": "9.9", "channel": ch, "state": "active"}
            self.run_one(vendor(gmail_thread_id="ga"))
            self.assertEqual(self.posts[0][0], first)

    def test_reminder_goes_to_its_deal(self):
        row = mail(payload={"inquiry_reminder": {"deal_id": "b"}}, original_body="", draft_text="架空の催促文")
        _, db = self.run_one(row)
        self.assertEqual(db.route("mail-0001")["thread"], "b")
        self.assertIn("架空の催促文", self.posts[-1][1])
        self.assertIn("ma:reply:mail-0001", self.posts[-1][1])

    def test_html_is_text_and_key_numbers_never_appear(self):
        body = "<html><body><p>キーボックスの番号は</p><div>4&#54;49</div></body></html>"
        self.run_one(vendor(gmail_thread_id="ga", original_body=body, draft_text="4649 で開けます"))
        text = "".join(b for _, b in self.posts)
        self.assertNotIn("4649", text)
        self.assertNotIn("<p>", text)
        self.assertNotIn("vr:send", text)  # 案を見せていない時は、そのまま送るボタンを出さない
        self.assertIn("vr:edit", text)

    def test_spelled_key_hides_subject_body_and_excerpt(self):
        row = vendor(subject="鍵はABCDです", original_body=f"{URL}1\n\n{URL}2")
        self.run_one(row)
        self.assertNotIn("ABCD", "".join(b for _, b in self.posts))
        self.assertEqual(pr.excerpt(row, self.book.props.root["a"], self.book.props), "")

    def test_mail_card_has_no_button_that_reposts_the_original(self):
        self.run_one(mail(gmail_thread_id="ga"))
        values = re.findall(r'"value": "([a-z]+:[a-z]+):', self.posts[-1][1])
        self.assertEqual(sorted(values), ["ma:done", "ma:full", "ma:reply", "pr:back"])

    def test_note_from_relay_once(self):
        db = DB()
        with mock.patch.object(pr, "load_book", return_value=self.book):
            self.assertTrue(pr.post_note(db, "a", "架空の経過", "a.md"))
            self.assertEqual(pr.post_note(db, "a", "架空の経過", "a.md"), "")
            self.assertRaises(pr.GiveUp, pr.post_note, db, "zz", "x", "b.md")
        self.assertEqual(len(self.posts), 2)


@needs_book
class IntakeTest(unittest.TestCase):
    def test_run_posts_and_returns_after_the_lock(self):
        db = DB(vendor(), vendor("re-vendor-2", payload={pr.ROUTE_KEY: {"status": "posting"}}))
        events = []

        @contextlib.contextmanager
        def lock():
            yield True
            events.append("unlock")

        with ON, mock.patch.object(pr, "load_context", return_value=ctx()), mock.patch.object(ma, "post_lock", lock), \
                mock.patch.object(pr, "load_book"), \
                mock.patch.object(pr, "waiting_rows", return_value=list(db.rows.values())), \
                mock.patch.object(pr, "handle", side_effect=lambda s, c, r, b: "posted" if r["id"].endswith("1") else "fallback"), \
                mock.patch.object(pr, "to_consult", side_effect=lambda s, r, st: events.append((r["id"], st))), \
                contextlib.redirect_stdout(io.StringIO()):
            out = pr.intake(db, dry_run=False)
        self.assertEqual((out["posted"], out["fallback"]), (1, 1))
        self.assertEqual(events[0], "unlock")
        self.assertIn(("re-vendor-2", "fallback"), events)
        self.assertIn(pr.HEARTBEAT_KEY, db.meta)


class ReconcileTest(unittest.TestCase):
    def test_where_each_mail_is(self):
        def w(row_, stamp=None, **route):
            row_["payload"].update({pr.ROUTE_KEY: route} if route else {})
            if stamp:
                row_["payload"][pr.posted_mark(row_)] = stamp
            return pr.where_is(row_, ctx())

        self.assertEqual(w(vendor(), "t1", status="posted", mark="t1"), "purchase")
        self.assertEqual(w(vendor(), "t2", status="posted", mark="t1"), "double")  # 後から #consult の係も出した
        self.assertEqual(w(mail(payload={"slack_ma_channel": "CBUY"}), "t2", status="posted", mark="t1"), "purchase")
        self.assertEqual(w(mail(payload={"mgmt_route": {"status": "posted"}}), "t1", status="posted", mark="t1"), "double")
        self.assertEqual(w(mail(payload={"mgmt_route": {"status": "posted"}}), "t1"), "mgmt")
        self.assertEqual(w(vendor(), "t1", status="fallback"), "consult")
        self.assertEqual(w(vendor(), status="excluded"), "excluded")
        self.assertEqual((w(vendor()), w(vendor(status="sent"))), ("missing", "excluded"))

    def test_text_only_when_something_is_wrong(self):
        ok = dict(received=3, purchase=1, mgmt=1, consult=1, excluded=0, missing=0, double=0, split_failed=0,
                  stuck_seats=0, worker_alive=True)
        self.assertEqual(pr.reconcile_text(ok), "")
        self.assertIn("1 漏れ 2件", pr.reconcile_text({**ok, "missing": 2}))


if __name__ == "__main__":
    unittest.main()
