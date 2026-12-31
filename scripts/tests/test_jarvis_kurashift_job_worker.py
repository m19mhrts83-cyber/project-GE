"""jarvis_kurashift_job_worker の単体テスト。

Supabase は偽物（FakeSB）、子プロセスは subprocess をモックする。
ネットワーク・ブラウザ・本番ジョブには触れない。
"""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_kurashift_job_worker as w  # noqa: E402

SCRIPT = Path(w.__file__)


class FakeQuery:
    def __init__(self, sb, op, data=None):
        self.sb, self.op, self.data, self.filters = sb, op, data, []

    def select(self, *_a):
        return FakeQuery(self.sb, "select")

    def update(self, data):
        return FakeQuery(self.sb, "update", data)

    def eq(self, k, v):
        self.filters.append(("eq", k, v))
        return self

    def lt(self, k, v):
        self.filters.append(("lt", k, v))
        return self

    def limit(self, _n):
        return self

    def execute(self):
        if self.op == "update":
            self.sb.updates.append((self.data, self.filters))
            return SimpleNamespace(data=self.sb.update_returns)
        return SimpleNamespace(data=self.sb.select_returns)


class FakeSB:
    def __init__(self, update_returns=None, select_returns=None):
        self.updates = []
        self.update_returns = [{"id": "x"}] if update_returns is None else update_returns
        self.select_returns = select_returns or []

    def table(self, name):
        assert name == "kurashift_jobs"
        return FakeQuery(self, "table")


