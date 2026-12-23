"""KPI ボードの「担当に渡す」を拾う役（scripts/jarvis_kpi_board_handoff.py）。ネットワーク・orca は使わない。"""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_kpi_board_handoff as h  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 23, 21, 10, tzinfo=JST)


def row(i=1, **o):
    return {"id": i, "row_id": "owner_wait", "title": "判断待ちが3日を越えた", "value": "13件", "href": "/mail",
            "created_at": "2026-12-23T12:00:00+00:00", "handoff_tries": 0, **o}


class Handoff(unittest.TestCase):
    def test_message_has_only_title_value_link_time(self):
        subject, body = h.message(row(), "https://example.test/")
        self.assertEqual(subject, "KPI ボードから: 判断待ちが3日を越えた")
        self.assertEqual(body.splitlines(), [
            "【KPI ボードから担当に渡す】判断待ちが3日を越えた（13件）",
            "押した時刻: 12/23 21:00",
            "開く先:",
            "https://example.test/mail",
            "アイテムにして担当へ振ってください。",
        ])

    def test_link_stays_inside_app(self):
        for bad in ("https://evil.example/x", "//evil.example", "", None, "mail"):
            self.assertEqual(h.safe_href(bad), "/kpi/boards")
        self.assertEqual(h.safe_href("/kpi/red"), "/kpi/red")
        self.assertIn("（題なし）", h.message(row(title=None, value=None))[1])

    def test_to_is_the_coordinator_bot(self):
        self.assertEqual(h.BOT, "bot:★000特命_シャア大佐")

    def test_dry_run_sends_and_writes_nothing(self):
        sent, written, lines = [], [], []
        n = h.run([row(1), row(2)], lambda s, b: sent.append(s), lambda i, u: written.append(i), apply=False, now=NOW, out=lines.append)
        self.assertEqual((sent, written), ([], []))
        self.assertEqual(n, {"seen": 2, "sent": 0, "retry": 0, "failed": 0})
        self.assertEqual(len(lines), 2)

    def test_sent_marks_row(self):
        written = {}
        n = h.run([row(7)], lambda s, b: None, lambda i, u: written.update({i: u}), apply=True, now=NOW, out=lambda s: None)
        self.assertEqual(n["sent"], 1)
        self.assertEqual(written[7]["handoff_state"], "sent")
        self.assertEqual(written[7]["handoff_at"], "2026-12-23T12:10:00+00:00")

    def test_failure_retries_then_fails_on_third(self):
        def boom(s, b):
            raise RuntimeError("send 失敗 (exit 1)")

        written = {}
        n = h.run([row(1, handoff_tries=0), row(2, handoff_tries=2)], boom, lambda i, u: written.update({i: u}), apply=True, now=NOW, out=lambda s: None)
        self.assertEqual((written[1]["handoff_state"], written[1]["handoff_tries"]), ("pending", 1))
        self.assertEqual((written[2]["handoff_state"], written[2]["handoff_tries"]), ("failed", 3))
        self.assertIn("send 失敗", written[2]["handoff_error"])
        self.assertEqual((n["retry"], n["failed"], n["sent"]), (1, 1, 0))

    def test_one_failure_does_not_stop_the_rest(self):
        calls = []

        def flaky(s, b):
            calls.append(s)
            if len(calls) == 1:
                raise RuntimeError("x")

        written = {}
        h.run([row(1), row(2)], flaky, lambda i, u: written.update({i: u}), apply=True, now=NOW, out=lambda s: None)
        self.assertEqual((written[1]["handoff_state"], written[2]["handoff_state"]), ("pending", "sent"))


if __name__ == "__main__":
    unittest.main()
