#!/usr/bin/env python3
"""音声入力（Typeless・Speakly）の読み替え辞書を引く・当てる（AI なし・標準ライブラリだけ）。

辞書は Supabase（jarvis-dashboard PJ）の voice_corrections。中身（人名・社名・物件名）は公開リポに置かない。

  # 引く（誤記でも正しい語でも当たる）
  python3 scripts/voice_fix.py lookup バントさん
  # 一覧（既定は proposed。--status confirmed / rejected / all）
  python3 scripts/voice_fix.py list --status all
  # 当てる: confirmed は置き換え、proposed は印〔→候補?〕だけ。原文は残し、隣に *.voicefix.<拡張子> を書く
  python3 scripts/voice_fix.py apply 議事録.md            # → 議事録.voicefix.md
  python3 scripts/voice_fix.py apply 議事録.md --stdout   # 書かずに出す
  # 足す（既定 proposed）・確かめる
  python3 scripts/voice_fix.py add --wrong ラッピー --correct チャッピー --kind person --source 'session:3e697b3f'
  python3 scripts/voice_fix.py confirm 12 --by matsuno
  python3 scripts/voice_fix.py reject 13 --by matsuno --note '本当に Zapier の話だった'
  # まとめて入れる（JSON の配列。同じ wrong/correct は重ねない）
  python3 scripts/voice_fix.py import ~/git-repos/.jarvis_state/voice_corrections/seed.json

鍵は JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY（環境変数か .env.jarvis_private）。値は表示しない。
行は消さない（違ったら reject）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

REPO = Path(__file__).resolve().parents[1]
TABLE = "voice_corrections"
KINDS = ("person", "company", "property", "tool", "general")
STATUSES = ("proposed", "confirmed", "rejected")
MARK_OPEN, MARK_CLOSE = "〔→", "?〕"


# ---------------------------------------------------------------- 当てる（ネットワーク不要・テスト対象）


def apply_text(text: str, rows: Iterable[dict[str, Any]], *, mark_proposed: bool = True) -> tuple[str, list[dict[str, Any]]]:
    """confirmed は置き換え、proposed は直後に〔→候補?〕を付けるだけ。rejected は無視。

    mark_proposed=False は proposed に印も付けない（数えるだけ。人に見せる清書用）。
    real_word=true（Zapier・Dify のような実在の語。2026-12-08 松野さん決定）は confirmed でも置き換えず、
    mark_proposed に関係なく必ず印だけ付ける。

    長い誤記から先に1回だけ走査するので、置き換えた結果をもう一度置き換えることはない。
    戻り値: (新しい本文, 当たった行ごとの {id, wrong_text, correct_text, status, count})
    """
    by_wrong: dict[str, dict[str, Any]] = {}
    proposals: dict[str, list[str]] = {}
    for r in rows:
        st = r.get("status")
        w = (r.get("wrong_text") or "").strip()
        c = (r.get("correct_text") or "").strip()
        if not w or not c or st not in ("confirmed", "proposed"):
            continue
        if st == "confirmed":
            # 同じ誤記に confirmed が2つあれば先の1つ（id の小さい方）だけ
            prev = by_wrong.get(w)
            if prev is None or prev.get("status") != "confirmed" or (r.get("id") or 0) < (prev.get("id") or 0):
                by_wrong[w] = r
        else:
            proposals.setdefault(w, [])
            if c not in proposals[w]:
                proposals[w].append(c)
            by_wrong.setdefault(w, r)
    if not by_wrong:
        return text, []
    pattern = re.compile("|".join(re.escape(w) for w in sorted(by_wrong, key=len, reverse=True)))
    protected = _protected_spans(text)
    counts: dict[str, int] = {}
    skipped: dict[str, int] = {}

    def repl(m: re.Match[str]) -> str:
        w = m.group(0)
        r = by_wrong[w]
        if _should_skip(text, m.start(), m.end(), r, protected):
            skipped[w] = skipped.get(w, 0) + 1
            return w
        counts[w] = counts.get(w, 0) + 1
        if r.get("status") == "confirmed" and not r.get("real_word"):
            return r["correct_text"]
        if not mark_proposed and not r.get("real_word"):
            return w
        return f"{w}{MARK_OPEN}{'／'.join(proposals.get(w) or [r['correct_text']])}{MARK_CLOSE}"

    out = pattern.sub(repl, text)
    hits = [
        {"id": by_wrong[w].get("id"), "wrong_text": w, "correct_text": by_wrong[w]["correct_text"],
         "status": by_wrong[w]["status"], "count": counts.get(w, 0), "skipped": skipped.get(w, 0),
         "replaced": by_wrong[w]["status"] == "confirmed" and not by_wrong[w].get("real_word")}
        for w in sorted(set(counts) | set(skipped))
    ]
    return out, hits


_PROTECT = re.compile(r"https?://[^\s)>\]」]+|`[^`\n]+`")
_WORD = re.compile(r"[A-Za-z0-9_]")


def _protected_spans(text: str) -> list[tuple[int, int]]:
    """URL と `コード` の中は当てない（パスやコマンドを壊さない）。"""
    return [(m.start(), m.end()) for m in _PROTECT.finditer(text)]


def _should_skip(text: str, start: int, end: int, row: dict[str, Any], protected: list[tuple[int, int]]) -> bool:
    """語全体一致（word_only）・前後の語（skip_if_near）・URL/コードの中で外す。status は見ない・変えない。"""
    if any(a <= start and end <= b for a, b in protected):
        return True
    if row.get("word_only"):
        w = text[start:end]
        if _WORD.match(w[:1]) and start > 0 and _WORD.match(text[start - 1]):
            return True
        if _WORD.match(w[-1:]) and end < len(text) and _WORD.match(text[end]):
            return True
    near = [str(x).lower() for x in (row.get("skip_if_near") or []) if str(x).strip()]
    if near:
        n = int(row.get("near_chars") or 20)
        around = (text[max(0, start - n):start] + "\n" + text[end:end + n]).lower()
        if any(x in around for x in near):
            return True
    return False


def lookup_rows(word: str, rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    w = word.strip()
    return [r for r in rows if w and (w in (r.get("wrong_text") or "") or w in (r.get("correct_text") or ""))]


def output_path(src: Path) -> Path:
    return src.with_name(f"{src.stem}.voicefix{src.suffix}")


def normalize_row(d: dict[str, Any]) -> dict[str, Any]:
    w = (d.get("wrong_text") or d.get("wrong") or "").strip()
    c = (d.get("correct_text") or d.get("correct") or "").strip()
    if not w or not c or w == c:
        raise ValueError(f"wrong/correct が空か同じ: {w!r} → {c!r}")
    kind = d.get("kind") or "general"
    status = d.get("status") or "proposed"
    if kind not in KINDS:
        raise ValueError(f"kind は {'/'.join(KINDS)}: {kind}")
    if status not in STATUSES:
        raise ValueError(f"status は {'/'.join(STATUSES)}: {status}")
    row: dict[str, Any] = {"wrong_text": w, "correct_text": c, "kind": kind, "status": status}
    for k in ("source", "first_seen", "confirmed_by", "note"):
        if d.get(k):
            row[k] = str(d[k])[:500]
    if status == "confirmed":
        row.setdefault("confirmed_by", "matsuno")
        row["confirmed_at"] = d.get("confirmed_at") or datetime.now(timezone.utc).isoformat(timespec="seconds")
    return row


# ---------------------------------------------------------------- Supabase（PostgREST）


def load_env() -> None:
    need = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if all(os.environ.get(k) for k in need):
        return
    for env in (REPO / ".env.jarvis_private", Path.home() / "git-repos" / ".env.jarvis_private"):
        if not env.exists():
            continue
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip().removeprefix("export ")
            k, sep, v = line.partition("=")
            if sep and k.strip() in need and not os.environ.get(k.strip()):
                os.environ[k.strip()] = v.strip().strip('"').strip("'")
        return


def _req(method: str, path: str, body: Any = None, prefer: str | None = None) -> Any:
    load_env()
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip().rstrip("/")
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise RuntimeError("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が無い")
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if prefer:
        headers["Prefer"] = prefer
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{url}/rest/v1/{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            raw = res.read().decode("utf-8")
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:200]}") from None


def fetch_rows(status: str | None = None) -> list[dict[str, Any]]:
    q = "select=*&order=id"
    if status and status != "all":
        q += f"&status=eq.{urllib.parse.quote(status)}"
    return _req("GET", f"{TABLE}?{q}") or []


def insert_rows(rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    keys = sorted({k for r in rows for k in r})  # PostgREST の一括は全行で同じ列が要る
    rows = [{k: r.get(k) for k in keys} for r in rows]
    res = _req("POST", f"{TABLE}?on_conflict=wrong_text,correct_text", rows,
               prefer="resolution=ignore-duplicates,return=representation")
    return len(res or [])


def patch_row(rid: int, fields: dict[str, Any]) -> dict[str, Any] | None:
    fields = {**fields, "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    res = _req("PATCH", f"{TABLE}?id=eq.{int(rid)}", fields, prefer="return=representation")
    return (res or [None])[0]


def fix_text(text: str, *, count: bool = True, mark_proposed: bool = True) -> tuple[str, list[dict[str, Any]], str | None]:
    """ほかの道具（714 議事録など）から呼ぶ入口。辞書を読んで当てる。

    戻り値: (直した本文, 当たり, 読めなかった理由)。読めない時は本文をそのまま返し、理由を返す
    （「辞書なし」と扱わず、呼び手が「辞書未適用」と記録する）。原文は呼び手が残す。
    """
    try:
        rows = fetch_rows("all")
    except (RuntimeError, OSError) as e:
        return text, [], str(e)[:200]
    out, hits = apply_text(text, rows, mark_proposed=mark_proposed)
    if count and hits:
        add_hits(hits, rows)
    return out, hits, None


def add_hits(hits: list[dict[str, Any]], rows: list[dict[str, Any]]) -> None:
    current = {r.get("id"): r for r in rows}
    for h in hits:
        if h.get("count") and h.get("id") in current:
            try:
                patch_row(h["id"], {"hits": int(current[h["id"]].get("hits") or 0) + h["count"]})
            except RuntimeError:
                pass  # 数え損ねても本文の直しは止めない


# ---------------------------------------------------------------- CLI


def _fmt(r: dict[str, Any]) -> str:
    return f"#{r.get('id')} [{r.get('status')}/{r.get('kind')}] {r.get('wrong_text')} → {r.get('correct_text')}  (hits {r.get('hits', 0)})"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="音声入力の読み替え辞書（voice_corrections）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("lookup", help="語を引く")
    p.add_argument("word")
    p = sub.add_parser("list", help="一覧")
    p.add_argument("--status", default="proposed", choices=(*STATUSES, "all"))
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("apply", help="ファイルに当てる（原文は残す）")
    p.add_argument("file")
    p.add_argument("--stdout", action="store_true", help="書かずに標準出力へ")
    p.add_argument("--out", help="書き先（既定 <名前>.voicefix.<拡張子>）")
    p.add_argument("--no-count", action="store_true", help="hits を数えない（試し）")
    p = sub.add_parser("add", help="1件足す（既定 proposed）")
    p.add_argument("--wrong", required=True)
    p.add_argument("--correct", required=True)
    p.add_argument("--kind", default="general", choices=KINDS)
    p.add_argument("--status", default="proposed", choices=("proposed", "confirmed"))
    p.add_argument("--source")
    p.add_argument("--note")
    for name in ("confirm", "reject"):
        p = sub.add_parser(name, help=f"{name}（行は消さない）")
        p.add_argument("id", type=int)
        p.add_argument("--by", default="matsuno")
        p.add_argument("--note")
    p = sub.add_parser("import", help="JSON 配列をまとめて入れる")
    p.add_argument("file")
    args = ap.parse_args(argv)

    try:
        if args.cmd == "lookup":
            hits = lookup_rows(args.word, fetch_rows("all"))
            print("\n".join(_fmt(r) for r in hits) if hits else "なし")
        elif args.cmd == "list":
            rows = fetch_rows(args.status)
            print(json.dumps(rows, ensure_ascii=False, indent=1) if args.json else "\n".join(_fmt(r) for r in rows) or "なし")
        elif args.cmd == "apply":
            src = Path(args.file)
            text, hits = apply_text(src.read_text(encoding="utf-8"), fetch_rows("all"))
            if args.stdout:
                sys.stdout.write(text)
            else:
                dst = Path(args.out) if args.out else output_path(src)
                if dst.resolve() == src.resolve():
                    raise RuntimeError("原文は上書きしない（--out に別の名前を）")
                dst.write_text(text, encoding="utf-8")
                print(f"書いた: {dst}")
            for h in hits:
                print(f"  {'置換' if h['replaced'] else '印'} {h['wrong_text']} → {h['correct_text']} ×{h['count']}"
                      + (f"（文脈で外した ×{h['skipped']}）" if h.get("skipped") else ""), file=sys.stderr)
            if not args.no_count:
                add_hits(hits, fetch_rows("all"))
        elif args.cmd == "add":
            row = normalize_row({"wrong_text": args.wrong, "correct_text": args.correct, "kind": args.kind,
                                 "status": args.status, "source": args.source, "note": args.note,
                                 "first_seen": datetime.now().date().isoformat()})
            n = insert_rows([row])
            print("足した" if n else "同じ組が既にある（重ねない）")
        elif args.cmd in ("confirm", "reject"):
            fields: dict[str, Any] = {"status": "confirmed" if args.cmd == "confirm" else "rejected", "confirmed_by": args.by,
                                      "confirmed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            if args.note:
                fields["note"] = args.note[:500]
            r = patch_row(args.id, fields)
            print(_fmt(r) if r else f"#{args.id} が無い")
        elif args.cmd == "import":
            data = json.loads(Path(args.file).expanduser().read_text(encoding="utf-8"))
            rows = [normalize_row(d) for d in data]
            n = insert_rows(rows)
            print(f"入れた {n} / {len(rows)} 件（残りは同じ組が既にある）")
    except (RuntimeError, ValueError, OSError) as e:
        print(f"できなかった: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
