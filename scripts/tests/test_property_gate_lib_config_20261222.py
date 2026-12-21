"""物件ゲート共有部品の設定の解決（アイテム570・コードの渡しやすさ）。

ホームの絶対パス・#consult の ID をコードに直書きせず、環境変数／非公開 env から読む。
通信・Supabase・秘密・ブラウザなし（personal_value と送信は差し替える）。
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_property_gate_lib as lib  # noqa: E402


def _pv(values: dict[str, str]):
    return lambda key: values.get(key, "")


class ResolvePythonTest(unittest.TestCase):
    def test_env_value_used_when_file_exists(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "python"
            exe.write_text("", encoding="utf-8")
            with mock.patch.object(lib, "personal_value", _pv({"JARVIS_PYTHON_MAC": str(exe)})):
                self.assertEqual(lib.resolve_python(), str(exe))

    def test_env_value_missing_file_falls_back_to_current(self) -> None:
        with mock.patch.object(lib, "personal_value", _pv({"JARVIS_PYTHON_MAC": "/nonexistent/py"})):
            self.assertEqual(lib.resolve_python(), sys.executable)

    def test_home_default_when_unset(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            exe = home / "selenium_env" / "venv" / "bin" / "python"
            exe.parent.mkdir(parents=True)
            exe.write_text("", encoding="utf-8")
            with mock.patch.object(lib, "personal_value", _pv({})):
                self.assertEqual(lib.resolve_python(home=home), str(exe))

    def test_current_python_when_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(lib, "personal_value", _pv({})):
                self.assertEqual(lib.resolve_python(home=Path(td)), sys.executable)

    def test_no_home_literal_in_source(self) -> None:
        src = (REPO / "scripts" / "jarvis_property_gate_lib.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)


class ResolveUrlTest(unittest.TestCase):
    def test_dashboard_from_setting_strips_slash(self) -> None:
        with mock.patch.object(lib, "personal_value", _pv({"JARVIS_DASHBOARD_URL": " https://dash.example.test/ "})):
            self.assertEqual(lib.resolve_dashboard_url(), "https://dash.example.test")

    def test_dashboard_default(self) -> None:
        with mock.patch.object(lib, "personal_value", _pv({})):
            self.assertEqual(lib.resolve_dashboard_url(), lib.DEFAULT_DASHBOARD_URL)

    def test_deals_ui_from_env(self) -> None:
        with mock.patch.dict(os.environ, {"JARVIS_TRADE_DESK_URL": "https://desk.example.test/"}):
            self.assertEqual(lib.resolve_deals_ui(), "https://desk.example.test/realestate/deals")

    def test_deals_ui_default(self) -> None:
        with mock.patch.dict(os.environ, {"JARVIS_TRADE_DESK_URL": ""}):
            self.assertEqual(lib.resolve_deals_ui(), lib.DEFAULT_TRADE_DESK_URL + "/realestate/deals")


class ConsultChannelTest(unittest.TestCase):
    def test_from_setting(self) -> None:
        with mock.patch.object(lib, "personal_value", _pv({"SLACK_CONSULT_CHANNEL_ID": " CTEST00001 "})):
            self.assertEqual(lib._consult_channel_id(), "CTEST00001")

    def test_empty_when_unset(self) -> None:
        with mock.patch.object(lib, "personal_value", _pv({})):
            self.assertEqual(lib._consult_channel_id(), "")

    def test_bot_refuses_without_channel(self) -> None:
        with mock.patch.object(lib, "personal_value", _pv({})), mock.patch.dict(
            os.environ, {"SLACK_BOT_TOKEN": "xoxb-test"}
        ), mock.patch("urllib.request.urlopen") as urlopen:
            r = lib._post_slack_bot("t", [{"type": "section"}], dry_run=False)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], "no_consult_channel_id")
        urlopen.assert_not_called()

    def test_post_slack_falls_back_to_webhook_without_channel(self) -> None:
        fake = mock.Mock(return_value={"ok": True, "via": "webhook"})
        with mock.patch.object(lib, "personal_value", _pv({})), mock.patch.dict(
            os.environ, {"SLACK_BOT_TOKEN": "xoxb-test"}
        ), mock.patch("urllib.request.urlopen") as urlopen, mock.patch.object(
            lib, "_post_slack_webhook", fake
        ):
            r = lib.post_slack("consult", "t", blocks=[{"type": "section"}])
        self.assertEqual(r["via"], "webhook")
        fake.assert_called_once()
        urlopen.assert_not_called()

    def test_bot_dry_run_uses_setting_channel(self) -> None:
        buf = io.StringIO()
        with mock.patch.object(lib, "personal_value", _pv({"SLACK_CONSULT_CHANNEL_ID": "CTEST00001"})), redirect_stdout(buf):
            r = lib._post_slack_bot("t", [{"type": "section"}], dry_run=True)
        self.assertTrue(r["ok"])
        out = buf.getvalue()
        self.assertIn("#CTEST00001", out)
        body = json.loads(out.splitlines()[1])
        self.assertEqual(body["channel"], "CTEST00001")


class StateFileTest(unittest.TestCase):
    def test_save_and_load_merge(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "property_gate.json"
            with mock.patch.object(lib, "STATE_PATH", path):
                self.assertEqual(lib.load_state()["deals"], {})
                lib.save_state({"deals": {"a": {"x": 1}}, "by_fp": {}})
                lib.save_state({"deals": {"b": {"x": 2}}, "by_fp": {"fp": "b"}})
                st = lib.load_state()
        self.assertEqual(set(st["deals"]), {"a", "b"})
        self.assertEqual(st["by_fp"], {"fp": "b"})


if __name__ == "__main__":
    unittest.main()
