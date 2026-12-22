"""shuhen_auto_open.sh の単体テスト（アイテム570）。本物のサーバ・ブラウザは使わない。

- 設定・URL 組み立ては --dry-run で確かめる。
- 起動済み扱いは、/api/health だけ返す仮サーバをテスト内で立てて確かめる（開くコマンドは偽物）。
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "shuhen_auto_open.sh"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class StaticTest(unittest.TestCase):
    def test_no_hardcoded_home(self):
        for p in (SCRIPT, ROOT / "scripts" / "shuhen_auto_server.py"):
            body = p.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"/Users/[^/\s\"']+", body), p.name)
            self.assertIsNone(re.search(r"/home/[^/\s\"']+", body), p.name)

    def test_no_preset_values_in_script(self):
        # 物件名・住所は設定ファイルへ。スクリプトには県名入りの住所を置かない
        body = SCRIPT.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"(都|道|府|県)[^\s\"']*(市|区|町|村)", body))

    def test_usage_in_header(self):
        head = "\n".join(SCRIPT.read_text(encoding="utf-8").splitlines()[:35])
        for key in ["使い方", "--dry-run", "--no-open", "--preset", "SHUHEN_ENV_FILE",
                    "SHUHEN_PYTHON", "SHUHEN_PRESET_NAME", "SHUHEN_OPEN_CMD", "テスト"]:
            self.assertIn(key, head)


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.envfile = self.tmp / "env"
        self.envfile.write_text("", encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith("SHUHEN_") and k not in ("NAME", "ADDRESS", "TARGET", "COUNT")}
        self.env.update(HOME=str(self.home), SHUHEN_PYTHON=sys.executable,
                        SHUHEN_ENV_FILE=str(self.envfile), SHUHEN_AUTO_PORT=str(_free_port()))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self, *args, **extra):
        env = dict(self.env, **extra)
        return subprocess.run(["bash", str(SCRIPT), *args], env=env, cwd=str(self.tmp),
                              capture_output=True, text=True, timeout=60)

    @staticmethod
    def url_of(out: str) -> str:
        m = re.search(r"^URL: (\S+)$", out, re.M)
        assert m, out
        return m.group(1)


@unittest.skipUnless(shutil.which("bash"), "bash が無い")
class RunTest(_Base):
    def test_help(self):
        r = self.run_script("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("使い方", r.stdout)
        self.assertNotIn("set -euo", r.stdout)

    def test_unknown_arg(self):
        r = self.run_script("--bogus")
        self.assertEqual(r.returncode, 2)
        self.assertIn("--help", r.stderr)

    def test_dry_run_defaults(self):
        r = self.run_script("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        port = self.env["SHUHEN_AUTO_PORT"]
        self.assertEqual(self.url_of(r.stdout), f"http://127.0.0.1:{port}/shuhen-auto.html")
        self.assertIn("/tmp/shuhen_auto_server.log", r.stdout)
        self.assertIn(f"python: {sys.executable}", r.stdout)

    def test_python_fallback_when_default_missing(self):
        env = dict(self.env)
        env.pop("SHUHEN_PYTHON")
        r = subprocess.run(["bash", str(SCRIPT), "--dry-run"], env=env, capture_output=True,
                           text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"python: {shutil.which('python3', path=env.get('PATH'))}", r.stdout)

    def test_preset_from_env_file(self):
        self.envfile.write_text(textwrap.dedent("""\
            SHUHEN_PRESET_NAME="テスト 物件"
            SHUHEN_PRESET_ADDRESS="どこか1-2&3"
            """), encoding="utf-8")
        for flag in ("--preset", "--caramel"):
            r = self.run_script("--dry-run", flag)
            self.assertEqual(r.returncode, 0, r.stderr)
            q = parse_qs(urlparse(self.url_of(r.stdout)).query)
            self.assertEqual(q["name"], ["テスト 物件"])
            self.assertEqual(q["address"], ["どこか1-2&3"])
            self.assertEqual(q["target"], ["ファミリー"])  # 旧 --caramel と同じ既定
            self.assertEqual(q["count"], ["15"])

    def test_preset_missing_config(self):
        r = self.run_script("--dry-run", "--preset")
        self.assertEqual(r.returncode, 2)
        self.assertIn("SHUHEN_PRESET_NAME", r.stderr)

    def test_name_address_env(self):
        r = self.run_script("--dry-run", NAME="A棟", ADDRESS="X町1", TARGET="単身", COUNT="7")
        self.assertEqual(r.returncode, 0, r.stderr)
        q = parse_qs(urlparse(self.url_of(r.stdout)).query)
        self.assertEqual((q["name"], q["address"], q["target"], q["count"]),
                         (["A棟"], ["X町1"], ["単身"], ["7"]))

    def test_count_must_be_number(self):
        r = self.run_script("--dry-run", NAME="A", ADDRESS="B", COUNT="7;rm")
        self.assertNotEqual(r.returncode, 0)

    def test_no_query_without_both(self):
        r = self.run_script("--dry-run", NAME="A")
        self.assertNotIn("?", self.url_of(r.stdout))

    def test_no_open_flag_in_dry_run(self):
        r = self.run_script("--dry-run", "--no-open")
        self.assertIn("開く: しない", r.stdout)
        r = self.run_script("--dry-run", SHUHEN_NO_OPEN="1")
        self.assertIn("開く: しない", r.stdout)


class _Health(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/api/health":
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *a):
        pass


@unittest.skipUnless(shutil.which("bash") and shutil.which("curl"), "bash/curl が無い")
class AlreadyRunningTest(_Base):
    def setUp(self):
        super().setUp()
        self.srv = ThreadingHTTPServer(("127.0.0.1", int(self.env["SHUHEN_AUTO_PORT"])), _Health)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.opened = self.tmp / "opened.txt"
        fake_open = self.tmp / "fake_open"
        fake_open.write_text(f'#!/bin/sh\nprintf "%s\\n" "$1" >> "{self.opened}"\n')
        fake_open.chmod(0o755)
        self.env["SHUHEN_OPEN_CMD"] = str(fake_open)

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def test_reuses_server_and_opens(self):
        r = self.run_script(NAME="A", ADDRESS="B")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("Starting", r.stdout)
        opened = self.opened.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(opened), 1)
        self.assertTrue(opened[0].endswith("/shuhen-auto.html?name=A&address=B"), opened[0])

    def test_no_open_prints_url_only(self):
        r = self.run_script("--no-open")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.opened.exists())
        self.assertIn("/shuhen-auto.html", self.url_of(r.stdout))


if __name__ == "__main__":
    unittest.main()
