"""scripts/jarvis_kurashift_rosenka_hazard_markdown.py のテスト。

通信・ブラウザ・メール送信はしない（子スクリプトの subprocess.run は偽物）。所在などは架空の値だけ。
"""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_kurashift_rosenka_hazard_markdown as rh  # noqa: E402

ADDR = "テスト県テスト市サンプル町1-2"


class FakeRun:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict]] = []
        self.sent_bodies: list[str] = []

    def __call__(self, cmd, **kw):
        self.calls.append((list(cmd), kw))
        if "--file" in cmd:
            self.sent_bodies.append(Path(cmd[cmd.index("--file") + 1]).read_text(encoding="utf-8"))
        return None


def _run(argv, env=None):
    fake = FakeRun()
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = rh.main(argv, env=env or {}, run=fake)
    return rc, out.getvalue(), err.getvalue(), fake


class ResolveTest(unittest.TestCase):
    def test_python_env_order(self):
        env = {"KURASHIFT_ROSENKA_PYTHON": "/x/py1", "KURASHIFT_PYTHON": "/x/py2"}
        self.assertEqual(rh.resolve_python(env), Path("/x/py1"))
        self.assertEqual(rh.resolve_python({"KURASHIFT_PYTHON": "/x/py2"}), Path("/x/py2"))

    def test_python_home_venv_then_self(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            self.assertEqual(rh.resolve_python({}, home=home), Path(sys.executable))
            venv = home / "selenium_env" / "venv" / "bin" / "python"
            venv.parent.mkdir(parents=True)
            venv.write_text("")
            self.assertEqual(rh.resolve_python({}, home=home), venv)

    def test_rosenka_default_and_override(self):
        self.assertEqual(rh.resolve_rosenka({}), rh.DEFAULT_ROSENKA)
        self.assertEqual(rh.resolve_rosenka({"KURASHIFT_ROSENKA_SCRIPT": "/x/r.py"}), Path("/x/r.py"))

    def test_no_hardcoded_home(self):
        src = Path(rh.__file__).read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)


class MarkdownTest(unittest.TestCase):
    def test_build_markdown(self):
        md = rh.build_markdown(
            address=ADDR, title="t", price_man="900", url="https://example.com/x",
            note="n", now=datetime(2026, 1, 2, 3, 4, 5),
        )
        self.assertIn("report_id: FALLBACK-20260102-030405", md)
        self.assertIn(f"- 所在: {ADDR}", md)
        self.assertIn("- 価格_万: 900", md)
        self.assertIn("- URL: https://example.com/x", md)
        self.assertIn("- 洪水: 要確認", md)


class MainTest(unittest.TestCase):
    def test_stdout_no_subprocess(self):
        rc, out, _, fake = _run(["--address", ADDR])
        self.assertEqual(rc, 0)
        self.assertIn(f"- 所在: {ADDR}", out)
        self.assertEqual(fake.calls, [])

    def test_address_required_without_file(self):
        with self.assertRaises(SystemExit):
            _run([])

    def test_out_writes_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.md"
            rc, out, _, fake = _run(["--address", ADDR, "--out", str(p)])
            self.assertEqual(rc, 0)
            self.assertIn(ADDR, p.read_text(encoding="utf-8"))
            self.assertEqual(fake.calls, [])

    def test_send_temp_file_removed(self):
        rc, _, _, fake = _run(
            ["--address", ADDR, "--title", "サンプル", "--send"],
            env={"KURASHIFT_PYTHON": "/x/py"},
        )
        self.assertEqual(rc, 0)
        self.assertEqual(len(fake.calls), 1)
        cmd, kw = fake.calls[0]
        self.assertEqual(cmd[0], "/x/py")
        self.assertEqual(cmd[1], rh.MAIL_SCRIPT)
        self.assertEqual(cmd[cmd.index("--subject") + 1], "[Grok調査] サンプル")
        self.assertEqual(kw["cwd"], str(rh.REPO))
        self.assertTrue(kw["check"])
        self.assertIn(ADDR, fake.sent_bodies[0])
        self.assertFalse(Path(cmd[cmd.index("--file") + 1]).exists())

    def test_send_existing_file_not_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "done.md"
            p.write_text("# 完成レポート（架空）\n", encoding="utf-8")
            rc, _, _, fake = _run(["--file", str(p), "--send"])
            self.assertEqual(rc, 0)
            self.assertEqual(p.read_text(encoding="utf-8"), "# 完成レポート（架空）\n")
            self.assertEqual(fake.sent_bodies, ["# 完成レポート（架空）\n"])
            cmd, _ = fake.calls[0]
            self.assertEqual(cmd[cmd.index("--subject") + 1], "[Grok調査] done")
            self.assertTrue(p.exists())

    def test_missing_file(self):
        rc, _, err, fake = _run(["--file", "/nonexistent/x.md", "--send"])
        self.assertEqual(rc, 2)
        self.assertEqual(fake.calls, [])

    def test_open_chikamap(self):
        with tempfile.TemporaryDirectory() as d:
            script = Path(d) / "rosenka.py"
            script.write_text("")
            env = {"KURASHIFT_ROSENKA_SCRIPT": str(script), "KURASHIFT_PYTHON": "/x/py"}
            rc, out, _, fake = _run(["--address", ADDR, "--open-chikamap"], env=env)
            self.assertEqual(rc, 0)
            self.assertEqual(fake.calls[0][0], ["/x/py", str(script), ADDR])
            self.assertFalse(fake.calls[0][1]["check"])
            self.assertIn("chikamap opened", out)

    def test_open_chikamap_missing_script(self):
        env = {"KURASHIFT_ROSENKA_SCRIPT": "/nonexistent/r.py"}
        rc, out, err, fake = _run(["--address", ADDR, "--open-chikamap"], env=env)
        self.assertEqual(rc, 0)
        self.assertEqual(fake.calls, [])
        self.assertIn("無い", err)
        self.assertNotIn("chikamap opened", out)


if __name__ == "__main__":
    unittest.main()
