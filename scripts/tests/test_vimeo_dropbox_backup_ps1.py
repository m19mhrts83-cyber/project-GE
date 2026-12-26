#!/usr/bin/env python3
"""PowerShell 版 Vimeo 退避（scripts/vimeo_dropbox_backup.ps1）のテスト。

手元に偽の Vimeo API とダウンロード先（127.0.0.1）を立て、pwsh でスクリプトを実際に動かす。
pwsh が無い環境では飛ばす（GitHub の ubuntu ランナーには入っている。PWSH_PATH で場所を指定できる）。
Windows の標準の PowerShell 5.1 でも、vimeo-backup-windows.yml が PWSH_PATH=powershell.exe で同じテストを回す。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "vimeo_dropbox_backup.ps1"
PWSH = os.environ.get("PWSH_PATH") or shutil.which("pwsh")
TOKEN = "fake-token-for-test"

FILES = {"101-src": b"a" * 900, "102-720": b"b" * 200}


class FakeVimeo(BaseHTTPRequestHandler):
    server_version = "fake"
    calls: list[tuple[str, str | None, str | None]] = []
    truncate_once: set[str] = set()
    rate_limit_once: set[str] = set()

    def log_message(self, *a):  # 静かに
        pass

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def videos(self):
        base = f"http://127.0.0.1:{self.server.server_address[1]}"
        return [
            {"uri": "/videos/101", "name": "第1回: 物件選び", "duration": 600, "parent_folder": {"name": "講座A"},
             "download": [
                 {"quality": "hd", "rendition": "1080p", "type": "video/mp4", "size": 300, "width": 1920, "link": f"{base}/dl/101-1080"},
                 {"quality": "source", "rendition": "source", "type": "video/quicktime", "size": 900, "link": f"{base}/dl/101-src"},
             ]},
            {"uri": "/videos/102", "name": "第2回/融資", "duration": 1200, "parent_folder": None,
             "download": [
                 {"quality": "sd", "rendition": "540p", "type": "video/mp4", "size": 100, "width": 960, "link": f"{base}/dl/102-540"},
                 {"quality": "hd", "rendition": "720p", "type": "video/mp4", "size": 200, "width": 1280, "link": f"{base}/dl/102-720"},
             ]},
            {"uri": "/videos/103", "name": "リンク無し", "duration": 60, "parent_folder": None, "download": []},
        ]

    def do_GET(self):
        path = self.path.split("?")[0]
        FakeVimeo.calls.append((path, self.headers.get("Authorization"), self.headers.get("Range")))
        if path.startswith("/dl/"):
            key = path[4:]
            data = FILES[key]
            rng = self.headers.get("Range")
            if key in FakeVimeo.truncate_once:
                FakeVimeo.truncate_once.discard(key)
                data = data[: len(data) // 2]
                self.send_response(200)
            elif rng:
                start = int(rng.split("=")[1].split("-")[0])
                data = data[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(FILES[key]) - 1}/{len(FILES[key])}")
            else:
                self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.headers.get("Authorization") != f"bearer {TOKEN}":
            return self._json({"error": "unauthorized"}, 401)
        vids = self.videos()
        if path == "/me/videos":
            if "page=2" in self.path:
                return self._json({"data": vids[2:], "paging": {"next": None}})
            return self._json({"data": vids[:2], "paging": {"next": "/me/videos?page=2"}})
        vid = path.rsplit("/", 1)[-1]
        if vid in FakeVimeo.rate_limit_once:
            FakeVimeo.rate_limit_once.discard(vid)
            return self._json({"error": "slow down"}, 429)
        for v in vids:
            if v["uri"].endswith("/" + vid):
                return self._json(v)
        self._json({"error": "not found"}, 404)


@unittest.skipUnless(PWSH, "pwsh が無いので PowerShell 版のテストを飛ばす")
class TestPowerShellBackup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeVimeo)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / "保存先"
        FakeVimeo.calls.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def run_ps(self, *args: str, token: str = TOKEN, disk_free: int | None = None) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if not k.startswith("VIMEO")}
        env.update({"VIMEO_API_BASE_FOR_TEST": self.base, "VIMEO_BACKUP_TEST_NO_WAIT": "1", "VIMEO_ACCESS_TOKEN": token})
        if disk_free is not None:
            env["VIMEO_TEST_DISK_FREE"] = str(disk_free)
        return subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-File", str(SCRIPT), *args, "-Dest", str(self.dest)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=180,
        )

    def ok(self, *args: str, **kw) -> str:
        r = self.run_ps(*args, **kw)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn(TOKEN, r.stdout + r.stderr)
        return r.stdout

    def state(self) -> dict:
        return json.loads((self.dest / "_meta" / "state.json").read_text(encoding="utf-8"))["videos"]

    def test_estimate_try1_all_resume_summary(self):
        out = self.ok("-Mode", "estimate")
        self.assertIn("動画 3本", out)
        self.assertIn("元ファイル 1本", out)
        inv = json.loads((self.dest / "_meta" / "inventory.json").read_text(encoding="utf-8"))
        self.assertEqual(inv["summary"]["total_bytes"], 1100)
        self.assertEqual(inv["videos"][0]["relpath"], "講座A/101_第1回_ 物件選び.mov")
        self.assertFalse(any(c[0].startswith("/dl/") for c in FakeVimeo.calls))  # 見積もりではダウンロードしない

        # 1本だけ試す。途中で切れて失敗 → .part が残る
        FakeVimeo.truncate_once.add("101-src")
        self.ok("-Mode", "try1")
        self.assertEqual(self.state()["101"]["status"], "failed")
        self.assertTrue((self.dest / "講座A" / "101_第1回_ 物件選び.mov.part").is_file())

        # もう一度 try1 → 続き（Range）から取り、1本目が済みになる
        FakeVimeo.rate_limit_once.add("101")
        self.ok("-Mode", "try1")
        st = self.state()
        self.assertEqual(st["101"]["status"], "done")
        self.assertNotIn("102", st)
        self.assertIn(("/dl/101-src", None, "bytes=450-"), FakeVimeo.calls)
        self.assertEqual((self.dest / "講座A" / "101_第1回_ 物件選び.mov").read_bytes(), FILES["101-src"])

        # 全部 → 済みは飛ばし、残りと「保存できない」を記録
        out = self.ok("-Mode", "all")
        self.assertIn("保存済みで飛ばした 1本", out)
        st = self.state()
        self.assertEqual(st["102"]["status"], "done")
        self.assertEqual(st["103"]["status"], "no_link")
        self.assertEqual((self.dest / "102_第2回_融資.mp4").read_bytes(), FILES["102-720"])

        out = self.ok("-Mode", "summary")
        self.assertIn("全3本: 済み 2・未了 0・失敗 0・保存できない 1", out)

        # ダウンロード先にはトークンを送らない
        for path, auth, _ in FakeVimeo.calls:
            if path.startswith("/dl/"):
                self.assertIsNone(auth)

    def test_disk_guard_stops(self):
        self.ok("-Mode", "estimate")
        out = self.ok("-Mode", "all", disk_free=1024)
        self.assertIn("空きが足りない", out)
        self.assertFalse((self.dest / "_meta" / "state.json").exists())

    def test_bad_token_message(self):
        r = self.run_ps("-Mode", "estimate", token="wrong")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("401", r.stdout + r.stderr)
        self.assertNotIn("wrong", (r.stdout + r.stderr).replace("正しくない", ""))

    def test_file_has_bom_for_windows_powershell(self):
        # Windows PowerShell 5.1 は BOM の無い UTF-8 を日本語の文字コードとして読み、日本語が化ける
        self.assertTrue(SCRIPT.read_bytes().startswith(b"\xef\xbb\xbf"))


class TestBomWithoutPwsh(unittest.TestCase):
    def test_bom(self):
        self.assertTrue(SCRIPT.read_bytes().startswith(b"\xef\xbb\xbf"))


if __name__ == "__main__":
    unittest.main()
