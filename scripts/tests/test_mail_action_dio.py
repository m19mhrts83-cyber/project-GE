"""116「ディオに依頼」（2026-12-23・アイテム593）: 偽の Supabase・偽の Orca・偽の Slack で流れを確かめる。

実際には送らない・渡さない。文は架空のものだけ。
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_mail_action_dio as d  # noqa: E402
import jarvis_mail_action_slack_post as m  # noqa: E402

CFG = {
    "enabled": True,
    "bot": {"name": "999テスト_ボット", "nickname": "ディオ"},
    "topic": {"keywords": ["空室", "内見"], "exclude_keywords": ["メルマガ"], "exclude_subject_keywords": ["調査", "物件情報"],
              "require_sender": True, "body_chars": 50},
    "handoff": {"body_chars": 30, "stale_hours": 6, "send_timeout_sec": 5},
    "worker": {"active_hours": [8, 21]},
    "proposal": {"slack_chars": 2600, "default_account": "estate", "thread_channel": ""},
}


class _Q:
    def __init__(self, db: "FakeDB", table: str):
        self.db, self.table, self.filters, self.patch, self.up = db, table, [], None, None

    def select(self, *_a, **_k):
        return self

    def eq(self, k, v):
        self.filters.append(lambda r: r.get(k) == v)
        return self

    def in_(self, k, vs):
        assert k == "payload->dio->>status"
        self.filters.append(lambda r: ((r.get("payload") or {}).get("dio") or {}).get("status") in vs)
        return self

    def limit(self, *_a, **_k):
        return self

    def update(self, patch):
        self.patch = patch
        return self

    def upsert(self, row, **_k):
        self.up = row
        return self

    def execute(self):
        rows = self.db.tables.setdefault(self.table, [])
        if self.up is not None:
            rows.append(self.up)
            return mock.Mock(data=[self.up])
        hit = [r for r in rows if all(f(r) for f in self.filters)]
        if self.patch is not None:
            for r in hit:
                r.update(self.patch)
        return mock.Mock(data=[dict(r) for r in hit])


class FakeDB:
    def __init__(self, rows):
        self.tables = {"triage_items": rows}

    def table(self, name):
        return _Q(self, name)


def _row(**kw):
    base = {
        "id": "gha-mail-test001",
        "kind": "mail",
        "status": "pending",
        "subject": "空室の件でご相談",
        "original_body": "お世話になっております。募集の進め方についてご相談です。" * 3,
        "from_email": "tanto@example.invalid",
        "partner": "テスト管理",
        "account": "estate",
        "gmail_message_id": "m1",
        "gmail_thread_id": "t1",
        "payload": {},
    }
    base.update(kw)
    return base


def _dio(status, **kw):
    return {"dio": {"status": status, "channel": "C1", "card_ts": "10.1", "thread_ts": "9.0", **kw}}


class TopicTest(unittest.TestCase):
    def test_keyword_in_subject_or_body(self):
        self.assertTrue(d.is_vacancy_topic(_row(), CFG))
        self.assertTrue(d.is_vacancy_topic(_row(subject="ご報告", original_body="今週の内見は2件でした"), CFG))
        self.assertFalse(d.is_vacancy_topic(_row(subject="請求書の件", original_body="お支払いのご案内"), CFG))

    def test_only_head_of_body_and_mail_only(self):
        far = "あ" * 60 + "空室"
        self.assertFalse(d.is_vacancy_topic(_row(subject="ご連絡", original_body=far), CFG))
        self.assertFalse(d.is_vacancy_topic(_row(kind="chat"), CFG))

    def test_exclude_keyword_wins(self):
        self.assertFalse(d.is_vacancy_topic(_row(subject="空室対策メルマガ"), CFG))

    def test_narrowing_subject_sender_and_vendor_lane(self):
        # 買う側の物件の話・調査の報告（件名）、差出人の無い報告、業者返信（516）には出さない
        self.assertFalse(d.is_vacancy_topic(_row(subject="[架空調査] ある町 空室あり"), CFG))
        self.assertFalse(d.is_vacancy_topic(_row(subject="【回答】物件情報を送ります", original_body="内見できます"), CFG))
        self.assertFalse(d.is_vacancy_topic(_row(from_email=""), CFG))
        self.assertFalse(d.is_vacancy_topic(_row(id="re-vendor-abc123"), CFG))
        self.assertFalse(d.is_vacancy_topic(_row(payload={"re_vendor_reply": True}), CFG))
        # 本文に「調査」があるだけなら出す（件名だけを見る）
        self.assertTrue(d.is_vacancy_topic(_row(original_body="空室の件、調査しました"), CFG))
        self.assertTrue(d.is_vacancy_topic(_row(from_email=""), {**CFG, "topic": {**CFG["topic"], "require_sender": False}}))

    def test_button_hidden_when_disabled_or_already_requested(self):
        self.assertEqual(len(d.card_buttons_for(_row(), cfg=CFG)), 1)
        self.assertEqual(d.card_buttons_for(_row(), cfg={**CFG, "enabled": False}), [])
        self.assertEqual(d.card_buttons_for(_row(payload=_dio("handed")), cfg=CFG), [])
        self.assertEqual(len(d.card_buttons_for(_row(payload=_dio("dismissed")), cfg=CFG)), 1)
        with mock.patch.dict("os.environ", {"JARVIS_MAIL_ACTION_DIO": "0"}):
            self.assertEqual(d.card_buttons_for(_row(), cfg=CFG), [])

    def test_unreadable_config_disables(self):
        cfg = d.load_config(Path("/nonexistent/mail_action_dio.yaml"))
        self.assertFalse(d.enabled(cfg))

    def test_repo_config_loads(self):
        cfg = d.load_config()
        self.assertTrue(d.enabled(cfg))
        self.assertTrue(cfg["topic"]["keywords"])


class CardTest(unittest.TestCase):
    def _ids(self, payload):
        acts = [b for b in payload["blocks"] if b["type"] == "actions"][0]
        return [e.get("action_id") for e in acts["elements"]]

    def test_card_gets_button_only_for_vacancy_mail_in_app_mode(self):
        with mock.patch.object(d, "load_config", return_value=CFG):
            ids = self._ids(m.build_compact_payload(_row(), url_mode=False, rank=1, total=1))
            self.assertEqual(ids[-1], d.ACTION_ID)
            other = m.build_compact_payload(_row(subject="請求書", original_body="ご確認ください"), url_mode=False, rank=1, total=1)
            self.assertNotIn(d.ACTION_ID, self._ids(other))
            url = m.build_compact_payload(_row(), url_mode=True, rank=1, total=1)
            self.assertNotIn(d.ACTION_ID, self._ids(url))

    def test_card_survives_button_failure(self):
        with mock.patch.object(d, "card_buttons_for", side_effect=RuntimeError("x")):
            payload = m.build_compact_payload(_row(), url_mode=False, rank=1, total=1)
        self.assertNotIn(d.ACTION_ID, self._ids(payload))


class HandoffTest(unittest.TestCase):
    def test_message_has_ids_commands_and_cut_body(self):
        row = _row(payload=_dio("queued"))
        subject, body = d.handoff_message(row, row["payload"]["dio"], CFG)
        self.assertIn("gha-mail-test001", subject)
        self.assertIn("thread=t1", body)
        self.assertIn("thread_ts=9.0", body)
        self.assertIn("propose --triage-id gha-mail-test001", body)
        self.assertIn("ここで切りました", body)
        self.assertIn("送信はしない", body)

    def test_revise_message_carries_note_and_previous(self):
        row = _row(payload=_dio("revise_queued", round=1, revise_note="もっと短く", proposal={"body": "前の案です"}))
        subject, body = d.handoff_message(row, row["payload"]["dio"], CFG)
        self.assertIn("直し", subject)
        self.assertIn("もっと短く", body)
        self.assertIn("前の案です", body)

    def test_handoff_marks_handed_and_sends_once(self):
        row = _row(payload=_dio("queued"))
        db = FakeDB([row])
        with mock.patch.object(d, "send_to_bot") as send:
            self.assertEqual(d.handoff_one(db, dict(row), CFG, orca="/bin/orca", dry_run=False), "handed")
        send.assert_called_once()
        self.assertEqual(row["payload"]["dio"]["status"], "handed")
        self.assertTrue(row["payload"]["dio"]["handed_at"])
        # もう一度見ても渡さない
        self.assertEqual(d.fetch_by_status(db, ["queued", "revise_queued"]), [])

    def test_handoff_failure_returns_to_queue(self):
        row = _row(payload=_dio("revise_queued", revise_note="x"))
        db = FakeDB([row])
        with mock.patch.object(d, "send_to_bot", side_effect=RuntimeError("boom")):
            self.assertEqual(d.handoff_one(db, dict(row), CFG, orca="/bin/orca", dry_run=False), "send_failed")
        self.assertEqual(row["payload"]["dio"]["status"], "revise_queued")

    def test_send_names_sender_and_keeps_orca_error(self):
        calls = {}

        def fake_run(cmd, **_k):
            calls["cmd"] = cmd
            return mock.Mock(returncode=1, stdout="", stderr="\nerror: no_active_sender_terminal: 架空の理由\n2行目\n")

        cfg = {**CFG, "handoff": {**CFG["handoff"], "sender_handle": "test-sender"}}
        with mock.patch.object(d.subprocess, "run", side_effect=fake_run):
            with self.assertRaises(RuntimeError) as cm:
                d.send_to_bot("/bin/orca", "件名", "本文", cfg)
        i = calls["cmd"].index("--from")
        self.assertEqual(calls["cmd"][i + 1], "test-sender")
        self.assertIn("no_active_sender_terminal", str(cm.exception))
        self.assertNotIn("2行目", str(cm.exception))

    def test_failure_reason_is_recorded(self):
        row = _row(payload=_dio("queued"))
        db = FakeDB([row])
        with mock.patch.object(d, "send_to_bot", side_effect=RuntimeError("orca send 失敗 (exit 1): error: x")):
            d.handoff_one(db, dict(row), CFG, orca="/bin/orca", dry_run=False)
        self.assertIn("error: x", row["payload"]["dio"]["error"])

    def test_no_orca_or_dry_run_changes_nothing(self):
        row = _row(payload=_dio("queued"))
        db = FakeDB([row])
        with mock.patch.object(d, "send_to_bot") as send:
            self.assertEqual(d.handoff_one(db, dict(row), CFG, orca=None, dry_run=False), "no_orca")
            self.assertEqual(d.handoff_one(db, dict(row), CFG, orca="/bin/orca", dry_run=True), "dry_run")
        send.assert_not_called()
        self.assertEqual(row["payload"]["dio"]["status"], "queued")

    def test_already_sent_mail_is_not_handed(self):
        row = _row(status="sent", payload=_dio("queued"))
        db = FakeDB([row])
        with mock.patch.object(d, "send_to_bot") as send:
            self.assertEqual(d.handoff_one(db, dict(row), CFG, orca="/bin/orca", dry_run=False), "already_sent")
        send.assert_not_called()

    def test_patch_keeps_other_payload_keys(self):
        row = _row(payload={"slack_ma_ts": "1.1", **_dio("queued", round=2)})
        db = FakeDB([row])
        d.patch_dio(db, row["id"], {"status": "handed"})
        self.assertEqual(row["payload"]["slack_ma_ts"], "1.1")
        self.assertEqual(row["payload"]["dio"]["round"], 2)

    def test_stale_notified_once(self):
        old = (datetime.now(timezone.utc) - timedelta(hours=7)).isoformat()
        fresh = datetime.now(timezone.utc).isoformat()
        a = _row(id="gha-mail-old001", payload=_dio("handed", handed_at=old))
        b = _row(id="gha-mail-new001", payload=_dio("handed", handed_at=fresh))
        db = FakeDB([a, b])
        with mock.patch.object(d, "post_thread", return_value={"ok": True}) as post:
            self.assertEqual(d.notify_stale(db, CFG, dry_run=False), 1)
            self.assertEqual(d.notify_stale(db, CFG, dry_run=False), 0)
        post.assert_called_once()


class ActiveHoursTest(unittest.TestCase):
    def _at(self, h, m=0):
        return datetime(2026, 12, 23, h, m, tzinfo=d.JST)

    def test_daytime_only(self):
        self.assertFalse(d.in_active_hours(CFG, self._at(7, 59)))
        self.assertTrue(d.in_active_hours(CFG, self._at(8, 0)))
        self.assertTrue(d.in_active_hours(CFG, self._at(20, 59)))
        self.assertFalse(d.in_active_hours(CFG, self._at(21, 0)))
        self.assertFalse(d.in_active_hours(CFG, self._at(2)))

    def test_utc_time_is_read_as_jst(self):
        self.assertTrue(d.in_active_hours(CFG, datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc)))  # 9:00 JST
        self.assertFalse(d.in_active_hours(CFG, datetime(2026, 12, 23, 13, 0, tzinfo=timezone.utc)))  # 22:00 JST

    def test_bad_setting_means_not_active(self):
        self.assertFalse(d.in_active_hours({"worker": {"active_hours": "x"}}, self._at(12)))
        self.assertFalse(d.in_active_hours({}, self._at(12)))

    def _worker(self, active, force=False):
        row = _row(payload=_dio("queued"))
        db = FakeDB([row])
        args = argparse.Namespace(dry_run=False, orca="/bin/orca", force=force, once=True)
        with mock.patch.object(d, "load_config", return_value=CFG), mock.patch.object(d, "client", return_value=db), \
                mock.patch.object(d, "in_active_hours", return_value=active), mock.patch.object(d, "send_to_bot") as send:
            rc = d.run_worker(args)
        return rc, send, row

    def test_worker_does_nothing_outside_hours(self):
        rc, send, row = self._worker(False)
        self.assertEqual(rc, 0)
        send.assert_not_called()
        self.assertEqual(row["payload"]["dio"]["status"], "queued")

    def test_worker_leaves_one_log_line_outside_hours(self):
        import contextlib
        import io

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self._worker(False)
        self.assertEqual(len(buf.getvalue().strip().splitlines()), 1)
        self.assertIn("時間外", buf.getvalue())

    def test_worker_runs_in_hours_or_forced(self):
        _rc, send, row = self._worker(True)
        send.assert_called_once()
        self.assertEqual(row["payload"]["dio"]["status"], "handed")
        _rc, send, _row2 = self._worker(False, force=True)
        send.assert_called_once()

    def test_launchd_is_five_minutes_without_run_at_load(self):
        src = (Path(d.__file__).resolve().parents[1] / "launchd" / "install_mail_action_dio_launchd.sh").read_text(encoding="utf-8")
        self.assertIn("<integer>300</integer>", src)
        self.assertNotIn("RunAtLoad", src)


class FakeGmail:
    def __init__(self):
        self.deleted: list[str] = []

    def users(self):
        return self

    def drafts(self):
        return self

    def delete(self, userId, id):  # noqa: A002, N803
        self.deleted.append(id)
        return mock.Mock(execute=lambda: {})


class ProposeTest(unittest.TestCase):
    def _args(self, body="架空の返信案です。\nよろしくお願いいたします。", **kw):
        f = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
        f.write(body)
        f.close()
        return argparse.Namespace(triage_id="gha-mail-test001", body_file=Path(f.name), note=kw.get("note", ""),
                                  dry_run=kw.get("dry_run", False), thread_ts=kw.get("thread_ts", ""))

    def _run(self, row, *, slack_ok=True, args=None, cfg=None):
        db = FakeDB([row])
        gmail = FakeGmail()
        gs = mock.Mock()
        gs.open_service.return_value = (gmail, "me@example.invalid")
        gs.find_reply_target.return_value = {}
        gs.build_reply_fields.return_value = {
            "to": "担当 <tanto@example.invalid>", "subject": "Re: 空室の件でご相談",
            "thread_id": "t1", "in_reply_to": "<a@x>", "references": "<a@x>",
        }
        gs.reply_subject.side_effect = lambda s: f"Re: {s}"
        gs.create_reply_draft.return_value = {"draft_id": "d-new", "open": "https://mail.example.invalid/d"}
        posts: list[tuple[str, dict]] = []

        def fake_slack(method, body):
            posts.append((method, body))
            return {"ok": slack_ok, "ts": "20.5", "error": None if slack_ok else "channel_not_found"}

        with mock.patch.object(d, "client", return_value=db), mock.patch.object(d, "load_config", return_value=cfg or CFG), \
                mock.patch.object(d, "slack_api", side_effect=fake_slack), \
                mock.patch.dict(sys.modules, {"jarvis_cloud_gmail_send": gs, "jarvis_slack_captain": mock.Mock(face_fields=lambda *_: {})}):
            rc = d.run_propose(args or self._args())
        return rc, gs, gmail, posts

    def test_refuses_without_owner_request(self):
        with self.assertRaises(SystemExit):
            self._run(_row())

    def test_refuses_closed_request(self):
        with self.assertRaises(SystemExit):
            self._run(_row(payload=_dio("sent")))
        with self.assertRaises(SystemExit):
            self._run(_row(status="sent", payload=_dio("handed")))

    def test_propose_makes_draft_posts_in_thread_and_records(self):
        row = _row(payload=_dio("handed"))
        rc, gs, _gmail, posts = self._run(row, args=self._args(note="まず内見の数を聞く"))
        self.assertEqual(rc, 0)
        gs.open_service.assert_called_once_with("estate")
        self.assertFalse(gs.create_reply_draft.call_args.kwargs["dry_run"])
        method, body = posts[0]
        self.assertEqual((method, body["channel"], body["thread_ts"]), ("chat.postMessage", "C1", "9.0"))
        acts = [b for b in body["blocks"] if b["type"] == "actions"][0]["elements"]
        self.assertEqual([e.get("value") for e in acts[:3]],
                         ["ma:diosend:gha-mail-test001", "ma:diorevise:gha-mail-test001", "ma:dioskip:gha-mail-test001"])
        self.assertIn("confirm", acts[0])  # 送るは確認ダイアログつき
        st = row["payload"]["dio"]
        self.assertEqual((st["status"], st["round"]), ("proposed", 1))
        self.assertEqual(st["proposal"]["to"], "tanto@example.invalid")
        self.assertEqual(st["proposal"]["msg_ts"], "20.5")
        self.assertEqual(st["proposal"]["draft_id"], "d-new")

    def test_repropose_cleans_previous_draft_and_buttons(self):
        prev = {"draft_id": "d-old", "account": "estate", "msg_ts": "15.0", "body": "前の案", "to": "a@example.invalid",
                "from": "me@example.invalid", "subject": "Re: x"}
        row = _row(payload=_dio("proposed", round=1, proposal=prev))
        _rc, _gs, gmail, posts = self._run(row)
        self.assertEqual(gmail.deleted, ["d-old"])
        upd = [b for mth, b in posts if mth == "chat.update"][0]
        self.assertEqual(upd["ts"], "15.0")
        self.assertFalse([b for b in upd["blocks"] if b["type"] == "actions"])
        self.assertEqual(row["payload"]["dio"]["round"], 2)

    def test_slack_failure_removes_new_draft_and_keeps_state(self):
        row = _row(payload=_dio("handed"))
        with self.assertRaises(SystemExit):
            self._run(row, slack_ok=False)
        self.assertEqual(row["payload"]["dio"]["status"], "handed")

    def test_other_mailbox_falls_back_to_default_account_and_row_fields(self):
        row = _row(account="admin", payload=_dio("handed"))
        db_row = row
        db = FakeDB([db_row])
        gs = mock.Mock()
        gs.open_service.return_value = (FakeGmail(), "me@example.invalid")
        gs.find_reply_target.side_effect = SystemExit("0 件")
        gs.reply_subject.side_effect = lambda s: f"Re: {s}"
        gs.create_reply_draft.return_value = {"draft_id": "d1", "open": ""}
        with mock.patch.object(d, "client", return_value=db), mock.patch.object(d, "load_config", return_value=CFG), \
                mock.patch.object(d, "slack_api", return_value={"ok": True, "ts": "1.0"}), \
                mock.patch.dict(sys.modules, {"jarvis_cloud_gmail_send": gs, "jarvis_slack_captain": mock.Mock(face_fields=lambda *_: {})}):
            d.run_propose(self._args())
        gs.open_service.assert_called_once_with("estate")
        kw = gs.create_reply_draft.call_args.kwargs
        self.assertEqual((kw["to"], kw["thread_id"]), ("tanto@example.invalid", ""))

    def test_thread_ts_needs_configured_channel(self):
        with self.assertRaises(SystemExit):
            self._run(_row(payload=_dio("handed")), args=self._args(thread_ts="5.5"))

    def test_thread_ts_posts_to_configured_channel_thread(self):
        cfg = {**CFG, "proposal": {**CFG["proposal"], "thread_channel": "C9"}}
        row = _row(payload=_dio("handed"))
        _rc, _gs, _gmail, posts = self._run(row, args=self._args(thread_ts="5.5"), cfg=cfg)
        self.assertEqual((posts[0][1]["channel"], posts[0][1]["thread_ts"]), ("C9", "5.5"))
        pr = row["payload"]["dio"]["proposal"]
        self.assertEqual((pr["channel"], pr["thread_ts"], pr["external_thread"]), ("C9", "5.5", True))
        # カードの場所は変えない（送った後に元のカードも閉じるため）
        self.assertEqual(row["payload"]["dio"]["card_ts"], "10.1")

    def test_default_place_is_card_thread_even_if_channel_configured(self):
        cfg = {**CFG, "proposal": {**CFG["proposal"], "thread_channel": "C9"}}
        row = _row(payload=_dio("handed"))
        _rc, _gs, _gmail, posts = self._run(row, cfg=cfg)
        self.assertEqual((posts[0][1]["channel"], posts[0][1]["thread_ts"]), ("C1", "9.0"))
        self.assertFalse(row["payload"]["dio"]["proposal"]["external_thread"])

    def test_dry_run_writes_nothing(self):
        row = _row(payload=_dio("handed"))
        rc, gs, _gmail, posts = self._run(row, args=self._args(dry_run=True))
        self.assertEqual(rc, 0)
        gs.open_service.assert_not_called()
        gs.create_reply_draft.assert_not_called()
        self.assertEqual(posts, [])
        self.assertEqual(row["payload"]["dio"]["status"], "handed")


class NoSendTest(unittest.TestCase):
    def test_script_never_calls_send(self):
        src = Path(d.__file__).read_text(encoding="utf-8")
        for needle in ("drafts().send", "messages().send", "send_existing_draft(", "send_mail("):
            self.assertNotIn(needle, src)



class RepostTest(unittest.TestCase):
    """--id ＋ --thread-ts の出し直し: 前のカードを1行の案内に差し替える。"""

    def test_retire_old_card_updates_to_pointer(self):
        sent = {}

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"ok": true}'

        def fake_open(req, timeout=0):
            sent["url"] = req.full_url
            sent["body"] = __import__("json").loads(req.data.decode("utf-8"))
            return _Resp()

        with mock.patch.dict("os.environ", {"SLACK_BOT_TOKEN": "x-test"}), \
                mock.patch.object(m.urllib.request, "urlopen", side_effect=fake_open):
            self.assertTrue(m.retire_old_card("C1", "10.1", new_channel="C1", new_ts="20.5"))
        self.assertTrue(sent["url"].endswith("chat.update"))
        self.assertEqual((sent["body"]["channel"], sent["body"]["ts"]), ("C1", "10.1"))
        self.assertIn("p205", sent["body"]["text"])
        self.assertFalse([b for b in sent["body"]["blocks"] if b["type"] == "actions"])

    def test_retire_skips_same_message_or_missing(self):
        with mock.patch.dict("os.environ", {"SLACK_BOT_TOKEN": "x-test"}), \
                mock.patch.object(m.urllib.request, "urlopen") as op:
            self.assertFalse(m.retire_old_card("C1", "10.1", new_channel="C1", new_ts="10.1"))
            self.assertFalse(m.retire_old_card("", "", new_channel="C1", new_ts="20.5"))
        op.assert_not_called()



class UnthreadedTest(unittest.TestCase):
    """受信した箱と差出の箱が違う時は、止めずに確認の窓へ一言出す（文は架空）。"""

    def test_unthreaded_when_boxes_differ_or_no_thread(self):
        row = {"gmail_thread_id": "t1", "account": "admin", "payload": {"mailbox_account": "admin"}}
        self.assertTrue(d.is_unthreaded(row, "estate"))
        self.assertFalse(d.is_unthreaded(row, "admin"))
        self.assertFalse(d.is_unthreaded({"gmail_thread_id": "t1", "account": "estate", "payload": {}}, "Estate"))
        self.assertTrue(d.is_unthreaded({"gmail_thread_id": "", "account": "estate", "payload": {}}, "estate"))

    def test_confirm_shows_note_only_when_unthreaded(self):
        cfg = d.load_config()
        base = {"to": "tanto@example.invalid", "from": "me@example.invalid", "subject": "Re: ご相談", "body": "架空の案です。"}

        def confirm(p):
            blocks = d.proposal_blocks(tid="gha-x", who="架空", round_no=1, proposal=p, cfg=cfg)
            return [b for b in blocks if b["type"] == "actions"][0]["elements"][0]["confirm"]["text"]["text"]

        self.assertNotIn(d.UNTHREADED_NOTE, confirm(base))
        text = confirm({**base, "unthreaded": True})
        self.assertIn(d.UNTHREADED_NOTE, text)
        self.assertLessEqual(len(text), 300)


if __name__ == "__main__":
    unittest.main()
