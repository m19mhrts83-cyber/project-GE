"""Gmail の個人設定による送信者判定・認可ヒント（通信・実値の読取なし）。"""
from __future__ import annotations

import ast
import contextlib
import io
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

MANUAL = Path(__file__).resolve().parents[2] / "215_kamiooya/C1_cursor/1b_Cursorマニュアル"


def load_parts(filename, names, namespace):
    # OAuth やローカル .env の読取をせず、本体の判定関数だけを実行する。
    tree = ast.parse((MANUAL / filename).read_text())
    nodes = [node for node in tree.body if (
        isinstance(node, ast.FunctionDef) and node.name in names
    ) or (
        isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in names for target in node.targets
        )
    )]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), filename, "exec"), namespace)
    return namespace


class SenderConfigTest(unittest.TestCase):
    def test_configured_senders_and_unrelated_sender(self):
        settings = {
            "GMAIL_ESTATE_EMAIL": "sender@example.invalid",
            "GMAIL_ADMIN_EMAIL": "admin@example.invalid",
            "JARVIS_M19M_ADDRESS": "personal@example.invalid",
        }
        ns = load_parts("gmail_to_yoritoori.py", {"_KNOWN_SELF_SENDERS", "_is_self_sender"},
                        {"personal_value": lambda key: settings.get(key, "")})
        check = ns["_is_self_sender"]
        for value in settings.values():
            self.assertTrue(check(value.upper()))
            self.assertTrue(check(None, f"Sender <{value}>"))
        self.assertFalse(check("other@example.invalid"))

    def test_missing_settings_do_not_match_every_header(self):
        ns = load_parts("gmail_to_yoritoori.py", {"_KNOWN_SELF_SENDERS", "_is_self_sender"},
                        {"personal_value": lambda key: ""})
        self.assertEqual(ns["_KNOWN_SELF_SENDERS"], set())
        self.assertFalse(ns["_is_self_sender"]("other@example.invalid", "Sender"))
        self.assertFalse(ns["_is_self_sender"](None))


class LoginHintTest(unittest.TestCase):
    def test_hint_uses_configuration_and_preserves_explicit_hint(self):
        for explicit in (None, "explicit@example.invalid"):
            service = object()
            build = Mock(return_value=(service, "sender@example.invalid"))
            latest = Mock(return_value=None)
            ns = load_parts("yoritoori_send.py", {"resolve_partner_gmail_service"}, {
                "os": os, "sys": sys,
                "credentials_path": Mock(exists=Mock(return_value=True)),
                "_partner_send_token_paths": lambda: [Path("token_estate.json")],
                "personal_value": lambda key: "configured@example.invalid",
                "build_service_for_token": build,
                "get_latest_message_from_partner": latest,
            })
            env = {} if explicit is None else {"GMAIL_LOGIN_HINT": explicit}
            with patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(io.StringIO()):
                result = ns["resolve_partner_gmail_service"](["recipient@example.invalid"])
                self.assertEqual(os.environ["GMAIL_LOGIN_HINT"], explicit or "configured@example.invalid")
            self.assertEqual(result, (service, "sender@example.invalid", None))
            latest.assert_called_once_with(service, ["recipient@example.invalid"],
                                           email_domains=None, prefer_subject=None)


if __name__ == "__main__":
    unittest.main()
