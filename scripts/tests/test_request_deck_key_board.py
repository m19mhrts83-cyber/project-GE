"""依頼デッキ → KPI のキー盤へ写す形（アイテム592）。外部には触れない（送る所は差し替え）。"""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import request_deck_export as deck  # noqa: E402

BOT = "00000000-0000-4000-8000-000000000001"


def item(n: int, status: str = "working", **kw) -> dict:
    return {"key": f"item:{n}", "kind": "item", "number": n, "title": "長い題" * 20, "short": f"見本の依頼 {n}", "status": status,
            "bot_id": BOT, "bot_code": "000", "bot_name": "見本のボット", "updated_at": 1000 + n, "snoozed": False, **kw}


def a_deck(keys: list[dict], items_ok: bool = True) -> dict:
    return {"generated_at": "2026-12-24T10:00:00+09:00", "generated_at_ms": 1798074000000,
            "sources": {"items": {"ok": items_ok}}, "keys": keys}


class PayloadTest(unittest.TestCase):
    def test_items_only_and_short_fields(self):
        deal = {"key": "deal:x", "kind": "deal", "title": "物件", "short": "物件", "price_man": 1, "updated_at": 5}
        p = deck.key_board_payload(a_deck([item(1, "needs_you"), deal, item(2, snoozed=True)]))
        self.assertEqual([i["n"] for i in p["items"]], [1, 2])
        self.assertEqual(set(p["items"][0]), {"n", "t", "s", "c", "b", "at", "z"})
        text = json.dumps(p, ensure_ascii=False)
        for word in ("長い題", "見本のボット", "物件", "price_man"):
            self.assertNotIn(word, text)
        self.assertTrue(p["items"][1]["z"])
        self.assertEqual(p["generated_at_ms"], 1798074000000)

    def test_same_item_is_not_sent_twice(self):
        p = deck.key_board_payload(a_deck([item(7), item(7, "needs_you"), item(8)]))
        self.assertEqual([i["n"] for i in p["items"]], [7, 8])

    def test_unread_items_are_not_pushed(self):
        self.assertIsNone(deck.key_board_payload(a_deck([item(1)], items_ok=False)))
        self.assertIsNone(deck.key_board_payload({"generated_at": "x", "generated_at_ms": 1, "sources": {}, "keys": []}))


class PushTest(unittest.TestCase):
    def test_upserts_one_sync_meta_row(self):
        sent = {}

        class Res:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake(req, timeout=0):
            sent["url"], sent["method"], sent["body"] = req.full_url, req.get_method(), json.loads(req.data)
            sent["prefer"] = req.get_header("Prefer")
            return Res()

        env = {"JARVIS_SUPABASE_URL": "https://example.invalid/", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "k"}
        with mock.patch.dict(os.environ, env), mock.patch.object(deck.urllib.request, "urlopen", fake):
            ok = deck.push_key_board(deck.key_board_payload(a_deck([item(1)])))
        self.assertTrue(ok)
        self.assertEqual(sent["url"], "https://example.invalid/rest/v1/sync_meta?on_conflict=key")
        self.assertEqual(sent["method"], "POST")
        self.assertIn("merge-duplicates", sent["prefer"])
        self.assertEqual(len(sent["body"]), 1)
        self.assertEqual(sent["body"][0]["key"], "kpi_key_board")
        self.assertEqual(json.loads(sent["body"][0]["value"])["items"][0]["n"], 1)

    def test_no_key_or_error_returns_false_without_leaking(self):
        payload = deck.key_board_payload(a_deck([item(1)]))
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"JARVIS_SUPABASE_URL": "", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": ""}), redirect_stderr(err):
            self.assertFalse(deck.push_key_board(payload))

        def boom(req, timeout=0):
            raise OSError("secret-in-message https://example.invalid/?apikey=zzz")

        env = {"JARVIS_SUPABASE_URL": "https://example.invalid", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "zzz"}
        with mock.patch.dict(os.environ, env), mock.patch.object(deck.urllib.request, "urlopen", boom), redirect_stderr(err):
            self.assertFalse(deck.push_key_board(payload))
        self.assertNotIn("zzz", err.getvalue())
        self.assertIn("OSError", err.getvalue())


if __name__ == "__main__":
    unittest.main()
