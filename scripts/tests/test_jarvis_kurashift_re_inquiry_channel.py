"""python3 -m unittest scripts/tests/test_jarvis_kurashift_re_inquiry_channel.py
問合せの経路仕分けの設定の読み方・--check・自分発信の見分け・行き先の決まり（アイテム570）。
ネット・DB・本物の設定は使わない。アドレス・名前・文面はすべて架空（見本の設定ファイルの値）。
"""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_kurashift_re_inquiry_channel as channel  # noqa: E402
from jarvis_private_config import PrivateConfigError  # noqa: E402

EXAMPLE = REPO / channel.CONFIG_EXAMPLE
SELF = "owner@example.invalid"
AGENT = "tantou@agent.example.invalid"
ENV_NAMES = (channel.CONFIG_ENV, "PERSONAL_EMAIL", "COMPANY_EMAIL", "INQUIRY_GROK_HANDOFF_TO")


def deal(title="架空の戸建", source="mail_estate", **summary):
    return {"id": "d1", "title": title, "source": source, "summary_json": summary}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for p in (
            patch.dict(os.environ, {}),
            patch.object(channel, "_config_cache", None),
            patch.object(channel, "_vendor_cache", {"v1": "vendor@agent.example.invalid"}),
        ):
            p.start()
            self.addCleanup(p.stop)
        for name in ENV_NAMES:
            os.environ.pop(name, None)
        os.environ[channel.CONFIG_ENV] = str(EXAMPLE)

    def write(self, text):
        path = self.tmp / "c.yaml"
        path.write_text(text, encoding="utf-8")
        return path

    def without_config(self):
        """この checkout にも非公開リポの clone にも設定が無い状態にする。"""
        os.environ.pop(channel.CONFIG_ENV)
        os.environ["PRIVATE_DATA_REPO_DIR"] = str(self.tmp / "none")
        p = patch.object(channel, "REPO", self.tmp)
        p.start()
        self.addCleanup(p.stop)


