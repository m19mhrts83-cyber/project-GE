"""jarvis_zaim_bank_notify.py のテスト（起票・ネット・ブラウザなし）。

subprocess.run は必ず差し替える。設定と状態は一時フォルダに置き、口座名はすべて架空。
"""
from __future__ import annotations

import importlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import jarvis_personal_config  # noqa: E402

NAME = "jarvis_zaim_bank_notify"
ENV_KEYS = ("JARVIS_ZAIM_BANK_SYNC_CFG", "JARVIS_ZAIM_STATE_DIR", "JARVIS_PYTHON_MAC")


def load_module(env: dict[str, str]):
    """パスは import 時に決まるので、環境変数を差し替えて読み直す。"""
    clean = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
    with mock.patch.dict(os.environ, {**clean, **env}, clear=True):
        sys.modules.pop(NAME, None)
        mod = importlib.import_module(NAME)
    sys.modules.pop(NAME, None)
    return mod


class PathTests(unittest.TestCase):
    def test_defaults_are_repo_relative(self):
        m = load_module({})
        self.assertEqual(m.CFG_PATH, SCRIPTS.parent / "config" / "zaim_bank_sync_watch.yaml")
        self.assertEqual(m.BANK_STATE, SCRIPTS.parent / ".jarvis_state" / "zaim_bank_sync.json")
        self.assertEqual(m.AUTO_STATE, SCRIPTS.parent / ".jarvis_state" / "zaim_bank_auto.json")

    def test_env_overrides_and_tilde(self):
        m = load_module(
            {"JARVIS_ZAIM_BANK_SYNC_CFG": "/fake/c.yaml", "JARVIS_ZAIM_STATE_DIR": "~/fake_state"}
        )
        self.assertEqual(m.CFG_PATH, Path("/fake/c.yaml"))
        self.assertEqual(m.BANK_STATE, Path.home() / "fake_state" / "zaim_bank_sync.json")

    def test_no_home_path_in_code(self):
        self.assertNotIn("/Users/", (SCRIPTS / f"{NAME}.py").read_text(encoding="utf-8"))

    def test_python_order(self):
        m = load_module({})
        with tempfile.TemporaryDirectory() as d:
            home, value = Path(d), {"v": ""}
            with mock.patch.object(m.Path, "home", return_value=home), mock.patch.object(
                jarvis_personal_config, "personal_value", side_effect=lambda k: value["v"]
            ):
                self.assertEqual(m.task_python(), sys.executable)
                default = home / "selenium_env" / "venv" / "bin" / "python"
                default.parent.mkdir(parents=True)
                default.write_text("")
                self.assertEqual(m.task_python(), str(default))
                own = home / "own_python"
                own.write_text("")
                value["v"] = str(own)
                self.assertEqual(m.task_python(), str(own))
                value["v"] = str(home / "none")
                self.assertEqual(m.task_python(), sys.executable)


class MainTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.cfg = self.dir / "cfg.yaml"
        self.write_cfg("enabled: true, lane: lane_x, label: 'L1,L2', dedupe_days: 5")
        self.m = load_module(
            {"JARVIS_ZAIM_BANK_SYNC_CFG": str(self.cfg), "JARVIS_ZAIM_STATE_DIR": str(self.dir)}
        )
        for p in (
            mock.patch.object(self.m, "task_python", return_value="fake_python"),
            mock.patch.object(
                self.m.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 0, '{"ok": true, "id": "T1"}\n', ""),
            ),
        ):
            self.run = p.start()  # 最後に入るのは subprocess.run
            self.addCleanup(p.stop)

    def write_cfg(self, body: str):
        self.cfg.write_text(f"todoist_notify: {{{body}}}\n", encoding="utf-8")

    def write_stale(self, *rows):
        self.m.BANK_STATE.write_text(
            json.dumps({"stale": list(rows), "summary": "架空の要約"}), encoding="utf-8"
        )

    def call(self, *argv: str):
        out = io.StringIO()
        with redirect_stdout(out):
            code = self.m.main(list(argv))
        return code, json.loads(out.getvalue())

    def opt(self, cmd: list[str], name: str) -> str:
        return cmd[cmd.index(name) + 1]

    def auto(self):
        return json.loads(self.m.AUTO_STATE.read_text(encoding="utf-8"))

    def test_nothing_to_notify(self):
        self.assertEqual(self.call(), (0, {"ok": True, "skipped": "nothing_to_notify"}))
        self.run.assert_not_called()

    def test_disabled_by_config_and_force(self):
        self.write_cfg("enabled: false")
        self.write_stale({"label": "架空A"})
        self.assertEqual(self.call()[1]["skipped"], "todoist_notify.disabled")
        self.run.assert_not_called()
        self.call("--force")
        self.run.assert_called_once()

    def test_stale_creates_task_and_records(self):
        self.m.AUTO_STATE.write_text(json.dumps({"attempts": {"架空A": {"ok": True}}}), encoding="utf-8")
        self.write_stale({"label": "架空B"}, {"match": "架空A"})
        self.assertEqual(self.call()[0], 0)
        cmd = self.run.call_args.args[0]
        self.assertEqual(
            cmd[:3], ["fake_python", str(SCRIPTS / "jarvis_todoist_api.py"), "create-task"]
        )
        self.assertEqual(self.opt(cmd, "--lane"), "lane_x")
        self.assertEqual(self.opt(cmd, "--label"), "L1,L2")
        self.assertEqual(self.opt(cmd, "--status"), "オーナー確認")
        self.assertEqual(self.opt(cmd, "--title"), "[Zaim] stale_persist · 架空B, 架空A")
        self.assertIn("bank_summary=架空の要約", self.opt(cmd, "--note"))
        auto = self.auto()
        self.assertEqual(auto["attempts"], {"架空A": {"ok": True}})  # 更新側の記録は消さない
        self.assertEqual(auto["last_todoist"]["task_id"], "T1")
        self.assertEqual(auto["last_todoist"]["fingerprint"], "stale_persist|架空A|架空B")

    def test_defaults_when_config_is_empty(self):
        self.cfg.write_text("", encoding="utf-8")
        self.call("--reason", "session_expired")
        cmd = self.run.call_args.args[0]
        self.assertEqual(self.opt(cmd, "--lane"), "ai_raimo")
        self.assertEqual(self.opt(cmd, "--label"), "要Jarvis連携,quick")
        self.assertEqual(self.opt(cmd, "--title"), "[Zaim] 銀行連携要対応: session_expired")

    def test_accounts_arg_wins_over_stale(self):
        self.write_stale({"label": "架空A"})
        self.call("--reason", "otp_required", "--accounts", " 架空C , ,架空D")
        self.assertEqual(self.auto()["last_todoist"]["accounts"], ["架空C", "架空D"])

    def test_second_run_is_deduped_unless_changed_or_forced(self):
        self.write_stale({"label": "架空A"})
        self.call()
        self.assertEqual(self.call()[1]["skipped"], "dedupe")
        self.assertEqual(self.run.call_count, 1)
        self.call("--force")
        self.assertEqual(self.run.call_count, 2)
        self.write_stale({"label": "架空B"})
        self.call()
        self.assertEqual(self.run.call_count, 3)

    def test_dedupe_window(self):
        def skip(at, days=5):
            return self.m.should_skip_dedupe({"last_todoist": {"fingerprint": "f", "at": at}}, "f", days)

        def ago(days):
            return (datetime.now(self.m.JST) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S%z")

        self.assertTrue(skip(ago(4)))
        self.assertFalse(skip(ago(6)))
        self.assertTrue(skip(ago(0.5), days=0))  # 最短は1日
        self.assertFalse(skip(""))
        self.assertFalse(skip("こわれた日時です。。。"))

    def test_dry_run_neither_creates_nor_records(self):
        self.write_stale({"label": "架空A"})
        code, out = self.call("--dry-run")
        self.assertEqual((code, out["dry_run"], out["cmd"][0]), (0, True, "create-task"))
        self.run.assert_not_called()
        self.assertFalse(self.m.AUTO_STATE.exists())

    def test_failed_create_returns_code_and_does_not_record(self):
        self.run.return_value = subprocess.CompletedProcess([], 2, '{"ok": false}', "")
        self.write_stale({"label": "架空A"})
        self.assertEqual(self.call()[0], 2)
        self.assertFalse(self.m.AUTO_STATE.exists())

    def test_broken_state_is_treated_as_empty(self):
        self.m.BANK_STATE.write_text("{", encoding="utf-8")
        self.assertEqual(self.call()[1]["skipped"], "nothing_to_notify")


if __name__ == "__main__":
    unittest.main()
