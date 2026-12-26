#!/usr/bin/env python3
"""スカイダイブ（ChatGPT の Mac 画面操作）の設定と状態をダッシュボードへ写す（アイテム651・ルールのみ・LLM なし）。

Mac の記録を読むだけ。音声コントロールの設定も、スカイダイブ自体も変えない・動かさない。
  自動で読む:
    1. 音声コントロールの独自コマンド（名前・ショートカット・オンか・声で認識した回数）
    2. スカイダイブに頼んだ仕事（題名・頼んだ言葉・状態・日時）。アプリが取り消し扱いにした物は件数だけ
    3. アプリの版・考える深さの設定
  手入力: config/skydive_manual.json（枠の説明・登録するはずのコマンド・これから頼む仕事・動作を確かめた日）
sync_meta の `skydive_now` に写す。画面は Jarvis Dashboard の /skydive。

  python3 scripts/jarvis_skydive_snapshot.py          # 表示だけ
  python3 scripts/jarvis_skydive_snapshot.py --push   # Supabase へ写す

読めなかった所は problems に理由を書き、0件・未登録とは扱わない。操作の中身（暗号化された記録）は読まない。
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import sqlite3
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HOME = Path(os.path.expanduser("~"))
PREFS = HOME / "Library/Preferences"
COMMANDS_PLIST = PREFS / "com.apple.speech.recognition.AppleSpeechRecognition.CustomCommands.plist"
SPEECH_PREFS_PLIST = PREFS / "com.apple.speech.recognition.AppleSpeechRecognition.prefs.plist"
APP_PREFS_PLIST = PREFS / "com.openai.Tinysky.plist"
APP_INFO_PLIST = HOME / ".codex/skydive/Skydive.app/Contents/Info.plist"
TASKS_DIR = HOME / "Library/Application Support/com.openai.sky.dive/Tasks"
MANUAL_PATH = Path(__file__).resolve().parents[1] / "config/skydive_manual.json"

SYNC_KEY = "skydive_now"
BUNDLE_ID = "com.openai.sky.dive"
JOBS_KEEP = 20
TEXT_MAX = 200

MODIFIERS = ((262144, "Control"), (524288, "Option"), (131072, "Shift"), (1048576, "Command"))
KEYS = {0: "A", 1: "S", 2: "D", 3: "F", 4: "H", 5: "G", 6: "Z", 7: "X", 8: "C", 9: "V", 11: "B", 12: "Q", 13: "W",
        14: "E", 15: "R", 16: "Y", 17: "T", 31: "O", 32: "U", 34: "I", 35: "P", 37: "L", 38: "J", 40: "K", 45: "N",
        46: "M", 36: "Return", 48: "Tab", 49: "Space", 53: "Esc"}


def iso(ts: float | None) -> str | None:
    return None if ts is None else datetime.fromtimestamp(float(ts), timezone.utc).isoformat(timespec="seconds")


def norm(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s)).lower()


def mask(s: str) -> str:
    """頼んだ言葉に混じったメールアドレスと長い数字は伏せる。"""
    s = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "（メール）", s)
    s = re.sub(r"\d(?:[\d\-\s]{4,}\d)", "（数字）", s)
    return s if len(s) <= TEXT_MAX else s[:TEXT_MAX] + "…"


def shortcut_text(code: Any, flags: Any) -> str | None:
    if code is None:
        return None
    mods = [name for bit, name in MODIFIERS if int(flags or 0) & bit]
    return "＋".join(mods + [KEYS.get(int(code), f"キー番号{int(code)}")])


def load_plist(path: Path) -> dict[str, Any]:
    with open(path, "rb") as fh:
        return plistlib.load(fh)


# ------------------------------------------------------------------ 読む
def read_commands(path: Path = COMMANDS_PLIST, prefs: Path = SPEECH_PREFS_PLIST) -> list[dict[str, Any]]:
    """独自コマンドのうち、スカイダイブ宛てか名前にスカイダイブが入る物だけ。ほかのコマンドは写さない。"""
    data = load_plist(path)
    try:
        counts = load_plist(prefs).get("DictationIMCommandCounts") or {}
    except (OSError, ValueError, plistlib.InvalidFileException):
        counts = None
    out = []
    for cid, c in data.items():
        if not cid.startswith("Custom.") or not isinstance(c, dict):
            continue
        by_lang = c.get("CustomCommands") or {}
        names = [n for lst in by_lang.values() for n in lst]
        if not names:
            continue
        hit = c.get("CustomScope") == BUNDLE_ID or any("スカイダイブ" in norm(n) or "skydive" in norm(n) for n in names)
        if not hit:
            continue
        mod = c.get("CustomModifyDate")
        out.append({
            "name": names[0], "aliases": names[1:],
            "shortcut": shortcut_text(c.get("CustomShortcutKeyCode"), c.get("CustomShortcutModifierFlags")),
            "only_in_app": c.get("CustomScope") == BUNDLE_ID,
            "enabled": str(c.get("Enabled", True)).lower() not in ("0", "false"),
            "modified_at": mod.replace(tzinfo=timezone.utc).isoformat() if isinstance(mod, datetime) else None,
            "heard": None if counts is None else int(counts.get(cid, 0)),
        })
    return out


def read_voice_control() -> bool | None:
    v = load_plist(PREFS / "com.apple.Accessibility.plist").get("CommandAndControlEnabled")
    return None if v is None else bool(v)


def read_jobs(base: Path = TASKS_DIR) -> dict[str, Any]:
    paths = sorted(base.glob("*/primary.sqlite3"))
    if not paths:
        raise FileNotFoundError("頼んだ仕事の記録が見つからない")
    jobs, dismissed = [], 0
    for p in paths:
        con = sqlite3.connect(f"{p.as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            for (rec,) in con.execute("select record from tasks"):
                d = json.loads(rec)
                if d.get("hidden"):
                    dismissed += 1
                    continue
                jobs.append({"title": mask(d.get("title") or "（題名なし）"), "prompt": mask(d.get("request") or "") or None,
                             "state": d.get("state"), "created_at": iso(d.get("created")), "changed_at": iso(d.get("changed"))})
        finally:
            con.close()
    jobs.sort(key=lambda j: j["created_at"] or "", reverse=True)
    return {"items": jobs[:JOBS_KEEP], "total": len(jobs), "dismissed": dismissed}


def read_app() -> dict[str, Any]:
    out = {"version": load_plist(APP_INFO_PLIST).get("CFBundleShortVersionString"), "reasoning": None}
    try:
        out["reasoning"] = load_plist(APP_PREFS_PLIST).get("skydive.reasoning")
    except FileNotFoundError:
        pass
    return out


# ------------------------------------------------------------------ まとめる
def merge_commands(found: list[dict[str, Any]] | None, manual: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """status: verified（動作確認済み・手入力の日付がある）/ registered / off / missing / unknown（設定を読めなかった）。"""
    rows, used = [], set()

    def row(m: dict[str, Any], f: dict[str, Any] | None, status: str) -> dict[str, Any]:
        exp = m.get("expected_shortcut")
        act = f["shortcut"] if f else None
        return {"name": f["name"] if f else m["name"], "status": status, "shortcut": act, "expected_shortcut": exp,
                "mismatch": bool(f and exp and norm(exp) != norm(act or "")),
                "only_in_app": f["only_in_app"] if f else None, "modified_at": f["modified_at"] if f else None,
                "heard": f["heard"] if f else None, "purpose": m.get("purpose"),
                "verified_on": m.get("verified_on"), "source": m.get("source")}

    def status_of(f: dict[str, Any], m: dict[str, Any]) -> str:
        return "off" if not f["enabled"] else "verified" if m.get("verified_on") else "registered"

    for m in manual:
        if found is None:
            rows.append(row(m, None, "unknown"))
            continue
        i = next((i for i, f in enumerate(found) if i not in used
                  and norm(m["name"]) in [norm(n) for n in [f["name"], *f["aliases"]]]), None)
        if i is None:
            rows.append(row(m, None, "missing"))
        else:
            used.add(i)
            rows.append(row(m, found[i], status_of(found[i], m)))
    for i, f in enumerate(found or []):
        if i not in used:
            rows.append(row({}, f, status_of(f, {})))
    return rows


def collect(now: float, manual: dict[str, Any]) -> dict[str, Any]:
    problems: list[str] = []

    def safe(label: str, fn: Any) -> Any:
        try:
            return fn()
        except Exception as e:  # 1か所読めなくても残りは写す
            problems.append(f"{label}を読めなかった（{type(e).__name__}）")
            return None

    return {
        "generated_at": iso(now),
        "voice_control_on": safe("音声コントロールのオン・オフ", read_voice_control),
        "commands": merge_commands(safe("音声コマンドの設定", read_commands), manual.get("commands") or []),
        "jobs": safe("頼んだ仕事の記録", read_jobs),
        "app": safe("アプリの版", read_app),
        "quota": manual.get("quota"),
        "planned_jobs": manual.get("planned_jobs") or [],
        "manual_updated_on": manual.get("updated_on"),
        "problems": problems,
    }


def push(rep: dict[str, Any]) -> bool:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("# supabase skip: JARVIS_SUPABASE_* 未設定", file=sys.stderr)
        return False
    try:
        from supabase import create_client
        create_client(url, key).table("sync_meta").upsert(
            {"key": SYNC_KEY, "value": json.dumps(rep, ensure_ascii=False), "updated_at": rep["generated_at"]},
            on_conflict="key").execute()
        return True
    except Exception as e:
        print(f"# supabase skip: {type(e).__name__}: {e}"[:200], file=sys.stderr)
        return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--push", action="store_true", help="sync_meta へ写す")
    args = ap.parse_args()
    rep = collect(time.time(), json.loads(MANUAL_PATH.read_text(encoding="utf-8")))
    if not args.push:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
        return 0
    for p in rep["problems"]:
        print(f"# skydive: {p}", file=sys.stderr)
    return 0 if push(rep) else 2


if __name__ == "__main__":
    raise SystemExit(main())
