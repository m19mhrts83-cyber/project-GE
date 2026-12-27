"""python3 -m unittest scripts/tests/test_kurashift_grok_mail_dedupe_668.py
同じ [Grok調査] が admin と estate の両方の箱に届く二重と、[Grok部長] の日報を取込の入口で外すこと（アイテム668）。
main() を --apply で通す。DB・Gmail は偽物で、文面はすべて架空。
"""
import base64
import contextlib
import io
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jarvis_kurashift_property_mail_match as mm  # noqa: E402

SURVEY = "[Grok調査] 架空市 架空町1丁目"
BODY = "戸建 架空の調査結果です。予算 500万円以下"


def _msg(gid, subject, message_id, body=BODY, unread=False):
    headers = [{"name": "Subject", "value": subject},
               {"name": "From", "value": "架空 <someone@example.invalid>"},
               {"name": "Date", "value": "Mon, 21 Dec 2026 10:00:00 +0900"}]
    if message_id:
        headers.append({"name": "Message-ID", "value": message_id})
    return {"id": gid, "labelIds": ["INBOX"] + (["UNREAD"] if unread else []),
            "payload": {"mimeType": "text/plain", "headers": headers,
                        "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()}}}


class _Exec:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return self.data


class _Svc:
    def __init__(self, msgs):
        self.msgs = {m["id"]: m for m in msgs}

    def users(self):
        return self

    messages = users

    def list(self, q="", **_k):
        only_survey = "Grok調査" in q
        return _Exec({"messages": [
            {"id": k} for k, m in self.msgs.items()
            if not only_survey or "[Grok調査]" in m["payload"]["headers"][0]["value"]]})

    def get(self, userId, id, format):  # noqa: A002,N803
        return _Exec(self.msgs[id])


class _Sb:
    """select は rows を返し、insert を覚える。update は呼ばれたら失敗させる（既存の行を変えないこと）。"""

    def __init__(self, rows):
        self.rows, self.inserted, self.mode = rows, [], "select"

    def table(self, _name):
        self.mode = "select"
        return self

    def select(self, *_a):
        return self

    in_ = order = eq = limit = select

    def range(self, start, _end):
        self.start = start
        return self

    def insert(self, row):
        self.mode = "insert"
        self.inserted.append(row)
        return self

    def update(self, _row):
        raise AssertionError("既存の行を更新した")

    def execute(self):
        class R:
            pass

        r = R()
        if self.mode == "insert":
            r.data = [{"id": f"new{len(self.inserted)}"}]
        else:
            r.data = self.rows if getattr(self, "start", 0) == 0 else []
        return r


class GrokMailDedupe(unittest.TestCase):
    def _run(self, admin, estate, rows=(), deals=(), estate_fails=False):
        sb = _Sb(list(rows))
        self.read = []
        self.absorbed = []

        def service(token):
            if token == "token_estate.json":
                if estate_fails:
                    raise RuntimeError("架空の接続失敗")
                return _Svc(estate)
            return _Svc(admin)

        err = io.StringIO()
        with patch.object(sys, "argv", ["x", "--apply"]), \
                patch.object(mm, "sb_client", lambda: sb), \
                patch.object(mm, "load_criteria_blob", lambda _s: "戸建"), \
                patch.object(mm, "gmail_service", service), \
                patch.object(mm, "_partner_filters", lambda: (set(), set())), \
                patch.object(mm, "_partner_name_by_email", dict), \
                patch.object(mm, "stamp_row_gmail_read_on_import", lambda c: c), \
                patch.object(mm, "mark_gmail_message_read",
                             lambda s, g, **_k: self.read.append((s, g)) or {"ok": True}), \
                patch.object(mm, "record_duplicate_gmail",
                             lambda _s, d, g, *_a, **_k: self.absorbed.append((d, g))), \
                patch.object(mm, "_mark_stage", lambda *_a: None), \
                patch.object(mm, "pass_deals_with_uketsuke_shuryo", lambda _s: {}), \
                patch("jarvis_kurashift_re_deal_dedupe_merge.fetch_all_deals", return_value=list(deals)), \
                patch("jarvis_kurashift_re_cleanup.run_cleanup", lambda *_a, **_k: {}), \
                patch("jarvis_kurashift_obsidian_pick_sync.sync_obsidian_picks", lambda *_a, **_k: {}), \
                patch("jarvis_kurashift_deal_events.insert_deal_event", lambda *_a, **_k: None), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            self.assertEqual(mm.main(), 0)
        self.log = err.getvalue()
        return [(r["source"], r["summary_json"]["gmail_id"]) for r in sb.inserted]

    def test_same_survey_in_both_boxes_makes_one_row(self):
        got = self._run([_msg("a1", SURVEY, "<m1@x>", unread=True)], [_msg("e1", SURVEY, "<m1@x>")])
        self.assertEqual(got, [("mail_grok", "e1")])
        self.assertIn("写しを除外=1件", self.log)
        self.assertIn(("mail_admin", "a1"), self.read)

    def test_survey_only_in_admin_is_imported(self):
        self.assertEqual(self._run([_msg("a1", SURVEY, "<m1@x>")], []), [("mail_admin", "a1")])
        self.assertIn("写しを除外=0件", self.log)

    def test_survey_only_in_estate_is_imported(self):
        self.assertEqual(self._run([], [_msg("e1", SURVEY, "<m1@x>")]), [("mail_grok", "e1")])

    def test_admin_copy_is_kept_when_grok_side_was_absorbed_by_old_row(self):
        # mail_grok 側は過去の行の重複として吸収済みで、自分の行が無い → admin 側を落とすと調査が消える
        rows = [{"source": "mail_grok", "summary_json": {"gmail_id": "old", "duplicate_gmail_ids": ["e1"]}}]
        got = self._run([_msg("a1", SURVEY, "<m1@x>")], [_msg("e1", SURVEY, "<m1@x>")], rows=rows)
        self.assertEqual(got, [("mail_admin", "a1")])

    def test_grok_row_imported_earlier_without_message_id(self):
        # 昼の grok-only が先に入れた行（この直しより前＝message_id なし）
        rows = [{"source": "mail_grok", "summary_json": {"gmail_id": "e1"}}]
        got = self._run([_msg("a1", SURVEY, "<m1@x>")], [_msg("e1", SURVEY, "<m1@x>")], rows=rows)
        self.assertEqual(got, [])

    def test_grok_row_with_message_id_works_when_estate_is_down(self):
        rows = [{"source": "mail_grok", "summary_json": {"gmail_id": "e1", "message_id": "<m1@x>"}}]
        self.assertEqual(self._run([_msg("a1", SURVEY, "<m1@x>")], [], rows=rows, estate_fails=True), [])

    def test_same_subject_but_different_mail_is_not_a_copy(self):
        got = self._run([_msg("a1", SURVEY, "<m2@x>", body="戸建 価格 900万円")],
                        [_msg("e1", SURVEY, "<m1@x>")])
        self.assertEqual(sorted(got), [("mail_admin", "a1"), ("mail_grok", "e1")])

    def test_no_message_id_is_not_a_copy(self):
        got = self._run([_msg("a1", SURVEY, "", body="戸建 価格 900万円")], [_msg("e1", SURVEY, "")])
        self.assertEqual(len(got), 2)

    def test_daily_report_makes_no_row_and_is_still_marked_read(self):
        admin = [_msg("r1", "[Grok部長] 日報 2026-01-01", "<r1@x>", unread=True),
                 _msg("r2", "[Grok部長] 夕方 2026-01-01", "<r2@x>"),
                 _msg("a1", SURVEY, "<m1@x>")]
        self.assertEqual(self._run(admin, []), [("mail_admin", "a1")])
        self.assertIn("# mail_admin: [Grok部長] の日報を除外=2件", self.log)
        self.assertEqual(self.read, [("mail_admin", "r1")])


if __name__ == "__main__":
    unittest.main()
