"""mac_to_onedrive_backup_notify.sh の単体テスト（アイテム570）。Slack へは送らない。

- 投稿は偽の python（引数を記録するだけ）か、本物の投稿スクリプトの --dry-run で確かめる。
- zsh が無い環境（CI の ubuntu 等）では動かす試験は飛ばし、静的な確認だけ行う。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "mac_to_onedrive_backup_notify.sh"
POSTER = ROOT / "scripts" / "jarvis_slack_webhook_post.py"


class StaticTest(unittest.TestCase):
    def test_no_hardcoded_home(self):
        body = SCRIPT.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"/Users/[^/\s\"']+", body))
        self.assertIsNone(re.search(r"/home/[^/\s\"']+", body))

    def test_usage_in_header(self):
        head = "\n".join(SCRIPT.read_text(encoding="utf-8").splitlines()[:25])
        for key in ["使い方", "--dry-run", "MAC_ONEDRIVE_NOTIFY_CHANNEL", "JARVIS_PYTHON",
                    "MAC_ONEDRIVE_NOTIFY_ENV_FILE"]:
            self.assertIn(key, head)

    def test_backup_still_calls_notify_with_one_message(self):
        # 本体からの呼び出し口（"$NOTIFY" "<本文>"）が変わっていないこと
        body = (ROOT / "scripts" / "mac_to_onedrive_backup.sh").read_text(encoding="utf-8")
        self.assertIn("scripts/mac_to_onedrive_backup_notify.sh", body)
        self.assertRegex(body, r'"\$NOTIFY" "[^"]+"')


@unittest.skipUnless(shutil.which("zsh"), "zsh が無い")
class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.args_log = self.tmp / "py_args.txt"
        fake_py = self.tmp / "fake_python"
        # 引数を1行ずつ記録（本文に空白があっても崩れないように）
        fake_py.write_text(textwrap.dedent(f"""\
            #!/bin/sh
            for a in "$@"; do printf '%s\\n' "$a" >> "{self.args_log}"; done
            echo "--" >> "{self.args_log}"
            """))
        fake_py.chmod(0o755)
        self.fake_py = fake_py
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("MAC_ONEDRIVE_", "SLACK_", "JARVIS_"))}
        self.env.update(HOME=str(self.home), JARVIS_PYTHON=str(fake_py))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self, *args, env=None):
        return subprocess.run(["zsh", str(SCRIPT), *args], env=env or self.env,
                              capture_output=True, text=True, timeout=60)

    def called_args(self):
        return self.args_log.read_text(encoding="utf-8").splitlines()

    def test_default_same_as_before(self):
        r = self.run_script("夜のOneDrive写しが失敗: orca-bots=失敗")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.called_args()
        self.assertEqual(args[0], str(POSTER))
        self.assertEqual(args[1:3], ["--channel", "ops"])
        self.assertEqual(args[3], "--text")
        self.assertEqual(
            args[4],
            "【ops】夜のOneDrive写しが失敗: orca-bots=失敗"
            "（記録: ~/Library/Logs/mac_onedrive_backup/backup.log）",
        )
        self.assertNotIn("--dry-run", args)

    def test_dry_run_flag_and_env(self):
        self.run_script("--dry-run", "x")
        self.assertIn("--dry-run", self.called_args())
        self.args_log.unlink()
        self.run_script("x", env=dict(self.env, MAC_ONEDRIVE_NOTIFY_DRY_RUN="1"))
        self.assertIn("--dry-run", self.called_args())

    def test_green_flag_sets_signal(self):
        # 戻った知らせ（アイテム589）: 本文に「失敗」が入っても 🟢 を明示する
        r = self.run_script("--green", "夜のOneDrive写しが失敗から戻った: 全部 ok")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.called_args()
        i = args.index("--signal")
        self.assertEqual(args[i + 1], "green")
        self.assertTrue(args[4].startswith("【ops】夜のOneDrive写しが失敗から戻った"))

    def test_settings_from_env_file(self):
        envf = self.tmp / "notify.env"
        envf.write_text("MAC_ONEDRIVE_NOTIFY_CHANNEL=report\nMAC_ONEDRIVE_NOTIFY_TAG='【試し】'\n")
        r = self.run_script("x", env=dict(self.env, MAC_ONEDRIVE_NOTIFY_ENV_FILE=str(envf)))
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.called_args()
        self.assertEqual(args[1:3], ["--channel", "report"])
        self.assertTrue(args[4].startswith("【試し】x"))

    def test_missing_message_is_usage_error(self):
        r = self.run_script()
        self.assertEqual(r.returncode, 2)
        self.assertFalse(self.args_log.exists())

    def test_python_fallback_when_default_missing(self):
        env = dict(self.env)
        env.pop("JARVIS_PYTHON")
        # 既定の $HOME/selenium_env/... は偽の HOME に無い → python3 に落ちる。
        # 本物の投稿スクリプトを --dry-run で動かし、送らずに出し方だけ見る。
        env.update(MAC_ONEDRIVE_NOTIFY_DRY_RUN="1",
                   SLACK_WEBHOOK_AI_TEAM_REPORT="https://hooks.slack.invalid/T/B/X",
                   SLACK_WEBHOOK_AI_TEAM_OPS="https://hooks.slack.invalid/T/B/Y",
                   PATH=f"{Path(sys.executable).parent}{os.pathsep}{env.get('PATH', '')}")
        r = self.run_script("試し", env=env)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("dry-run", r.stdout)
        self.assertIn("【ops】試し", r.stdout)


if __name__ == "__main__":
    unittest.main()
