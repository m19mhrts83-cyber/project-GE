#!/usr/bin/env python3
"""Orca 定時「業者サイトの見回り（テクプロ・リタ不動産）」の事前チェック。

終了コード: 0=AIを起こす（新着あり／サイトが読めない・形が変わった） 1=見送り（全部記録済み）
最後の行: seen=<見た件数> new=<新しい件数> [error=<site>]
AIを呼ばない・何も書かない・読むだけ。標準ライブラリのみ。全体60秒以内。
会員限定（画像セルに「会員限定」の札がある物）は除く。除けない形に変わった時は含まれる。
"""
import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

TP_URL = "https://storage.googleapis.com/techpro-property-public/prod/properties.json"
RITA_URL = ("https://rita-hudousan.com/list.php?pref_id%5B%5D=22&pref_id%5B%5D=23"
            "&pref_id%5B%5D=24&display_num=100")
PREFS = {"愛知県", "岐阜県", "三重県"}
DEFAULT_SEEN = Path.home() / ".jarvis_reports/property_watch_seen.json"
DEADLINE = time.monotonic() + 55


def fetch(url, headers=None):
    left = max(3, DEADLINE - time.monotonic())
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=min(25, left)) as r:
        return r.read()


def load_seen(path):
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    if isinstance(d, dict):
        d = d.get("seen", [])
    if isinstance(d, dict):
        d = list(d)
    return {str(x) for x in d} if isinstance(d, list) else set()


def techpro_keys():
    d = json.loads(fetch(TP_URL).decode("utf-8"))
    items = d if isinstance(d, list) else next((v for v in d.values() if isinstance(v, list)), [])
    return {f"tp:{x['id']}" for x in items if isinstance(x, dict) and x.get("pref") in PREFS and x.get("id")}


def rita_keys():
    html = fetch(RITA_URL, {"User-Agent": "Mozilla/5.0"}).decode("cp932", errors="replace")
    keys = set()
    for cell in re.findall(r"<td[^>]*>(.*?)</td>", html, flags=re.S):
        if "会員限定" in cell:
            continue
        keys.update(f"rita:{m}" for m in re.findall(r"(s_r_\d+)/index", cell))
    return keys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seen", default=str(DEFAULT_SEEN))
    a = ap.parse_args()
    seen_prev = load_seen(a.seen)
    keys, errors = set(), []
    for name, fn in (("techpro", techpro_keys), ("rita", rita_keys)):
        try:
            got = fn()
            if not got:
                errors.append(name)
            keys |= got
        except Exception:
            errors.append(name)
    new = keys - seen_prev
    line = f"seen={len(keys)} new={len(new)}"
    if errors:
        line += " error=" + ",".join(errors)
    print(line)
    return 0 if (new or errors) else 1


if __name__ == "__main__":
    sys.exit(main())