class Config(Base):
    def test_example_loads_and_relative_path_is_from_repo(self):
        os.environ[channel.CONFIG_ENV] = channel.CONFIG_EXAMPLE
        self.assertIn(SELF, channel.load_config(channel.find_config()).self_emails)

    def test_private_file_in_checkout_is_the_default(self):
        self.without_config()
        path = self.tmp / channel.CONFIG_REL
        path.parent.mkdir()
        path.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
        self.assertEqual(channel.find_config(), path)
        self.assertTrue(channel.is_self_email(SELF))

    def test_missing_config_stops_instead_of_saying_not_self(self):
        self.without_config()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            for call in (
                lambda: channel.is_self_email(AGENT),
                lambda: channel.is_kamiooya_ops_email(AGENT),
                lambda: channel.looks_like_self_outbound_body("本文"),
                lambda: channel._ADDRESSED_TO_SELF_HEAD.search("本文"),
                lambda: channel.classify_inquiry_channel(deal(contact_email=AGENT)),
            ):
                with self.assertRaises(PrivateConfigError):
                    call()
        self.assertIn(channel.CONFIG_REL, err.getvalue())

    def test_env_path_missing_does_not_fall_back(self):
        os.environ[channel.CONFIG_ENV] = str(self.tmp / "nai.yaml")
        with self.assertRaises(PrivateConfigError):
            channel.find_config()

    def test_each_item_is_required_and_error_has_no_value(self):
        full = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
        for key in full:
            for bad in (None, [], [""], [1]):
                with self.subTest(key=key, bad=bad):
                    with self.assertRaises(PrivateConfigError) as cm:
                        channel.load_config(self.write(yaml.safe_dump({**full, key: bad}, allow_unicode=True)))
                    self.assertIn(key, str(cm.exception))
                    self.assertNotIn(SELF, str(cm.exception))

    def test_broken_yaml_and_regex_do_not_leak_contents(self):
        full = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
        broken_regex = yaml.safe_dump({**full, "partner_voice": ["himitsu("]}, allow_unicode=True)
        for text in ("a: [himitsu\nb: }", "himitsu", broken_regex):
            with self.subTest(text=text[:12]):
                with self.assertRaises(PrivateConfigError) as cm:
                    channel.load_config(self.write(text))
                self.assertNotIn("himitsu", str(cm.exception))

    def test_check_prints_counts_only(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(channel.main(["--check"]), 0)
            self.without_config()
            self.assertEqual(channel.main(["--check"]), 2)
        self.assertIn("自分のアドレス 2件", out.getvalue())
        self.assertNotIn("@", out.getvalue() + err.getvalue())


class SelfMail(Base):
    def test_self_email(self):
        for addr in (SELF, "見本 <Owner@Example.invalid>", "anyone@company.example.invalid"):
            self.assertTrue(channel.is_self_email(addr), addr)
        for addr in ("", None, "owner", AGENT, "x@sub.company.example.invalid", "x@notcompany.example.invalid"):
            self.assertFalse(channel.is_self_email(addr), addr)

    def test_env_addresses_are_added(self):
        os.environ["PERSONAL_EMAIL"] = "Extra@example.invalid"
        self.assertTrue(channel.is_self_email("extra@example.invalid"))
        self.assertFalse(channel.is_self_email("extra@example.invalid", extra=["other@example.invalid"]))

    def test_outbound_body(self):
        mine = "架空管理\n担当 様\n\nお世話になっております。\n株式会社見本商事の見本です。\n\nご連絡です。"
        self.assertTrue(channel.looks_like_self_outbound_body(mine))
        for theirs in ("", "ご連絡です。", "見本 太郎 様\n\nお世話になっております。\n> 見本です",
                       "お世話になります。見本です\n架空です。よろしくお願いします。"):
            self.assertFalse(channel.looks_like_self_outbound_body(theirs), theirs)

    def test_mail_action_excluded_by_address_or_body(self):
        self.assertTrue(channel.is_mail_action_excluded(from_email=SELF))
        self.assertTrue(channel.is_mail_action_excluded(from_email=AGENT, body="オーナーの見本です。"))
        self.assertFalse(channel.is_mail_action_excluded(from_email=AGENT, body="資料をお送りします。"))


class Route(Base):
    def route(self, d, **kw):
        r = channel.classify_inquiry_channel(d, **kw)
        return r["channel"], r["to"], r["reason"]

    def test_agent_email_order(self):
        full = dict(contact_email="c@agent.example.invalid", reply_to="r@agent.example.invalid",
                    **{"from": f"担当 <{AGENT}>"}, vendor_id="v1")
        self.assertEqual(self.route(deal(**full), explicit_to="e@agent.example.invalid"),
                         ("agent_email", "e@agent.example.invalid", "to_from_explicit"))
        for key, want in (("contact_email", "c@agent.example.invalid"), ("reply_to", "r@agent.example.invalid"),
                          ("from", AGENT), ("vendor_id", "vendor@agent.example.invalid")):
            name = "vendor_list" if key == "vendor_id" else key
            self.assertEqual(self.route(deal(**full)), ("agent_email", want, f"to_from_{name}"))
            full.pop(key)

    def test_never_routes_to_self_portal_or_ops(self):
        for addr in (SELF, "a@company.example.invalid", "no-reply@agent.example.invalid",
                     "x@mail." + channel.PORTAL_DOMAIN_HINTS[0],
                     "jimu@ops.example.invalid", "jimu@mail.ops.example.invalid", "mihon-unei@free.example.invalid"):
            with self.subTest(addr=addr):
                got = self.route(deal(contact_email=addr), explicit_to=addr)
                self.assertEqual(got, ("grok_handoff", SELF, "no_agent_email"))

    def test_handoff_order(self):
        self.assertEqual(channel.handoff_to(), SELF)
        os.environ["PERSONAL_EMAIL"] = "p@example.invalid"
        self.assertEqual(channel.handoff_to(), "p@example.invalid")
        os.environ["INQUIRY_GROK_HANDOFF_TO"] = "h@example.invalid"
        self.assertEqual(channel.handoff_to(), "h@example.invalid")

    def test_other_channels(self):
        url = "https://listing.example.invalid/1"
        self.assertEqual(self.route(deal("業者開拓の控え", contact_email=AGENT))[0], "not_applicable")
        self.assertEqual(self.route(deal(interest_form_url=url))[:2], ("kamiooya_form", url))
        self.assertEqual(self.route(deal(source="mail_grok", grok={"url": url}))[:2], ("listing_web", url))
        self.assertEqual(self.route(deal(source="mail_grok"))[0], "not_applicable")

    def test_handoff_mail(self):
        self.assertEqual(channel.build_grok_handoff_subject("あ" * 50),
                         f"{channel.GROK_HANDOFF_SUBJECT_PREFIX} " + "あ" * 39 + "…")
        body = channel.build_grok_handoff_body(deal(url="https://x.example.invalid"), inquiry_subject="件名見本",
                                               inquiry_body="本文見本")
        for want in ("deal_id: d1", "URL: https://x.example.invalid", "価格: （不明）", "件名: 件名見本", "本文見本"):
            self.assertIn(want, body)


if __name__ == "__main__":
    unittest.main()
