"""承認リンクの鍵の分け方（jarvis_action_keys）。TS 側 lib/actionKeys.ts と同じ規則か。"""

from __future__ import annotations

import hashlib
import hmac
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_action_keys as ak  # noqa: E402

NOW = 1_795_910_400  # 2026-11-29 00:00 UTC


def h10(key: str, msg: str) -> str:
    return hmac.new(key.encode(), msg.encode(), hashlib.sha256).hexdigest()[:10]


class ActionKeysTest(unittest.TestCase):
    def test_no_key_means_no_signature(self):
        self.assertEqual(ak.sign_link("mail", "ma:x:skip", NOW, {}), "")
        self.assertEqual(ak.sign("t313", "t313:1:close", {}), "")
        self.assertEqual(ak.signing_key_name("vendor", {}), "")

    def test_legacy_fallback_until_own_key(self):
        env = {"PROPERTY_GATE_ACTION_TOKEN": "g"}
        self.assertEqual(ak.signing_key_name("mail", env), "PROPERTY_GATE_ACTION_TOKEN")
        env["MAIL_ACTION_TOKEN"] = "m"
        self.assertEqual(ak.signing_key_name("mail", env), "MAIL_ACTION_TOKEN")
        self.assertEqual(ak.signing_key("mail", env), "m")

    def test_strict_drops_legacy(self):
        env = {"PROPERTY_GATE_ACTION_TOKEN": "g", "ACTION_KEYS_STRICT": "1"}
        self.assertEqual(ak.signing_key_name("s9", env), "")
        self.assertEqual(ak.signing_key_name("gate", env), "PROPERTY_GATE_ACTION_TOKEN")

    def test_todoist_or_other_channel_keys_never_used(self):
        env = {"TODOIST_API_TOKEN": "t", "MAIL_ACTION_TOKEN": "m", "TODOIST_313_ACTION_TOKEN": "x"}
        self.assertEqual(ak.signing_key_name("t312", env), "")
        self.assertEqual(ak.signing_key_name("s9", env), "")

    def test_link_format_matches_ts(self):
        env = {"MAIL_ACTION_TOKEN": "m"}
        tok = ak.sign_link("mail", "ma:x:skip", NOW, env)
        sig, e = tok.split(".")
        self.assertEqual(int(e), NOW + 14 * 86400)
        self.assertEqual(sig, h10("m", f"ma:x:skip:e{e}"))
        env["ACTION_LINK_TTL_DAYS"] = "2"
        self.assertEqual(int(ak.sign_link("mail", "m", NOW, env).split(".")[1]), NOW + 2 * 86400)

    def test_signers_use_channel_keys(self):
        env = {"PROPERTY_GATE_ACTION_TOKEN": "g", "MAIL_ACTION_TOKEN": "m", "VENDOR_REPLY_ACTION_TOKEN": "v"}
        with patch.dict(os.environ, env, clear=False):
            for k in ("ACTION_KEYS_STRICT", "TODOIST_312_ACTION_TOKEN", "TODOIST_313_ACTION_TOKEN", "S9_ACTION_TOKEN"):
                os.environ.pop(k, None)
            import jarvis_mail_action_slack_post as ma
            import jarvis_property_gate_lib as pg
            import jarvis_vendor_reply_slack_post as vr

            s, e = ma.ma_sig("abc-123456", "skip").split(".")
            self.assertEqual(s, h10("m", f"ma:abc-123456:skip:e{e}"))
            s, e = vr.vr_sig("re-vendor-1", "send").split(".")
            self.assertEqual(s, h10("v", f"vr:re-vendor-1:send:e{e}"))
            u = pg.deal_url("00000000-0000-0000-0000-000000000001")
            self.assertIn("/api/g/d/00000000-0000-0000-0000-000000000001?s=", u)
            s, e = u.split("?s=")[1].split(".")
            self.assertEqual(s, h10("g", f"00000000-0000-0000-0000-000000000001:detail:e{e}"))
            s, e = pg.action_url("00000000-0000-0000-0000-000000000001", "y").split("?s=")[1].split(".")
            self.assertEqual(s, h10("g", f"00000000-0000-0000-0000-000000000001:yes:e{e}"))


class ReloginChannelTest(unittest.TestCase):
    def test_relogin_channel_and_short_ttl(self):
        env = {"PROPERTY_GATE_ACTION_TOKEN": "g", "RELOGIN_ACTION_TOKEN": "rl"}
        self.assertEqual(ak.signing_key_name("relogin", env), "RELOGIN_ACTION_TOKEN")
        tok = ak.sign_link("relogin", "rl:rl-abc:open", NOW, env, ttl_sec=1800)
        sig, exp = tok.split(".")
        self.assertEqual(int(exp), NOW + 1800)
        self.assertEqual(sig, h10("rl", f"rl:rl-abc:open:e{exp}"))
        # ttl_sec 無しは従来どおり日数
        old = ak.sign_link("relogin", "rl:rl-abc:open", NOW, env)
        self.assertEqual(int(old.split(".")[1]), NOW + 14 * 86400)


if __name__ == "__main__":
    unittest.main()