class ConfigTest(unittest.TestCase):
    def test_no_home_absolute_path(self):
        src = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)
        self.assertTrue(w.DEFAULT_PY.startswith("~/"))

    def test_env_path_uses_env_then_default(self):
        self.assertEqual(w.env_path("X", "/tmp/a", {"X": "/tmp/b"}), Path("/tmp/b"))
        self.assertEqual(w.env_path("X", "/tmp/a", {"X": "  "}), Path("/tmp/a"))
        self.assertEqual(w.env_path("X", "~/q", {}), Path.home() / "q")

    def test_resolve_python_falls_back(self):
        self.assertEqual(w.resolve_python({"KURASHIFT_PYTHON": "/nonexistent/py"}), sys.executable)
        self.assertEqual(w.resolve_python({"KURASHIFT_PYTHON": sys.executable}), sys.executable)

    def test_playbook_override(self):
        with tempfile.TemporaryDirectory() as d:
            pb = Path(d) / "pb.yaml"
            pb.write_text("allowed_jobs:\n  - secrets_status\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"KURASHIFT_PLAYBOOK": str(pb)}):
                self.assertEqual(w.load_allowed(), {"secrets_status"})

    def test_default_playbook_lists_jobs(self):
        with mock.patch.dict(os.environ, {"KURASHIFT_PLAYBOOK": ""}):
            self.assertIn("re_ops_form_fill", w.load_allowed())

    def test_form_fill_mode(self):
        self.assertEqual(w.form_fill_mode({}), "headed")
        self.assertEqual(w.form_fill_mode({"KURASHIFT_FORM_FILL_MODE": " Headless "}), "headless")
        self.assertEqual(w.form_fill_mode({"KURASHIFT_FORM_FILL_MODE": "bogus"}), "headed")

    def test_example_env_lists_all_settings_without_values(self):
        ex = SCRIPT.parents[1] / "config" / "kurashift_job_worker.example.env"
        lines = [l for l in ex.read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")]
        keys = {l.split("=", 1)[0] for l in lines}
        self.assertEqual(
            keys,
            {"JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY", "KURASHIFT_PYTHON",
             "KURASHIFT_PLAYBOOK", "KURASHIFT_FORM_FILL_MODE"},
        )
        for l in lines:
            self.assertEqual(l.split("=", 1)[1], "", l)

    def test_sb_client_requires_env(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("JARVIS_SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.dict(
            sys.modules, {"supabase": SimpleNamespace(create_client=mock.Mock(side_effect=AssertionError))}
        ):
            with self.assertRaises(SystemExit):
                w.sb_client()


class CommandForTest(unittest.TestCase):
    def test_uses_resolved_python_and_repo_scripts(self):
        with mock.patch.dict(os.environ, {"KURASHIFT_PYTHON": sys.executable}):
            cmd = w.command_for("lifeplan_snapshot", {"fiscal_year": 2030})
        self.assertEqual(cmd[0], sys.executable)
        self.assertEqual(cmd[1], str(w.REPO / "scripts" / "jarvis_kurashift_lifeplan.py"))
        self.assertEqual(cmd[-2:], ["--year", "2030"])

    def test_every_mapped_script_exists(self):
        payload = {"deal_id": "d-1", "theme_id": "t", "evidence_id": "e", "vendor_id": "v", "symbol": "s"}
        for job in sorted(w.load_allowed()):
            if job in ("secrets_upsert",):
                continue
            try:
                cmd = w.command_for(job, payload)
            except ValueError:
                continue  # 許可リストにあっても worker 未対応の種別
            except ImportError as e:
                self.skipTest(str(e))
            self.assertTrue(Path(cmd[1]).exists(), f"{job}: {cmd[1]}")

    def test_unknown_job_raises(self):
        with self.assertRaises(ValueError):
            w.command_for("no_such_job", {})

    def test_form_fill_headed_default(self):
        with mock.patch.dict(os.environ, {"KURASHIFT_FORM_FILL_MODE": ""}):
            cmd = w.command_for("re_ops_form_fill", {"deal_id": "d-1"})
        self.assertIn("--headed", cmd)
        self.assertIn("--leave-open", cmd)

    def test_form_fill_headless(self):
        with mock.patch.dict(os.environ, {"KURASHIFT_FORM_FILL_MODE": "headless"}):
            cmd = w.command_for("re_ops_form_fill", {"deal_id": "d-1"})
        self.assertNotIn("--headed", cmd)
        self.assertNotIn("--leave-open", cmd)
        self.assertIn("--apply", cmd)

    def test_inquiry_send_always_needs_confirm_flag(self):
        cmd = w.command_for("re_deal_inquiry_send", {"deal_id": "d-1"})
        self.assertIn("--i-confirm-send", cmd)


class RunOneTest(unittest.TestCase):
    def setUp(self):
        self.allow = mock.patch.object(
            w, "load_allowed", return_value={"secrets_status", "re_ops_form_fill"}
        )
        self.allow.start()
        self.addCleanup(self.allow.stop)

    def test_denied_job_marks_failed(self):
        sb = FakeSB()
        row = {"id": "j1", "job_type": "theme_preview", "payload": {}}
        self.assertEqual(w.run_one(sb, row, dry_run=False), "denied")
        self.assertEqual(sb.updates[0][0]["status"], "failed")

    def test_dry_run_does_not_touch_db_or_spawn(self):
        sb = FakeSB()
        row = {"id": "j1", "job_type": "secrets_status", "payload": {}}
        with mock.patch.object(w.subprocess, "run", side_effect=AssertionError("spawned")), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(w.run_one(sb, row, dry_run=True), "dry_run")
        self.assertEqual(sb.updates, [])
        self.assertIn("jarvis_kurashift_secrets.py", out.getvalue())

    def test_not_claimed_is_skipped(self):
        sb = FakeSB(update_returns=[], select_returns=[{"status": "running"}])
        row = {"id": "j1", "job_type": "secrets_status", "payload": {}}
        with mock.patch.object(w.subprocess, "run", side_effect=AssertionError("spawned")), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(w.run_one(sb, row, dry_run=False), "skipped")

    def test_success_writes_result_and_parsed_line(self):
        sb = FakeSB()
        row = {"id": "j1", "job_type": "secrets_status", "payload": {}}
        proc = SimpleNamespace(returncode=0, stdout='hi\nKURASHIFT_RESULT:{"artifacts":["a"]}\n', stderr="")
        with mock.patch.object(w.subprocess, "run", return_value=proc) as run, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(w.run_one(sb, row, dry_run=False), "ok")
        self.assertEqual(run.call_args.kwargs["env"]["KURASHIFT_JOB_ID"], "j1")
        final = sb.updates[-1][0]
        self.assertEqual(final["status"], "succeeded")
        self.assertEqual(final["artifacts"], ["a"])

    def test_failure_records_stderr(self):
        sb = FakeSB()
        row = {"id": "j1", "job_type": "secrets_status", "payload": {}}
        proc = SimpleNamespace(returncode=2, stdout="", stderr="boom")
        with mock.patch.object(w.subprocess, "run", return_value=proc), redirect_stdout(io.StringIO()):
            self.assertEqual(w.run_one(sb, row, dry_run=False), "fail")
        self.assertEqual(sb.updates[-1][0]["error_text"], "boom")

    def test_form_fill_headless_uses_plain_run_not_popen(self):
        sb = FakeSB()
        row = {"id": "j1", "job_type": "re_ops_form_fill", "payload": {"deal_id": "d-1"}}
        proc = SimpleNamespace(returncode=0, stdout='KURASHIFT_RESULT:{"filled_count":3}\n', stderr="")
        with mock.patch.dict(os.environ, {"KURASHIFT_FORM_FILL_MODE": "headless"}), \
                mock.patch.object(w.subprocess, "Popen", side_effect=AssertionError("popen")), \
                mock.patch.object(w.subprocess, "run", return_value=proc) as run, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(w.run_one(sb, row, dry_run=False), "ok")
        self.assertNotIn("--headed", run.call_args.args[0])


class SecretsUpsertTest(unittest.TestCase):
    def test_masks_values_and_clears_payload(self):
        sb = FakeSB()
        row = {"id": "j9", "job_type": "secrets_upsert", "payload": {"updates": {"K": "s3cret-value"}}}
        proc = SimpleNamespace(returncode=0, stdout="wrote s3cret-value\n", stderr="")
        with mock.patch.object(w.subprocess, "run", return_value=proc), redirect_stdout(io.StringIO()):
            self.assertEqual(w.run_secrets_upsert(sb, row, dry_run=False), "ok")
        final = sb.updates[-1][0]
        self.assertEqual(final["payload"], {})
        self.assertNotIn("s3cret-value", final["log_text"])


WARN = (
    "/x/site-packages/google/api_core/_python_version_support.py:266: FutureWarning: "
    "You are using a Python version that is past its end of life.\n"
    "  warnings.warn(message, FutureWarning)\n"
)


class ErrorTextTest(unittest.TestCase):
    """error_text が警告だけで埋まらない（アイテム813）。値は架空。"""

    def test_result_error_wins_over_warning(self):
        out = 'log\nKURASHIFT_RESULT:{"ok": false, "error": "send_failed:HttpError 403"}\n'
        self.assertEqual(w.job_error_text(out, WARN, 1, 4000), "send_failed:HttpError 403")

    def test_warning_only_stderr_falls_back_to_exit(self):
        self.assertEqual(w.job_error_text("", WARN, 3, 4000), "exit 3")

    def test_warning_removed_real_error_kept(self):
        err = WARN + "Traceback (most recent call last):\n  File \"a.py\", line 1\nValueError: bad\n"
        got = w.job_error_text("no result line", err, 1, 4000)
        self.assertNotIn("FutureWarning", got)
        self.assertTrue(got.startswith("Traceback"))
        self.assertIn("ValueError: bad", got)
        self.assertIn('  File "a.py", line 1', got)

    def test_result_without_error_uses_stderr(self):
        out = 'KURASHIFT_RESULT:{"ok": false}\n'
        self.assertEqual(w.job_error_text(out, "boom", 2, 4000), "boom")

    def test_limit(self):
        self.assertEqual(len(w.job_error_text("", "x" * 50, 1, 10)), 10)

    def test_run_one_failure_uses_result_error(self):
        sb = FakeSB()
        with mock.patch.object(w, "load_allowed", return_value={"secrets_status"}):
            row = {"id": "j1", "job_type": "secrets_status", "payload": {}}
            proc = SimpleNamespace(
                returncode=1,
                stdout='KURASHIFT_RESULT:{"ok": false, "error": "send_failed"}\n',
                stderr=WARN,
            )
            with mock.patch.object(w.subprocess, "run", return_value=proc), redirect_stdout(io.StringIO()):
                self.assertEqual(w.run_one(sb, row, dry_run=False), "fail")
        self.assertEqual(sb.updates[-1][0]["error_text"], "send_failed")

    def test_secrets_failure_masks_value_in_error_text(self):
        sb = FakeSB()
        row = {"id": "j9", "job_type": "secrets_upsert", "payload": {"updates": {"K": "s3cret-value"}}}
        proc = SimpleNamespace(returncode=1, stdout="", stderr=WARN + "bad value s3cret-value\n")
        with mock.patch.object(w.subprocess, "run", return_value=proc), redirect_stdout(io.StringIO()):
            w.run_secrets_upsert(sb, row, dry_run=False)
        et = sb.updates[-1][0]["error_text"]
        self.assertNotIn("s3cret-value", et)
        self.assertNotIn("FutureWarning", et)


if __name__ == "__main__":
    unittest.main()
