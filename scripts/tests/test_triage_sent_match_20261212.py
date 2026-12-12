"""triage pending と Gmail 送信済みの突き合わせ（Gmail・Supabase は呼ばない・2026-12-12）。"""
import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_triage_sent_match as m  # noqa: E402

J = m.JST


def sent(i, thread, at, to, subject):
    return {"id": i, "thread_id": thread, "at": datetime(*at, tzinfo=J), "to": set(to), "subject": subject}


ROW = {"id": "r1", "subject": "RE: 件名A", "received_at": "2026/12/07 10:05", "from_email": "a@x.example", "gmail_thread_id": None}


class Match(unittest.TestCase):
    def test_norm_subject(self):
        self.assertEqual(m.norm_subject("Re: RE：  件名 A"), m.norm_subject("件名A"))

    def test_thread_match(self):
        row = {**ROW, "gmail_thread_id": "T1"}
        r, hit, why = m.match_row(row, [sent("s1", "T1", (2026, 12, 8, 21, 38), ["a@x.example"], "x")])
        self.assertEqual((r, why, hit["id"]), ("matched", "thread", "s1"))

    def test_thread_forward_or_third_party_not_closed(self):
        row = {**ROW, "gmail_thread_id": "T1"}
        # 第三者への共有・転送
        self.assertEqual(m.match_row(row, [sent("s1", "T1", (2026, 12, 8, 21, 38), ["z@y.example"], "Re: 件名A")])[0], "ambiguous")
        # 受信元宛でも件名が転送
        self.assertEqual(m.match_row(row, [sent("s2", "T1", (2026, 12, 8, 21, 38), ["a@x.example"], "Fwd: 件名A")])[0], "none")
        self.assertEqual(m.match_row(row, [sent("s3", "T1", (2026, 12, 8, 21, 38), ["a@x.example"], "転送：件名A")])[0], "none")

    def test_sent_just_before_received_not_counted(self):
        row = {**ROW, "gmail_thread_id": "T1"}
        self.assertEqual(m.match_row(row, [sent("s1", "T1", (2026, 12, 7, 10, 4), ["a@x.example"], "x")])[0], "none")

    def test_thread_sent_before_received_not_counted(self):
        row = {**ROW, "gmail_thread_id": "T1"}
        self.assertEqual(m.match_row(row, [sent("s1", "T1", (2026, 12, 7, 9, 0), [], "x")])[0], "none")

    def test_subject_to_match(self):
        r, hit, why = m.match_row(ROW, [sent("s1", "T9", (2026, 12, 8, 21, 38), ["a@x.example"], "Re: 件名A")])
        self.assertEqual((r, why), ("matched", "subject_to"))

    def test_subject_same_but_other_recipient_is_ambiguous(self):
        r, _, _ = m.match_row(ROW, [sent("s1", "T9", (2026, 12, 8, 21, 38), ["other@x.example"], "件名A")])
        self.assertEqual(r, "ambiguous")

    def test_two_threads_is_ambiguous(self):
        s = [sent("s1", "T1", (2026, 12, 8, 1, 0), ["a@x.example"], "件名A"), sent("s2", "T2", (2026, 12, 9, 1, 0), ["a@x.example"], "件名A")]
        self.assertEqual(m.match_row(ROW, s)[0], "ambiguous")

    def test_no_from_or_subject_no_change(self):
        self.assertEqual(m.match_row({**ROW, "from_email": ""}, [sent("s1", "T9", (2026, 12, 8, 1, 0), [], "件名A")])[0], "none")
        self.assertEqual(m.match_row({**ROW, "subject": ""}, [])[0], "none")


class FakeSB:
    def __init__(self):
        self.calls = []

    def table(self, _):
        return self

    def update(self, body):
        self.calls.append(("update", body))
        return self

    def eq(self, k, v):
        self.calls.append(("eq", k, v))
        return self

    def execute(self):
        return type("R", (), {"data": [{"id": "r1"}]})()


class Run(unittest.TestCase):
    S = [sent("s1", "T9", (2026, 12, 8, 21, 38), ["a@x.example"], "件名A")]

    def test_dry_run_writes_nothing(self):
        sb = FakeSB()
        st = m.run([{**ROW, "payload": {"k": 1}}], self.S, sb=sb, push=False)
        self.assertEqual((st["matched"], st["closed"], sb.calls), (1, 0, []))

    def test_push_closes_only_pending_and_keeps_payload(self):
        sb = FakeSB()
        st = m.run([{**ROW, "payload": {"k": 1}}], self.S, sb=sb, push=True)
        self.assertEqual(st["closed"], 1)
        body = sb.calls[0][1]
        self.assertEqual(body["status"], "sent")
        self.assertEqual(body["payload"]["k"], 1)
        self.assertIn(("eq", "status", "pending"), sb.calls)


if __name__ == "__main__":
    unittest.main()
