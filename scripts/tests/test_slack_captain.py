"""室の隊長の名前とアイコンで出す共通部品（jarvis_slack_captain.py）。通信はしない。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))
import jarvis_slack_captain as cap  # noqa: E402
import jarvis_slack_webhook_post as wh  # noqa: E402

# 仮の値（本物の Webhook ではない）
HOOK = "https://hooks.slack.com/services/TEST/TEST/report"
HOOK_OPS = "https://hooks.slack.com/services/TEST/TEST/ops"
TOKEN = "xoxb-test"


class FakeResp:
    def __init__(self, body: dict | str, headers: dict | None = None, status: int = 200):
        self.body = body if isinstance(body, str) else json.dumps(body)
        self.headers = headers or {}
        self.status = status

    def read(self):
        return self.body.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSlack:
    """urlopen の代わり。呼ばれた先を記録する。post / history には例外も入れられる。"""

    def __init__(self, *, scopes="chat:write,chat:write.customize", post=None, history=None):
        self.scopes = scopes
        self.post = {"ok": True, "ts": "1.2", "channel": "C0C866FNU3C"} if post is None else post
        self.history = {"ok": True, "messages": []} if history is None else history
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, req, timeout=None):
        url = req.full_url
        body = json.loads(req.data.decode("utf-8")) if req.data else {}
        self.calls.append((url, body))
        if url.endswith("auth.test"):
            return FakeResp({"ok": True}, {"x-oauth-scopes": self.scopes})
        if url.endswith("chat.postMessage"):
            out = self.post
        elif "conversations." in url:
            out = self.history
        else:
            return FakeResp("ok")
        if isinstance(out, Exception):
            raise out
        return FakeResp(out)

    def names(self):
        return [u.rsplit("/", 1)[-1].split("?")[0] for u, _ in self.calls]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SLACK_", "JARVIS_SLACK_"))}
        env.update({"SLACK_BOT_TOKEN": TOKEN, "SLACK_WEBHOOK_AI_TEAM_REPORT": HOOK, "SLACK_WEBHOOK_AI_TEAM_OPS": HOOK_OPS})
        for p in (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(cap, "CONFIRM_WAIT_SEC", 0),
            mock.patch.object(wh, "DEDUPE_PATH", Path(self.tmp.name) / "dedupe.json"),
        ):
            p.start()
            self.addCleanup(p.stop)
        cap._scope_cache.clear()

    def slack(self, **kw) -> FakeSlack:
        fake = FakeSlack(**kw)
        p = mock.patch.object(cap.urllib.request, "urlopen", fake)  # wh と同じ urllib
        p.start()
        self.addCleanup(p.stop)
        return fake


class FaceTableTests(Base):
    def test_rooms_and_agents(self):
        want = {
            "111": "こんぶ隊長", "114": "こんぶ隊長", "100": "こんぶ隊長",
            "315 連携健全性": "ラス隊長", "318": "ラス隊長",
            "516": "ペド隊長", "S9": "ペド隊長", "S9 管理会社開拓": "ペド隊長", "511": "ペド隊長",
            "614": "ラコ隊長", "613 Zaim費目学習": "ラコ隊長",
            "211": "シャア大佐", "FRIDAY 715 家族会議週次係": "シャア大佐", "814": "シャア大佐",
            "400": "シャア大佐", "000": "シャア大佐", "hawk": "Grok・ホーク",
            "Jarvis AI Team": "シャア大佐", "朝の見張り": "シャア大佐", "": "シャア大佐", None: "シャア大佐",
        }
        for who, name in want.items():
            self.assertEqual(cap.face_for(who)["username"], name, who)

    def test_every_face_has_slack_icon(self):
        data = cap.load_faces()
        for key, face in data["captains"].items():
            self.assertTrue(face["icon_url"].startswith("https://avatars.slack-edge.com/"), key)
        self.assertEqual(sorted(data["rooms"]), [f"{n}00" for n in range(9)])
        self.assertTrue(set(data["rooms"].values()) <= set(data["captains"]))

    def test_channels_match_hub_config(self):
        text = (REPO / "config" / "slack_ai_team_hub.yaml").read_text(encoding="utf-8")
        ids = dict(re.findall(r"^  (\w+):\n    id: (C\w+)", text, re.M))
        self.assertEqual(cap.load_faces()["channels"], ids)


class RouteTests(Base):
    def test_posts_with_captain_face_to_same_channel(self):
        fake = self.slack()
        r = cap.post_as_captain(HOOK_OPS, {"text": "本文", "username": "315 連携健全性"}, "315")
        self.assertTrue(r.sent)
        body = fake.calls[-1][1]
        self.assertEqual(body["channel"], "C0C88A6CWQH")
        self.assertEqual(body["username"], "ラス隊長")
        self.assertIn("avatars.slack-edge.com", body["icon_url"])
        self.assertEqual(body["text"], "本文")

    def test_blocks_are_kept(self):
        fake = self.slack()
        cap.post_as_captain(HOOK, {"text": "t", "blocks": [{"type": "divider"}]}, "114")
        self.assertEqual(fake.calls[-1][1]["blocks"], [{"type": "divider"}])

    def test_missing_scope_does_not_post(self):
        fake = self.slack(scopes="chat:write,channels:history")
        r = cap.post_as_captain(HOOK, {"text": "t"}, "111")
        self.assertEqual((r.status, r.reason), (cap.FALLBACK, "missing_scope:chat:write.customize"))
        self.assertEqual(fake.names(), ["auth.test"])
        self.assertEqual(cap.face_fields("111"), {})

    def test_face_fields_when_scope_present(self):
        self.slack()
        self.assertEqual(cap.face_fields("313")["username"], "ラス隊長")

    def test_no_network_without_real_token_hook_or_when_disabled(self):
        fake = self.slack()
        for url in ("http://127.0.0.1/x", "https://hooks.slack.com/services/TEST/TEST/other"):
            self.assertEqual(cap.post_as_captain(url, {"text": "t"}).reason, "unknown_destination")
        os.environ["SLACK_BOT_TOKEN"] = "x"
        self.assertFalse(cap.post_as_captain(HOOK, {"text": "t"}).sent)
        os.environ["SLACK_BOT_TOKEN"] = ""
        self.assertEqual(cap.post_as_captain(HOOK, {"text": "t"}).reason, "no_bot_token")
        os.environ.update({"SLACK_BOT_TOKEN": TOKEN, "JARVIS_SLACK_CAPTAIN_DISABLE": "1"})
        self.assertEqual(cap.post_as_captain(HOOK, {"text": "t"}).reason, "disabled")
        self.assertEqual(fake.calls, [])

    def test_captain_only_token_name(self):
        self.slack()
        os.environ.pop("SLACK_BOT_TOKEN")
        os.environ["SLACK_CAPTAIN_BOT_TOKEN"] = TOKEN
        self.assertTrue(cap.post_as_captain(HOOK, {"text": "t"}, "211").sent)

    def test_definite_failures_fall_back(self):
        for post in (
            {"ok": False, "error": "missing_scope"},
            {"ok": False, "error": "not_in_channel"},
            urllib.error.HTTPError("u", 429, "x", {}, None),
            urllib.error.URLError("refused"),
        ):
            self.slack(post=post)
            self.assertEqual(cap.post_as_captain(HOOK, {"text": "t"}).status, cap.FALLBACK, post)

    def test_ambiguous_failure_is_checked_in_history(self):
        sent = "【報告】A <https://example.invalid/a?x=1&y=2|開く>"
        saved = "【報告】A <https://example.invalid/a?x=1&amp;y=2|開く>"
        self.slack(post=TimeoutError(), history={"ok": True, "messages": [{"text": saved}]})
        self.assertTrue(cap.post_as_captain(HOOK, {"text": sent}).sent)
        self.slack(post=TimeoutError(), history={"ok": True, "messages": [{"text": "他"}]})
        self.assertEqual(cap.post_as_captain(HOOK, {"text": sent}).status, cap.FALLBACK)
        self.slack(post={"ok": False, "error": "internal_error"}, history={"ok": False, "error": "x"})
        self.assertEqual(cap.post_as_captain(HOOK, {"text": sent}).status, cap.UNKNOWN)

    def test_deliver_raises_when_unknown(self):
        self.slack(post=TimeoutError(), history={"ok": False})
        with self.assertRaises(TimeoutError):
            cap.deliver(HOOK, {"text": "t"}, "618")


class SharedScriptTests(Base):
    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["x", *argv]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = wh.main()
        return rc, out.getvalue(), err.getvalue()

    def test_captain_route_does_not_touch_webhook(self):
        fake = self.slack()
        rc, out, _ = self.run_main("--channel", "report", "--agent", "614", "--text", "t", "--notification-kind", "approval")
        self.assertEqual(rc, 0)
        self.assertEqual(fake.names(), ["auth.test", "chat.postMessage"])
        self.assertEqual(fake.calls[-1][1]["username"], "ラコ隊長")
        self.assertIn("Slack webhook OK", out)

    def test_thread_and_receipt_use_captain_route(self):
        fake = self.slack()
        receipt = Path(self.tmp.name) / "receipt.json"
        rc, _, _ = self.run_main("--channel", "ops", "--text", "本番が停止", "--thread-ts", "100.200",
                                 "--receipt-file", str(receipt))
        self.assertEqual(rc, 0)
        self.assertEqual(fake.calls[-1][1]["thread_ts"], "100.200")
        self.assertEqual(json.loads(receipt.read_text()), {"status": "sent", "ts": "1.2", "channel": "C0C866FNU3C"})

    def test_thread_is_preserved_in_webhook_fallback_and_dedupe_is_per_thread(self):
        fake = self.slack(scopes="chat:write")
        receipt = Path(self.tmp.name) / "receipt.json"
        for ts in ("100.200", "100.300", "100.200"):
            self.run_main("--channel", "ops", "--text", "本番が停止", "--thread-ts", ts,
                          "--receipt-file", str(receipt))
        hooks = [body for url, body in fake.calls if url == HOOK_OPS]
        self.assertEqual([body["thread_ts"] for body in hooks], ["100.200", "100.300"])
        self.assertEqual(json.loads(receipt.read_text())["status"], "sent")

    def test_before_permission_uses_webhook_as_today(self):
        fake = self.slack(scopes="chat:write")
        rc, _, err = self.run_main("--channel", "report", "--agent", "614", "--text", "t", "--notification-kind", "approval")
        self.assertEqual(rc, 0)
        self.assertEqual(fake.calls[-1][0], HOOK)
        self.assertEqual(sorted(fake.calls[-1][1]), ["text", "username"])
        self.assertEqual(err, "")

    def test_failure_falls_back_to_webhook(self):
        fake = self.slack(post={"ok": False, "error": "not_in_channel"})
        rc, _, err = self.run_main("--channel", "ops", "--text", "t")
        self.assertEqual(rc, 0)
        self.assertEqual(fake.calls[-1][0], HOOK_OPS)
        self.assertIn("not_in_channel", err)

    def test_unknown_is_not_resent(self):
        fake = self.slack(post=TimeoutError(), history={"ok": False})
        rc, _, _ = self.run_main("--channel", "report", "--text", "t", "--notification-kind", "approval")
        self.assertEqual(rc, wh.EXIT_UNKNOWN)
        self.assertNotIn(HOOK, [u for u, _ in fake.calls])

    def test_missing_dedicated_webhook_goes_to_report_channel(self):
        fake = self.slack()
        self.run_main("--channel", "consult", "--agent", "312", "--text", "t")
        body = fake.calls[-1][1]
        self.assertEqual(body["channel"], "C0C866FNU3C")
        self.assertTrue(body["text"].startswith("【#consult】"))

    def test_dry_run_never_posts(self):
        for scopes in ("chat:write", "chat:write.customize"):
            cap._scope_cache.clear()
            fake = self.slack(scopes=scopes)
            rc, out, _ = self.run_main("--channel", "ops", "--agent", "315", "--text", "本文", "--dry-run")
            self.assertEqual(rc, 0)
            self.assertEqual(fake.names(), ["auth.test"])
            self.assertIn("ラス隊長", out)
            self.assertNotIn("hooks.slack.com", out)


class CallerTests(unittest.TestCase):
    def test_every_caller_names_the_agent(self):
        """共通送信を呼ぶ所は社員番号（--agent）を渡す。渡さないと 000 の名前になる。"""
        missing = []
        paths = [*SCRIPTS.glob("*.py"), *SCRIPTS.glob("*.sh"), *(REPO / "launchd").glob("*.sh"),
                 REPO / "line_unofficial_poc" / "watch_relogin_guard.py"]
        for path in paths:
            # 名簿の係は古いままの worktree の共通送信を呼ぶことがあるので付けない（無指定＝000）
            if path.name in ("jarvis_slack_webhook_post.py", "kamiooya_roster_sync_runner.sh"):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if "jarvis_slack_webhook_post" not in text:
                continue
            lines = text.splitlines()
            for i, line in enumerate(lines):
                if ('"--channel"' in line and "add_argument" not in line) or re.search(r"--channel (ops|hub|report|consult)\b.*\\$", line):
                    if "--agent" not in "\n".join(lines[max(0, i - 3): i + 14]):
                        missing.append(f"{path.name}:{i + 1}")
        self.assertEqual(missing, [])


class SenderIdentityTests(Base):
    def test_jarvis_app_posts(self):
        for m in (
            {"bot_id": "B0C88GCUESE"},  # Webhook
            {"bot_id": "B0C83CKLHV3", "username": "ラス隊長", "subtype": "bot_message"},
            {"user": "U0C7TA8TA5D", "bot_id": "B0C83CKLHV3"},
            {"app_id": "A0C8CC0B78C", "username": "Grok・ホーク"},
        ):
            self.assertTrue(cap.is_jarvis_app(m), m)
        for m in (
            {"user": "U0CMQMUALDP", "bot_id": "B0CMNKN1M3L"},
            {"user": "U0C7X79N4P7", "bot_id": "B0C88GCUESE"},
            {"user": "U0C7X79N4P7", "app_id": "A0C8CC0B78C"},
            {},
        ):
            self.assertFalse(cap.is_jarvis_app(m), m)


if __name__ == "__main__":
    unittest.main()
