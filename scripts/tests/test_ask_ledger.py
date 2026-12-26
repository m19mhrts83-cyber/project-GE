"""質問の予約・照会台帳の CLI（アイテム642）。通信はしない。"""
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
        ledger, http = led({"ok": True, "kind": "taken", "ask_id": 1}, token="t")
        ledger.take(("a", "b", "c"), "hawk", summary="s")
        url, body, headers = http.calls[0]
        self.assertTrue(url.endswith("/rpc/ask_direct"))
        self.assertEqual(body, {"p_op": "take", "p": {"theme": "a", "target": "b", "qtype": "c", "summary": "s"}})
        self.assertEqual(headers["X-ask-token"], "t")
        self.assertNotIn("Authorization", headers)

    def test_taisa_only_operations_are_not_possible(self):
        ledger, http = led(token="t")
        with self.assertRaises(al.LedgerError):
            ledger.handover(1, "banto", "taisa", "x")
        self.assertEqual(http.calls, [])


class IntakeTest(unittest.TestCase):
    def test_register(self):
        ledger, http = led({"ok": True, "kind": "taken", "ask_id": 5, "expires_at": "2026-12-26T10:00:00+00:00"})
        r = al.intake(ledger, "miss_lemon", "slack:1", f"質問台帳 登録 鍵={KEY} 回答期限=2026-12-28 要旨=進めて よいか a=b")
        body = http.calls[0][1]
        self.assertEqual((body["p_agent"], body["p_request_id"], body["p_summary"]), ("miss_lemon", "slack:1", "進めて よいか a=b"))
        self.assertEqual(body["p_answer_due_at"], "2026-12-28T23:59:00+09:00")
        self.assertIn("まだ聞かない", al.intake_reply("miss_lemon", "slack:1", r))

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


if __name__ == "__main__":
    unittest.main()
