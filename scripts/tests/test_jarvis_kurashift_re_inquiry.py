"""python3 -m unittest scripts/tests/test_jarvis_kurashift_re_inquiry.py
第一問い合わせの設定の読み方・--check・文面の組み立て・送信前に止まること（アイテム570）。
ネット・DB・本物の token は使わず、メールも送らない。文面・アドレス・値はすべて架空。
"""
import ast
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jarvis_kurashift_re_inquiry as inq  # noqa: E402
import jarvis_kurashift_re_inquiry_channel as channel  # noqa: E402
import jarvis_personal_config as personal  # noqa: E402

SB = {"JARVIS_SUPABASE_URL": "https://db.example.invalid", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy-key-value"}
TOKEN = {"refresh_token": "dummy-refresh", "client_id": "dummy-id", "client_secret": "dummy-secret"}
AGENT = "tantou@agent.example.invalid"
HANDOFF = "handoff@example.invalid"
TEMPLATE = {
    "from_account": "estate",
    "subject_template": "資料のお願い（{title_short}）",
    "body_template": "お世話になっております。\n資料をお願いします。\n\n{signature}\n",
    "body_append_bairitsu": f"{inq.BAIRITSU_MARKER}課税明細もお願いします。",
    "signature_template": "{company_name}\n{representative_name}\n",
    "title_short_max": 10,
}
CLEAR = (*SB, inq.TOKEN_DIR_ENV, "PERSONAL_NAME", "COMPANY_NAME", "REPRESENTATIVE_NAME", "PERSONAL_EMAIL",
         "COMPANY_EMAIL", "INQUIRY_GROK_HANDOFF_TO", "JARVIS_ENV_FILE", "JARVIS_INQUIRY_SEND_STOP")


def deal(**summary):
    return {"id": "d1", "title": "架空の戸建", "status": "info", "summary_json": summary}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for p in (
            patch.dict(os.environ, {}),
            # 本物の .env.jarvis_private・token・業者一覧を読まない
            patch.object(personal, "personal_value", lambda key: os.environ.get(key, "")),
            patch.object(inq, "MANUAL", self.tmp / "manual"),
            patch.object(inq, "load_template", lambda: dict(TEMPLATE)),
            patch.object(channel, "_vendor_cache", {}),
        ):
            p.start()
            self.addCleanup(p.stop)
        for name in CLEAR:
            os.environ.pop(name, None)

    def put_token(self, name, data=TOKEN, folder="manual"):
        path = self.tmp / folder / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["x", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = inq.main()
        self.out, self.err = out.getvalue(), err.getvalue()
        return code


class Settings(Base):
    def test_supabase_missing_names_only_the_missing_one(self):
        os.environ["JARVIS_SUPABASE_URL"] = SB["JARVIS_SUPABASE_URL"]
        with self.assertRaises(SystemExit) as cm:
            inq.sb_client()
        self.assertIn("JARVIS_SUPABASE_SERVICE_ROLE_KEY", str(cm.exception))
        self.assertNotIn("JARVIS_SUPABASE_URL", str(cm.exception))
        self.assertNotIn(SB["JARVIS_SUPABASE_URL"], str(cm.exception))

    def test_token_dir_default_and_override(self):
        self.assertEqual(inq.token_dir(), self.tmp / "manual")
        os.environ[inq.TOKEN_DIR_ENV] = str(self.tmp / "other")
        self.assertEqual(inq.token_dir(), self.tmp / "other")
        os.environ[inq.TOKEN_DIR_ENV] = "~/tokens"
        self.assertEqual(inq.token_dir(), Path.home() / "tokens")

    def test_token_dir_survives_broken_env_file(self):
        with patch.object(personal, "personal_value", side_effect=ValueError("No closing quotation")):
            self.assertEqual(inq.token_dir(), self.tmp / "manual")

    def test_missing_token_message_has_name_but_not_path(self):
        for account, name in (("estate", "token_estate.json"), ("admin", "token_livingsupport.json")):
            with self.subTest(account), self.assertRaises(FileNotFoundError) as cm:
                inq.gmail_for_account(account)
            self.assertIn(name, str(cm.exception))
            self.assertIn(inq.TOKEN_DIR_ENV, str(cm.exception))
            self.assertNotIn(str(self.tmp), str(cm.exception))

    def test_no_browser_library(self):
        """画面なしで動く前提（先頭の説明）を守る。"""
        names = set()
        for node in ast.walk(ast.parse(Path(inq.__file__).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add((node.module or "").split(".")[0])
        self.assertFalse(names & {"selenium", "playwright", "webbrowser"})


class Check(Base):
    def run_check(self):
        with patch.object(inq, "sb_client", side_effect=AssertionError("DB へつないだ")), \
                patch.object(inq, "build", side_effect=AssertionError("Gmail へつないだ")):
            return self.main("--check")

    def test_all_missing(self):
        self.assertEqual(self.run_check(), 1)
        for word in ("NG Supabase", "NG token: token_estate.json", "NG token: token_livingsupport.json",
                     "-- 署名", "-- 調査を頼む先"):
            self.assertIn(word, self.out)

    def test_ok_and_values_are_not_printed(self):
        os.environ.update(SB, PERSONAL_NAME="架空 太郎", INQUIRY_GROK_HANDOFF_TO=HANDOFF)
        self.put_token("token_estate.json")
        self.put_token("token_livingsupport.json")
        self.assertEqual(self.run_check(), 0)
        self.assertNotIn("--", self.out)
        for value in (*SB.values(), *TOKEN.values(), "架空 太郎", HANDOFF):
            self.assertNotIn(value, self.out + self.err)

    def test_broken_or_incomplete_token(self):
        os.environ.update(SB)
        self.put_token("token_livingsupport.json")
        self.put_token("token_estate.json", {**TOKEN, "refresh_token": ""})
        self.assertEqual(self.run_check(), 1)
        self.assertIn("refresh_token が無い", self.out)
        (self.tmp / "manual" / "token_estate.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.run_check(), 1)
        self.assertIn("を読めない", self.out)


class Preview(Base):
    def test_agent_mail(self):
        os.environ["PERSONAL_NAME"] = "架空 太郎"
        prev = inq.build_preview({**deal(contact_email=AGENT), "title": "架空の町の長い名前の戸建"})
        self.assertEqual((prev["inquiry_channel"], prev["to"]), ("agent_email", AGENT))
        self.assertEqual(prev["subject"], "資料のお願い（架空の町の長い名前…）")
        self.assertTrue(prev["body"].endswith("架空 太郎"))
        self.assertNotIn(inq.BAIRITSU_MARKER, prev["body"])

    def test_signature_falls_back_to_company(self):
        os.environ.update(COMPANY_NAME="架空商事", REPRESENTATIVE_NAME="架空 花子")
        self.assertTrue(inq.build_preview(deal(contact_email=AGENT))["body"].endswith("架空商事\n架空 花子"))

    def test_bairitsu_is_added_once_before_signature(self):
        os.environ["PERSONAL_NAME"] = "架空 太郎"
        body = inq.build_preview(deal(contact_email=AGENT, grok={"land_method": "倍率"}))["body"]
        self.assertLess(body.index(inq.BAIRITSU_MARKER), body.index("架空 太郎"))
        self.assertEqual(inq.append_bairitsu_block(body, TEMPLATE), body)

    def test_listing_only_goes_to_handoff_setting(self):
        os.environ["INQUIRY_GROK_HANDOFF_TO"] = HANDOFF
        url = "https://listing.example.invalid/1"
        prev = inq.build_preview({**deal(listing_url=url), "source": "mail_grok"})
        self.assertEqual((prev["inquiry_channel"], prev["to"], prev["listing_url"]), ("grok_handoff", HANDOFF, url))


class Main(Base):
    """入口。Gmail・案件の更新は「触ったら失敗」の偽物。"""

    def run_main(self, *argv, summary=None):
        boom = AssertionError("書き込み・送信をした")
        row = deal(**(summary or {"contact_email": AGENT}))
        with patch.object(inq, "sb_client", object), patch.object(inq, "get_deal", lambda *_: row), \
                patch.object(inq, "list_messages", lambda *_: []), \
                patch.object(inq, "sibling_block", lambda *_: None), \
                patch.object(inq, "update_inquiry", side_effect=boom), \
                patch.object(inq, "insert_message", side_effect=boom), \
                patch.object(inq, "_run_inquiry_311_gate", side_effect=boom), \
                patch.object(inq, "gmail_for_account", side_effect=boom):
            return self.main(*argv)

    def result(self):
        return json.loads(self.out.split("KURASHIFT_RESULT:")[1])

    def test_send_needs_confirm(self):
        self.assertEqual(self.run_main("--send-deal-id", "d1"), 1)
        self.assertIn("--i-confirm-send", self.err)

    def test_dry_run_wins_over_confirm(self):
        for argv in (("--dry-run",), ("--dry-run", "--i-confirm-send")):
            with self.subTest(argv):
                self.assertEqual(self.run_main("--send-deal-id", "d1", *argv), 0)
                self.assertEqual((self.result()["to"], self.result()["dry_run"]), (AGENT, True))

    def test_send_stop_setting(self):
        os.environ["JARVIS_INQUIRY_SEND_STOP"] = "1"
        self.assertEqual(self.run_main("--send-deal-id", "d1", "--i-confirm-send"), 1)
        self.assertEqual(self.result()["error"], "send_stopped")

    def test_poll_without_any_token_stops(self):
        with patch.object(inq, "poll_replies", side_effect=AssertionError("取込を始めた")):
            self.assertEqual(self.run_main("--poll-replies"), 2)
        self.assertIn("--check", self.err)

    def test_poll_with_one_token_continues(self):
        self.put_token("token_livingsupport.json")
        with patch.object(inq, "poll_replies", return_value={"ok": True}) as poll:
            self.assertEqual(self.run_main("--poll-replies", "--deal-id", "d1", "--dry-run"), 0)
        self.assertEqual(poll.call_args.kwargs, {"deal_id": "d1", "dry_run": True})

    def test_no_mode_shows_help(self):
        self.assertEqual(self.run_main(), 2)


if __name__ == "__main__":
    unittest.main()
