"""FB対応PRの各コミット前にステージ済み追加行と公開用のPR本文を検査する。"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path

import public_repo_guard as guard

POLICY = guard.REPO / "config/fb_pr_policy.json"


def findings(rows, patterns, allow):
    for line_number, line in rows:
        normalized = unicodedata.normalize("NFKC", line)
        for label, pattern in patterns.items():
            if re.search(pattern, normalized):
                yield f"{line_number}行目: {label}"
        if guard.scan_line(normalized, allow):
            yield f"{line_number}行目: 連絡先等"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--body-file", type=Path, required=True)
    args = parser.parse_args()
    patterns = json.loads(POLICY.read_text(encoding="utf-8"))["sensitive_patterns"]
    allow = guard.load_allow()
    names, added = guard.changed(None, None, True)
    problems = []
    if guard.check(names, added, guard.load_patterns(), allow):
        problems.append("ステージ済み差分が公開リポ共通検査に該当")
    for index, rows in enumerate(added.values(), start=1):
        problems.extend(f"差分ファイル{index} {hit}" for hit in findings(rows, patterns, allow))
    body = args.body_file.read_text(encoding="utf-8").splitlines()
    if not body or body[0] not in {f"マージ区分: {v}" for v in ("記録のみ", "軽い直し", "要判断")}:
        problems.append("PR本文の先頭にマージ区分が必要")
    problems.extend(f"PR本文 {hit}" for hit in findings(enumerate(body, 1), patterns, allow))
    for problem in problems:
        print(problem)
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
