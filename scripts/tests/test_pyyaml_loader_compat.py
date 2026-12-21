"""PyYAML の読み方の試験（アイテム570・PyYAML 6.0.3→6.0.5 の還元）。

1. 状況ウォッチ（jarvis_situation_watch.py）は C 版の SafeLoader を使うが、結果は純 Python 版と同じ。
   C 版が無い PyYAML でも純 Python 版に落ちて動く。
2. リポのYAML（.github を除く）は、純 Python 版と C 版で読んだ結果が同じ。
   → C 版へ横に広げてよいかの根拠。読めないファイルは両方とも読めないこと。
3. リポのYAMLに、引用符なしの「9:00」のような値（YAML 1.1 では60進数の整数 540 になる）が無い。
   6.0.5 は60進数の桁数に上限を入れた（CVE）ので、そもそも60進数として読ませない。

CI は 3.9 では 6.0.3、3.14 では 6.0.5 が入るので、両方の版で同じ試験が通ることを見る。
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]

try:
    import yaml

    HAVE_YAML = True
except ImportError:  # pragma: no cover - CI では入れている
    HAVE_YAML = False

HAVE_LIBYAML = HAVE_YAML and hasattr(yaml, "CSafeLoader")


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _tracked_yaml_files() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z", "--", "*.yaml", "*.yml"],
            cwd=REPO,
            capture_output=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    files = []
    for raw in out.split(b"\0"):
        rel = raw.decode("utf-8")
        # .github は GHA が読む（PyYAML では読まない）。node_modules などは対象外
        if not rel or rel.startswith(".github/") or "node_modules/" in rel:
            continue
        p = REPO / rel
        if p.is_file():
            files.append(p)
    return files


def _read_all(text: str, loader: type) -> tuple[str, object]:
    try:
        return "ok", list(yaml.load_all(text, Loader=loader))
    except yaml.YAMLError as e:
        return "error", type(e).__name__


@unittest.skipUnless(HAVE_YAML, "PyYAML が無い")
class SituationWatchLoaderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sw = _load("jarvis_situation_watch_yaml_t", "scripts/jarvis_situation_watch.py")

    def test_uses_c_loader_when_available(self) -> None:
        expected = yaml.CSafeLoader if HAVE_LIBYAML else yaml.SafeLoader
        self.assertIs(self.sw._yaml_safe_loader(), expected)

    def test_registry_same_as_pure_python(self) -> None:
        text = self.sw.YAML_PATH.read_text(encoding="utf-8")
        self.assertEqual(self.sw.load_registry(), yaml.load(text, Loader=yaml.SafeLoader) or {})

    def test_falls_back_without_libyaml(self) -> None:
        with mock.patch.dict(yaml.__dict__):
            yaml.__dict__.pop("CSafeLoader", None)
            self.assertIs(self.sw._yaml_safe_loader(), yaml.SafeLoader)
            data = self.sw.load_registry()
        self.assertIsInstance(data, dict)
        self.assertIn("items", data)


@unittest.skipUnless(HAVE_YAML, "PyYAML が無い")
class RepoYamlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.files = _tracked_yaml_files()

    def test_found_files(self) -> None:
        if not self.files:
            self.skipTest("git ls-files が使えない")
        self.assertGreater(len(self.files), 50)

    @unittest.skipUnless(HAVE_LIBYAML, "libyaml 入りの PyYAML ではない")
    def test_c_loader_matches_pure_python(self) -> None:
        for p in self.files:
            text = p.read_text(encoding="utf-8")
            with self.subTest(file=str(p.relative_to(REPO))):
                self.assertEqual(
                    _read_all(text, yaml.CSafeLoader),
                    _read_all(text, yaml.SafeLoader),
                )

    def test_no_sexagesimal_scalars(self) -> None:
        found = []

        def walk(node, rel: str) -> None:
            if isinstance(node, yaml.ScalarNode):
                if node.tag in ("tag:yaml.org,2002:int", "tag:yaml.org,2002:float") and ":" in node.value:
                    found.append(f"{rel}:{node.start_mark.line + 1} {node.value}")
            elif isinstance(node, yaml.SequenceNode):
                for child in node.value:
                    walk(child, rel)
            elif isinstance(node, yaml.MappingNode):
                for k, v in node.value:
                    walk(k, rel)
                    walk(v, rel)

        for p in self.files:
            rel = str(p.relative_to(REPO))
            try:
                for doc in yaml.compose_all(p.read_text(encoding="utf-8"), Loader=yaml.SafeLoader):
                    if doc is not None:
                        walk(doc, rel)
            except yaml.YAMLError:
                continue
        self.assertEqual(found, [], "時刻などは引用符で囲む（例: \"9:00\"）。引用符なしは60進数の整数になる")

    def test_sexagesimal_behavior_is_known(self) -> None:
        # YAML 1.1 の決まり: 引用符なしの 9:00 は 540、引用符付きは文字列
        self.assertEqual(yaml.safe_load("t: 9:00"), {"t": 540})
        self.assertEqual(yaml.safe_load('t: "9:00"'), {"t": "9:00"})


if __name__ == "__main__":
    unittest.main()
