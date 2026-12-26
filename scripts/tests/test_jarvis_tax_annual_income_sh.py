"""scripts/jarvis_tax_annual_income.sh（と .py の設定読込）のテスト。

本物の確定申告PDF・.env.jarvis_private には触れない。シェル側は偽の Python（受け取った引数と
JARVIS_TAX_ENV_FILE を記録し、決まった export 行を出す）で動かす。Python 側は一時ディレクトリの
架空の .env・架空のPDFで動かす。外部送信・画面なし。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SH = REPO / "scripts" / "jarvis_tax_annual_income.sh"
PY = REPO / "scripts" / "jarvis_tax_annual_income.py"
BASH = shutil.which("bash") or "/bin/bash"
DROP = ("JARVIS_TAX", "JARVIS_PRIVATE", "JARVIS_PYTHON", "ANNUAL_INCOME", "TAX_RETURN", "FAKE_")


def _base_env(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(DROP)}
    env["HOME"] = str(home)
    return env


def _fake_python(path: Path, log: Path) -> None:
    path.write_text(
        "#!/bin/sh\n"
        f'echo "args=$*|env_file=${{JARVIS_TAX_ENV_FILE:-}}" >> "{log}"\n'
        'if [ -n "$FAKE_FAIL" ]; then echo "⚠️  架空の失敗" >&2; exit 2; fi\n'
        "echo 'TAX_RETURN_PDF_PATH=/tmp/x.pdf'\n"
        "echo 'ANNUAL_INCOME=1234567'\n"
        "echo \"export TAX_RETURN_PDF_PATH='/tmp/架空 フォルダ/x.pdf'\"\n"
        "echo 'export ANNUAL_INCOME_GROSS_YEN=1234567'\n"
        "echo 'export ANNUAL_INCOME_MANYEN=123'\n"
        "echo 'export ANNUAL_INCOME=1234567'\n",
        encoding="utf-8",
    )
    os.chmod(path, 0o755)


class TaxAnnualIncomeShellTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        # リポの形の写し: <root>/scripts/ に .sh と（中身は使わない）.py を置く
        self.root = self.d / "repo"
        (self.root / "scripts").mkdir(parents=True)
        self.sh = self.root / "scripts" / SH.name
        shutil.copy2(SH, self.sh)
        (self.root / "scripts" / PY.name).write_text("# 偽物\n", encoding="utf-8")
        self.home = self.d / "home"
        self.home.mkdir()
        self.log = self.d / "called.log"
        self.fake_py = self.d / "fake_python"
        _fake_python(self.fake_py, self.log)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def env(self, **extra: str) -> dict[str, str]:
        e = _base_env(self.home)
        e.update(extra)
        return e

    def run_sh(self, body: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [BASH, "-c", body], cwd=self.d, env=env, capture_output=True, text=True, timeout=30
        )

    def test_source_exports_values(self) -> None:
        body = (
            f'set -euo pipefail; source "{self.sh}"; jarvis_export_annual_income; '
            'echo "G=$ANNUAL_INCOME_GROSS_YEN M=$ANNUAL_INCOME_MANYEN A=$ANNUAL_INCOME P=$TAX_RETURN_PDF_PATH"'
        )
        r = self.run_sh(body, self.env(JARVIS_TAX_ANNUAL_INCOME_PYTHON=str(self.fake_py)))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("G=1234567 M=123 A=1234567 P=/tmp/架空 フォルダ/x.pdf", r.stdout)
        self.assertIn("args=" + str(self.root / "scripts" / PY.name) + " --export-shell", self.log.read_text())

    def test_failure_unsets_and_shows_reason(self) -> None:
        body = (
            f'source "{self.sh}"; export ANNUAL_INCOME=old; '
            'if jarvis_export_annual_income; then echo ok; else echo "rc=1 A=${ANNUAL_INCOME-unset}"; fi'
        )
        r = self.run_sh(body, self.env(JARVIS_TAX_ANNUAL_INCOME_PYTHON=str(self.fake_py), FAKE_FAIL="1"))
        self.assertIn("rc=1 A=unset", r.stdout)
        self.assertIn("架空の失敗", r.stderr)

    def test_no_python_stops_clearly(self) -> None:
        body = f'source "{self.sh}"; jarvis_export_annual_income; echo "rc=$?"'
        # PATH には dirname だけ置く（python3 は見つからない）
        bindir = self.d / "bin"
        bindir.mkdir()
        os.symlink(shutil.which("dirname") or "/usr/bin/dirname", bindir / "dirname")
        env = self.env(PATH=str(bindir))
        r = subprocess.run([BASH, "-c", body], cwd=self.d, env=env, capture_output=True, text=True, timeout=30)
        self.assertIn("rc=1", r.stdout)
        self.assertIn("Python が見つかりません", r.stderr)

    def test_python_order(self) -> None:
        # JARVIS_PYTHON → $HOME/selenium_env/venv/bin/python の順。専用の変数が最優先
        home_py = self.home / "selenium_env" / "venv" / "bin" / "python"
        home_py.parent.mkdir(parents=True)
        shutil.copy2(self.fake_py, home_py)
        body = f'source "{self.sh}"; _jarvis_tax_resolve_python'
        r = self.run_sh(body, self.env())
        self.assertEqual(r.stdout.strip(), str(home_py))
        r = self.run_sh(body, self.env(JARVIS_PYTHON=str(self.fake_py)))
        self.assertEqual(r.stdout.strip(), str(self.fake_py))
        other = self.d / "other_python"
        shutil.copy2(self.fake_py, other)
        r = self.run_sh(body, self.env(JARVIS_PYTHON=str(self.fake_py), JARVIS_TAX_ANNUAL_INCOME_PYTHON=str(other)))
        self.assertEqual(r.stdout.strip(), str(other))

    def test_args_pass_through(self) -> None:
        body = f'source "{self.sh}"; jarvis_export_annual_income --pdf "/tmp/架空.pdf"'
        r = self.run_sh(body, self.env(JARVIS_TAX_ANNUAL_INCOME_PYTHON=str(self.fake_py), JARVIS_TAX_ENV_FILE="/tmp/e.env"))
        self.assertEqual(r.returncode, 0, r.stderr)
        log = self.log.read_text()
        self.assertIn("--export-shell --pdf /tmp/架空.pdf", log)
        self.assertIn("env_file=/tmp/e.env", log)

    def test_direct_run_prints(self) -> None:
        r = subprocess.run(
            [BASH, str(self.sh)], cwd=self.d, capture_output=True, text=True, timeout=30,
            env=self.env(JARVIS_TAX_ANNUAL_INCOME_PYTHON=str(self.fake_py)),
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ANNUAL_INCOME_MANYEN=123", r.stdout)

    def test_dry_run_does_not_call_python(self) -> None:
        r = subprocess.run(
            [BASH, str(self.sh)], cwd=self.d, capture_output=True, text=True, timeout=30,
            env=self.env(JARVIS_TAX_ANNUAL_INCOME_PYTHON=str(self.fake_py), JARVIS_TAX_ANNUAL_INCOME_DRY_RUN="1"),
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"python={self.fake_py}", r.stdout)
        self.assertIn(f"env_file={self.root / '.env.jarvis_private'}（無い）", r.stdout)
        self.assertFalse(self.log.exists())

    def test_source_does_not_change_caller_options(self) -> None:
        # source しただけで呼び出し側に set -e などを持ち込まない
        body = f'source "{self.sh}"; case $- in *e*) echo has-e;; *) echo no-e;; esac'
        r = self.run_sh(body, self.env())
        self.assertIn("no-e", r.stdout)

    def test_no_home_absolute_path(self) -> None:
        for p in (SH, PY):
            self.assertNotIn("/Users/", p.read_text(encoding="utf-8"), p.name)


class TaxAnnualIncomePythonSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_py(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = _base_env(self.d)
        env.update(extra)
        return subprocess.run(
            [sys.executable, str(PY), *args], cwd=self.d, env=env, capture_output=True, text=True, timeout=60
        )

    def test_missing_env_file_stops_clearly(self) -> None:
        r = self.run_py(JARVIS_TAX_ENV_FILE=str(self.d / "nothing.env"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("設定の .env が見つかりません", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_missing_root_stops_clearly(self) -> None:
        envf = self.d / "e.env"
        envf.write_text("OTHER=1\n", encoding="utf-8")
        r = self.run_py(JARVIS_TAX_ENV_FILE=str(envf))
        self.assertEqual(r.returncode, 2)
        self.assertIn("TAX_RETURN_ROOT", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_missing_year_pdf_stops_clearly(self) -> None:
        root = self.d / "tax"
        (root / "2025年度").mkdir(parents=True)
        envf = self.d / "e.env"
        envf.write_text(f'TAX_RETURN_ROOT="{root}"\n', encoding="utf-8")
        r = self.run_py(JARVIS_PRIVATE_ENV_FILE=str(envf))
        self.assertEqual(r.returncode, 2)
        self.assertIn("確定申告PDFが見つかりません", r.stderr)

    def test_missing_pdf_arg_stops_clearly(self) -> None:
        r = self.run_py("--pdf", str(self.d / "none.pdf"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("PDF が見つかりません", r.stderr)

    def test_env_file_order(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("jarvis_tax_annual_income_t", PY)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        saved = {k: os.environ.pop(k, None) for k in ("JARVIS_TAX_ENV_FILE", "JARVIS_PRIVATE_ENV_FILE")}
        try:
            self.assertEqual(mod.env_file_path(), REPO / ".env.jarvis_private")
            os.environ["JARVIS_PRIVATE_ENV_FILE"] = "/tmp/b.env"
            self.assertEqual(mod.env_file_path(), Path("/tmp/b.env"))
            os.environ["JARVIS_TAX_ENV_FILE"] = "/tmp/a.env"
            self.assertEqual(mod.env_file_path(), Path("/tmp/a.env"))
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
