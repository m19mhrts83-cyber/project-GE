"""116 管理会社・仲介の受信 → 会社ごとのスレッド（アイテム738）。偽の DB・Slack・Gmail だけ。文・会社は架空。"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_mail_action_dio as d  # noqa: E402
import jarvis_mail_action_mgmt as g  # noqa: E402
import jarvis_mail_action_slack_post as m  # noqa: E402

NOW = datetime.now(timezone.utc)
VENDORS = [
    {"id": "v1", "name": "架空管理A", "contact_email": "info@kanri-a.example"},
    {"id": "v2", "name": "架空仲介B", "contact_email": "kakuu.b@free.example"},
    {"id": "v3", "name": "架空管理C", "contact_email": "c1@shared-c.example"},
    {"id": "v4", "name": "架空管理D", "contact_email": "d1@shared-c.example"},
]
BODY = "架空の本文です。鍵の番号は 4649、電話は 00-0000-0000 です。\n"


def ago(hours: float) -> str:
    return (NOW - timedelta(hours=hours)).isoformat()


def row(**kw):
    base = {
        "id": "t-1", "kind": "mail", "status": "pending", "subject": "架空の件名", "original_body": BODY,
        "from_email": "架空の担当 <tanto@kanri-a.example>", "partner": "架空の担当", "account": "estate",
        "gmail_message_id": "m1", "gmail_thread_id": "g1", "folder": "", "received_at": "2026/12/29 09:00",
        "created_at": ago(1), "payload": {},
    }
    base.update(kw)
    base["payload"] = {"original_body_complete": True, **base["payload"]}
    return base


def ctx(**kw):
    by_address, by_domain = g.index_vendors(VENDORS, g.SHARED_DOMAINS | {"free.example"})
    return g.Context(**{"channel": "CMGMT", "cfg": dict(g.DEFAULTS), "by_address": by_address, "by_domain": by_domain,
                        "heartbeat": NOW, **kw})


class DB:
    """triage_items の payload と sync_meta だけを持つ偽の DB。"""

    def __init__(self, rows, meta=None):
        self.rows = {r["id"]: r for r in rows}
        self.meta = dict(meta or {})
        self.fail_table = ""

    def table(self, name):
        if name == self.fail_table:
            raise RuntimeError("down")
        return Q(self, name)


class Q:
    def __init__(self, db, name):
        self.db, self.name, self.where, self.patch, self.up, self.span = db, name, [], None, None, None

    def __getattr__(self, _name):  # select・order・limit・gte・is_ などは絞らずに通す
        return lambda *a, **k: self

    def eq(self, k, v):
        self.where.append(lambda r: r.get(k) == v)
        return self

    def in_(self, path, vs):
        keys = path.replace("->>", "->").split("->")

        def ok(r):
            for k in keys:
                r = (r or {}).get(k)
            return r in vs

        self.where.append(ok)
        return self

    def range(self, a, b):
        self.span = (a, b + 1)
        return self

    def update(self, patch):
        self.patch = patch
        return self

    def upsert(self, row, **_k):
        self.db.meta[row["key"]] = row["value"]
        return self

    def execute(self):
        if self.name == "sync_meta":
            rows = [{"key": k, "value": v} for k, v in self.db.meta.items()]
        elif self.name == g.VENDOR_TABLE:
            rows = VENDORS
        else:
            rows = list(self.db.rows.values())
        hit = [r for r in rows if all(f(r) for f in self.where)]
        if self.patch is not None:
            for r in hit:
                r.update(self.patch)
        return mock.Mock(data=[dict(r) for r in (hit[slice(*self.span)] if self.span else hit)])


class RouteTest(unittest.TestCase):
    def dest(self, r, c=None, alive=True):
        return g.destination(r, c or ctx(), worker_alive=alive, now=NOW)

    def test_ledger_address_or_company_domain(self):
        self.assertEqual(self.dest(row()), "mgmt")
        self.assertEqual(g.match_company(row(), ctx()), ("vendor:v1", "架空管理A"))

    def test_free_mail_is_exact_address_only(self):
        self.assertIn("gmail.com", g.SHARED_DOMAINS)
        self.assertEqual(self.dest(row(from_email="kakuu.b@free.example")), "mgmt")
        self.assertEqual(self.dest(row(from_email="someone.else@free.example")), "consult")

    def test_words_do_not_decide(self):
        self.assertEqual(self.dest(row(from_email="x@other.example", subject="空室と内見の件")), "consult")

    def test_two_companies_on_one_domain_share_one_thread(self):
        self.assertEqual(g.match_company(row(from_email="new@shared-c.example"), ctx())[0], "domain:shared-c.example")
        self.assertEqual(g.match_company(row(from_email="c1@shared-c.example"), ctx())[0], "vendor:v3")

    def test_human_choice_wins(self):
        self.assertEqual(self.dest(row(), ctx(senders={"tanto@kanri-a.example": "consult"})), "consult")
        self.assertEqual(self.dest(row(from_email="x@other.example"), ctx(senders={"x@other.example": "mgmt"})), "mgmt")

    def test_known_gmail_thread(self):
        c = ctx(threads={"companies": {"vendor:v1": {"gmail_threads": ["g9"]}}})
        self.assertEqual(self.dest(row(from_email="x@other.example", gmail_thread_id="g9"), c), "mgmt")

    def test_unsafe_cases_go_to_consult(self):
        self.assertEqual(self.dest(row(), alive=False), "consult")
        self.assertEqual(self.dest(row(created_at=ago(30))), "consult")
        self.assertEqual(self.dest(row(payload={"original_body_complete": False})), "consult")
        self.assertEqual(self.dest(row(kind="chat")), "consult")
        self.assertEqual(self.dest(row(payload={"re_vendor_reply": True})), "consult")
        for status in ("fallback", "consult", "returned"):
            self.assertEqual(self.dest(row(payload={"mgmt_route": {"status": status}})), "consult")
        self.assertEqual(g.destination(row(), None, worker_alive=True), "consult")

    def test_requested_moves_even_unmatched_until_stale(self):
        def r(h):
            return row(from_email="x@other.example", payload={"mgmt_route": {"status": "requested", "at": ago(h)}})

        self.assertEqual(self.dest(r(1)), "mgmt")
        self.assertEqual(self.dest(r(30)), "consult")

    def test_empty_env_is_old_behaviour(self):
        with mock.patch.dict("os.environ", {g.CHANNEL_ENV: ""}):
            db = DB([row()])
            self.assertIsNone(m.mgmt_router(db))
            self.assertEqual(g.move_buttons(row()), [])
            self.assertEqual(d.mgmt_intake(db, {}, dry_run=False), {"posted": 0, "failed": 0, "consult": 0})
            self.assertEqual(d.close_sent_elsewhere(db, {}, dry_run=False), 0)
            self.assertEqual(db.meta, {})

    def test_unreadable_ledger_falls_back_to_consult(self):
        db = DB([row()])
        db.fail_table = g.VENDOR_TABLE
        with mock.patch.dict("os.environ", {g.CHANNEL_ENV: "CMGMT"}), contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(m.mgmt_router(db))

    def test_poster_leaves_mgmt_rows_only_while_worker_lives(self):
        with mock.patch.dict("os.environ", {g.CHANNEL_ENV: "CMGMT"}):
            self.assertEqual(m.mgmt_router(DB([], {g.HEARTBEAT_KEY: ago(1)}))(row()), "mgmt")
            self.assertEqual(m.mgmt_router(DB([], {g.HEARTBEAT_KEY: ago(20)}))(row()), "consult")
            self.assertEqual(m.mgmt_router(DB([]))(row()), "consult")


class MaskTest(unittest.TestCase):
    def test_accounts_and_cards_are_marked(self):
        for text in ("普通 1234567", "口座番号：1234567", "普通預金　１２３４５６７", "口座番号\n1234567", "当座（1234567）"):
            out = g.mask_account_numbers(text)
            self.assertIn("【伏せ：口座番号】", out, text)
            self.assertNotRegex(out, r"\d{6}")
        self.assertNotRegex(g.mask_account_numbers("記号 12345 番号 1234567"), r"\d{5}")
        self.assertEqual(g.mask_account_numbers("4111 1111 1111 1111"), "【伏せ：カード番号】")

    def test_everything_else_stays(self):
        text = BODY + "携帯 000-0000-0000 / 00000000000、管理番号 1234567、普通に 3 件、家賃 65,000円、2026/12/29"
        self.assertEqual(g.mask_account_numbers(text), text)


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.posts = []
        self.fail_at = None

        def post(payload, *, dry_run, thread_ts=None):
            if self.fail_at is not None and len(self.posts) == self.fail_at:
                return 1, "", ""
            self.posts.append((thread_ts, payload))
            return 0, "", f"1700000000.{len(self.posts):06d}"

        self.api = mock.Mock(return_value={"ok": True})
        self.sub = mock.Mock(return_value=mock.Mock(returncode=0, stdout="架空の件名"))
        for p in (
            mock.patch.dict("os.environ", {g.CHANNEL_ENV: "CMGMT", "JARVIS_MAIL_ACTION_SLACK_DISABLE": ""}),
            mock.patch.object(m, "post_bot_message", post),
            mock.patch.object(m, "mark_posted"),
            mock.patch.object(m, "mark_gmail_read_after_slack"),
            mock.patch.object(m, "_consult_channel", return_value="CCONSULT"),
            mock.patch.object(m, "post_lock", lambda: contextlib.nullcontext(True)),
            mock.patch.object(m, "load_reply_wait_from_supabase", return_value=([], {})),
            mock.patch.object(m, "load_pending_from_supabase",
                              lambda *, limit, route, extra_rows: (extra_rows[:limit], {})),
            mock.patch.object(d, "slack_api", self.api),
            mock.patch.object(d.subprocess, "run", self.sub),
            mock.patch.object(d.time, "sleep"),
        ):
            p.start()
            self.addCleanup(p.stop)

    def run_intake(self, db):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            counts = d.mgmt_intake(db, {}, dry_run=False)
        for secret in ("架空", "example", "4649"):
            self.assertNotIn(secret, out.getvalue())
        return counts

    def test_posts_whole_original_then_queues(self):
        body = "".join(f"架空の行{i:05d}\n" for i in range(900)) + BODY
        db = DB([row(original_body=body)])
        self.assertEqual(self.run_intake(db)["posted"], 1)
        (parent_ts, parent), *parts = self.posts
        self.assertIsNone(parent_ts)
        self.assertIn("架空管理A", json.dumps(parent, ensure_ascii=False))
        self.assertTrue(all(ts == "1700000000.000001" and p["_channel"] == "CMGMT" for ts, p in parts))
        shown = "".join(b["text"]["text"] for i, (_, p) in enumerate(parts[:-1]) for b in p["blocks"][1 if i == 0 else 0:])
        self.assertEqual(shown, body)
        ids = [e["action_id"] for e in parts[-1][1]["blocks"][-1]["elements"]]
        self.assertIn(g.BACK_ACTION_ID, ids)
        self.assertNotIn(m.MA_ACTION_IDS["skip"], ids)
        pl = db.rows["t-1"]["payload"]
        self.assertEqual(pl["mgmt_route"]["status"], "posted")
        self.assertEqual((pl["dio"]["status"], pl["dio"]["mgmt"], pl["dio"]["thread_ts"]), ("queued", True, "1700000000.000001"))
        self.assertEqual(pl["dio"]["card_ts"], pl["slack_ma_ts"])
        note = self.api.call_args[0][1]
        self.assertEqual(note["channel"], "CCONSULT")
        self.assertNotIn("架空", note["text"])

    def test_same_company_reuses_thread(self):
        db = DB([row(), row(id="t-2", from_email="other@kanri-a.example", gmail_thread_id="g2")])
        self.assertEqual(self.run_intake(db)["posted"], 2)
        self.assertEqual(sum(ts is None for ts, _ in self.posts), 1)

    def test_failure_resumes_then_falls_back_to_consult(self):
        db = DB([row()])
        self.fail_at = 2  # 親・原文は出て、ボタンで失敗
        self.assertEqual(self.run_intake(db)["failed"], 1)
        self.assertEqual(db.rows["t-1"]["payload"]["mgmt_route"]["status"], "posting")
        self.assertNotIn("dio", db.rows["t-1"]["payload"])
        self.run_intake(db)
        self.run_intake(db)
        self.assertEqual(len(self.posts), 2)  # 出た分は出し直さない
        self.assertEqual(self.run_intake(db)["consult"], 1)
        self.assertEqual(db.rows["t-1"]["payload"]["mgmt_route"]["status"], "fallback")
        self.assertEqual(self.sub.call_args[0][0][-2:], ["--id", "t-1"])

    def test_returned_goes_to_consult_once(self):
        db = DB([row(payload={"mgmt_route": {"status": "returned"}, "slack_ma_posted_at": "x"})])
        self.assertEqual(self.run_intake(db)["consult"], 1)
        self.assertNotIn("slack_ma_posted_at", db.rows["t-1"]["payload"])
        self.assertEqual(self.run_intake(db)["consult"], 0)


class SentGuardTest(unittest.TestCase):
    REQUEST = {"dio": {"status": "proposed", "mgmt": True, "channel": "CMGMT", "card_ts": "2.0", "requested_at": ago(2),
                       "proposal": {"to": "tanto@kanri-a.example", "msg_ts": "3.0", "channel": "CMGMT", "body": "架空の案"}}}

    def service(self, *, to="tanto@kanri-a.example", subject="Re: 架空の件名", thread="gX", at=None):
        at = at or datetime(2026, 12, 29, 3, tzinfo=timezone.utc)
        svc = mock.MagicMock()
        msgs = svc.users.return_value.messages.return_value
        msgs.list.return_value.execute.return_value = {"messages": [{"id": "s1"}]}
        msgs.get.return_value.execute.return_value = {
            "id": "s1", "threadId": thread, "internalDate": str(int(at.timestamp() * 1000)),
            "payload": {"headers": [{"name": "To", "value": to}, {"name": "Subject", "value": subject}]}}
        return svc

    def find(self, **kw):
        svc = self.service(**kw)
        return d.find_sent_reply(row(), self.REQUEST["dio"], lambda _a: svc)

    def test_match_rules(self):
        self.assertEqual(self.find()["message_id"], "s1")
        self.assertTrue(self.find(subject="別の件名", thread="g1"))
        self.assertIsNone(self.find(subject="別の件名"))
        self.assertIsNone(self.find(subject="Fwd: 架空の件名"))
        self.assertIsNone(self.find(to="x@other.example"))
        self.assertIsNone(self.find(at=datetime(2026, 12, 28, tzinfo=timezone.utc)))

    def test_closes_row_and_removes_send_button(self):
        db = DB([row(payload=json.loads(json.dumps(self.REQUEST)))])
        api = mock.Mock(return_value={"ok": True})
        svc = self.service()
        with mock.patch.dict("os.environ", {g.CHANNEL_ENV: "CMGMT"}), mock.patch.object(d, "slack_api", api), \
                mock.patch("jarvis_mail_twin.close_pending_twins"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(d.close_sent_elsewhere(db, d.load_config(), dry_run=False, service_for=lambda _a: svc), 1)
        self.assertEqual(db.rows["t-1"]["status"], "sent")
        self.assertEqual(db.rows["t-1"]["payload"]["dio"]["status"], "sent")
        self.assertEqual([c[0][1]["ts"] for c in api.call_args_list], ["3.0", "2.0"])
        self.assertTrue(all("diosend" not in json.dumps(c[0][1]) for c in api.call_args_list))

    def test_unreadable_mailbox_changes_nothing(self):
        db = DB([row(payload=json.loads(json.dumps(self.REQUEST)))])
        with mock.patch.dict("os.environ", {g.CHANNEL_ENV: "CMGMT"}), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(d.close_sent_elsewhere(db, {}, dry_run=False, service_for=mock.Mock(side_effect=OSError)), 0)
        self.assertEqual(db.rows["t-1"]["status"], "pending")


if __name__ == "__main__":
    unittest.main()
