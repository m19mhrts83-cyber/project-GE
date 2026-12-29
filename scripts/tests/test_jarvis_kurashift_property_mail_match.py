"""python3 -m unittest scripts/tests/test_jarvis_kurashift_property_mail_match.py
物件紹介メール取込の設定の読み方・--check・振り分けの判定・dry-run が書かないこと（アイテム570）。
ネット・DB・本物の token は使わない。文面・アドレス・値はすべて架空。
"""
import base64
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
import jarvis_kurashift_property_mail_match as mm  # noqa: E402

SB = {"JARVIS_SUPABASE_URL": "https://db.example.invalid", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy-key-value"}
TOKEN = {"refresh_token": "dummy-refresh", "client_id": "dummy-id", "client_secret": "dummy-secret"}
CONTACTS = "partners:\n  - name: 架空管理\n    emails: [tantou@partner.example.invalid]\n    email_domains: [partner.example.invalid]\n"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.env = {}
        for p in (
            patch.dict(os.environ, {}),
            # .env.jarvis_private を読まない
            patch.object(mm, "personal_value", lambda key: self.env.get(key, "")),
            patch.object(mm, "MANUAL", self.tmp / "manual"),
            patch.object(mm, "CONTACT_YAML", self.tmp / "home.yaml"),
            patch.object(mm, "CONTACT_CI", self.tmp / "snapshot.yaml"),
        ):
            p.start()
            self.addCleanup(p.stop)
        for name in SB:
            os.environ.pop(name, None)

    def put_token(self, name, data=TOKEN, folder="manual"):
        path = self.tmp / folder / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["x", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mm.main()
        self.out, self.err = out.getvalue(), err.getvalue()
        return code


class Settings(Base):
    def test_supabase_missing_names_only_the_missing_one(self):
        os.environ["JARVIS_SUPABASE_URL"] = SB["JARVIS_SUPABASE_URL"]
        with self.assertRaises(SystemExit) as cm:
            mm.sb_client()
        self.assertIn("JARVIS_SUPABASE_SERVICE_ROLE_KEY", str(cm.exception))
        self.assertNotIn("JARVIS_SUPABASE_URL", str(cm.exception))
        self.assertNotIn(SB["JARVIS_SUPABASE_URL"], str(cm.exception))

    def test_token_dir_default_and_override(self):
        self.assertEqual(mm.token_dir(), self.tmp / "manual")
        self.env["KURASHIFT_MAIL_TOKEN_DIR"] = str(self.tmp / "other")
        self.assertEqual(mm.token_dir(), self.tmp / "other")

    def test_missing_token_message_names_file_and_setting(self):
        with self.assertRaises(FileNotFoundError) as cm:
            mm.gmail_service("token_estate.json")
        self.assertIn("token_estate.json", str(cm.exception))
        self.assertIn("KURASHIFT_MAIL_TOKEN_DIR", str(cm.exception))

    def test_contact_yaml_order(self):
        self.assertEqual(mm.contact_yaml(), mm.CONTACT_CI)
        mm.CONTACT_YAML.write_text(CONTACTS, encoding="utf-8")
        self.assertEqual(mm.contact_yaml(), mm.CONTACT_YAML)
        own = self.tmp / "own.yaml"
        self.env["CONTACT_LIST_PATH"] = str(own)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(mm.contact_yaml(), mm.CONTACT_YAML)  # 指定先が無い時は既定へ
        self.assertIn("CONTACT_LIST_PATH", err.getvalue())
        own.write_text(CONTACTS, encoding="utf-8")
        self.assertEqual(mm.contact_yaml(), own)

    def test_partner_meta_from_contact_list(self):
        mm.CONTACT_YAML.write_text(CONTACTS, encoding="utf-8")
        emails, domains = mm._partner_filters()
        names = mm._partner_name_by_email()
        hit = mm._partner_meta({"from": "別の担当 <other@partner.example.invalid>"}, emails, domains, names)
        self.assertEqual(hit, {"is_partner": True, "partner_name": "架空管理"})
        miss = mm._partner_meta({"from": "a@vendor.example.invalid"}, emails, domains, names)
        self.assertEqual(miss, {"is_partner": False})


class Check(Base):
    def run_check(self, *argv):
        with patch.object(mm, "sb_client", side_effect=AssertionError("DB へつないだ")), \
                patch.object(mm, "gmail_service", side_effect=AssertionError("Gmail へつないだ")):
            return self.main("--check", *argv)

    def test_all_missing(self):
        self.assertEqual(self.run_check(), 1)
        for word in ("NG Supabase", "NG token: token_livingsupport.json", "NG token: token_estate.json", "-- 連絡先一覧"):
            self.assertIn(word, self.out)

    def test_ok_and_values_are_not_printed(self):
        os.environ.update(SB)
        self.put_token("token_livingsupport.json")
        self.put_token("token_estate.json")
        self.assertEqual(self.run_check(), 0)  # 連絡先一覧は任意
        for value in (*SB.values(), *TOKEN.values()):
            self.assertNotIn(value, self.out + self.err)

    def test_grok_only_needs_estate_only(self):
        os.environ.update(SB)
        self.put_token("token_estate.json")
        self.assertEqual(self.run_check("--grok-only"), 0)
        self.assertEqual(self.run_check(), 1)

    def test_broken_or_incomplete_token(self):
        os.environ.update(SB)
        self.put_token("token_estate.json", {**TOKEN, "refresh_token": ""})
        self.assertEqual(self.run_check("--grok-only"), 1)
        self.assertIn("refresh_token が無い", self.out)
        (self.tmp / "manual" / "token_estate.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.run_check("--grok-only"), 1)
        self.assertIn("を読めない", self.out)


class Judgment(unittest.TestCase):
    def test_score_text(self):
        score, hits = mm.score_text("岡崎 戸建 土地値 利回り 12% 1200万円", "岡崎")
        self.assertEqual(score, 2.0 + 3.0 + 2.0 + 1.5 + 1.5 + 0.5)
        self.assertEqual(hits, ["岡崎", "戸建", "土地値", "利回り", "価格帯1200"])

    def test_out_of_scope_reasons(self):
        for subject, text, score, want in (
            ("※受付終了※ 架空の戸建", "戸建", 9.0, "uketsuke_shuryo"),
            ("[Grok部長] 日報", "戸建", 9.0, "subject_noise"),
            ("架空セミナーのご案内", "お話しします", 9.0, "non_property_notice"),
            ("架空の物件", "ワンルームです", 9.0, "mansion_unit"),
            ("架空の物件", "都内の一棟です", 9.0, "tokyo_focus"),
        ):
            with self.subTest(want):
                self.assertEqual(mm.clearly_out_of_scope(subject, text, score), (True, want))
        self.assertEqual(mm.clearly_out_of_scope("架空の物件", "岡崎 戸建", 5.0), (False, ""))

    def test_interest_form_skips_excluded_ids(self):
        excluded = next(iter(mm.EXCLUDED_INTEREST_FORM_IDS))
        text = f"https://form.os7.biz/f/{excluded}/ と https://form.os7.biz/f/abc12345/"
        self.assertEqual(mm.extract_interest_form(text)["interest_form_id"], "abc12345")
        self.assertEqual(mm.extract_interest_form(f"https://form.os7.biz/f/{excluded}/"), {})

    def test_intro_mail_sender(self):
        # 差出人の目印はドメインに関係なく、これまでどおり @ の前だけで足りる
        sender = "事務局 <kami.ooyasan-club@example.invalid>"
        self.assertTrue(mm.is_kamiooya_intro_mail(subject="物件紹介 架空", from_hdr=sender))
        self.assertFalse(mm.is_kamiooya_intro_mail(subject="お知らせ", from_hdr=sender))
        self.assertFalse(mm.is_kamiooya_intro_mail(subject="物件紹介 架空", from_hdr="a@example.invalid"))
        self.assertTrue(mm.is_kamiooya_intro_mail(subject="【神大家】物件紹介 架空", from_hdr="a@example.invalid"))

    def test_decode_body_reads_nested_plain_text(self):
        data = base64.urlsafe_b64encode("架空の本文".encode()).decode()
        payload = {"mimeType": "multipart/mixed", "parts": [{"mimeType": "text/plain", "body": {"data": data}}]}
        self.assertEqual(mm.decode_body(payload), "架空の本文")


class Main(Base):
    """取込の入口。DB は「触ったら失敗」の偽物。"""

    def run_main(self, *argv):
        with patch.object(mm, "sb_client", object), patch.object(mm, "load_criteria_blob", lambda _s: "戸建"):
            return self.main(*argv)

    def test_no_token_at_all_stops_before_writing(self):
        for argv in (("--apply",), ("--grok-only", "--apply"), ("--dry-run",)):
            with self.subTest(argv):
                self.assertEqual(self.run_main(*argv), 2)
                self.assertIn("--check", self.err)
                self.assertNotIn("KURASHIFT_RESULT", self.out)

    def test_dry_run_is_default_and_writes_nothing(self):
        row = {"title": "架空の戸建", "match_score": 6.0, "source": "mail_admin", "area": None,
               "summary_json": {"gmail_id": "g1"}}

        def fetch(_token, source, **_k):
            if source == "mail_estate":  # 片方の箱だけ token が無い時は、これまでどおり続ける
                raise FileNotFoundError("架空")
            return [row], []

        for argv in ((), ("--dry-run",)):
            with self.subTest(argv), patch.object(mm, "fetch_account", fetch), \
                    patch.object(mm, "fetch_grok_mails", lambda **_k: []), \
                    patch.object(mm, "mark_gmail_message_read", side_effect=AssertionError("既読にした")):
                self.assertEqual(self.run_main(*argv), 0)
                result = json.loads(self.out.split("KURASHIFT_RESULT:")[1])
                self.assertEqual(result, {"candidates": 1, "auto_pass": 0, "dry_run": True})


if __name__ == "__main__":
    unittest.main()
