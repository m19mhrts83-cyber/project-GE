"""jarvis_property_gate_degraded.py のテスト（子プロセス・ネットワーク・画面なし）。"""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_property_gate_degraded as g  # noqa: E402


class ParseScanCountTests(unittest.TestCase):
    def test_reads_last_result(self):
        blob = 'x\nKURASHIFT_RESULT: {"count": 1}\nKURASHIFT_RESULT: {"count": 3}\n'
        self.assertEqual(g.parse_scan_count(blob), 3)

    def test_missing_or_broken(self):
        self.assertIsNone(g.parse_scan_count("no result"))
        self.assertIsNone(g.parse_scan_count("KURASHIFT_RESULT: {broken"))
        self.assertIsNone(g.parse_scan_count('KURASHIFT_RESULT: {"other": 1}'))


class PythonPathTests(unittest.TestCase):
    def test_setting_wins_when_file_exists(self):
        with tempfile.TemporaryDirectory() as d:
            py = Path(d) / "python"
            py.write_text("")
            with mock.patch.object(g, "_setting", return_value=str(py)):
                self.assertEqual(g._py(), str(py))

    def test_falls_back_to_running_python(self):
        with mock.patch.object(g, "_setting", return_value="/nonexistent/python"):
            self.assertEqual(g._py(), sys.executable)

    def test_default_is_under_home_not_hardcoded(self):
        self.assertEqual(g.DEFAULT_PY, Path.home() / "selenium_env" / "venv" / "bin" / "python")

    def test_setting_reads_env(self):
        with mock.patch.dict(os.environ, {"JARVIS_PYTHON_MAC": "/x/python"}):
            self.assertEqual(g._setting("JARVIS_PYTHON_MAC"), "/x/python")


class RunTests(unittest.TestCase):
    def _cmd(self, args, dry_run):
        with mock.patch.object(g.subprocess, "run", return_value=mock.Mock(returncode=0)) as run, \
                mock.patch.object(g, "_py", return_value="py"), redirect_stdout(io.StringIO()):
            g._run(args, dry_run=dry_run)
        return run.call_args[0][0]

    def test_dry_run_drops_post(self):
        self.assertEqual(self._cmd(["s.py", "--post"], True), ["py", "s.py", "--dry-run"])

    def test_dry_run_adds_flag_but_not_for_heal(self):
        self.assertEqual(self._cmd(["s.py"], True), ["py", "s.py", "--dry-run"])
        self.assertEqual(self._cmd(["s.py", "--heal-handoff"], True), ["py", "s.py", "--heal-handoff"])

    def test_live_unchanged(self):
        self.assertEqual(self._cmd(["s.py", "--post"], False), ["py", "s.py", "--post"])


class MainTests(unittest.TestCase):
    def _main(self, argv, scan=(0, 'KURASHIFT_RESULT: {"count": 2}\n'), run_rc=0):
        with mock.patch.object(sys, "argv", ["x", *argv]), \
                mock.patch.object(g, "_run", return_value=run_rc) as run, \
                mock.patch.object(g, "_run_tee", return_value=scan) as tee, \
                mock.patch.object(g, "_heartbeat") as hb, \
                mock.patch.object(g, "_py", return_value="py"), \
                mock.patch.dict(os.environ, {"JARVIS_PROPERTY_GATE_DISABLE": ""}), \
                redirect_stdout(io.StringIO()) as out:
            rc = g.main()
        return rc, run, tee, hb, out.getvalue()

    def test_live_posts_and_beats_ok(self):
        rc, run, tee, hb, out = self._main([])
        self.assertEqual(rc, 0)
        self.assertIn("--post", tee.call_args[0][0])
        hb.assert_called_once_with("ok", 2)
        self.assertEqual(run.call_count, 2)  # heal と remind
        self.assertIn("本人がやること", out)

    def test_dry_run_no_post(self):
        rc, run, tee, hb, _ = self._main(["--dry-run", "--skip-heal"])
        cmd = tee.call_args[0][0]
        self.assertNotIn("--post", cmd)
        self.assertIn("--dry-run", cmd)
        self.assertEqual(run.call_count, 1)
        self.assertTrue(run.call_args.kwargs["dry_run"])

    def test_no_post_passes_to_remind(self):
        _, run, tee, _, _ = self._main(["--no-post", "--skip-heal"])
        self.assertNotIn("--post", tee.call_args[0][0])
        self.assertIn("--no-post", run.call_args[0][0])

    def test_scan_failure(self):
        rc, _, _, hb, _ = self._main([], scan=(2, ""))
        self.assertEqual(rc, 1)
        hb.assert_called_once_with("error", None, "scan exit=2")

    def test_zero_count(self):
        _, _, _, hb, _ = self._main([], scan=(0, 'KURASHIFT_RESULT: {"count": 0}'))
        hb.assert_called_once_with("zero", 0)

    def test_disable(self):
        with mock.patch.object(sys, "argv", ["x"]), \
                mock.patch.dict(os.environ, {"JARVIS_PROPERTY_GATE_DISABLE": "1"}), \
                mock.patch.object(g, "_run_tee") as tee, redirect_stdout(io.StringIO()):
            self.assertEqual(g.main(), 0)
        tee.assert_not_called()


if __name__ == "__main__":
    unittest.main()
