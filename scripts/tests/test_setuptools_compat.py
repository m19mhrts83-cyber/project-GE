"""setuptools の使い方の試験（アイテム570・setuptools 58.0.4→84.2.1 の還元）。

1. リポの Python に、setuptools の新しい版で消えた物を読み込む所が無い。
   - pkg_resources（82.0.0 で setuptools から削除）
   - setuptools.command.easy_install・setuptools.package_index・setuptools.sandbox（80.0〜80.3 で削除）
   - setuptools.dep_util・setuptools.convert_path（70 前後で削除）
   - 標準の distutils（Python 3.12 で削除。setuptools の写しに頼ると版で中身が変わる）
2. リポのシェル・GHA・requirements に、消えた使い方が無い。
   - `setup.py install` / `setup.py develop`（直接実行。install は 80.1 で期限、develop は 80.0 で pip 任せ）
   - `easy_install`（80.0 で削除）・`--dry-run` を setup.py に渡す（81.0 で削除）
   - setuptools の上限固定（`setuptools<`・`setuptools==`）
3. setuptools が入っている環境では、undetected-chromedriver（215 の browser_automation）が頼る
   `from distutils.version import LooseVersion` が通る（3.12 以上は setuptools の写しの distutils）。

CI は 3.9 では 82.0.1、3.14 では 84.x が入るので、両方の版で同じ試験が通ることを見る。
"""
from __future__ import annotations

import ast
import re
import subprocess
import sys
import unittest
import warnings
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

REMOVED_MODULES = {
    "pkg_resources": "pkg_resources（setuptools 82.0.0 で削除）。importlib.metadata / importlib.resources へ",
    "setuptools.command.easy_install": "easy_install（80.0 で削除）",
    "setuptools.package_index": "package_index（80.3 で削除）",
    "setuptools.sandbox": "sandbox（80.0 で削除）",
    "setuptools.dep_util": "dep_util（69 で削除）。setuptools.modified へ",
    "distutils": "標準の distutils（Python 3.12 で削除）",
}
REMOVED_SETUPTOOLS_NAMES = {"convert_path": "setuptools.convert_path（70 で削除）"}

SHELL_PATTERNS = [
    (re.compile(r"\bsetup\.py\s+(install|develop)\b"), "setup.py install/develop の直接実行"),
    (re.compile(r"\bsetup\.py\b[^\n]*--dry-run"), "setup.py への --dry-run（81.0 で削除）"),
    (re.compile(r"(^|[\s;&|`(])easy_install\b"), "easy_install（80.0 で削除）"),
]
PIN_PATTERN = re.compile(r"^\s*setuptools\s*(<|==|~=)", re.IGNORECASE)


def _git_ls(*patterns: str) -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z", *patterns], cwd=REPO, capture_output=True, check=True, timeout=30
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [REPO / p for p in out.decode("utf-8").split("\0") if p]


def _module_problems(src: str) -> list[str]:
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    found: list[str] = []

    def check(mod: str, lineno: int) -> None:
        for removed, why in REMOVED_MODULES.items():
            if mod == removed or mod.startswith(removed + "."):
                found.append(f"{lineno}: {why}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                check(alias.name, node.lineno)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            check(node.module, node.lineno)
            if node.module == "setuptools":
                for alias in node.names:
                    if alias.name in REMOVED_SETUPTOOLS_NAMES:
                        found.append(f"{node.lineno}: {REMOVED_SETUPTOOLS_NAMES[alias.name]}")
        elif isinstance(node, ast.Call):
            # __import__("pkg_resources") / importlib.import_module("pkg_resources")
            f = node.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            if name in {"__import__", "import_module"} and node.args:
                a = node.args[0]
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    check(a.value, node.lineno)
    return found


def _text_problems(text: str) -> list[str]:
    found = []
    for i, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        for pat, why in SHELL_PATTERNS:
            if pat.search(line):
                found.append(f"{i}: {why}")
    return found


class DetectorSelfTest(unittest.TestCase):
    """検出器が古い書き方を拾うこと（拾えないまま緑になるのを防ぐ）。"""

    def test_module_detector(self):
        bad = (
            "import pkg_resources\n"
            "from pkg_resources import get_distribution\n"
            "from setuptools.command.easy_install import main\n"
            "from distutils.version import LooseVersion\n"
            "from setuptools import convert_path\n"
            "x = __import__('pkg_resources')\n"
        )
        self.assertEqual(len(_module_problems(bad)), 6)
        ok = "import setuptools\nfrom setuptools import setup, Extension\nimport importlib.metadata\n"
        self.assertEqual(_module_problems(ok), [])

    def test_text_detector(self):
        bad = "python setup.py install\npython setup.py develop --user\neasy_install foo\npython setup.py build --dry-run\n"
        self.assertEqual(len(_text_problems(bad)), 4)
        ok = "# python setup.py install は使わない\npip install -U pip setuptools wheel\npython3 scripts/agent_builder_setup.py --dry-run\n"
        self.assertEqual(_text_problems(ok), [])


class RepoUsageTest(unittest.TestCase):
    def test_no_removed_modules_in_python(self):
        problems = []
        for path in _git_ls("*.py"):
            if path.resolve() == Path(__file__).resolve():
                continue  # この試験自身は確かめのために distutils・pkg_resources を読む
            try:
                src = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if not any(k in src for k in ("pkg_resources", "setuptools", "distutils")):
                continue
            problems += [f"{path.relative_to(REPO)}:{p}" for p in _module_problems(src)]
        self.assertEqual(problems, [], "setuptools の新しい版・3.12 以上で消えた物を読み込んでいる")

    def test_no_removed_commands_in_shell_and_workflows(self):
        problems = []
        for path in _git_ls("*.sh", "*.bash", ".github/workflows/*.yml", ".github/workflows/*.yaml", "*Dockerfile"):
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            problems += [f"{path.relative_to(REPO)}:{p}" for p in _text_problems(text)]
        self.assertEqual(problems, [], "setup.py の直接実行・easy_install が残っている")

    def test_requirements_do_not_cap_setuptools(self):
        problems = []
        for path in _git_ls("*requirements*.txt"):
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except (UnicodeDecodeError, OSError):
                continue
            problems += [f"{path.relative_to(REPO)}:{i}" for i, l in enumerate(lines, 1) if PIN_PATTERN.match(l)]
        self.assertEqual(problems, [], "setuptools の上限固定（古い版に縛ると 3.12 以上の distutils が欠ける）")


class DistutilsShimTest(unittest.TestCase):
    """undetected-chromedriver（patcher.py）が頼る distutils.version.LooseVersion が通るか。"""

    def test_loose_version_available(self):
        try:
            import setuptools  # noqa: F401  # 3.12 以上は setuptools が distutils の写しを差し込む
        except ImportError:
            self.skipTest("setuptools が無い環境")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            from distutils.version import LooseVersion  # noqa: PLC0415

            self.assertLess(LooseVersion("120.0.6099.109"), LooseVersion("121.0.0"))

    def test_pkg_resources_not_required(self):
        """82.0.0 以降は pkg_resources が無い。リポの試験が pkg_resources 無しで通る前提を記録する。"""
        try:
            import setuptools
        except ImportError:
            self.skipTest("setuptools が無い環境")
        major = int(setuptools.__version__.split(".")[0])
        if major < 82:
            self.skipTest(f"setuptools {setuptools.__version__} は pkg_resources を同梱")
        with self.assertRaises(ImportError):
            import pkg_resources  # noqa: F401


if __name__ == "__main__":
    unittest.main()
