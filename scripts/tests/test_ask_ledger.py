"""質問の予約・照会台帳の CLI（アイテム642）。通信はしない。"""
import argparse
import contextlib
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ask_ledger as al  # noqa: E402

KEY = "zz_theme/zz_target/zz_go"


class FakeHttp:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, req, timeout=None):
        self.calls.append((req.full_url, json.loads(req.data) if req.data else None, dict(req.header_items())))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return contextlib.closing(io.BytesIO(r if isinstance(r, bytes) else json.dumps(r).encode()))


def led(*replies, token=None):
    http = FakeHttp(*replies)
    return al.Ledger("https://example.invalid", "k", token=token, opener=http), http


def cli(argv, ledger):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = al.main(argv, ledger)
    return code, out.getvalue(), err.getvalue()


class CheckTest(unittest.TestCase):
    def test_three_answers_have_different_exit_codes(self):
        for reply, code, head in (
            ({"ok": True, "action": "ask_ok", "kind": "new"}, 0, "聞いてよい"),
            ({"ok": True, "action": "wait", "kind": "asked", "ask_id": 3, "holder": "hawk"}, 10, "待つ"),
            ({"ok": True, "action": "use_previous", "kind": "answered", "ask_id": 3, "answer_summary": "了承", "answered_at": "2026-12-26T01:02:03.4+00:00"}, 11, "前の答えを使う"),
            ({"ok": False, "kind": "unknown_key", "fields": "theme"}, 10, "待つ"),
        ):
            got, out, _ = cli(["check", KEY], led(reply)[0])
            self.assertEqual(got, code)
            self.assertTrue(out.startswith(head), out)

    def test_unreadable_ledger_never_says_ok(self):
        err = urllib.error.HTTPError("u", 500, "x", {}, io.BytesIO(b""))
        for bad in (err, urllib.error.URLError("down"), TimeoutError(), b"<html>", [], {}, {"ok": True}, {"ok": True, "action": "new"},
                    {"ok": False, "kind": "not_authorized"}):
            code, out, e = cli(["check", KEY], led(bad)[0])
            self.assertEqual(code, 2, bad)
            self.assertEqual(out, "")
            self.assertIn("前例なしではない", e)

    def test_open_zero_rows_and_unreadable_are_different(self):
        self.assertEqual(cli(["open"], led([])[0])[0], 0)
        self.assertEqual(cli(["open"], led({"message": "x"})[0])[0], 2)

    def test_trial_rows_by_default(self):
        ledger, http = led({"ok": True, "action": "ask_ok"})
        cli(["check", KEY], ledger)
        self.assertIs(http.calls[0][1]["p_is_test"], True)


class DirectTest(unittest.TestCase):
    def test_name_is_not_sent(self):
        ledger, http = led({"ok": True, "kind": "taken", "ask_id": 1, "is_test": True}, token="t")
        ledger.take(("a", "b", "c"), "hawk", summary="s")
        url, body, headers = http.calls[0]
        self.assertTrue(url.endswith("/rpc/ask_direct"))
        self.assertEqual(body, {"p_op": "take", "p": {"theme": "a", "target": "b", "qtype": "c", "summary": "s", "expect_test": True}})
        self.assertEqual(headers["X-ask-token"], "t")
        self.assertNotIn("Authorization", headers)

    def test_taisa_only_operations_are_not_possible(self):
        ledger, http = led(token="t")
        with self.assertRaises(al.LedgerError):
            ledger.handover(1, "banto", "taisa", "x")
        self.assertEqual(http.calls, [])


    def test_trial_key_with_live_stops(self):
        """点検2: 試し専用の鍵で --live を付けても「聞いてよい」にならない。"""
        for reply in ({"ok": False, "kind": "mode_mismatch", "is_test": True}, {"ok": True, "action": "ask_ok", "is_test": True}, {"ok": True, "action": "ask_ok"}):
            ledger, http = led(reply, token="t")
            ledger.is_test = False
            code, out, _ = cli(["--direct", "--live", "check", KEY], ledger)
            self.assertEqual((code, out), (2, ""), reply)
            self.assertIs(http.calls[0][1]["p"]["expect_test"], False)


