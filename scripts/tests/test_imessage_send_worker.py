"""iMessage 送信係（2026-12-02）: 偽の Supabase と偽の送信で流れを確かめる（実際には送らない）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_imessage_send_worker as w  # noqa: E402


class _Q:
    def __init__(self, db: "FakeDB", table: str):
        self.db, self.table, self.filters, self.patch = db, table, [], None

    def select(self, *_a, **_k):
        return self

    def eq(self, k, v):
        self.filters.append(lambda r: r.get(k) == v)
        return self

    def in_(self, k, vs):
        self.filters.append(lambda r: r.get(k) in vs)
        return self

    def lt(self, k, v):
        self.filters.append(lambda r: str(r.get(k) or "") < v)
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def update(self, patch):
        self.patch = patch
        return self

    def upsert(self, row, **_k):
        self.patch = ("upsert", row)
        return self

    def execute(self):
        rows = [r for r in self.db.tables.setdefault(self.table, []) if all(f(r) for f in self.filters)]
        if isinstance(self.patch, tuple):
            self.db.tables[self.table].append(self.patch[1])
            return mock.Mock(data=[self.patch[1]])
        if self.patch is not None:
            for r in rows:
                r.update(self.patch)
        return mock.Mock(data=rows)


class FakeDB:
    def __init__(self, tables):
        self.tables = tables

    def table(self, name):
        return _Q(self, name)


BODY = "水田様\n承知しました。よろしくお願いします。"


def _db(**job_kw):
    job = {
        "id": "j1",
        "triage_id": "t1",
        "channel": "imessage",
        "to_handle": "09012345678",
        "body": BODY,
        "body_hash": w.body_hash(BODY),
        "status": "queued",
        "slack_channel": "C1",
        "slack_ts": "1.1",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    job.update(job_kw)
    return FakeDB(
        {
            "chat_send_jobs": [job],
            "triage_items": [
                {
                    "id": "t1",
                    "status": "pending",
                    "partner": "水田塾",
                    "channel": "iMessage/SMS",
                    "folder": "P123_水田塾",
                    "draft_text": BODY,
                    "payload": {"chat_draft_msg": {"channel": "C1", "ts": "2.2"}},
                }
            ],
            "comm_parties": [{"partner_folder": "123_水田塾", "chat_ids": {"phones": ["090-1234-5678"]}}],
        }
    )


class Sent:
    def __init__(self, ok=True, err=""):
        self.calls, self.ok, self.err = [], ok, err

    def __call__(self, handle, body):
        self.calls.append((handle, body))
        return self.ok, self.err


@mock.patch.dict(os.environ, {"JARVIS_IMESSAGE_SEND_TEST_TO": ""})
@mock.patch.object(w, "slack_api", return_value={"ok": True})
class ProcessJobTest(unittest.TestCase):
    def test_sends_to_party_phone_and_marks_sent(self, slack):
        db = _db()
        job = w.claim(db)
        sender = Sent()
        self.assertEqual(w.process_job(db, job, sender=sender), "sent")
        self.assertEqual(sender.calls, [("+819012345678", BODY)])
        self.assertEqual(db.tables["chat_send_jobs"][0]["status"], "sent")
        tri = db.tables["triage_items"][0]
        self.assertEqual(tri["status"], "sent")
        self.assertNotIn("chat_draft_msg", tri["payload"])
        self.assertNotIn("09012345678", tri["payload"]["sent_to"])
        methods = [c.args[0] for c in slack.call_args_list]
        self.assertIn("chat.delete", methods)  # 本文だけのメッセージを消す
        self.assertIn("chat.update", methods)  # カードを「送信しました」に
        upd = [c.args[1] for c in slack.call_args_list if c.args[0] == "chat.update"][0]
        self.assertIn("送信しました", upd["blocks"][0]["text"]["text"])

    def test_already_sent_is_cancelled_without_sending(self, slack):
        db = _db()
        db.tables["triage_items"][0]["status"] = "sent"
        sender = Sent()
        self.assertEqual(w.process_job(db, w.claim(db), sender=sender), "cancelled")
        self.assertEqual(sender.calls, [])

    def test_handle_not_in_roster_fails_without_sending(self, slack):
        db = _db(to_handle="08000000000")
        sender = Sent()
        self.assertEqual(w.process_job(db, w.claim(db), sender=sender), "failed")
        self.assertEqual(sender.calls, [])

    def test_body_changed_fails(self, slack):
        db = _db(body_hash="x")
        sender = Sent()
        self.assertEqual(w.process_job(db, w.claim(db), sender=sender), "failed")
        self.assertEqual(sender.calls, [])

    def test_expired_is_not_sent(self, slack):
        old = (datetime.now(timezone.utc) - timedelta(minutes=w.IMSEND_EXPIRE_MIN + 1)).isoformat()
        db = _db(created_at=old)
        sender = Sent()
        self.assertEqual(w.process_job(db, w.claim(db), sender=sender), "expired")
        self.assertEqual(sender.calls, [])
        self.assertEqual(db.tables["triage_items"][0]["status"], "pending")

    def test_send_error_marks_failed_and_keeps_pending(self, slack):
        db = _db()
        self.assertEqual(w.process_job(db, w.claim(db), sender=Sent(ok=False, err="no buddy")), "failed")
        self.assertEqual(db.tables["triage_items"][0]["status"], "pending")
        self.assertEqual(db.tables["chat_send_jobs"][0]["error"], "no buddy")

    def test_timeout_is_unknown_not_failed(self, slack):
        db = _db()

        def boom(_h, _b):
            raise w.SendUnknown("timeout")

        self.assertEqual(w.process_job(db, w.claim(db), sender=boom), "unknown")
        self.assertEqual(db.tables["chat_send_jobs"][0]["status"], "unknown")
        self.assertEqual(db.tables["triage_items"][0]["status"], "pending")

    def test_sender_timeout_is_unknown_and_withdraws_request(self, slack):
        with tempfile.TemporaryDirectory() as t:
            app = Path(t) / "JarvisiMessageSender.app"
            app.mkdir()
            ok_open = mock.Mock(returncode=0, stdout="", stderr="")
            with mock.patch.dict(os.environ, {"JARVIS_IMESSAGE_SENDER_APP": str(app)}), \
                    mock.patch.object(w, "SENDER_DIR", Path(t) / "q"), \
                    mock.patch.object(w.subprocess, "run", return_value=ok_open) as run, \
                    mock.patch.object(w, "_wait_file", return_value=None):
                with self.assertRaises(w.SendUnknown) as cm:
                    w.send_imessage("+819012345678", BODY)
            self.assertNotIn("9012345678", str(cm.exception))
            # 番号・本文はコマンド行に載せない（依頼dirで渡す）
            self.assertNotIn("+819012345678", " ".join(run.call_args.args[0]))
            # 諦めたら依頼dirを消す（アプリは handle が無ければ送らない）
            self.assertEqual(list((Path(t) / "q" / "requests").iterdir()), [])

    def test_sender_error_is_masked(self, slack):
        with tempfile.TemporaryDirectory() as t:
            app = Path(t) / "JarvisiMessageSender.app"
            app.mkdir()
            ok_open = mock.Mock(returncode=0, stdout="", stderr="")
            with mock.patch.dict(os.environ, {"JARVIS_IMESSAGE_SENDER_APP": str(app)}), \
                    mock.patch.object(w, "SENDER_DIR", Path(t) / "q"), \
                    mock.patch.object(w.subprocess, "run", return_value=ok_open), \
                    mock.patch.object(w, "_wait_file", return_value="error -1728 no buddy +819012345678"):
                ok, err = w.send_imessage("+819012345678", BODY)
        self.assertFalse(ok)
        self.assertNotIn("9012345678", err)

    def test_missing_app_fails_without_sending(self, slack):
        with mock.patch.dict(os.environ, {"JARVIS_IMESSAGE_SENDER_APP": "/nonexistent/X.app"}), \
                mock.patch.object(w.subprocess, "run") as run:
            ok, err = w.send_imessage("+819012345678", BODY)
        self.assertFalse(ok)
        self.assertIn("未導入", err)
        run.assert_not_called()

    def test_test_to_sends_to_self_and_keeps_pending(self, slack):
        db = _db()
        sender = Sent()
        with mock.patch.dict(os.environ, {"JARVIS_IMESSAGE_SEND_TEST_TO": "080-9999-0000"}):
            self.assertEqual(w.process_job(db, w.claim(db), sender=sender), "sent")
        self.assertEqual(sender.calls[0][0], "+818099990000")
        self.assertEqual(db.tables["triage_items"][0]["status"], "pending")
        self.assertEqual(db.tables["chat_send_jobs"][0]["status"], "cancelled")

    def test_claim_is_once(self, slack):
        db = _db()
        self.assertIsNotNone(w.claim(db))
        self.assertIsNone(w.claim(db))

    def test_stuck_sending_becomes_unknown_not_resent(self, slack):
        old = (datetime.now(timezone.utc) - timedelta(minutes=w.STUCK_MIN + 1)).isoformat()
        db = _db(status="sending", claimed_at=old)
        self.assertEqual(w.sweep_stuck(db), 1)
        self.assertEqual(db.tables["chat_send_jobs"][0]["status"], "unknown")


class HelpersTest(unittest.TestCase):
    def test_e164(self):
        self.assertEqual(w.e164("090-1234-5678"), "+819012345678")
        self.assertEqual(w.e164("+81 90 1234 5678"), "+819012345678")
        self.assertEqual(w.e164("123"), "")

    def test_test_to_accepts_imessage_email(self):
        with mock.patch.dict(os.environ, {"JARVIS_IMESSAGE_SEND_TEST_TO": " Me@Example.com "}):
            self.assertEqual(w.test_to(), "me@example.com")
        with mock.patch.dict(os.environ, {"JARVIS_IMESSAGE_SEND_TEST_TO": "not an address"}):
            self.assertEqual(w.test_to(), "")

    def test_mask(self):
        self.assertEqual(w.mask("+819012345678"), "•••••••5678")

    def test_applet_checks_deadline_and_withdrawal_before_send(self):
        src = (Path(__file__).resolve().parents[1] / "imessage_sender_app" / "JarvisiMessageSender.applescript").read_text(encoding="utf-8")
        self.assertLess(src.index("deadline passed"), src.index("send m to b"))
        self.assertLess(src.index("request withdrawn"), src.index("send m to b"))
        self.assertIn('readText(d & "handle")', src)

    def test_selftest_without_test_to_does_not_send(self):
        with mock.patch.dict(os.environ, {"JARVIS_IMESSAGE_SEND_TEST_TO": ""}), mock.patch.object(w, "send_imessage") as s:
            self.assertEqual(w.main(["--selftest"]), 2)
            s.assert_not_called()


if __name__ == "__main__":
    unittest.main()
