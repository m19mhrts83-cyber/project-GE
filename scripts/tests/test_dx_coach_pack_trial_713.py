"""713 の試運転。データはすべて架空。外部への通信・子プロセスは禁止。"""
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
import jarvis_dx_coach_pack_trial_713 as trial  # noqa: E402

END = date(2030, 1, 9)


class Trial713Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "output"
        self.src = Path(tmp.name) / "input"
        self.src.mkdir()
        for target in ("urllib.request.urlopen", "subprocess.run", "subprocess.Popen"):
            p = patch(target, side_effect=AssertionError("external side effect"))
            p.start()
            self.addCleanup(p.stop)

    def run_trial(self, sample=False, source=None):
        return trial.run_trial(end=END, source=source or self.src, sample=sample, output_root=self.root)

    def put(self, prompts=None, tools=None):
        if prompts is not None:
            (self.src / "prompts.md").write_text(prompts, encoding="utf-8")
        if tools is not None:
            (self.src / "tools.json").write_text(json.dumps({"items": tools}), encoding="utf-8")

    def read(self, result, name):
        return (Path(result["output_dir"]) / name).read_text(encoding="utf-8")

    def test_sample_success(self):
        r = self.run_trial(sample=True)
        self.assertEqual((r["result"], r["next_node"], r["approval"], r["external_writes"]),
                         ("success", "n07", "pending", False))
        # 同じ本文は1件にまとめる
        self.assertEqual((r["prompts"], r["tools"], r["judge_items"]), (3, 2, 1))
        draft = self.read(r, "draft.md")
        self.assertIn("未確定", draft)
        self.assertIn("（2回）", draft)
        self.assertIn("投稿するならこの文面", self.read(r, "run.log"))
        self.assertFalse((Path(r["output_dir"]) / "ops.txt").exists())
        self.assertEqual((Path(r["output_dir"]) / "draft.md").stat().st_mode & 0o777, 0o600)

    def test_anomaly_holds_draft(self):
        self.put("- 2030-01-08 架空の作業\n", [{"date": "2030-01-08", "tool": "架空A", "status": "ng"}])
        r = self.run_trial()
        self.assertEqual((r["result"], r["held"], r["draft"], r["next_node"]), ("partial", True, False, "n10"))
        self.assertFalse((Path(r["output_dir"]) / "draft.md").exists())
        self.assertIn("道具の異常 1件", self.read(r, "ops.txt"))

    def test_partial_when_tools_missing(self):
        self.put(prompts="- 2030-01-08 架空の作業\n")
        r = self.run_trial()
        self.assertEqual((r["result"], r["draft"]), ("partial", True))
        self.assertIn("道具の記録を読めない", self.read(r, "ops.txt"))

    def test_failed_has_no_draft(self):
        r = self.run_trial(source=self.src / "none")
        self.assertEqual((r["result"], r["next_node"], r["draft"]), ("failed", "n02", False))
        self.assertFalse((Path(r["output_dir"]) / "consult.txt").exists())

    def test_sensitive_lines_never_reach_outputs(self):
        self.put(
            "- 2030-01-08 架空の作業\n- 2030-01-08 password=FAKEVALUE\n"
            "- 2030-01-08 fake.person@example.com に返信\n- 2030-01-08 架空の費用 12,345円\n"
            "- 2029-12-01 期間外の相談\n",
            [{"date": "2030-01-08", "tool": "架空A", "status": "ok", "note": "token=FAKETOKEN"}],
        )
        r = self.run_trial()
        self.assertEqual((r["excluded"], r["prompts"], r["tools"]), (4, 1, 0))
        everything = "".join(p.read_text(encoding="utf-8")
                             for p in Path(r["output_dir"]).iterdir() if p.is_file())
        for leaked in ("FAKEVALUE", "FAKETOKEN", "fake.person", "12,345", "期間外"):
            self.assertNotIn(leaked, everything)

    def test_broken_inputs_do_not_echo_contents(self):
        (self.src / "tools.json").write_text("{FAKEPRIVATE", encoding="utf-8")
        self.put(prompts="- 2030-13-40 不正な日付\n- 2030-01-07 架空の相談\n")
        r = self.run_trial()
        self.assertEqual((r["result"], r["prompts"]), ("partial", 1))
        self.assertNotIn("FAKEPRIVATE", self.read(r, "run.log"))

    def test_input_untouched_and_second_run_is_new_dir(self):
        self.put("- 2030-01-07 架空\n", [{"date": "2030-01-07", "tool": "架空A", "status": "ok"}])
        before = {p.name: p.read_bytes() for p in self.src.iterdir()}
        a, b = self.run_trial(), self.run_trial()
        self.assertNotEqual(a["output_dir"], b["output_dir"])
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.src.iterdir()})

    def test_lock_blocks_second_run(self):
        self.root.mkdir()
        with open(self.root / ".trial.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = trial.main(["--sample", "--end", "2030-01-09", "--output-root", str(self.root)])
            self.assertEqual(code, 2)
            self.assertIn("already_running", out.getvalue())

    def test_latest_wednesday(self):
        self.assertEqual(trial.latest_wednesday(date(2030, 1, 9)), date(2030, 1, 9))
        self.assertEqual(trial.latest_wednesday(date(2030, 1, 8)), date(2030, 1, 2))

    def test_no_apply_option(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            trial.main(["--sample", "--apply"])


if __name__ == "__main__":
    unittest.main()
