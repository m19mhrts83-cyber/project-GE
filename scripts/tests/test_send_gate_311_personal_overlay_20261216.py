#!/usr/bin/env python3
"""アイテム523: 送信前チェック311の個人の値（本人アドレス・宛名↔アドレス）は env から足される。架空の値だけ。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_send_gate_311 as g  # noqa: E402

AT = "@"


class OverlayTest(unittest.TestCase):
    def test_overlay_adds_from_env(self):
        env = {
            "SEND_GATE_ALLOWED_FROM_EMAILS": f"a{AT}example.test, b{AT}example.test",
            "SEND_GATE_GREET_EMAIL_HINTS_JSON": json.dumps({"甲": f"k{AT}example.test"}, ensure_ascii=False),
        }
        with mock.patch.dict(os.environ, env):
            cfg = g.apply_personal_overlay({"allowed_from_emails": [], "greet_email_hints": {}})
        self.assertEqual(cfg["allowed_from_emails"], [f"a{AT}example.test", f"b{AT}example.test"])
        self.assertEqual(cfg["greet_email_hints"], {"甲": f"k{AT}example.test"})

    def test_overlay_without_env_keeps_config(self):
        with mock.patch.object(g, "personal_value", return_value=""):
            cfg = g.apply_personal_overlay({"allowed_from_emails": ["x"], "greet_email_hints": {"a": "b"}})
        self.assertEqual(cfg["allowed_from_emails"], ["x"])
        self.assertEqual(cfg["greet_email_hints"], {"a": "b"})

    def test_bad_json_is_ignored(self):
        with mock.patch.object(g, "personal_value", side_effect=lambda k: "{bad" if k.endswith("JSON") else ""):
            cfg = g.apply_personal_overlay({})
        self.assertEqual(cfg.get("greet_email_hints") or {}, {})

    def test_repo_yaml_has_no_personal_addresses(self):
        cfg = g._load_yaml(g.DEFAULT_CONFIG)
        self.assertEqual(cfg.get("allowed_from_emails"), [])
        self.assertEqual(cfg.get("greet_email_hints"), {})


if __name__ == "__main__":
    unittest.main()