class LookupLogTest(unittest.TestCase):
    def test_marks_are_sent_and_words_are_refused(self):
        ok = {"ok": True, "action": "ask_ok", "kind": "new", "is_test": True, "logged": True}
        ledger, http = led(ok, token="t" * 64)
        self.assertEqual(cli(["--direct", "check", KEY, "--run-kind", "patrol", "--candidate", "p1-2"], ledger)[0], 0)
        self.assertEqual(http.calls[0][1]["p"], {"theme": "zz_theme", "target": "zz_target", "qtype": "zz_go", "run_kind": "patrol", "candidate_id": "p1-2", "expect_test": True})
        ledger, http = led(ok)
        self.assertEqual(cli(["check", KEY, "--candidate", "物件の件"], ledger)[0], 3)
        self.assertEqual(http.calls, [])
        cli(["check", KEY, "--as", "taisa", "--after-send"], ledger)
        self.assertTrue(http.calls[0][0].endswith("/rpc/ask_lookup_logged"))
        self.assertEqual((http.calls[0][1]["p_agent"], http.calls[0][1]["p_after_send"]), ("taisa", True))


class LookupListTest(unittest.TestCase):
    def test_list(self):
        ledger, http = led([{"at": "2030-01-05T03:00:00.1+00:00", "agent": "banto", "run_kind": "patrol", "candidate_id": "p1", "action": "use_previous", "after_send": False}])
        code, out, _ = cli(["lookups"], ledger)
        self.assertEqual((code, out.strip()), (0, "1/5 12:00 番頭 patrol 候補 p1 → use_previous"))
        self.assertIn("is_test=is.true", http.calls[0][0])
        self.assertEqual(cli(["--direct", "lookups"], led(token="t" * 64)[0])[0], 2)


class DupMarkTest(unittest.TestCase):
    def test_direct_sends_only_reference(self):
        ledger, http = led({"ok": True, "kind": "dup_marked", "mark_id": 1, "ask_id": 12, "is_test": True}, token="t" * 64)
        code, out, _ = cli(["--direct", "dup-mark", "12"], ledger)
        self.assertEqual(code, 0)
        self.assertIn("質問ID 12", out)
        self.assertEqual(http.calls[0][1], {"p_op": "dup_mark", "p": {"ask_id": 12, "place": "direct_chat", "expect_test": True}})

    def test_without_ask_id_needs_request_id(self):
        ledger, http = led({"ok": True, "kind": "already_marked", "mark_id": 1, "ask_id": None})
        self.assertEqual(cli(["dup-mark", "--as", "banto"], ledger)[0], 3)
        self.assertEqual(http.calls, [])
        code, out, _ = cli(["dup-mark", "--as", "banto", "--request-id", "chat-1"], ledger)
        self.assertEqual((code, "台帳にない重複" in out), (0, True))
        self.assertTrue(http.calls[0][0].endswith("/rpc/ask_dup_mark"))
        self.assertEqual(http.calls[0][1], {"p_agent": "banto", "p_place": "direct_chat", "p_request_id": "chat-1", "p_is_test": True})

    def test_not_my_question_is_refused(self):
        self.assertEqual(cli(["dup-mark", "12", "--as", "banto"], led({"ok": False, "kind": "not_sender"})[0])[0], 3)


class TaisaOnlyTest(unittest.TestCase):
    def test_others_cannot_use_taisa_mark(self):
        """点検5: --as が大佐でなければ、台帳へ送る前に断る。"""
        for who in (["--as", "hawk"], ["--as", "banto"], []):
            for argv in (["take", KEY, "--summary", "s", "--cleared-note", "別"], ["key-add", "target", "x", "X"]):
                ledger, http = led()
                self.assertEqual((cli(argv + who, ledger)[0], http.calls), (3, []), argv)

    def test_taisa_can(self):
        ledger, http = led({"ok": True, "kind": "taken", "ask_id": 1}, {"ok": True, "kind": "added"})
        self.assertEqual(cli(["take", KEY, "--summary", "s", "--cleared-note", "別", "--as", "taisa"], ledger)[0], 0)
        self.assertEqual(cli(["key-add", "target", "x", "X", "--as", "taisa"], ledger)[0], 0)
        self.assertEqual((http.calls[0][1]["p_cleared_by"], http.calls[1][1]["p_by"]), ("taisa", "taisa"))


