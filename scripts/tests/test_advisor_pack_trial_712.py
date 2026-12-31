"""712 の試運転。データはすべて架空。外部への通信・子プロセスは禁止。"""
import contextlib
import fcntl
import io
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_advisor_pack_trial_712 as trial  # noqa: E402

END = date(2030, 1, 11)


class Trial712Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "output"
        self.src = Path(tmp.name) / "input"
        self.src.mkdir()
        for target in ("urllib.request.urlopen", "subprocess.run"):
            p = patch(target, side_effect=AssertionError("external side effect"))
            p.start()
            self.addCleanup(p.stop)
        for name in ("gsk_meeting", "write_outboxes", "write_state"):
            p = patch.object(trial.pack, name, side_effect=AssertionError("external side effect"))
            p.start()
            self.addCleanup(p.stop)

    def run_trial(self, sample=False, source=None):
        return trial.run_trial(end=END, source=source or self.src, sample=sample, output_root=self.root)

    def put(self, items=None, progress=None, week_end="2030-01-11"):
        if items is not None:
            (self.src / "numbers.json").write_text(
                json.dumps({"week_end": week_end, "items": items}), encoding="utf-8")
        if progress is not None:
            (self.src / "progress.md").write_text(progress, encoding="utf-8")

    def read(self, result, name):
        return (Path(result["output_dir"]) / name).read_text(encoding="utf-8")

    def test_sample_success(self):
        r = self.run_trial(sample=True)
        self.assertEqual((r["result"], r["next_node"], r["external_writes"]), ("success", "n06", False))
        # 大きい変化1・前の値なし1・語に当たる進捗2
        self.assertEqual(r["topics"], 4)
        self.assertIn("人の確認前", self.read(r, "draft.md"))
        self.assertIn("投稿するならこの文面", self.read(r, "run.log"))
        self.assertFalse((Path(r["output_dir"]) / "ops.txt").exists())
        self.assertEqual((Path(r["output_dir"]) / "draft.md").stat().st_mode & 0o777, 0o600)

    def test_partial_when_progress_missing_and_week_mismatch(self):
        self.put(items=[{"name": "架空A", "current": 1, "previous": 1}], week_end="2030-01-04")
        r = self.run_trial()
        self.assertEqual(r["result"], "partial")
        ops = self.read(r, "ops.txt")
        self.assertIn("週が対象週と違う", ops)
        self.assertIn("進捗ログを読めない", ops)

    def test_failed_has_no_draft(self):
        r = self.run_trial(source=self.src / "none")
        self.assertEqual((r["result"], r["next_node"]), ("failed", "n02"))
        self.assertFalse((Path(r["output_dir"]) / "draft.md").exists())
        self.assertFalse((Path(r["output_dir"]) / "consult.txt").exists())

    def test_sensitive_lines_never_reach_outputs(self):
        self.put(
            items=[{"name": "架空A", "current": 2, "previous": 1},
                   {"name": "口座 9999999", "current": 3, "previous": 1}],
            progress="- 2030-01-10 架空の作業\n- 2030-01-10 password=FAKEVALUE\n"
                     "- 2030-01-10 番号 1234-5678-9012\n- 2029-12-01 期間外の面談\n",
        )
        r = self.run_trial()
        self.assertEqual((r["excluded"], r["progress"], r["numbers"]), (3, 1, 1))
        everything = "".join(p.read_text(encoding="utf-8")
                             for p in Path(r["output_dir"]).iterdir() if p.is_file())
        for leaked in ("FAKEVALUE", "1234-5678-9012", "9999999", "期間外"):
            self.assertNotIn(leaked, everything)

    def test_broken_inputs_do_not_echo_contents(self):
        (self.src / "numbers.json").write_text("{FAKEPRIVATE", encoding="utf-8")
        self.put(progress="- 2030-13-40 不正な日付\n- 2030-01-09 架空の面談\n")
        r = self.run_trial()
        self.assertEqual((r["result"], r["progress"]), ("partial", 1))
        self.assertNotIn("FAKEPRIVATE", self.read(r, "run.log"))

    def test_input_untouched_and_second_run_is_new_dir(self):
        self.put(items=[{"name": "架空A", "current": 1, "previous": 0}], progress="- 2030-01-09 架空\n")
        before = {p.name: p.read_bytes() for p in self.src.iterdir()}
        a, b = self.run_trial(), self.run_trial()
        self.assertNotEqual(a["output_dir"], b["output_dir"])
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.src.iterdir()})

    def test_lock_blocks_second_run(self):
        self.root.mkdir()
        with open(self.root / ".trial.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            out = io.StringIO()
            with patch.object(trial, "OUTPUT_ROOT", self.root), contextlib.redirect_stdout(out):
                self.assertEqual(trial.main(["--sample", "--end", "2030-01-11"]), 2)
            self.assertIn("already_running", out.getvalue())

    def test_no_apply_option(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            trial.main(["--sample", "--apply"])


if __name__ == "__main__":
    unittest.main()
