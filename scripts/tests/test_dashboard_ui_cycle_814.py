#!/usr/bin/env python3
"""814 Q6=A: 814 の点検は 814 の画面だけを見る（値は架空・送信なし・外部の読み書きなし）。"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_ui_cycle_814 as c  # noqa: E402

NOW = datetime(2030, 1, 10, 12, 35, tzinfo=c.trial.JST)


def meta(**ages: float) -> dict[str, str]:
    return {s["key"]: (NOW - timedelta(hours=ages.get(s["id"], 1))).isoformat() for s in c.trial.SCREENS}


class UiCycle814Test(unittest.TestCase):
    def test_fresh_is_ok_and_silent(self) -> None:
        r = c.evaluate(meta(), "ok", 0, NOW)
        self.assertEqual(r["overall"], "OK")
        self.assertIsNone(c.build_ops_alert(r, NOW))

    def test_stale_screen_is_found_even_when_push_succeeded(self) -> None:
        r = c.evaluate(meta(watch=31), "ok", 0, NOW)
        self.assertIn("要フォロー", r["overall"])
        self.assertIn("watch", c.build_ops_alert(r, NOW))

    def test_money_screens_have_48h(self) -> None:
        self.assertEqual(c.evaluate(meta(finance=47), "ok", 0, NOW)["overall"], "OK")
        self.assertIn("要フォロー", c.evaluate(meta(finance=49), "ok", 0, NOW)["overall"])

    def test_unreadable_is_not_ok(self) -> None:
        r = c.evaluate(None, "鍵なし", 0, NOW)
        self.assertIn("確認できない", r["overall"])

    def test_push_failure(self) -> None:
        r = c.evaluate(meta(), "ok", 3, NOW)
        self.assertEqual(r["overall"], "要フォロー（push失敗）")
        self.assertIn("今回 push exit=3", c.build_ops_alert(r, NOW))

    def test_dry_run_writes_and_posts_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(c, "LOG_DIR", Path(tmp) / "logs"), \
                mock.patch.object(c.outer, "fetch_sync_meta", return_value=(None, "鍵なし")), \
                mock.patch.object(c, "post_ops") as post, \
                mock.patch.dict(os.environ, {"JARVIS_UI_CYCLE_DISABLE": ""}), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(c.main(["--dry-run", "--post"]), 0)
            self.assertFalse((Path(tmp) / "logs").exists())
            post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
