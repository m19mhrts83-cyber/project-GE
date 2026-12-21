"""requests の使い方の試験（アイテム570・requests 2.32.5→2.34.2 の還元）。

1. リポの Python（試験を除く）で requests の get/post/put/patch/delete/request/head を呼ぶ所は、
   すべて timeout を渡している（無いと相手が黙った時に止まったままになる）。verify=False も無い。
2. 物件一次判定のハザードのタイルは Session を使い回し、一時的な 502/503/504 は GET を2回まで取り直す。
   取り直しても駄目なら 503 のまま返り、TileReader は「読めなかった」に数える。

CI は 3.9 では 2.32.5、3.14 では 2.34.x が入るので、両方の版で同じ試験が通ることを見る。
"""
from __future__ import annotations

import ast
import http.server
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

try:
    import requests  # noqa: F401

    HAVE_REQUESTS = True
except ImportError:  # pragma: no cover - CI では入れている
    HAVE_REQUESTS = False

METHODS = {"get", "post", "put", "patch", "delete", "request", "head", "options"}
RECEIVER_HINTS = ("requests", "session", "sess", "transport", "http", "getter")


def _tracked_py_files() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z", "*.py"], cwd=REPO, capture_output=True, check=True, timeout=30
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [REPO / p for p in out.decode("utf-8").split("\0") if p]


def _uses_requests(src: str) -> bool:
    return "import requests" in src or "from requests" in src


def _calls_without_timeout(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, OSError):
        return []
    bad = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr not in METHODS:
            continue
        receiver = ast.unparse(node.func.value).lower()
        if not any(h in receiver for h in RECEIVER_HINTS):
            continue
        kws = {k.arg for k in node.keywords}
        if "timeout" in kws or None in kws:  # **opts で渡す所は中身を目で確かめた
            continue
        bad.append(f"{path.relative_to(REPO)}:{node.lineno}")
    return bad


class RepoUsageTest(unittest.TestCase):
    def setUp(self) -> None:
        files = _tracked_py_files()
        if not files:
            self.skipTest("git ls-files が使えない")
        self.files = [
            f
            for f in files
            if "tests" not in f.relative_to(REPO).parts and f.exists() and _uses_requests(f.read_text(encoding="utf-8", errors="replace"))
        ]

    def test_found_some_users(self) -> None:
        self.assertGreaterEqual(len(self.files), 10)

    def test_every_call_has_timeout(self) -> None:
        bad = [b for f in self.files for b in _calls_without_timeout(f)]
        self.assertEqual(bad, [], "timeout の無い requests 呼び出し")

    def test_no_verify_false(self) -> None:
        bad = []
        for f in self.files:
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.keyword) and node.arg == "verify":
                    if isinstance(node.value, ast.Constant) and node.value.value is False:
                        bad.append(f"{f.relative_to(REPO)}:{node.value.lineno}")
        self.assertEqual(bad, [])


@unittest.skipUnless(HAVE_REQUESTS, "requests が無い")
class TileSessionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import jarvis_property_gate_precheck as pc

        cls.pc = pc
        cls.hits = 0
        fails = {"n": 0}
        test = cls

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                test.hits += 1
                if test.hits <= fails["n"]:
                    self.send_response(503)
                else:
                    self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *args) -> None:  # noqa: D401
                pass

        cls.fails = fails
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def _session(self):
        s = self.pc._tile_session()
        s.mount("http://", s.get_adapter("https://example.invalid"))  # 試験だけ http に同じ取り直しを付ける
        return s

    def test_retry_settings(self) -> None:
        retry = self.pc._tile_session().get_adapter("https://example.invalid").max_retries
        self.assertEqual(retry.total, 2)
        self.assertEqual(set(retry.status_forcelist), {502, 503, 504})
        self.assertEqual(set(retry.allowed_methods), {"GET"})
        self.assertFalse(retry.raise_on_status)

    def test_one_503_is_retried(self) -> None:
        type(self).hits = 0
        self.fails["n"] = 1
        with self._session() as s:
            r = s.get(f"http://127.0.0.1:{self.server.server_port}/t", timeout=5)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(type(self).hits, 2)

    def test_plain_200_is_one_request(self) -> None:
        type(self).hits = 0
        self.fails["n"] = 0
        with self._session() as s:
            r = s.get(f"http://127.0.0.1:{self.server.server_port}/t", timeout=5)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(type(self).hits, 1)

    def test_tile_reader_uses_one_session(self) -> None:
        calls = []

        class FakeResp:
            status_code = 404

        class FakeSession:
            def get(self, url, **kw):
                calls.append(kw.get("timeout"))
                return FakeResp()

        with mock.patch.object(self.pc, "_tile_session", return_value=FakeSession()) as made:
            hz = self.pc.hazard_at(35.0, 137.0, reader=self.pc.TileReader())
        self.assertEqual(made.call_count, 1)
        self.assertTrue(calls)
        self.assertTrue(all(t == 12 for t in calls))
        self.assertEqual(hz["flood_here"], "色なし（想定なし）")


if __name__ == "__main__":
    unittest.main()
