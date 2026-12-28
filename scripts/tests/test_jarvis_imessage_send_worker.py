"""iMessage 送信係: 偽の Supabase と偽の送信で流れを確かめる。宛先・名前はすべて架空。

実際の送信・アプリの起動（open / osascript）・ネット・手元の .env は、setUpModule でファイル全体で止める。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_imessage_send_worker as w  # noqa: E402

_GUARDS = [
    mock.patch.object(w.subprocess, "run", side_effect=AssertionError("テスト中に外部コマンドを呼んだ")),
    mock.patch.object(w.urllib.request, "urlopen", side_effect=AssertionError("テスト中にネットへ出た")),
    mock.patch.object(w, "client", side_effect=AssertionError("テスト中に本物の DB へつないだ")),
    mock.patch.object(w, "personal_value", return_value=""),
    mock.patch.dict(os.environ, {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "SLACK_"))}, clear=True),
]


def setUpModule():
    for g in _GUARDS:
        g.start()


def tearDownModule():
    for g in reversed(_GUARDS):
        g.stop()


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


BODY = "架空様\n承知しました。よろしくお願いします。"


def _db(**job_kw):
    job = {
        "id": "j1",
        "triage_id": "t1",
        "channel": "imessage",
        "to_handle": "09000001234",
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
                    "partner": "架空塾",
                    "channel": "iMessage/SMS",
                    "folder": "P123_架空塾",
                    "draft_text": BODY,
                    "payload": {"chat_draft_msg": {"channel": "C1", "ts": "2.2"}},
                }
            ],
            "comm_parties": [{"partner_folder": "123_架空塾", "chat_ids": {"phones": ["090-0000-1234"]}}],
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
        self.assertEqual(sender.calls, [("+819000001234", BODY)])
        self.assertEqual(db.tables["chat_send_jobs"][0]["status"], "sent")
        tri = db.tables["triage_items"][0]
        self.assertEqual(tri["status"], "sent")
        self.assertNotIn("chat_draft_msg", tri["payload"])
        self.assertNotIn("09000001234", tri["payload"]["sent_to"])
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
                    w.send_imessage("+819000001234", BODY)
            self.assertNotIn("9000001234", str(cm.exception))
            # 番号・本文はコマンド行に載せない（依頼dirで渡す）
            self.assertNotIn("+819000001234", " ".join(run.call_args.args[0]))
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
                    mock.patch.object(w, "_wait_file", return_value="error -1728 no buddy +819000001234"):
                ok, err = w.send_imessage("+819000001234", BODY)
        self.assertFalse(ok)
        self.assertNotIn("9000001234", err)

    def test_missing_app_fails_without_sending(self, slack):
        with mock.patch.dict(os.environ, {"JARVIS_IMESSAGE_SENDER_APP": "/nonexistent/X.app"}), \
                mock.patch.object(w.subprocess, "run") as run:
            ok, err = w.send_imessage("+819000001234", BODY)
        self.assertFalse(ok)
        self.assertIn("未導入", err)
        run.assert_not_called()

    def test_test_to_sends_to_self_and_keeps_pending(self, slack):
        db = _db()
        sender = Sent()
        with mock.patch.dict(os.environ, {"JARVIS_IMESSAGE_SEND_TEST_TO": "080-0000-9999"}):
            self.assertEqual(w.process_job(db, w.claim(db), sender=sender), "sent")
        self.assertEqual(sender.calls[0][0], "+818000009999")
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
        self.assertEqual(w.e164("090-0000-1234"), "+819000001234")
        self.assertEqual(w.e164("+81 90 0000 1234"), "+819000001234")
        self.assertEqual(w.e164("123"), "")

    def test_test_to_accepts_imessage_email(self):
        with mock.patch.dict(os.environ, {"JARVIS_IMESSAGE_SEND_TEST_TO": " Me@Example.com "}):
            self.assertEqual(w.test_to(), "me@example.com")
        with mock.patch.dict(os.environ, {"JARVIS_IMESSAGE_SEND_TEST_TO": "not an address"}):
            self.assertEqual(w.test_to(), "")

    def test_mask(self):
        self.assertEqual(w.mask("+819000001234"), "•••••••1234")

    def test_applet_checks_deadline_and_withdrawal_before_send(self):
        src = (Path(__file__).resolve().parents[1] / "imessage_sender_app" / "JarvisiMessageSender.applescript").read_text(encoding="utf-8")
        self.assertLess(src.index("deadline passed"), src.index("send m to b"))
        self.assertLess(src.index("request withdrawn"), src.index("send m to b"))
        self.assertIn('readText(d & "handle")', src)

    def test_selftest_without_test_to_does_not_send(self):
        with mock.patch.dict(os.environ, {"JARVIS_IMESSAGE_SEND_TEST_TO": ""}), mock.patch.object(w, "send_imessage") as s:
            self.assertEqual(w.main(["--selftest"]), 2)
            s.assert_not_called()

    def test_fail_wait_doubles_up_to_max(self):
        self.assertEqual([w.fail_wait_sec(n) for n in (1, 2, 3, 99)], [10, 20, 40, 300])
        self.assertEqual(w.fail_wait_sec(3, 1, 3), 3)


class SettingsTest(unittest.TestCase):
    def load(self, **env):
        with mock.patch.dict(os.environ, {f"JARVIS_IMESSAGE_{k}": v for k, v in env.items()}):
            return w.load_settings()

    def test_defaults_are_the_same_as_before(self):
        s = self.load()
        self.assertEqual(s.app, Path.home() / "Applications/JarvisiMessageSender.app")
        self.assertEqual((s.test_to, s.request_dir), ("", None))
        self.assertEqual((s.poll_sec, s.heartbeat_sec, s.send_wait_sec, s.ping_wait_sec), (4, 60, 60, 120))
        self.assertEqual((s.stuck_min, s.fail_wait_base_sec, s.fail_wait_max_sec), (5, 10, 300))

    def test_overrides(self):
        s = self.load(SENDER_APP="~/x/S.app", SEND_REQUEST_DIR="~/x/q", SEND_POLL_SEC="9", SEND_SEND_WAIT_SEC="20")
        self.assertEqual((s.app, s.request_dir), (Path.home() / "x/S.app", Path.home() / "x/q"))
        self.assertEqual((s.poll_sec, s.send_wait_sec), (9, 20))

    def test_bad_values_stop_without_showing_the_value(self):
        for env in (
            {"SEND_POLL_SEC": "0"},
            {"SEND_POLL_SEC": "bad-value"},
            {"SEND_SEND_WAIT_SEC": "9"},
            {"SEND_REQUEST_DIR": "bad-value"},
            {"SEND_TEST_TO": "bad-value"},  # 黙って実在の相手へ送らない
            {"SEND_STUCK_MIN": "1"},  # 送信待ち 60 秒より先に「不明」になる
        ):
            with self.subTest(env), self.assertRaises(w.ConfigError) as cm:
                self.load(**env)
            self.assertNotIn("bad-value", str(cm.exception))

    def test_env_wins_even_when_empty_then_private_file(self):
        with mock.patch.object(w, "personal_value", return_value="from-file"):
            self.assertEqual(w.setting("JARVIS_X"), "from-file")
            with mock.patch.dict(os.environ, {"JARVIS_X": ""}):
                self.assertEqual(w.setting("JARVIS_X"), "")

    def test_broken_private_file_is_config_error(self):
        with mock.patch.object(w, "personal_value", side_effect=ValueError("No closing quotation")):
            with self.assertRaises(w.ConfigError):
                w.setting("JARVIS_X")
            self.assertFalse(w.slack_api("chat.update", {})["ok"])  # 送った後の記録は止めない


class SendRequestTest(unittest.TestCase):
    """送信アプリへの渡し方。open は偽物で、依頼dir の中身だけを見る。"""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.app = self.root / "S.app"
        self.app.mkdir()

    def test_request_files_and_custom_dir(self):
        box = self.root / "box"
        box.mkdir(mode=0o755)
        os.chmod(box, 0o755)
        seen = {}

        def fake_open(cmd, **_k):
            self.assertEqual(cmd[:4], ["open", "-g", "-a", str(self.app)])
            d = Path(cmd[4])
            seen.update({f.name: f.read_text(encoding="utf-8") for f in d.iterdir()}, parent=d.parent)
            seen["modes"] = {oct(p.stat().st_mode & 0o777) for p in d.iterdir()} | {oct(d.stat().st_mode & 0o777)}
            (d / "result").write_text("ok", encoding="utf-8")
            return mock.Mock(returncode=0, stdout="", stderr="")

        cfg = w.Settings(app=self.app, request_dir=box, send_wait_sec=20)
        with mock.patch.object(w.subprocess, "run", side_effect=fake_open), \
                mock.patch.object(w.time, "sleep"), mock.patch.object(w.time, "time", return_value=1000.0):
            self.assertEqual(w.send_imessage("+819000001234", BODY, cfg), (True, ""))
        self.assertEqual((seen["handle"], seen["body"], seen["deadline"]), ("+819000001234", BODY, "1015"))
        self.assertEqual(seen["parent"], box)
        self.assertEqual(seen["modes"], {"0o600", "0o700"})
        self.assertEqual(list(box.iterdir()), [])  # 番号・本文を残さない
        self.assertEqual(box.stat().st_mode & 0o777, 0o755)  # 指定フォルダの権限は変えない

    def test_open_failure_is_failed(self):
        ng = mock.Mock(returncode=1, stdout="", stderr="cannot open")
        with mock.patch.object(w.subprocess, "run", return_value=ng), mock.patch.object(w, "SENDER_DIR", self.root / "q"):
            self.assertEqual(w.send_imessage("+819000001234", BODY, w.Settings(app=self.app)), (False, "cannot open"))

    def test_ping_passes_no_request(self):
        def fake_open(cmd, **_k):
            self.assertEqual(cmd, ["open", "-g", "-a", str(self.app)])
            (self.root / "q" / "ping.result").write_text("ok accounts=1", encoding="utf-8")
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch.object(w.subprocess, "run", side_effect=fake_open), \
                mock.patch.object(w, "SENDER_DIR", self.root / "q"), mock.patch.object(w.time, "sleep"):
            self.assertEqual(w.ping_sender(w.Settings(app=self.app)), (True, "ok accounts=1"))


@mock.patch.object(w, "slack_api", return_value={"ok": True})
class MainTest(unittest.TestCase):
    def run_main(self, *argv, db=None, **env):
        out = io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), \
                mock.patch.object(w, "send_imessage", return_value=(True, "")) as send:
            if db is None:
                rc = w.main(list(argv))
            else:
                with mock.patch.object(w, "client", return_value=db):
                    rc = w.main(list(argv))
        return rc, out.getvalue(), send

    def test_once_sends_one_job(self, slack):
        db = _db()
        rc, out, send = self.run_main("--once", db=db)
        self.assertEqual((rc, send.call_count), (0, 1))
        self.assertEqual(send.call_args.args[:2], ("+819000001234", BODY))
        self.assertEqual(db.tables["chat_send_jobs"][0]["status"], "sent")
        self.assertEqual(db.tables["sync_meta"][0]["key"], w.HEARTBEAT_KEY)
        self.assertNotIn("0001234", out)
        self.assertNotIn(BODY, out)

    def test_dry_run_changes_nothing(self, slack):
        db = _db()
        rc, _out, send = self.run_main("--dry-run", db=db)
        self.assertEqual(rc, 0)
        send.assert_not_called()
        self.assertEqual(db.tables["chat_send_jobs"][0]["status"], "queued")
        self.assertNotIn("sync_meta", db.tables)

    def test_disable_stops_before_db(self, slack):
        rc, out, send = self.run_main(JARVIS_IMESSAGE_SEND_WORKER_DISABLE="1")
        self.assertEqual(rc, 0)
        self.assertIn("disabled", out)
        send.assert_not_called()

    def test_bad_test_to_stops_before_claim(self, slack):
        db = _db()
        with self.assertRaises(SystemExit) as cm:
            self.run_main("--once", db=db, JARVIS_IMESSAGE_SEND_TEST_TO="not an address")
        self.assertNotIn("not an address", str(cm.exception))
        self.assertEqual(db.tables["chat_send_jobs"][0]["status"], "queued")

    def test_check_config_hides_secrets_and_handle(self, slack):
        rc, out, send = self.run_main(
            "--check-config", SLACK_BOT_TOKEN="example-secret", JARVIS_IMESSAGE_SEND_TEST_TO="080-0000-9999"
        )
        self.assertEqual(rc, 0)
        self.assertNotIn("example-secret", out)
        self.assertNotIn("9999", out)
        got = json.loads(out)
        self.assertEqual(got["SLACK_BOT_TOKEN"], "設定あり")
        self.assertEqual(got["JARVIS_SUPABASE_URL"], "未設定")
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
