#!/usr/bin/env python3
"""Glucon: Obsidian ★Journal → glucon_journal_days（神大家関連のみ）.

Vercel はローカル Disk を見ないため、Mac で抜粋を jarvis-dashboard に投影する。

何をする: Journal の YYYY-MM-DD.md（同じ日の2つ目は YYYY-MM-DD_2.md）から直近 --days 日分を読み、
  神大家関連の行と周辺だけを抜き出して Supabase（jarvis-dashboard）の glucon_journal_days へ
  recorded_at ごとに upsert する（同じ日が2本ある時は抜粋の長い方）。行を消すことはしない。
画面: 使わない（ファイルを読んで HTTPS で Supabase に書くだけ。Selenium・ブラウザ・Keychain は不要）。
入力:
  Journal の場所  JARVIS_LANES_OBSIDIAN_JOURNAL → QUIET_EDGE_JOURNAL_DIR → config/dashboard_lanes.yaml の obsidian_journal
  秘密・設定の .env  JARVIS_ENV_FILE → JARVIS_PRIVATE_ENV_FILE → <リポ>/.env.jarvis_private（既に環境にある値が先）
  秘密  JARVIS_SUPABASE_URL と JARVIS_SUPABASE_SERVICE_ROLE_KEY（無ければ SUPABASE_SERVICE_ROLE_KEY）。値は出さない
使い方:
  python scripts/jarvis_glucon_journal_sync.py                 # 本番（90日分を upsert）
  python scripts/jarvis_glucon_journal_sync.py --dry-run --days 60   # 抜粋を作って頭だけ表示（Supabase に触れない・鍵も不要）
  python scripts/jarvis_glucon_journal_sync.py --check-config  # 設定の確かめだけ（Journal を数えるだけ・通信なし）
終了コード: 0=済み（--check-config は揃っている）／1=supabase-py が無い・--check-config で足りない物がある／
  2=Journal の場所が無い・Supabase の鍵が無い
テスト: scripts/tests/test_glucon_journal_sync_runner.py（通信なし）
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
YAML_PATH = ROOT / "config" / "dashboard_lanes.yaml"
ENV_PATH = ROOT / ".env.jarvis_private"
DEFAULT_DAYS = 90
DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:_[2-9])?\.md$")  # _2 = 同じ日の2つ目

KEYWORD_RE = re.compile(
    r"神大家|神尾屋|WeStudy|グルコン|物件|融資|空室|戸建|アパート|"
    r"LEAF|ミニテック|Raimo|AI推進|購入相談|管理会社|利回り|修繕|"
    r"インベース|買付|決済|賃料|大家|オリックス|滋賀銀行|公庫",
    re.I,
)

# 会社人事・社内業務（キーワード偶発ヒットで混入しやすい行を除外）
EXCLUDE_RE = re.compile(
    r"人員計画|採用枠|人事部|工数計上|防衛省|コンプライアンス監査|"
    r"社内DX|評価面談|1on1|ワンオンワン|組織改編|異動発令|"
    r"採用協議|チェックリスト展開|工数教育",
    re.I,
)

# 除外行でもこれがあれば神大家関連として残す
STRONG_KAMIOOYA_RE = re.compile(
    r"神大家|神尾屋|WeStudy|グルコン|物件購入|融資実行|空室|戸建|"
    r"アパート|LEAF|ミニテック|大家さん|利回り|買付|決済",
    re.I,
)


def env_path() -> Path:
    """秘密・設定の .env。ランナーと同じ順（JARVIS_ENV_FILE → JARVIS_PRIVATE_ENV_FILE → リポ直下）。"""
    raw = (os.environ.get("JARVIS_ENV_FILE") or os.environ.get("JARVIS_PRIVATE_ENV_FILE") or "").strip()
    return Path(raw).expanduser() if raw else ENV_PATH


def load_env() -> None:
    path = env_path()
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def journal_dir() -> Path:
    reg = yaml.safe_load(YAML_PATH.read_text(encoding="utf-8")) or {}
    raw = (
        os.environ.get("JARVIS_LANES_OBSIDIAN_JOURNAL")
        or os.environ.get("QUIET_EDGE_JOURNAL_DIR")
        or reg.get("obsidian_journal")
        or ""
    )
    return Path(str(raw)).expanduser()


def supabase_settings() -> tuple[str, str]:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (
        os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
        or os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or ""
    ).strip()
    return url, key


def iter_journal_notes(jdir: Path, cutoff: date):
    """(日付, パス) を古い順に。日付の名前でない .md と cutoff より前は飛ばす。"""
    for path in sorted(jdir.rglob("????-??-??*.md")):
        m = DATE_RE.match(path.name)
        if not m:
            continue
        try:
            day = date.fromisoformat(m.group(1))
        except ValueError:  # 2026-13-40.md など
            continue
        if day < cutoff:
            continue
        yield day, path


def check_config(days: int) -> int:
    """設定の確かめだけ。Journal を数え、鍵は有無だけ。通信・書き込みなし。"""
    ng = 0

    def report(ok: bool, text: str) -> None:
        nonlocal ng
        print(f"  {'OK' if ok else 'NG'}  {text}")
        if not ok:
            ng = 1

    print("glucon_journal_sync: --check-config（通信・書き込みなし。秘密は有無だけ）")
    path = env_path()
    print(f"  --  .env: {path}（{'あり' if path.is_file() else '無し'}）")
    try:
        jdir = journal_dir()
    except Exception as e:  # 設定 YAML が読めない
        report(False, f"Journal の場所: 設定が読めない（{type(e).__name__}）")
        jdir = None
    if jdir is not None:
        ok = jdir.is_dir()
        report(ok, f"Journal の場所: {jdir}（{'あり' if ok else '無い'}）")
        if ok:
            cutoff = date.today() - timedelta(days=max(1, days))
            n = sum(1 for _ in iter_journal_notes(jdir, cutoff))
            print(f"  --  直近 {max(1, days)} 日の日付ノート: {n} 本")
    url, key = supabase_settings()
    report(bool(url), f"設定 JARVIS_SUPABASE_URL: {'あり' if url else '未設定'}")
    report(bool(key), f"設定 JARVIS_SUPABASE_SERVICE_ROLE_KEY: {'あり' if key else '未設定'}")
    try:
        import supabase  # noqa: F401
        report(True, "supabase-py が入っている")
    except ImportError:
        report(False, "supabase-py が入っていない（pip install supabase）")
    return ng


def clean_line(s: str) -> str:
    s = re.sub(r"[*`_]+", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def find_keywords(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for m in KEYWORD_RE.finditer(text):
        k = m.group(0)
        if k.lower() not in seen:
            seen.add(k.lower())
            found.append(k)
    return found


def line_is_kamiooya(line: str) -> bool:
    """キーワードヒットかつ会社人事行でないこと。"""
    if not KEYWORD_RE.search(line):
        return False
    if EXCLUDE_RE.search(line) and not STRONG_KAMIOOYA_RE.search(line):
        return False
    return True


def extract_kamiooya_excerpt(text: str, max_chars: int = 2400) -> tuple[str, list[str]]:
    """キーワードヒット行と周辺を抜粋。ヒットが無ければ空。"""
    keywords = find_keywords(text)
    if not keywords and not re.search(r"kamiooya|westudy|glucon", text, re.I):
        return "", []

    lines = text.splitlines()
    chunks: list[str] = []
    for i, line in enumerate(lines):
        if not line_is_kamiooya(line):
            continue
        for j in range(max(0, i - 1), min(len(lines), i + 5)):
            # 周辺行も人事だけの行は落とす
            if EXCLUDE_RE.search(lines[j]) and not STRONG_KAMIOOYA_RE.search(lines[j]):
                continue
            t = clean_line(lines[j])
            if t and t not in chunks:
                chunks.append(t)
        if sum(len(c) for c in chunks) >= max_chars:
            break

    # 「主要戦果」ブロック内のキーワード行も優先
    if not chunks:
        in_battle = False
        for line in lines:
            s = line.strip()
            if "主要戦果" in s:
                in_battle = True
                continue
            if s.startswith("## ") or s.startswith("---"):
                in_battle = False
            if in_battle and line_is_kamiooya(s):
                chunks.append(clean_line(s))

    excerpt = "\n".join(chunks)[:max_chars]
    if not excerpt:
        return "", []
    return excerpt, find_keywords(excerpt) or keywords


def longest_per_day(rows: list[dict]) -> list[dict]:
    """同じ日のノートが2つ（YYYY-MM-DD_2.md）ある時は、抜粋の長い方だけ残す。"""
    best: dict[str, dict] = {}
    for r in rows:
        cur = best.get(r["recorded_at"])
        if cur is None or r["char_count"] > cur["char_count"]:
            best[r["recorded_at"]] = r
    return [best[k] for k in sorted(best)]


def build_rows(jdir: Path, days: int) -> list[dict]:
    cutoff = date.today() - timedelta(days=max(1, days))
    rows: list[dict] = []
    for day, path in iter_journal_notes(jdir, cutoff):
        text = path.read_text(encoding="utf-8", errors="replace")
        excerpt, keywords = extract_kamiooya_excerpt(text)
        if not excerpt:
            continue
        rows.append(
            {
                "recorded_at": day.isoformat(),
                "excerpt": excerpt,
                "keywords": keywords,
                "char_count": len(excerpt),
                "synced_at": datetime.now().astimezone().isoformat(),
            }
        )
    return longest_per_day(rows)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Glucon Journal sync (神大家関連)")
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS, help=f"直近何日分を読むか（既定 {DEFAULT_DAYS}・1 未満は 1）")
    ap.add_argument("--dry-run", action="store_true", help="抜粋を作って頭だけ表示。Supabase に触れない")
    ap.add_argument("--check-config", action="store_true", help="設定の確かめだけ（通信・書き込みなし）")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    load_env()
    if args.check_config:
        return check_config(args.days)

    jdir = journal_dir()
    if not jdir.is_dir():
        print(f"journal dir missing: {jdir}", file=sys.stderr)
        return 2

    url, key = supabase_settings()
    if not args.dry_run and (not url or not key):
        print("JARVIS_SUPABASE_URL / SERVICE_ROLE_KEY missing", file=sys.stderr)
        return 2

    rows = build_rows(jdir, args.days)
    print(f"# glucon journal sync: dir={jdir} hits={len(rows)} days={args.days}")
    if args.dry_run:
        for r in rows[:8]:
            print(f"- {r['recorded_at']} kw={r['keywords'][:5]} chars={r['char_count']}")
        return 0

    try:
        from supabase import create_client
    except ImportError:
        print("need supabase-py", file=sys.stderr)
        return 1
    sb = create_client(url, key)
    for r in rows:
        sb.table("glucon_journal_days").upsert(r, on_conflict="recorded_at").execute()
    print(f"# upserted={len(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
