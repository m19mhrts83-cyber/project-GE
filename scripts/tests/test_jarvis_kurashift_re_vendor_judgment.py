"""jarvis_kurashift_re_vendor_judgment.py のテスト（台帳・ネット・子プロセスなし）。

台帳への追記と subprocess.run は必ず差し替える。業者はすべて架空。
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
from datetime import date
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import jarvis_kurashift_job_worker as worker  # noqa: E402
import jarvis_kurashift_re_vendor_judgment as mod  # noqa: E402
import jarvis_kurashift_vendor_list as vendor_list  # noqa: E402

VID = "example-001"
NOTE = "2026-01-01 返信判断: 担当待ち"


class PythonTests(unittest.TestCase):
    def test_no_home_path_in_code(self):
        self.assertNotIn("/Users/", Path(mod.__file__).read_text(encoding="utf-8"))

    def test_order(self):
        with tempfile.TemporaryDirectory() as d:
            default = Path(d) / "selenium_env/venv/bin/python"
            custom = Path(d) / "custom-python"
            custom.touch()
            with mock.patch.dict(os.environ, {"HOME": d, "KURASHIFT_PYTHON": ""}):
                self.assertEqual(mod.sync_python(), sys.executable)
                default.parent.mkdir(parents=True)
                default.touch()
                self.assertEqual(mod.sync_python(), str(default))
                os.environ["KURASHIFT_PYTHON"] = "~/custom-python"
                self.assertEqual(mod.sync_python(), str(custom))
                os.environ["KURASHIFT_PYTHON"] = str(Path(d) / "missing")
                self.assertEqual(mod.sync_python(), sys.executable)


class MainTests(unittest.TestCase):
    def run_main(self, *extra: str, argv=None, sync_rc: int = 0):
        """台帳は一時の値、sync は偽物。戻り値は (終了コード, 標準出力, 標準エラー)。"""
        self.ledger = {"vendors": [{"id": VID, "status": "contacted", "notes": "前の記録",
                                    "contacted_at": date(2026, 1, 1)}]}
        argv = argv or ["--vendor-id", VID, "--note", NOTE]
        out, err = io.StringIO(), io.StringIO()
        done = subprocess.CompletedProcess([], sync_rc, "sync-out", "sync-err")
        with mock.patch.object(sys, "argv", ["x", *argv, *extra]), mock.patch.object(
            vendor_list, "load_list", return_value=self.ledger
        ), mock.patch.object(vendor_list, "save_list") as self.save, mock.patch.object(
            mod.subprocess, "run", return_value=done
        ) as self.sync, redirect_stdout(out), redirect_stderr(err):
            rc = mod.main()
        return rc, out.getvalue(), err.getvalue()

    @staticmethod
    def result(out: str) -> dict:
        lines = [x for x in out.splitlines() if x.startswith("KURASHIFT_RESULT:")]
        assert len(lines) == 1, out
        return json.loads(lines[0].split(":", 1)[1])

    def test_dry_run_writes_nothing(self):
        rc, out, _ = self.run_main("--dry-run")
        self.assertEqual(rc, 0)
        self.save.assert_not_called()
        self.sync.assert_not_called()
        res = self.result(out)
        self.assertEqual(res["sync"], "dry_run")
        self.assertEqual(res["append_note"]["vendor"]["contacted_at"], "2026-01-01")

    def test_appends_note_then_syncs(self):
        rc, out, _ = self.run_main("--judgment", "await_staff")
        self.assertEqual(rc, 0)
        self.save.assert_called_once()
        vendor = self.ledger["vendors"][0]
        self.assertEqual(vendor["notes"], f"前の記録 | {NOTE}")
        self.assertEqual(vendor["status"], "contacted")
        cmd = self.sync.call_args.args[0]
        self.assertEqual(cmd[1:], [str(SCRIPTS / "jarvis_kurashift_vendor_sync.py"), "--apply"])
        self.assertEqual(
            self.result(out),
            {"vendor_id": VID, "judgment": "await_staff", "append_note": {"ok": True}, "sync_returncode": 0},
        )

    def test_unknown_vendor_or_blank_note_stops(self):
        for argv in (["--vendor-id", "example-999", "--note", NOTE], ["--vendor-id", VID, "--note", " "]):
            with self.subTest(argv=argv):
                rc, out, _ = self.run_main(argv=argv)
                self.assertEqual(rc, 1)
                self.assertNotIn("KURASHIFT_RESULT:", out)
                self.save.assert_not_called()
                self.sync.assert_not_called()

    def test_sync_failure_returns_its_code(self):
        rc, out, err = self.run_main(sync_rc=3)
        self.assertEqual(rc, 3)
        self.assertNotIn("KURASHIFT_RESULT:", out)
        self.assertIn("sync-err", err)

    def test_worker_command_is_accepted(self):
        """worker が組み立てる引数のまま動く。"""
        cmd = worker.command_for(
            "re_vendor_judgment", {"vendor_id": VID, "note": NOTE, "judgment": "later"}
        )
        self.assertEqual(Path(cmd[1]), Path(mod.__file__))
        rc, out, _ = self.run_main(argv=cmd[2:])
        self.assertEqual(rc, 0)
        self.assertEqual(self.result(out)["judgment"], "later")


if __name__ == "__main__":
    unittest.main()