class IntakeTest(unittest.TestCase):
    def test_register(self):
        ledger, http = led({"ok": True, "kind": "taken", "ask_id": 5, "expires_at": "2026-12-26T10:00:00+00:00"})
        r = al.intake(ledger, "miss_lemon", "slack:1", f"質問台帳 登録 鍵={KEY} 回答期限=2026-12-28 要旨=進めて よいか a=b")
        body = http.calls[0][1]
        self.assertEqual((body["p_agent"], body["p_request_id"], body["p_summary"]), ("miss_lemon", "slack:1", "進めて よいか a=b"))
        self.assertEqual(body["p_answer_due_at"], "2026-12-28T23:59:00+09:00")
        self.assertIn("まだ聞かない", al.intake_reply("miss_lemon", "slack:1", r))

    def test_closed_request_is_not_taken(self):
        """点検7: 終わった依頼の再処理に「担当を取れた」と返さない。"""
        for reply, word in (({"ok": False, "kind": "request_closed", "ask_id": 5, "status": "answered"}, "もう終わっている（質問ID 5・回答済み）"),
                            ({"ok": False, "action": "wait", "kind": "asked", "ask_id": 5, "holder": "miss_lemon"}, "待つ")):
            text = al.intake_reply("miss_lemon", "slack:1", al.intake(led(reply)[0], "miss_lemon", "slack:1", f"質問台帳 登録 鍵={KEY} 要旨=x"))
            self.assertIn(word, text)
            self.assertNotIn("取れた", text)

    def test_bad_lines_do_not_reach_the_ledger(self):
        for line in ("登録して", "質問台帳 登録", f"質問台帳 登録 鍵={KEY}", f"質問台帳 照会 鍵={KEY} 担当", "質問台帳 照会 鍵=日本語/b/c", "質問台帳 付け替え 質問ID=1",
                     f"質問台帳 照会 鍵={KEY} 要旨=x", "質問台帳 送信権 質問ID=1 種類=3回目 送り先=test_sink", f"質問台帳 照会 鍵={KEY} 鍵={KEY}", f"質問台帳 照会 鍵={KEY}\n質問台帳 照会"):
            ledger, http = led()
            code, _, err = cli(["intake", "--from", "miss_lemon", "--ref", "r", "--line", line], ledger)
            self.assertEqual((code, http.calls), (3, []), line)
            self.assertIn("書き方が違う", err)


class SendTest(unittest.TestCase):
    RIGHT = {"ok": True, "kind": "send_right", "send_id": 9, "ask_id": 1}
    OPEN = {"ok": False, "kind": "send_open", "send_id": 9, "send_kind": "first", "send_state": "sending"}

    def send(self, ledger, found=None, fail=False):
        posts = []

        def post():
            posts.append(1)
            if fail:
                raise TimeoutError()
            return "sink:1"

        return al.send_with_right(ledger, 1, "hawk", "first", "test_sink", post, lambda: found), len(posts)

    def test_right_then_post_then_result(self):
        r, n = self.send(led(self.RIGHT, {"ok": True, "kind": "recorded"})[0])
        self.assertEqual((r["posted"], n), (True, 1))

    def test_open_send_is_never_posted_again(self):
        ledger, http = led(self.OPEN, {"ok": True, "kind": "recorded"})
        r, n = self.send(ledger, found="sink:1")
        self.assertEqual((r["ok"], n, http.calls[1][1]["p_result"]), (True, 0, "sent"))
        r, n = self.send(led(self.OPEN)[0])
        self.assertEqual((r["ok"], r["kind"], n), (False, "unconfirmed", 0))

    def test_failed_post_is_unknown(self):
        ledger, http = led(self.RIGHT, {"ok": True, "kind": "recorded"})
        r, n = self.send(ledger, fail=True)
        self.assertEqual((r["kind"], n, http.calls[1][1]["p_result"]), ("unknown", 1, "unknown"))

    def test_refused_is_not_posted(self):
        r, n = self.send(led({"ok": False, "kind": "not_holder"})[0])
        self.assertEqual((r["ok"], n), (False, 0))


class SpecialistNames(unittest.TestCase):
    def test_names(self):
        for n in ("specialist_001", "specialist_006", "captain_300"):
            self.assertEqual(al.agent_arg(n), n)
        for n in ("specialist_000", "specialist_007", "specialist_0011"):
            with self.assertRaises(argparse.ArgumentTypeError):
                al.agent_arg(n)
        self.assertEqual(al.who("specialist_004"), "ワムウ")


if __name__ == "__main__":
    unittest.main()
