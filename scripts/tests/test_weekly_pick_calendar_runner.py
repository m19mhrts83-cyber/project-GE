"""launchd/weekly_pick_calendar_runner.sh と scripts/jarvis_weekly_pick_calendar.py のテスト。

本物の Google カレンダー・Supabase・launchctl には触れない（外部送信なし・ブラウザも開かない）。
ランナーは偽の Python（受けた引数・環境変数の有無・作業場所を書き、FAKE_EXIT の終了コードで終わる）と偽の .env で動かす。
Python 側は fetch を差し替え、設定の読み込み・色分け・終了コードだけ確かめる。
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "launchd" / "weekly_pick_calendar_runner.sh"
ZSH = shutil.which("zsh") or "/bin/zsh"
DROP = ("WEEKLY_PICK_CALENDAR", "JARVIS_PRIVATE", "JARVIS_PYTHON", "JARVIS_SUPABASE", "DUMMY_SECRET", "FAKE_EXIT")

sys.path.insert(0, str(REPO / "scripts"))
import jarvis_weekly_pick_calendar as wpc  # noqa: E402


def _base_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(DROP)}


def _fake_python(path: Path, log: Path) -> None:
    path.write_text(
        "#!/bin/sh\n"
        f'echo "args=$*" >> "{log}"\n'
        f'[ -n "$DUMMY_SECRET_KEY" ] && echo "key=set" >> "{log}"\n'
        f'echo "no_browser=$WEEKLY_PICK_CALENDAR_NO_BROWSER" >> "{log}"\n'
        f'echo "cwd=$(pwd)" >> "{log}"\n'
        'exit "${FAKE_EXIT:-0}"\n',
        encoding="utf-8",
    )
    os.chmod(path, 0o755)


@unittest.skipUnless(Path(ZSH).exists(), "zsh が無い")
class RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text("DUMMY_SECRET_KEY=dummy-secret-value\necho leaked-by-source\n", encoding="utf-8")
        self.log = self.d / "called.log"
        self.fake_py = self.d / "fake_python"
        _fake_python(self.fake_py, self.log)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *args: str, base: dict[str, str] | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
        env = _base_env()
        env.update(base if base is not None else {
            "WEEKLY_PICK_CALENDAR_ENV_FILE": str(self.env_file),
            "WEEKLY_PICK_CALENDAR_PYTHON": str(self.fake_py),
        })
        env.update(extra)
        return subprocess.run([ZSH, str(RUNNER), *args], env=env, capture_output=True, text=True,
                              timeout=30, cwd=str(self.d))

    def _get(self, key: str) -> list[str]:
        if not self.log.exists():
            return []
        return [ln[len(key) + 1:] for ln in self.log.read_text(encoding="utf-8").splitlines()
                if ln.startswith(key + "=")]

    def test_default_is_publish_with_no_browser(self):
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._get("args"), [f"{REPO}/scripts/jarvis_weekly_pick_calendar.py --publish"])
        self.assertEqual(self._get("no_browser"), ["1"])
        self.assertEqual(self._get("key"), ["set"])
        self.assertEqual(self._get("cwd"), [str(REPO)])  # どこから呼んでもリポで動く

    def test_env_file_output_and_values_not_leaked(self):
        r = self._run()
        self.assertNotIn("leaked-by-source", r.stdout + r.stderr)
        self.assertNotIn("dummy-secret-value", r.stdout + r.stderr)

    def test_args_passed_through(self):
        self._run("--dry-run")
        self.assertEqual(self._get("args"), [f"{REPO}/scripts/jarvis_weekly_pick_calendar.py --dry-run"])

    def test_no_browser_can_be_turned_off(self):
        self._run(WEEKLY_PICK_CALENDAR_NO_BROWSER="0")
        self.assertEqual(self._get("no_browser"), ["0"])

    def test_exit_code_from_python(self):
        for code in ("2", "3"):
            r = self._run(FAKE_EXIT=code)
            self.assertEqual(r.returncode, int(code))

    def test_disable_by_env(self):
        r = self._run(WEEKLY_PICK_CALENDAR_DISABLE="1")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "disabled"))
        self.assertFalse(self.log.exists())

    def test_disable_by_env_file(self):
        self.env_file.write_text("WEEKLY_PICK_CALENDAR_DISABLE=1\n", encoding="utf-8")
        r = self._run()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "disabled"))
        self.assertFalse(self.log.exists())

    def test_python_from_env_file_and_legacy_name(self):
        self.env_file.write_text(f"JARVIS_PYTHON={self.fake_py}\n", encoding="utf-8")
        r = self._run(base={"WEEKLY_PICK_CALENDAR_ENV_FILE": str(self.env_file)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self._get("args")), 1)

    def test_missing_python_falls_back_to_path_python3(self):
        r = self._run(WEEKLY_PICK_CALENDAR_PYTHON=str(self.d / "nope"), WEEKLY_PICK_CALENDAR_RUNNER_DRY_RUN="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"cmd: \S*python3 ")

    def test_default_python_is_under_home(self):
        home = self.d / "home"
        venv_py = home / "selenium_env" / "venv" / "bin" / "python"
        venv_py.parent.mkdir(parents=True)
        _fake_python(venv_py, self.log)
        r = self._run(base={"WEEKLY_PICK_CALENDAR_ENV_FILE": str(self.d / "none.env"), "HOME": str(home)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self._get("args")), 1)

    def test_runner_dry_run_does_not_call_python(self):
        r = self._run(WEEKLY_PICK_CALENDAR_RUNNER_DRY_RUN="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("読込済み・値は出さない", r.stdout)
        self.assertIn("--publish", r.stdout)
        self.assertFalse(self.log.exists())

    def test_missing_env_file_does_not_stop(self):
        r = self._run(base={"WEEKLY_PICK_CALENDAR_ENV_FILE": str(self.d / "none.env"),
                            "WEEKLY_PICK_CALENDAR_PYTHON": str(self.fake_py)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._get("key"), [])

    def test_runner_has_no_home_absolute_path(self):
        text = RUNNER.read_text(encoding="utf-8")
        self.assertNotRegex(text, r"/Users/[A-Za-z0-9_.-]+")


class PythonTests(unittest.TestCase):
    def _main(self, argv: list[str], env: dict[str, str] | None = None, fetch=None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        clean = {k: v for k, v in os.environ.items() if not k.startswith(DROP)}
        clean.update(env or {})
        fake = fetch or mock.Mock(return_value=[])
        with mock.patch.dict(os.environ, clean, clear=True), mock.patch.object(wpc, "fetch", fake), \
                redirect_stdout(out), redirect_stderr(err):
            code = wpc.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_no_personal_values_in_script(self):
        text = (REPO / "scripts" / "jarvis_weekly_pick_calendar.py").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"[A-Za-z0-9._%+-]+@(?!example\.com|group\.v\.calendar)[A-Za-z0-9.-]+\.[a-z]{2,}")
        self.assertNotRegex(text, r"/Users/[A-Za-z0-9_.-]+")

    def test_family_keywords_from_env(self):
        kw = wpc.family_keywords({"WEEKLY_PICK_CALENDAR_FAMILY_KEYWORDS": " 名前A, ,塾X "})
        self.assertEqual(kw[-2:], ("名前A", "塾X"))
        self.assertEqual(wpc.classify("名前A 歯医者", kw), "family")
        self.assertEqual(wpc.classify("保護者会（学校）", wpc.family_keywords({})), "family")
        self.assertEqual(wpc.classify("打合せ", kw), "event")

    def test_window_and_slim(self):
        self.assertEqual(wpc.window(date(2026, 12, 21)), (date(2026, 12, 21), date(2027, 1, 10)))  # 月曜
        self.assertEqual(wpc.window(date(2026, 12, 20)), (date(2026, 12, 20), date(2027, 1, 10)))  # 日曜
        self.assertIsNone(wpc.slim({"status": "cancelled"}, "event"))
        row = wpc.slim({"summary": "x", "start": {"dateTime": "2026-12-22T01:00:00+00:00"},
                        "end": {"dateTime": "2026-12-22T02:00:00+00:00"}}, "event")
        self.assertEqual((row["date"], row["start"], row["end"]), ("2026-12-22", "10:00", "11:00"))

    def test_settings_passed_to_fetch(self):
        fake = mock.Mock(return_value=[])
        code, _, _ = self._main(["--dry-run"], {"WEEKLY_PICK_CALENDAR_LOGIN_HINT": "someone@example.com",
                                                "WEEKLY_PICK_CALENDAR_ID": "cal-x",
                                                "WEEKLY_PICK_CALENDAR_NO_BROWSER": "1"}, fake)
        self.assertEqual(code, 0)
        args, kwargs = fake.call_args
        self.assertEqual(args[1], "someone@example.com")
        self.assertEqual(kwargs, {"calendar_id": "cal-x", "allow_browser": False})

    def test_defaults_without_settings(self):
        fake = mock.Mock(return_value=[])
        self._main(["--dry-run"], {}, fake)
        args, kwargs = fake.call_args
        self.assertIsNone(args[1])
        self.assertEqual(kwargs, {"calendar_id": "primary", "allow_browser": True})

    def test_publish_without_supabase_env_exits_2_before_fetch(self):
        fake = mock.Mock(return_value=[])
        code, _, err = self._main(["--publish"], {}, fake)
        self.assertEqual(code, wpc.EXIT_CONFIG)
        self.assertIn("JARVIS_SUPABASE_URL", err)
        fake.assert_not_called()

    def test_auth_required_exits_3(self):
        fake = mock.Mock(side_effect=wpc.AuthRequired("token が無い"))
        code, _, err = self._main(["--dry-run", "--no-browser"], {}, fake)
        self.assertEqual(code, wpc.EXIT_AUTH)
        self.assertIn("認可し直し", err)

    def test_fetch_maps_no_browser_error_to_auth_required(self):
        gcc = types.ModuleType("google_calendar_create")

        def _load(**kw):
            self.assertFalse(kw["allow_browser"])
            raise PermissionError("要認可")

        gcc._load_credentials = _load
        disc = types.ModuleType("googleapiclient.discovery")
        disc.build = mock.Mock()
        with mock.patch.dict(sys.modules, {"google_calendar_create": gcc, "googleapiclient": types.ModuleType("g"),
                                           "googleapiclient.discovery": disc}):
            with self.assertRaises(wpc.AuthRequired):
                wpc.fetch(date(2026, 12, 21), None, allow_browser=False)
        disc.build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
