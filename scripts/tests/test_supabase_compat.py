"""supabase（Python）の使い方の試験（アイテム570・supabase 2.31.0→2.34.3 の還元）。

この Mac の /usr/bin/python3（3.9）は 2.31.0、CI の 3.9 は 2.33.0（3.9 で入る最新）、
GHA の 3.11・CI の 3.14 は 2.34.x（3.11 以上が要る）が入る。同じコードが3つの版で動くことを見る。

1. maybe_single() は 0 件のとき応答そのものが None（2.31〜2.34 共通）。
   `.maybe_single().execute().data` と書くと AttributeError で落ちるので、None を見てから .data を読む。
2. 偽の PostgREST（127.0.0.1 の小さな HTTP サーバ）に向けて、実際のクライアントで
   - 0 件の maybe_single が None になり、直したスクリプトが「見つからない」の道へ進む
   - jarvis_comm_hub.insert_items が戻りの行を受け取らない（Prefer: return=minimal）
   - 402（egress 枠超過）を jarvis_supabase_errors が版によらず見分ける
   を確かめる。本番の Supabase には繋がない。
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
import threading
import unittest
import warnings
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

try:
    import supabase  # noqa: F401

    HAVE_SUPABASE = True
except Exception:  # noqa: BLE001
    HAVE_SUPABASE = False

# .claude/worktrees は古い作業コピー（本体の週次点検だけがここを拾って落ちていた・2026-12-26）
SKIP_DIRS = {".claude", "node_modules", ".venv", "venv", ".git", "__pycache__", "site-packages"}
# ダミーの JWT 形（本物の鍵ではない）
DUMMY_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.x"


def _py_files():
    for p in REPO.rglob("*.py"):
        if SKIP_DIRS & set(p.relative_to(REPO).parts):
            continue
        if p.name == Path(__file__).name:
            continue
        yield p


def _chain_has_maybe_single(node: ast.AST) -> bool:
    """X.maybe_single().execute() の形か。"""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "execute"):
        return False
    cur = node.func.value
    while isinstance(cur, (ast.Call, ast.Attribute)):
        if isinstance(cur, ast.Call) and isinstance(cur.func, ast.Attribute) and cur.func.attr == "maybe_single":
            return True
        cur = cur.func.value if isinstance(cur, ast.Call) else cur.value
    return False


class MaybeSingleStaticTest(unittest.TestCase):
    def test_no_unguarded_maybe_single_data(self):
        bad: set[str] = set()
        for path in _py_files():
            src = path.read_text(encoding="utf-8", errors="ignore")
            if "maybe_single" not in src:
                continue
            try:
                tree = ast.parse(src)
            except SyntaxError:
                continue
            for fn in ast.walk(tree):
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
                    continue
                body_src = ast.get_source_segment(src, fn) or src
                for node in ast.walk(fn):
                    # 直書き: (...maybe_single().execute()).data
                    if isinstance(node, ast.Attribute) and node.attr == "data" and _chain_has_maybe_single(node.value):
                        bad.add(f"{path.relative_to(REPO)}:{node.lineno} .execute().data を直に読んでいる")
                    # 代入: r = ...maybe_single().execute() → r.data を読む前に r を確かめているか
                    if (
                        isinstance(node, ast.Assign)
                        and len(node.targets) == 1
                        and isinstance(node.targets[0], ast.Name)
                        and _chain_has_maybe_single(node.value)
                    ):
                        name = re.escape(node.targets[0].id)
                        guard = re.compile(
                            rf"\b{name}\s+is\s+not\s+None|\bif\s+(not\s+)?{name}\b(?!\.)|\b{name}\s+and\b|hasattr\({name}\b"
                        )
                        if re.search(rf"\b{name}\.data\b", body_src) and not guard.search(body_src):
                            bad.add(f"{path.relative_to(REPO)}:{node.lineno} {node.targets[0].id}.data の前に None を見ていない")
        self.assertEqual(sorted(bad), [], "maybe_single() は 0 件で None を返す:\n" + "\n".join(sorted(bad)))


# ------------------------------------------------------------------ 偽の PostgREST


class _FakeRest:
    def __init__(self):
        self.log: list[tuple[str, str, str, str]] = []
        self.status = 200
        self.body = "[]"
        self.ctype = "application/json"
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D401
                pass

            def _do(self):
                n = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(n).decode() if n else ""
                fake.log.append((self.command, self.path, self.headers.get("Prefer") or "", body))
                b = fake.body.encode()
                self.send_response(fake.status)
                self.send_header("content-type", fake.ctype)
                self.send_header("content-length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            do_GET = do_POST = do_PATCH = do_DELETE = do_HEAD = _do

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}"

    def client(self):
        from supabase import create_client

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return create_client(self.url, DUMMY_KEY)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@unittest.skipUnless(HAVE_SUPABASE, "supabase が入っていない")
class SupabaseRuntimeTest(unittest.TestCase):
    def setUp(self):
        # 3.9 の非推奨・timeout/verify の非推奨は supabase 内部から出る（こちらの書き方ではない）
        self._warn = warnings.catch_warnings()
        self._warn.__enter__()
        warnings.simplefilter("ignore", DeprecationWarning)
        self.fake = _FakeRest()
        self.sb = self.fake.client()
        self.env = mock.patch.dict(
            os.environ, {"JARVIS_SUPABASE_URL": self.fake.url, "JARVIS_SUPABASE_SERVICE_ROLE_KEY": DUMMY_KEY}
        )
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.fake.close()
        self._warn.__exit__(None, None, None)

    def test_maybe_single_zero_rows_is_none(self):
        self.fake.body = "[]"
        self.assertIsNone(self.sb.table("t").select("id").eq("id", "z").maybe_single().execute())
        self.fake.body = '[{"id":"z"}]'
        self.assertEqual(self.sb.table("t").select("id").eq("id", "z").maybe_single().execute().data, {"id": "z"})

    def test_ops_form_draft_not_found_path(self):
        import jarvis_kurashift_re_ops_form_draft as m

        with self.assertRaises(SystemExit) as cm:
            m.persist_draft(self.sb, "00000000-0000-0000-0000-000000000000", {})
        self.assertIn("deal not found", str(cm.exception))

    def test_obsidian_pick_sync_falls_back_when_deal_missing(self):
        import jarvis_kurashift_obsidian_pick_sync as m

        # deal_id は uuid だが行が無い → 落ちずに住所照合へ回り、何も見つからず None
        out = m.find_matching_deal(self.sb, {"deal_id": "00000000-0000-0000-0000-000000000000", "address": "", "filename": ""})
        self.assertIsNone(out)

    def test_vendor_reply_fetch_one_missing(self):
        import jarvis_vendor_reply_slack_post as m

        self.assertIsNone(m.fetch_one("00000000-0000-0000-0000-000000000000"))

    def test_comm_hub_insert_items_returns_minimal(self):
        import jarvis_comm_hub as m

        self.fake.body = "[]"
        with mock.patch.object(m, "ensure_parties"), mock.patch.object(m, "lookup_ids", return_value={}):
            m.insert_items(self.sb, [{"channel": "mail", "account": "a", "external_id": "x1", "party_id": ""}])
        posts = [r for r in self.fake.log if r[0] == "POST" and "/rest/v1/comm_items" in r[1]]
        self.assertEqual(len(posts), 1, self.fake.log)
        self.assertIn("return=minimal", posts[0][2])
        self.assertIn("resolution=ignore-duplicates", posts[0][2])
        self.assertIn("on_conflict=channel%2Caccount%2Cexternal_id", posts[0][1])

    def test_update_returning_minimal_still_accepted(self):
        # jarvis_openchat_publish の書き方（returning=ReturnMethod.minimal）が 2.31〜2.34 で通る
        from postgrest.types import ReturnMethod

        self.fake.status, self.fake.body = 204, ""
        self.sb.table("t").update({"s": "x"}, returning=ReturnMethod.minimal).in_("id", ["a"]).execute()
        self.assertIn("return=minimal", self.fake.log[-1][2])

    def test_quota_error_detected_any_version(self):
        from postgrest.exceptions import APIError

        import jarvis_supabase_errors as e

        for status, ctype, body in (
            (402, "text/plain", "exceed_egress_quota: restricted"),
            (402, "application/json", json.dumps({"message": "Service for this project is restricted due to exceed_egress_quota"})),
        ):
            self.fake.status, self.fake.ctype, self.fake.body = status, ctype, body
            with self.assertRaises(APIError) as cm:
                self.sb.table("t").select("id").execute()
            self.assertTrue(e.is_supabase_quota_error(cm.exception), (body, cm.exception))


if __name__ == "__main__":
    unittest.main()
