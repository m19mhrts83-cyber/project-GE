"""ループウェアの週報（--obsidian-dir）: 書いた直後に Drive へ上げる・読めない時は書かない（外部送信なし）。"""

from __future__ import annotations

import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_loopware_weekly as lw  # noqa: E402
import jarvis_owner_decisions_weekly as w  # noqa: E402


class LoopwareWeeklyNoteTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.vault = self.d / "vault"
        self.note_dir = self.vault / "03_ノート" / "ループウェア週次"

    def _main(self, *, note_dir: Path | None = None, errors: list[str] | None = None, rc: int = 0,
              raises: Exception | None = None):
        done = subprocess.CompletedProcess([], rc, "", "Traceback\nboom\n" if rc else "")
        with mock.patch.object(w, "OBSIDIAN_VAULT", self.vault), \
                mock.patch.object(w, "client", return_value=object()), \
                mock.patch.object(w, "fetch_all_sources", return_value=([], errors or [])), \
                mock.patch.object(lw, "attach_from_email"), \
                mock.patch.object(lw, "rejected_ids", return_value=set()), \
                mock.patch.object(lw, "publish_candidates") as publish, \
                mock.patch.object(w.subprocess, "run", return_value=done, side_effect=raises) as run, \
                redirect_stderr(io.StringIO()) as err:
            code = w.main(["--obsidian-dir", str(note_dir or self.note_dir), "--out", str(self.d / "out.md"),
                           "--ledger", str(self.d / "none.md")])
        publish.assert_not_called()
        return code, run, err.getvalue()

    def test_note_is_written_then_pushed_with_vault_relative_path(self):
        code, run, _ = self._main()
        self.assertEqual(code, 0)
        notes = list(self.note_dir.glob("*.md"))
        self.assertEqual(len(notes), 1)
        self.assertRegex(notes[0].name, r"^\d{4}-W\d{2}\.md$")
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[1:], [str(w.OGD_RETAG), notes[0].relative_to(self.vault).as_posix()])
        self.assertTrue(w.OGD_RETAG.is_file())

    def test_drive_failure_is_nonzero_but_note_and_summary_stay(self):
        for kw in ({"rc": 1}, {"raises": subprocess.TimeoutExpired("x", 180)}):
            code, _, err = self._main(**kw)
            self.assertEqual(code, 1)
            self.assertIn("# drive: 失敗", err)
            self.assertEqual(len(list(self.note_dir.glob("*.md"))), 1)
            self.assertTrue((self.d / "out.md").is_file())

    def test_outside_vault_is_not_pushed(self):
        code, run, _ = self._main(note_dir=self.d / "elsewhere")
        self.assertEqual(code, 0)
        run.assert_not_called()

    def test_read_error_does_not_write_note(self):
        code, run, _ = self._main(errors=["owner_decisions: down"])
        self.assertEqual(code, 1)
        run.assert_not_called()
        self.assertFalse(self.note_dir.exists())


if __name__ == "__main__":
    unittest.main()
