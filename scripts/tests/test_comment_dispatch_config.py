#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/jarvis_comment_dispatch.py の設定・秘密の読込・dry-run のテスト。

外へはつながない（urllib と subprocess はモック）。本物の Slack・Todoist・Supabase に触らない。
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
TARGET = SCRIPTS / "jarvis_comment_dispatch.py"
sys.path.insert(0, str(SCRIPTS))

DUMMY_URL = "https://example.invalid"
DUMMY_KEY = "dummy-service-key-do-not-print"


def _load():
    spec = importlib.util.spec_from_file_location("jarvis_comment_dispatch_cfgtest", TARGET)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cd = _load()

# テスト中は外の環境変数に左右されないよう、関係する名前を落とす
_DROP_PREFIX = ("JARVIS_", "NEXT_PUBLIC_SUPABASE", "DUMMY_")


def _clean_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(_DROP_PREFIX)}
    env.update(extra)
    return env


class _FakeResp:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode("utf-8") if payload is not None else b""

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class SourceHygieneTests(unittest.TestCase):
    def test_no_home_absolute_path(self):
        src = TARGET.read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)
        self.assertNotIn("/home/", src)

    def test_no_email_literal(self):
        import re

        src = TARGET.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", src))


class ResolvePythonTests(unittest.TestCase):
    def test_explicit_jarvis_python_with_tilde(self):
        with mock.patch.dict(os.environ, _clean_env(JARVIS_PYTHON="~/venv/bin/python"), clear=True):
            self.assertEqual(cd.resolve_python(), Path.home() / "venv" / "bin" / "python")

    def test_home_venv_when_exists(self):
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "python"
            fake.write_text("", encoding="utf-8")
            with mock.patch.dict(os.environ, _clean_env(), clear=True), mock.patch.object(cd, "_MAC_PY", fake):
                self.assertEqual(cd.resolve_python(), fake)

    def test_fallback_to_current_python(self):
        missing = Path("/nonexistent/venv/bin/python")
        with mock.patch.dict(os.environ, _clean_env(), clear=True), mock.patch.object(cd, "_MAC_PY", missing):
            self.assertEqual(cd.resolve_python(), Path(sys.executable))

    def test_default_is_under_home(self):
        self.assertEqual(cd._MAC_PY, Path.home() / "selenium_env" / "venv" / "bin" / "python")


class LoadPrivateEnvTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.env_file = self.d / "private.env"
        self.env_file.write_text(
            "# comment\n"
            "DUMMY_A=plain\n"
            "export DUMMY_B=\"quoted value\"\n"
            "DUMMY_C='single'\n"
            "DUMMY_KEEP=from-file\n"
            "not a pair\n"
            f"DUMMY_SECRET={DUMMY_KEY}\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_fills_missing_only_and_prints_nothing(self):
        env = _clean_env(JARVIS_PRIVATE_ENV_FILE=str(self.env_file), DUMMY_KEEP="from-env")
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            state = cd.load_private_env()
            self.assertEqual(os.environ["DUMMY_A"], "plain")
            self.assertEqual(os.environ["DUMMY_B"], "quoted value")
            self.assertEqual(os.environ["DUMMY_C"], "single")
            self.assertEqual(os.environ["DUMMY_KEEP"], "from-env")  # 上書きしない
            self.assertEqual(os.environ["DUMMY_SECRET"], DUMMY_KEY)
        self.assertEqual(state, "loaded(4 keys)")
        self.assertEqual(out.getvalue(), "")

    def test_explicit_missing_file_does_not_fall_back(self):
        env = _clean_env(JARVIS_PRIVATE_ENV_FILE=str(self.d / "nope.env"))
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(cd.load_private_env(), "none")
            self.assertNotIn("DUMMY_A", os.environ)

    def test_disabled(self):
        env = _clean_env(
            JARVIS_PRIVATE_ENV_FILE=str(self.env_file),
            JARVIS_COMMENT_DISPATCH_ENV_FILE_DISABLE="1",
        )
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(cd.load_private_env(), "disabled")
            self.assertNotIn("DUMMY_A", os.environ)

    def test_default_candidates_repo_then_home(self):
        with mock.patch.dict(os.environ, _clean_env(), clear=True):
            cands = cd._private_env_candidates()
        self.assertEqual(cands[0], cd.REPO / ".env.jarvis_private")
        self.assertEqual(cands[1], Path.home() / "git-repos" / ".env.jarvis_private")


class MainRunTests(unittest.TestCase):
    """main() を外部通信なしで回す。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.state = self.d / "state" / "comment_dispatch.json"
        self.calls: list[list[str]] = []
        self.requests: list[tuple[str, str, bytes | None]] = []
        self.dispatch_child_rc = 0

    def tearDown(self):
        self._tmp.cleanup()

    def _fake_run(self, cmd, *a, **kw):
        call = list(cmd) if isinstance(cmd, (list, tuple)) else [str(cmd)]
        self.calls.append(call)
        rc = self.dispatch_child_rc if any(str(part).endswith("jarvis_dispatch_launch.py") for part in call) else 0
        return mock.Mock(returncode=rc, stdout="", stderr="")

    def _fake_urlopen(self, notes):
        def _open(req, timeout=None):
            self.requests.append((req.get_method(), req.full_url, req.data))
            if req.get_method() == "GET" and "todoist_webhook_events" in req.full_url:
                return _FakeResp(notes)
            if req.get_method() == "GET":
                return _FakeResp([])
            return _FakeResp(None)

        return _open

    def _run_main(self, argv, env, notes=None):
        out = io.StringIO()
        err = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(cd, "STATE", self.state), \
                mock.patch.object(cd, "EXAMPLE", self.d / "no_example.json"), \
                mock.patch.object(cd.subprocess, "run", side_effect=self._fake_run), \
                mock.patch.object(cd.urllib.request, "urlopen", side_effect=self._fake_urlopen(notes or [])), \
                mock.patch.object(sys, "argv", ["jarvis_comment_dispatch.py", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cd.main()
        return rc, out.getvalue() + err.getvalue()

    def _env(self, **extra):
        base = {
            "JARVIS_COMMENT_DISPATCH_QUIET_DISABLE": "1",
            "JARVIS_PRIVATE_ENV_FILE": str(self.d / "missing.env"),
            "JARVIS_PYTHON": "/fake/python",
        }
        base.update(extra)
        return _clean_env(**base)

    def test_dry_run_without_creds_touches_nothing(self):
        rc, out = self._run_main(["--dry-run"], self._env())
        self.assertEqual(rc, 0)
        self.assertEqual(self.requests, [])
        # dry-run で実際に起動するのは 611 配車の --dry-run だけ（従来どおり）
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.calls[0][1].endswith("jarvis_dispatch_launch.py"))
        self.assertEqual(self.calls[0][2:], ["--dry-run"])
        self.assertEqual(self.calls[0][0], "/fake/python")
        self.assertFalse(self.state.exists())
        self.assertIn("# dry-run: state not saved", out)

    def test_dry_run_with_creds_reads_only_and_hides_secret(self):
        env_file = self.d / "private.env"
        env_file.write_text(
            f"JARVIS_SUPABASE_URL={DUMMY_URL}\nJARVIS_SUPABASE_SERVICE_ROLE_KEY={DUMMY_KEY}\n",
            encoding="utf-8",
        )
        notes = [
            {
                "id": 1,
                "event_data": {"item_id": "t1", "content": "方針どうする？", "item": {"content": "見本タスク"}},
                "initiator": {"full_name": "見本"},
            }
        ]
        env = self._env(JARVIS_PRIVATE_ENV_FILE=str(env_file), JARVIS_COMMENT_DISPATCH_611="0")
        rc, out = self._run_main(["--dry-run"], env, notes=notes)
        self.assertEqual(rc, 0)
        self.assertTrue(self.requests)
        self.assertTrue(all(m == "GET" for m, _u, _b in self.requests), self.requests)
        self.assertTrue(all(u.startswith(DUMMY_URL) for _m, u, _b in self.requests))
        self.assertEqual(self.calls, [])  # 611 を止めたので副次の起動なし
        self.assertNotIn(DUMMY_KEY, out)
        self.assertIn("loaded(2 keys)", out)
        self.assertIn("# dry-run slack #report", out)
        self.assertIn("見本タスク", out)
        self.assertFalse(self.state.exists())

    def test_apply_writes_heartbeat_and_state_with_mocks(self):
        env = self._env(
            JARVIS_SUPABASE_URL=DUMMY_URL,
            JARVIS_SUPABASE_SERVICE_ROLE_KEY=DUMMY_KEY,
        )
        rc, out = self._run_main(["--apply", "--no-slack"], env)
        self.assertEqual(rc, 0)
        posts = [u for m, u, _b in self.requests if m == "POST"]
        self.assertTrue(any("sync_meta" in u for u in posts))
        scripts = [Path(c[1]).name for c in self.calls]
        self.assertEqual(
            scripts,
            [
                "jarvis_slack_report_fb_poll.py",
                "jarvis_todoist_event_reconcile.py",
                "jarvis_todoist_webhook_handle.py",
                "jarvis_dispatch_launch.py",
            ],
        )
        self.assertTrue(self.state.is_file())
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["last_path"], "mac")
        self.assertNotIn(DUMMY_KEY, out)

    def test_dispatch_failure_is_recorded_and_later_processing_continues(self):
        self.dispatch_child_rc = 2
        rc, out = self._run_main(["--apply", "--no-slack"], self._env())
        self.assertEqual(rc, 0)  # 317 completes its independent follow-up work
        scripts = [Path(c[1]).name for c in self.calls]
        self.assertIn("jarvis_todoist_webhook_handle.py", scripts)
        self.assertIn("jarvis_dispatch_launch.py", scripts)
        saved = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(saved["last_summary"]["dispatch_rc"], 2)
        self.assertIn("soft-fail dispatch_rc=2", out)

    def test_disabled_exits_early(self):
        rc, out = self._run_main(["--apply"], self._env(JARVIS_COMMENT_DISPATCH_DISABLE="1"))
        self.assertEqual(rc, 0)
        self.assertIn("disabled", out)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.requests, [])

    def test_state_path_env_override(self):
        with mock.patch.dict(
            os.environ, _clean_env(JARVIS_COMMENT_DISPATCH_STATE="~/x/state.json"), clear=True
        ):
            mod = _load()
        self.assertEqual(mod.STATE, Path.home() / "x" / "state.json")


if __name__ == "__main__":
    unittest.main()
