"""jarvis_gmail_token_health.py のテスト（ネット・画面・本物の token なし）。

token は一時フォルダの架空の物。Google へつなぐ自己修復は偽物に差し替え、.env も読まない。
自己修復そのものは test_gmail_token_self_heal_20261110.py が見る。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shlex
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_gmail_token_health as mod  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

FULL = list(mod.GMAIL_SCOPES_215)
READ_MODIFY = FULL[:2]
CALENDAR = ["https://www.googleapis.com/auth/calendar.events"]
SECRET = "SECRET-VALUE"
EMAIL = "admin@example.com"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.repo = self.home / "git-repos"
        self.manual = self.repo / "manual"
        self.manual.mkdir(parents=True)
        self.extra = self.repo / "mail_automation" / "token_estate.json"
        self.extra.parent.mkdir()
        self.state = self.repo / ".jarvis_state" / "gmail_token_health.json"
        self.conf = {}
        self.heal = mock.Mock(return_value=False)
        env = {k: v for k, v in os.environ.items() if not k.startswith("JARVIS_GMAIL_TOKEN_")}
        env["HOME"] = str(self.home)
        for patcher in (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(mod, "REPO", self.repo),
            mock.patch.object(mod, "MANUAL", self.manual),
            mock.patch.object(mod, "STATE_PATH", self.state),
            mock.patch.object(mod, "EXTRA_TOKENS", (("estate_mail_automation", self.extra),)),
            mock.patch.object(mod, "heal_token_scopes_via_refresh", self.heal),
            mock.patch.object(mod, "personal_value", side_effect=lambda key: self.conf.get(key, "")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def put(self, name, scopes, *, refresh=True):
        path = self.extra if name == "extra" else self.manual / name
        record = {"token": SECRET, "scopes": scopes}
        if refresh:
            record["refresh_token"] = SECRET
        path.write_text(json.dumps(record))
        return path

    def run_main(self, *argv):
        """(終了コード, 標準出力)。秘密が出ていないことも毎回見る。"""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["health", *argv]):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = mod.main()
        self.assertNotIn(SECRET, out.getvalue() + err.getvalue())
        return code, out.getvalue()

    def saved(self):
        return json.loads(self.state.read_text())


class CommandTests(Base):
    def test_defaults_keep_the_former_text(self):
        self.assertEqual(
            mod.reauth_command("token_m19m.json"),
            "cd ~/git-repos/manual && "
            'export YORITOORI_BASE_PATH="$HOME/Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部/'
            'C2_ルーティン作業/26_パートナー社への相談" && '
            "export GMAIL_TOKEN_PATHS=token_m19m.json && "
            "~/selenium_env/venv/bin/python gmail_to_yoritoori.py --include-read",
        )
        self.assertEqual(
            mod.reauth_estate_send_command(),
            "cd ~/git-repos/manual && ~/selenium_env/venv/bin/python reauth_estate_gmail_send.py",
        )

    def test_settings_replace_paths(self):
        self.conf = {"JARVIS_ONEDRIVE_ROOT": "~/drive", "JARVIS_PYTHON_MAC": "$HOME/py/bin/python"}
        cmd = mod.reauth_command("t.json")
        self.assertIn('"$HOME/drive/215_', cmd)
        self.assertIn("~/py/bin/python gmail_to", cmd)
        self.conf["YORITOORI_BASE_PATH"] = "/data/partners"
        self.assertIn("YORITOORI_BASE_PATH=/data/partners &&", mod.reauth_command("t.json"))

    def test_symbols_are_quoted_for_the_shell(self):
        for raw in ('/a b/$x`"\\y', "/a'b/c&d"):
            quoted = mod._shell_path(Path(raw))
            self.assertEqual(shlex.split(quoted.replace("\\$", "$").replace("\\`", "`")), [raw])

    def test_calendar_hint(self):
        self.assertEqual(mod.calendar_reauth_hint(), "google_calendar_create.py --auth-console")
        self.conf["GMAIL_ADMIN_EMAIL"] = EMAIL
        self.assertTrue(mod.calendar_reauth_hint().endswith(f" --login-hint {EMAIL}"))

    def test_private_env_and_environment_override(self):
        private = self.home / "personal.env"
        private.write_text(
            'GMAIL_ADMIN_EMAIL=admin@example.com\n'
            'YORITOORI_BASE_PATH="/data/partner files"\n'
            'JARVIS_PYTHON_MAC="/data/python env/bin/python"\n',
            encoding="utf-8",
        )
        with mock.patch.object(mod, "personal_value", personal_value):
            with mock.patch.dict(os.environ, {"JARVIS_ENV_FILE": str(private),
                                             "GMAIL_ADMIN_EMAIL": "", "YORITOORI_BASE_PATH": "",
                                             "JARVIS_PYTHON_MAC": ""}):
                self.assertTrue(mod.calendar_reauth_hint().endswith(EMAIL))
                command = mod.reauth_command("t.json")
                self.assertIn('YORITOORI_BASE_PATH="/data/partner files"', command)
                self.assertIn('"/data/python env/bin/python" gmail_to', command)
                with mock.patch.dict(os.environ, {"GMAIL_ADMIN_EMAIL": "override@example.com"}):
                    self.assertTrue(mod.calendar_reauth_hint().endswith("override@example.com"))

    def test_login_hint_is_one_shell_argument(self):
        self.conf["GMAIL_ADMIN_EMAIL"] = "account name@example.com"
        self.assertEqual(shlex.split(mod.calendar_reauth_hint())[-1], self.conf["GMAIL_ADMIN_EMAIL"])


class HealthTests(Base):
    def test_missing_files_are_not_issues(self):
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(out.count(": なし"), len(mod.TOKENS) + 1)
        self.assertIn("判定: 取込・送信に必要な token は OK", out)

    def test_full_scopes_are_ok_without_google(self):
        self.put("token_estate.json", FULL)
        self.put("extra", FULL)
        self.put("token_calendar.json", CALENDAR)
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("- estate (token_estate.json): OK · refresh=あり · scopes=3", out)
        self.assertIn("(mail_automation/token_estate.json): OK", out)
        self.heal.assert_not_called()

    def test_estate_without_send(self):
        self.put("token_estate.json", READ_MODIFY)
        code, out = self.run_main("--json")
        data = json.loads(out)
        self.assertEqual((code, data["issues"], data["estate_send_missing"]), (1, ["estate_send"], True))
        text = "\n".join(data["lines"])
        self.assertIn("不足: gmail.send", text)
        self.assertIn(mod.reauth_estate_send_command(), text)

    def test_other_tokens_show_their_command(self):
        self.put("token_m19m.json", READ_MODIFY)
        self.put("extra", READ_MODIFY)
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn(mod.reauth_command("token_m19m.json"), out)
        self.assertIn(f"reauth_estate_gmail_send.py --token {mod._shell_path(self.extra)}", out)

    def test_missing_refresh_token_is_an_issue(self):
        self.put("token_jarvis.json", FULL, refresh=False)
        self.assertEqual(json.loads(self.run_main("--json")[1])["issues"], ["jarvis"])

    def test_calendar_without_scope(self):
        self.conf["GMAIL_ADMIN_EMAIL"] = EMAIL
        self.put("token_calendar.json", FULL)
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn(f"再認証: google_calendar_create.py --auth-console --login-hint {EMAIL}", out)

    def test_broken_file(self):
        (self.manual / "token_m19m.json").write_text("{" + SECRET)
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("- m19m: 読取失敗", out)

    def test_self_heal_success_and_stop(self):
        self.put("token_m19m.json", READ_MODIFY)
        with mock.patch.dict(os.environ, {"JARVIS_GMAIL_TOKEN_SELF_HEAL": "0"}):
            self.assertEqual(self.run_main()[0], 1)
        self.heal.assert_not_called()
        self.heal.side_effect = lambda *_: bool(self.put("token_m19m.json", FULL))
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("自動で直しました", out)


class OutputTests(Base):
    def test_disabled_by_env_or_state_and_force(self):
        self.put("token_m19m.json", READ_MODIFY)
        with mock.patch.dict(os.environ, {"JARVIS_GMAIL_TOKEN_HEALTH_DISABLE": "1"}):
            self.assertEqual(self.run_main(), (0, ""))
            self.assertEqual(json.loads(self.run_main("--json")[1]), {"disabled": True, "issues": []})
            self.assertEqual(self.run_main("--force")[0], 1)
        self.state.write_text('{"disabled": true}')
        self.assertEqual(self.run_main(), (0, ""))

    def test_quiet_ok(self):
        self.assertEqual(self.run_main("--quiet-ok", "--mark-prompted"), (0, ""))
        self.assertTrue(self.saved()["last_prompted_at"])
        self.put("token_m19m.json", READ_MODIFY)
        self.assertIn("要再同意", self.run_main("--quiet-ok")[1])

    def test_same_result_is_suppressed_until_cooldown(self):
        self.put("token_m19m.json", READ_MODIFY)
        self.assertTrue(self.run_main("--mark-prompted")[1])
        self.assertEqual(self.run_main("--mark-prompted"), (1, ""))
        self.assertTrue(self.run_main("--force")[1])
        self.assertTrue(self.run_main("--json")[1])
        later = mod._now() + timedelta(hours=mod.PROMPT_COOLDOWN_HOURS_NG, minutes=1)
        with mock.patch.object(mod, "_now", return_value=later):
            self.assertTrue(self.run_main()[1])

    def test_changed_result_is_shown(self):
        self.run_main("--mark-prompted")
        self.put("token_m19m.json", READ_MODIFY)
        self.assertTrue(self.run_main()[1])

    def test_ng_history_keeps_seven_days(self):
        self.put("token_m19m.json", READ_MODIFY)
        self.state.parent.mkdir()
        old = (mod._now() - timedelta(days=8)).isoformat()
        self.state.write_text(json.dumps({"ng_events": [{"at": old, "issues": ["x"]}]}))
        self.assertEqual(json.loads(self.run_main("--json")[1])["ng_count_7d"], 1)
        self.assertEqual([e["issues"] for e in self.saved()["ng_events"]], [["m19m"]])


if __name__ == "__main__":
    unittest.main()
