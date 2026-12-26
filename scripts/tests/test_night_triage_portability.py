#!/usr/bin/env python3
"""jarvis_night_triage の設定の読み方・画面なし動作（ネットワーク・ブラウザ不要）。

本人の名前・置き場は設定から読む。テストは架空の値だけを使う。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_night_triage as nt  # noqa: E402

FAKE = {"OWNER_NAME": "山田", "PERSONAL_NAME": "山田 太郎", "COMPANY_NAME": "株式会社サンプル商事"}


def _patch_settings(tc: unittest.TestCase, values: dict[str, str]) -> None:
    p = mock.patch.object(nt, "_setting", side_effect=lambda k: values.get(k, ""))
    p.start()
    tc.addCleanup(p.stop)
    nt.reset_settings_cache()
    tc.addCleanup(nt.reset_settings_cache)


class SelfSpeakerSettingsTest(unittest.TestCase):
    def test_names_from_owner_settings(self) -> None:
        _patch_settings(self, FAKE)
        self.assertEqual(nt.self_speaker_names(), ["山田", "山田太郎", "サンプル商事"])

    def test_explicit_names_win(self) -> None:
        _patch_settings(self, {**FAKE, "JARVIS_SELF_SPEAKER_NAMES": "田中, 田中商店"})
        self.assertEqual(nt.self_speaker_names(), ["田中", "田中商店"])

    def test_regex_allows_spaces_and_escapes(self) -> None:
        pat = nt.build_self_speaker_re(["山田太郎", "A.B"])
        assert pat is not None
        self.assertTrue(pat.search("山田 太郎"))
        self.assertTrue(pat.search("A.B"))
        self.assertFalse(pat.search("AXB"))

    def test_company_speaker_is_self(self) -> None:
        _patch_settings(self, FAKE)
        body = "2026/10/28 20:12  サンプル商事  了解です"
        self.assertTrue(nt.chat_last_speaker_is_self(body))

    def test_no_settings_never_self(self) -> None:
        _patch_settings(self, {})
        self.assertIsNone(nt.build_self_speaker_re(nt.self_speaker_names()))
        self.assertFalse(nt.chat_last_speaker_is_self("2026/10/28 20:12  山田太郎  了解です"))


class PromptNameTest(unittest.TestCase):
    def _cand(self) -> dict:
        return {"partner_name": "サンプル管理", "received_at": "2026/10/28 20:12", "channel": "Gmail", "context": []}

    def test_prompts_use_settings(self) -> None:
        _patch_settings(self, FAKE)
        judge = nt.build_judge_prompt(self._cand())
        self.assertIn("不動産オーナー（山田）", judge)
        draft = nt.build_draft_prompt(self._cand(), {}, [])
        self.assertIn("株式会社サンプル商事の代表・山田 太郎", draft)
        self.assertIn("末尾署名は「山田」のみ", draft)

    def test_prompts_without_settings(self) -> None:
        _patch_settings(self, {})
        self.assertIn("不動産オーナー（オーナー）", nt.build_judge_prompt(self._cand()))
        draft = nt.build_draft_prompt(self._cand(), {}, [])
        self.assertIn("あなたはオーナーです", draft)


class PathSettingTest(unittest.TestCase):
    def test_path_setting_default_and_override(self) -> None:
        _patch_settings(self, {"X_DIR": "~/sample_dir"})
        self.assertEqual(nt._path_setting("X_DIR", Path("/tmp/default")), Path.home() / "sample_dir")
        self.assertEqual(nt._path_setting("Y_DIR", Path("/tmp/default")), Path("/tmp/default"))

    def test_onedrive_partner_is_under_root(self) -> None:
        self.assertEqual(nt.ONEDRIVE_PARTNER, nt.ONEDRIVE_ROOT / nt.PARTNER_BASE_REL)

    def test_partner_base_env(self) -> None:
        with mock.patch.dict("os.environ", {"YORITOORI_BASE_PATH": str(REPO / "scripts")}):
            self.assertEqual(nt.partner_base(), (REPO / "scripts").resolve())


class NoGuiTest(unittest.TestCase):
    def test_env_disables_gui(self) -> None:
        with mock.patch.dict("os.environ", {"JARVIS_NIGHT_TRIAGE_NO_GUI": "1"}):
            self.assertFalse(nt.gui_available())

    def test_notify_skips_subprocess_without_gui(self) -> None:
        with mock.patch.dict("os.environ", {"JARVIS_NIGHT_TRIAGE_NO_GUI": "1"}), mock.patch.object(
            nt.subprocess, "run"
        ) as run:
            nt.macos_notify("t", "b")
            run.assert_not_called()

    def test_open_dashboard_skips_without_gui(self) -> None:
        with mock.patch.dict("os.environ", {"JARVIS_NIGHT_TRIAGE_NO_GUI": "1"}), mock.patch.object(
            nt, "pending_items", return_value=[]
        ), mock.patch.object(nt, "already_auto_opened_today", return_value=False), mock.patch.object(
            nt.subprocess, "run"
        ) as run, mock.patch.object(nt, "mark_auto_opened_today") as mark:
            opened, msg = nt.open_dashboard_browser(force=True, require_daytime=False)
        self.assertFalse(opened)
        self.assertIn("no-gui", msg)
        run.assert_not_called()
        mark.assert_not_called()


if __name__ == "__main__":
    unittest.main()
