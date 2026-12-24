"""jarvis_todoist_312_miss_scan.py のテスト（ネットワーク・画面なし）。

置き場は一時フォルダ、Supabase は偽物に差し替える。名前・文面はすべて架空。
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_todoist_312_miss_scan as ms  # noqa: E402

ASK = "見積書をご確認ください"


def _settings(**kw):
    return mock.patch.object(ms, "_setting", side_effect=lambda k: kw.get(k, ""))


class PathTests(unittest.TestCase):
    def test_no_home_absolute_path_in_code(self):
        self.assertNotIn("/Users/", Path(ms.__file__).read_text(encoding="utf-8"))

    def test_defaults_are_the_previous_places_under_home(self):
        with _settings(), mock.patch.object(ms.Path, "home", return_value=Path("/h")):
            self.assertEqual(
                ms.partners_dir(),
                Path("/h/Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部/C2_ルーティン作業/26_パートナー社への相談"),
            )
            self.assertEqual(ms.journal_dir(), Path("/h/Documents/500_Obsidian_r1/01_Journaling/★Journal"))

    def test_settings_order(self):
        with _settings(JARVIS_ONEDRIVE_ROOT="/od", JARVIS_OBSIDIAN_VAULT="/v"):
            self.assertEqual(ms.partners_dir(), Path("/od") / ms.PARTNERS_REL)
            self.assertEqual(ms.journal_dir(), Path("/v") / ms.JOURNAL_REL)
        with _settings(JARVIS_ONEDRIVE_ROOT="/od", YORITOORI_BASE_PATH="/p"):
            self.assertEqual(ms.partners_dir(), Path("/p"))

    def test_tilde_is_expanded(self):
        with _settings(YORITOORI_BASE_PATH="~/p"):
            self.assertEqual(ms.partners_dir(), Path("~/p").expanduser())

    def test_setting_reads_env(self):
        with mock.patch.dict(os.environ, {"YORITOORI_BASE_PATH": "/x/p"}):
            self.assertEqual(ms._setting("YORITOORI_BASE_PATH"), "/x/p")


class ScanBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.partners = self.root / "partners"
        self.vault = self.root / "vault"
        self.state = self.root / "state" / "miss.json"
        for p in (
            _settings(YORITOORI_BASE_PATH=str(self.partners), JARVIS_OBSIDIAN_VAULT=str(self.vault)),
            mock.patch.object(ms, "STATE", self.state),
        ):
            p.start()
            self.addCleanup(p.stop)

    def thread(self, folder: str, text: str, mtime: int = 1000):
        d = self.partners / folder
        d.mkdir(parents=True)
        f = d / "5.やり取り.md"
        f.write_text(text, encoding="utf-8")
        os.utime(f, (mtime, mtime))

    def journal(self, days_ago: int, text: str):
        d = datetime.now(ms.JST).date() - timedelta(days=days_ago)
        f = self.vault / ms.JOURNAL_REL / f"{d:%Y-%m}" / f"{d:%Y-%m-%d}.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")


class ScanTests(ScanBase):
    def test_missing_folders_give_nothing(self):
        self.assertEqual(ms.scan_yoritoori() + ms.scan_journal(), [])

    def test_yoritoori_newest_first_with_limit_and_exclusions(self):
        self.thread("P1_架空A社", ASK, 1000)
        self.thread("P2_架空B社", ASK, 3000)
        self.thread("P3_815_架空", ASK, 2000)
        self.thread("P4_架空C社", "今日は晴れです", 2500)
        self.thread("X9_対象外", ASK, 4000)
        self.assertEqual([c["folder"] for c in ms.scan_yoritoori()], ["P2_架空B社", "P1_架空A社"])
        self.assertEqual([c["folder"] for c in ms.scan_yoritoori(limit=1)], ["P2_架空B社"])

    def test_yoritoori_reads_only_tail_and_takes_last_ask(self):
        self.thread("P1_架空A社", ASK + "\n" + "雑談\n" * 60)
        self.thread("P2_架空B社", ASK + "\n資料提出をお願いします\n雑談\n")
        self.assertEqual([c["snippet"] for c in ms.scan_yoritoori()], ["資料提出をお願いします"])

    def test_journal_looks_back_three_days(self):
        self.journal(2, "- 宿題: 架空の用事\n")
        self.journal(3, "- 宿題: 古い用事\n")
        self.assertEqual([c["snippet"] for c in ms.scan_journal()], ["宿題: 架空の用事"])


class MainTests(ScanBase):
    def setUp(self):
        super().setUp()
        self.thread("P1_架空A社", ASK)

    def run_main(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            rc = ms.main(list(argv))
        return rc, out.getvalue()

    def test_default_saves_state_and_does_not_push(self):
        with mock.patch.object(ms, "push_supabase") as push:
            rc, out = self.run_main()
        push.assert_not_called()
        self.assertEqual(rc, 0)
        self.assertIn("拾い漏れ候補: 1 件", out)
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["candidates"][0]["snippet"], ASK)

    def test_json_output_matches_state(self):
        rc, out = self.run_main("--json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), json.loads(self.state.read_text(encoding="utf-8")))

    def test_push_dry_run_writes_nothing(self):
        with mock.patch.object(ms, "push_supabase") as push:
            rc, out = self.run_main("--push", "--dry-run")
        push.assert_not_called()
        self.assertEqual(rc, 0)
        self.assertIn("dry-run: 1件", out)
        self.assertFalse(self.state.exists())

    def test_push_failure_still_returns_zero(self):
        with mock.patch.object(ms, "push_supabase", return_value=False) as push:
            rc, _ = self.run_main("--push")
        push.assert_called_once()
        self.assertEqual(rc, 0)


class PushTests(unittest.TestCase):
    ENV = {"JARVIS_SUPABASE_URL": "https://db.example.com", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy-key"}
    PAYLOAD = {
        "at": "2026-01-01T00:00:00+09:00",
        "candidates": [
            {"source": "yoritoori", "ref": "/secret/path", "folder": "P1", "snippet": "s", "hypothesis": "h"}
        ],
    }

    def push(self, env, create_client):
        err = io.StringIO()
        fake = types.SimpleNamespace(create_client=create_client)
        with mock.patch.dict(os.environ, env), mock.patch.dict(sys.modules, {"supabase": fake}), redirect_stderr(err):
            ok = ms.push_supabase(self.PAYLOAD)
        return ok, err.getvalue()

    def test_skips_without_settings(self):
        cc = mock.Mock()
        ok, _ = self.push(dict.fromkeys(self.ENV, ""), cc)
        self.assertFalse(ok)
        cc.assert_not_called()

    def test_upserts_without_local_path(self):
        cc = mock.Mock()
        ok, _ = self.push(self.ENV, cc)
        self.assertTrue(ok)
        cc.return_value.table.assert_called_once_with("sync_meta")
        call = cc.return_value.table.return_value.upsert.call_args
        self.assertEqual(call.kwargs, {"on_conflict": "key"})
        self.assertEqual(call.args[0]["key"], "loopware_312_candidates")
        self.assertNotIn("/secret/path", call.args[0]["value"])
        self.assertEqual(
            json.loads(call.args[0]["value"])["candidates"],
            [{"source": "yoritoori", "folder": "P1", "snippet": "s", "hypothesis": "h"}],
        )

    def test_error_text_hides_url_and_key(self):
        cc = mock.Mock(side_effect=RuntimeError("failed https://db.example.com with dummy-key"))
        ok, err = self.push(self.ENV, cc)
        self.assertFalse(ok)
        self.assertIn("supabase skip", err)
        self.assertNotIn("db.example.com", err)
        self.assertNotIn("dummy-key", err)


if __name__ == "__main__":
    unittest.main()
