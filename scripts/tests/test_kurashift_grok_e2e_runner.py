"""scripts/jarvis_kurashift_grok_e2e_runner.py のテスト。

本物の Supabase・Gmail・子スクリプトには触れない（偽のクライアント・偽の subprocess）。
送信・ネット接続・ブラウザ・画面は使わない。値はすべて仮のもの。
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_kurashift_grok_e2e_runner as er  # noqa: E402

SECRET_ENV = {"JARVIS_SUPABASE_URL": "https://example.invalid", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy"}


class _Res:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, fake: "_FakeSb", table: str):
        self.fake = fake
        self.table = table
        self.op = "select"
        self.payload = None
        self.filters: list[tuple] = []
        self._single = False

    def select(self, *_a, **_k):
        return self

    def eq(self, k, v):
        self.filters.append(("eq", k, v))
        return self

    def contains(self, k, v):
        self.filters.append(("contains", k, v))
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, _n):
        return self

    def single(self):
        self._single = True
        return self

    def insert(self, payload):
        self.op, self.payload = "insert", payload
        return self

    def update(self, payload):
        self.op, self.payload = "update", payload
        return self

    def delete(self):
        self.op = "delete"
        return self

    def execute(self):
        self.fake.calls.append((self.table, self.op, self.payload, list(self.filters)))
        if self.op != "select":
            return _Res([])
        rows = list(self.fake.tables.get(self.table, []))
        for f in self.filters:
            if f[0] == "eq":
                rows = [r for r in rows if r.get(f[1]) == f[2]]
        if self._single:
            return _Res(rows[0] if rows else None)
        return _Res(rows)


class _FakeSb:
    def __init__(self, tables=None):
        self.tables = tables or {}
        self.calls: list[tuple] = []

    def table(self, name):
        return _Query(self, name)

    def ops(self, op):
        return [c for c in self.calls if c[1] == op]


def _deal(report_id: str, **over) -> dict:
    d = {
        "id": "dddddddd-0000-0000-0000-000000000001",
        "title": f"仮の案件 {er.E2E_MARKER}",
        "source": "mail_grok",
        "status": "viewing",
        "summary_json": {
            "grok": {
                "report_id": report_id,
                "listen_value": "聞く",
                "land_method": "倍率",
                "hazard_eval": "OK",
            }
        },
    }
    d.update(over)
    return d


class FakeRunner:
    """subprocess.run の代わり。呼ばれたコマンドを記録し、スクリプトごとの仮の出力を返す。"""

    def __init__(self, pack_out: str = 'KURASHIFT_RESULT:{"consultation_id": "c-1"}'):
        self.cmds: list[list[str]] = []
        self.sent_bodies: list[str] = []
        self.pack_out = pack_out

    def __call__(self, cmd, **kw):
        self.cmds.append(list(cmd))
        if "--file" in cmd:
            self.sent_bodies.append(Path(cmd[cmd.index("--file") + 1]).read_text(encoding="utf-8"))
        out = ""
        if "--preview-deal-id" in cmd:
            out = "from_account: estate\n【倍率地域のため】固定資産\n"
        elif "--send-deal-id" in cmd:
            out = "dry_run: true\n"
        elif "--build-ops-pack" in cmd:
            out = self.pack_out + "\n"
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")


def _quiet(fn, *a, **k):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = fn(*a, **k)
    return rc, out.getvalue(), err.getvalue()


class ResolveTest(unittest.TestCase):
    def test_python_order(self):
        self.assertEqual(er.resolve_python({}), sys.executable)
        self.assertEqual(er.resolve_python({"JARVIS_PYTHON_MAC": "/opt/py/bin/python"}), "/opt/py/bin/python")
        self.assertEqual(
            er.resolve_python({"JARVIS_PYTHON_MAC": "/opt/a", "KURASHIFT_E2E_PYTHON": "/opt/b"}), "/opt/b"
        )

    def test_estate_email_and_area_defaults(self):
        self.assertEqual(er.estate_email({}), "estate@example.com")
        self.assertEqual(er.estate_email({"GMAIL_ESTATE_EMAIL": "me@example.org"}), "me@example.org")
        self.assertEqual(er.e2e_area({}), "岡崎")
        self.assertEqual(er.e2e_area({"KURASHIFT_E2E_AREA": "テスト"}), "テスト")

    def test_no_home_path_or_real_mail_in_source(self):
        src = (REPO / "scripts" / "jarvis_kurashift_grok_e2e_runner.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)
        self.assertNotIn("selenium_env", src)
        self.assertNotIn("@gmail.com", src)

    def test_fixture_body_has_marker_and_area(self):
        body = er.fixture_body("E2E-1", "テスト")
        self.assertIn("report_id: E2E-1", body)
        self.assertIn(f"所在: テスト市（{er.E2E_MARKER}", body)
        self.assertIn(er.E2E_MARKER, er.report_subject("テスト"))


class EnvLoadTest(unittest.TestCase):
    def test_parse_env_text(self):
        got = er.parse_env_text("# c\nexport A='1'\nB=\"2\"\n\nC=3\nbad\n")
        self.assertEqual(got, {"A": "1", "B": "2", "C": "3"})

    def test_load_fills_only_missing(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env"
            p.write_text("JARVIS_SUPABASE_URL=https://from-file\nJARVIS_SUPABASE_SERVICE_ROLE_KEY=k\n", encoding="utf-8")
            env = {"JARVIS_SUPABASE_URL": "https://keep"}
            self.assertTrue(er.load_supabase_env(p, env))
            self.assertEqual(env["JARVIS_SUPABASE_URL"], "https://keep")
            self.assertEqual(env["JARVIS_SUPABASE_SERVICE_ROLE_KEY"], "k")

    def test_load_skips_when_present_or_missing_file(self):
        self.assertFalse(er.load_supabase_env(Path("/nonexistent/x"), dict(SECRET_ENV)))
        self.assertFalse(er.load_supabase_env(Path("/nonexistent/x"), {}))

    def test_sb_client_missing_exits_2_with_guidance(self):
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            er.sb_client({"JARVIS_PRIVATE_ENV_FILE": "/tmp/x.env"})
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("JARVIS_SUPABASE_SERVICE_ROLE_KEY", err.getvalue())
        self.assertIn("source .env.jarvis_private", err.getvalue())
        self.assertIn("--dry-run", err.getvalue())


class DryRunTest(unittest.TestCase):
    def test_dry_run_touches_nothing(self):
        runner = FakeRunner()
        factory = mock.Mock()
        with mock.patch.dict(os.environ, {}, clear=False):
            for k in er.SUPABASE_KEYS:
                os.environ.pop(k, None)
            rc, out, _ = _quiet(er.main, ["--dry-run"], sb_factory=factory, runner=runner)
        self.assertEqual(rc, 0)
        factory.assert_not_called()
        self.assertEqual(runner.cmds, [])
        self.assertIn("would run:", out)
        self.assertIn("--send", out)
        self.assertIn("必要", out)

    def test_planned_commands_skip_send(self):
        cmds = er.planned_commands("R", skip_send=True, area="テスト")
        self.assertFalse(any("jarvis_grok_report_mail.py" in c[0] for c in cmds))
        send = [c for c in cmds if "--send-deal-id" in c][0]
        self.assertIn("--dry-run", send)


class CleanupTest(unittest.TestCase):
    def _sb(self):
        return _FakeSb(
            {
                "kurashift_re_deals": [
                    {"id": "aaaaaaaa-1", "title": f"x {er.E2E_MARKER}", "source": "mail_grok"},
                    {"id": "bbbbbbbb-2", "title": "通常の案件", "source": "mail_grok", "summary_json": {}},
                    {
                        "id": "cccccccc-3",
                        "title": "所在だけ印",
                        "source": "mail_grok",
                        "summary_json": {"grok": {"location": f"テスト市（{er.E2E_MARKER}）"}},
                    },
                ],
                "kurashift_consultations": [{"id": "cons-1"}],
            }
        )

    def test_cleanup_deletes_only_e2e(self):
        sb = self._sb()
        rc, out, _ = _quiet(er.cleanup_e2e, sb)
        self.assertEqual(rc, 2)
        deleted_deals = [c for c in sb.ops("delete") if c[0] == "kurashift_re_deals"]
        ids = sorted(f[2] for c in deleted_deals for f in c[3] if f[1] == "id")
        self.assertEqual(ids, ["aaaaaaaa-1", "cccccccc-3"])
        self.assertIn("removed 2", out)

    def test_cleanup_dry_run_deletes_nothing(self):
        sb = self._sb()
        with mock.patch.dict(os.environ, SECRET_ENV):
            rc, out, _ = _quiet(er.main, ["--cleanup", "--dry-run"], sb_factory=lambda: sb, runner=FakeRunner())
        self.assertEqual(rc, 0)
        self.assertEqual(sb.ops("delete"), [])
        self.assertIn("would remove 2", out)


class FullRunTest(unittest.TestCase):
    def _run(self, sb, runner, argv=None, env=None):
        sleeps: list[float] = []
        e = dict(SECRET_ENV, KURASHIFT_E2E_PYTHON="/opt/fake/python", GMAIL_ESTATE_EMAIL="me@example.org")
        e.update(env or {})
        with mock.patch.dict(os.environ, e):
            rc, out, err = _quiet(
                er.main, argv or ["--report-id", "E2E-T1"], sb_factory=lambda: sb, runner=runner, sleep=sleeps.append
            )
        return rc, out, err, sleeps

    def test_pass_flow_with_mocks(self):
        sb = _FakeSb({"kurashift_re_deals": [_deal("E2E-T1")]})
        runner = FakeRunner()
        rc, out, _, _ = self._run(sb, runner)
        self.assertEqual(rc, 0, out)
        self.assertIn("Grok E2E PASS", out)
        # 子スクリプトは指定の Python で、決めた順に呼ばれる
        self.assertTrue(all(c[0] == "/opt/fake/python" for c in runner.cmds))
        scripts = [Path(c[1]).name for c in runner.cmds]
        self.assertEqual(
            scripts,
            [
                "jarvis_grok_report_mail.py",
                "jarvis_kurashift_property_mail_match.py",
                "jarvis_kurashift_re_inquiry.py",
                "jarvis_kurashift_re_inquiry.py",
                "jarvis_kurashift_re_inquiry.py",
                "jarvis_kurashift_re_inquiry.py",
            ],
        )
        # 対外の問合せは必ず --dry-run・仮の宛先
        send = [c for c in runner.cmds if "--send-deal-id" in c][0]
        self.assertIn("--dry-run", send)
        self.assertNotIn("--i-confirm-send", send)
        self.assertEqual(send[send.index("--to") + 1], "e2e-agent@example.com")
        # fixture 本文に印と report_id
        self.assertIn("report_id: E2E-T1", runner.sent_bodies[0])
        # seed の estate アドレスは環境変数から
        inserts = [c for c in sb.ops("insert") if c[0] == "kurashift_re_deal_messages"]
        self.assertEqual(len(inserts), 2)
        self.assertEqual(inserts[0][2]["from_email"], "me@example.org")
        self.assertEqual(inserts[1][2]["to_email"], "me@example.org")
        last = [l for l in out.splitlines() if l.startswith("KURASHIFT_RESULT:")][-1]
        self.assertTrue(json.loads(last.split(":", 1)[1])["ok"])

    def test_skip_send_does_not_send(self):
        sb = _FakeSb({"kurashift_re_deals": [_deal("E2E-T1")]})
        runner = FakeRunner()
        rc, _, _, _ = self._run(sb, runner, ["--skip-send", "--report-id", "E2E-T1"])
        self.assertEqual(rc, 0)
        self.assertFalse(any("jarvis_grok_report_mail.py" in c[1] for c in runner.cmds))

    def test_deal_not_found_retries_then_fails(self):
        sb = _FakeSb({"kurashift_re_deals": []})
        runner = FakeRunner()
        rc, out, _, sleeps = self._run(sb, runner, ["--skip-send", "--report-id", "E2E-T1"])
        self.assertEqual(rc, 1)
        self.assertIn("deal not found", out)
        self.assertEqual(len(runner.cmds), er.INGEST_TRIES)
        self.assertEqual(len(sleeps), er.INGEST_TRIES - 1)

    def test_assertion_mismatch_fails_before_inquiry(self):
        sb = _FakeSb({"kurashift_re_deals": [_deal("E2E-T1", status="info")]})
        runner = FakeRunner()
        rc, _, _, _ = self._run(sb, runner, ["--skip-send", "--report-id", "E2E-T1"])
        self.assertEqual(rc, 1)
        self.assertFalse(any("jarvis_kurashift_re_inquiry.py" in c[1] for c in runner.cmds))
        self.assertEqual(sb.ops("insert"), [])

    def test_ops_pack_missing_is_fail(self):
        sb = _FakeSb({"kurashift_re_deals": [_deal("E2E-T1")]})
        rc, out, _, _ = self._run(sb, FakeRunner(pack_out="nothing"), ["--skip-send", "--report-id", "E2E-T1"])
        self.assertEqual(rc, 1)
        self.assertIn("Grok E2E FAIL", out)

    def test_child_failure_raises(self):
        def bad(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 3, stdout="", stderr="boom")

        sb = _FakeSb({"kurashift_re_deals": [_deal("E2E-T1")]})
        with self.assertRaises(RuntimeError):
            self._run(sb, bad, ["--skip-send", "--report-id", "E2E-T1"])


if __name__ == "__main__":
    unittest.main()
