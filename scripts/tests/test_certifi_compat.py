"""certifi と証明書の確認の試験（アイテム570・certifi 2026.6.17→2026.11.20 の還元）。

1. requirements に certifi を書く所は、下限が 2026.10.19 以上。
   2026.10.18 より前は、鍵が漏れた emSign ECC Root CA - G3 を信頼したまま（GHSA-6q48-6c7w-9gw2）。
2. Python とシェルに、証明書の確認を飛ばす書き方が無い。
"""
from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MINIMUM = (2026, 10, 19)
DIRECT = "scripts/stock_fx_backtest/earnings/requirements-daily.txt"
BYPASS = re.compile(
    r"--trusted-host|_create_unverified_context|\bCERT_NONE\b|check_hostname\s*=\s*False"
    r"|\b(?:requests|httpx|session|sess)\b.*\bverify\s*=\s*False|\bcurl\b.*\s(?:--insecure|-[a-zA-Z]*k[a-zA-Z]*)(?:\s|$)"
)


def _tracked(*patterns: str) -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z", *patterns], cwd=REPO, capture_output=True, check=True, timeout=30
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [p for p in (REPO / n for n in out.decode("utf-8").split("\0") if n) if p.is_file()]


def _floor(line: str) -> tuple[int, ...] | None:
    m = re.match(r"certifi\s*(?:>=|==)\s*(\d+(?:\.\d+)*)", line.strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


class CertifiTest(unittest.TestCase):
    def test_floor(self) -> None:
        files = _tracked("*requirements*.txt")
        if not files:
            self.skipTest("git ls-files が使えない")
        seen, bad = set(), []
        for f in files:
            for line in f.read_text(encoding="utf-8").splitlines():
                if re.match(r"\s*certifi\b", line):
                    seen.add(str(f.relative_to(REPO)))
                    if (_floor(line) or (0,)) < MINIMUM:
                        bad.append(f"{f.relative_to(REPO)}: {line}")
        self.assertEqual(bad, [])
        self.assertIn(DIRECT, seen)

    def test_no_verification_bypass(self) -> None:
        files = _tracked("*.py", "*.sh")
        if not files:
            self.skipTest("git ls-files が使えない")
        bad = []
        for f in files:
            if "tests" in f.relative_to(REPO).parts:
                continue
            for i, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if not line.lstrip().startswith("#") and BYPASS.search(line):
                    bad.append(f"{f.relative_to(REPO)}:{i}")
        self.assertEqual(bad, [])

    def test_detectors(self) -> None:
        self.assertLess(_floor("certifi>=2024"), MINIMUM)
        self.assertIsNone(_floor("certifi"))
        for line in ("requests.get(u, verify=False)", "curl -sk https://x", "pip install --trusted-host pypi.org x"):
            self.assertRegex(line, BYPASS)
        for line in ("hub.link_items(sb, links, verify=False)", "curl -fsS https://x", "curl -s --max-time 5 x"):
            self.assertNotRegex(line, BYPASS)


if __name__ == "__main__":
    unittest.main()
