"""KPI ボードの「担当に渡す」を拾う役（scripts/jarvis_kpi_board_handoff.py）。ネットワークは使わない。"""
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
    def test_link_stays_inside_app(self):
        for bad in ("https://evil.example/x", "//evil.example", "", None, "mail"):
            self.assertEqual(h.safe_href(bad), "/kpi")
        self.assertEqual(h.safe_href("/kpi/red"), "/kpi/red")

    def test_no_way_to_send_remains(self):
        # 誤って launchd に載せても送れないよう、orca を呼ぶ道そのものを置かない
        src = Path(h.__file__).read_text(encoding="utf-8")
        for word in ("subprocess", "--apply", "shutil", '"send"'):
            self.assertNotIn(word, src)
        for name in ("orca_sender", "find_orca", "run", "BOT"):
            self.assertFalse(hasattr(h, name), name)
        with self.assertRaises(SystemExit):
            h.main(["--apply"])

    def test_check_exit_codes(self):
        self.assertEqual([h.check_exit(n) for n in (0, 1, 5)], [1, 0, 0])

    def test_list_rows_has_only_the_agreed_fields_and_safe_link(self):
        out = h.list_rows([row(3, href="https://evil.example/x", handoff_tries=2, handoff_error="x", idem_key="k")])
        self.assertEqual(list(out[0]), ["id", "row_id", "title", "value", "href", "created_at"])
        self.assertEqual((out[0]["id"], out[0]["row_id"], out[0]["title"], out[0]["value"]), (3, "owner_wait", "判断待ちが3日を越えた", "13件"))
        self.assertEqual(out[0]["href"], "/kpi")
        self.assertEqual(h.list_rows([row(4)])[0]["href"], "/mail")
        self.assertEqual(h.list_rows([]), [])

    def test_mark_sent(self):
        upd = h.plan_mark({"handoff_tries": 0}, sent=True, error=None, now=NOW)
        self.assertEqual(upd, {"handoff_state": "sent", "handoff_at": "2026-12-23T12:10:00+00:00", "handoff_tries": 1, "handoff_error": None})

    def test_mark_failed_keeps_a_short_one_line_reason(self):
        upd = h.plan_mark({"handoff_tries": 2}, sent=False, error="アイテムを\n作れなかった " + "x" * 400, now=NOW)
        self.assertEqual((upd["handoff_state"], upd["handoff_tries"], upd["handoff_at"]), ("failed", 3, "2026-12-23T12:10:00+00:00"))
        self.assertTrue(upd["handoff_error"].startswith("アイテムを 作れなかった x"))
        self.assertEqual(len(upd["handoff_error"]), h.ERROR_MAX)
        self.assertEqual(h.plan_mark({}, sent=False, error="  ", now=NOW)["handoff_error"], "理由なし")

    def test_only_handoff_rows_not_yet_sent_can_be_marked(self):
        self.assertIsNone(h.can_mark({"action": "handoff", "handoff_state": "pending"}))
        self.assertIsNone(h.can_mark({"action": "handoff", "handoff_state": "failed"}))
        for bad in (None, {"action": "done", "handoff_state": None}, {"action": "handoff", "handoff_state": "sent"},
                    {"action": "handoff", "handoff_state": "cancelled"}, {"action": "undo", "handoff_state": None}):
            self.assertIsNotNone(h.can_mark(bad))

    def test_mark_needs_exactly_one_result_and_a_reason_for_failed(self):
        for argv in (["mark", "--id", "1"], ["mark", "--id", "1", "--sent", "--failed"], ["mark", "--id", "1", "--failed"],
                     ["mark", "--id", "1", "--sent", "--error", "x"], ["mark", "--sent"], []):
            with self.assertRaises(SystemExit, msg=argv):
                h.main(argv)

    # --- 締めの分 C1: 渡した先・アイテムの番号を行へ書き戻す ---

    def test_result_is_written_only_when_given(self):
        self.assertEqual(h.plan_result(item=None, to=None), {})
        self.assertEqual(h.plan_result(item=612, to="  ラス\n隊長 "), {"handoff_to": "ラス 隊長", "handoff_item": 612})
        self.assertEqual(h.plan_result(item=None, to="x" * 100), {"handoff_to": "x" * h.TO_MAX})

    def test_result_flags_belong_to_sent_only(self):
        for argv in (["mark", "--id", "1", "--failed", "--error", "x", "--item", "3"], ["mark", "--id", "1", "--failed", "--error", "x", "--to", "大佐"],
                     ["mark", "--id", "1", "--sent", "--item", "0"], ["mark", "--id", "1", "--sent", "--item", "abc"]):
            with self.assertRaises(SystemExit, msg=argv):
                h.main(argv)

    def _run_mark(self, argv, *, no_column=False):
        writes = []

        class Q:
            def __init__(self, kind=None, values=None):
                self.kind, self.values = kind, values

            def select(self, *_a, **_k):
                return Q("select")

            def update(self, values):
                return Q("update", values)

            def eq(self, *_a):
                return self

            in_ = limit = eq

            def execute(self):
                if self.kind == "select":
                    return type("R", (), {"data": [{"id": 1, "action": "handoff", "handoff_state": "pending", "handoff_tries": 0}]})()
                writes.append(self.values)
                if no_column and "handoff_item" in self.values:
                    raise RuntimeError("{'code': 'PGRST204', 'message': \"Could not find the 'handoff_item' column\"}")
                return type("R", (), {"data": [{"id": 1}]})()

        sb = type("SB", (), {"table": lambda self, _t: Q()})()
        old = h._client
        h._client = lambda: sb
        try:
            code = h.main(argv)
        finally:
            h._client = old
        return code, writes

    def test_mark_sent_writes_who_and_item(self):
        code, writes = self._run_mark(["mark", "--id", "1", "--sent", "--item", "612", "--to", "ラス隊長"])
        self.assertEqual(code, 0)
        self.assertEqual(len(writes), 1)
        self.assertEqual((writes[0]["handoff_state"], writes[0]["handoff_to"], writes[0]["handoff_item"]), ("sent", "ラス隊長", 612))

    def test_mark_sent_without_result_does_not_touch_result_columns(self):
        code, writes = self._run_mark(["mark", "--id", "1", "--sent"])
        self.assertEqual(code, 0)
        self.assertNotIn("handoff_item", writes[0])
        self.assertNotIn("handoff_to", writes[0])

    def test_sent_is_still_saved_when_result_columns_are_missing(self):
        # SQL を当てる前の表: 渡せた事（sent）だけは残す。結果の列は書かない
        code, writes = self._run_mark(["mark", "--id", "1", "--sent", "--item", "612", "--to", "ラス隊長"], no_column=True)
        self.assertEqual(code, 0)
        self.assertEqual(len(writes), 2)
        self.assertEqual(writes[1]["handoff_state"], "sent")
        self.assertNotIn("handoff_item", writes[1])

    def test_other_write_errors_are_not_swallowed(self):
        self.assertFalse(h.missing_result_column(RuntimeError("connection reset")))
        self.assertFalse(h.missing_result_column(RuntimeError("42703 column op_id does not exist")))
        self.assertTrue(h.missing_result_column(RuntimeError("42703 column handoff_to does not exist")))


if __name__ == "__main__":
    unittest.main()
