#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""家族会議・週次（FRIDAY / 715 家族会議週次係）。

松野さんが前週ページを複製して当日ページ `(YYYY/MM/DD)` を用意した前提で、
会議終了後（日曜 21:30）に次を順番どおり実行する。

  1. Genspark AI Meeting Notes（Speakly 同一ストア）から当該週の会議を取得
  2. 議事録 MD を Drive `13_家族会議_週次/議事録/` へ保存（NLM ソース用）
  3. NotebookLM「家族会議」1ノートへソース追加
  4. Studio で週次インフォグラフィックを生成（当該週議事録のみ参照）
  5. Notion 当日ページ末尾へ「インフォ → 議事録要約」の順で挿入
  6. Slack #report（成功）／#ops（失敗）
     人の手当てが要る失敗・月曜 retry でも直らない失敗は #ai-hub へ【要手当て】
     （番頭さんが解決確認、ホークが Todoist 起票。docs/…/715_家族会議週次係/CLAUDE.md §4）

ページの複製・アジェンダ編集はしない（松野さん担当）。
再実行しても二重挿入しない（見出しで判定）。使用量制限などで失敗したら
状態を pending に残し、月曜朝の --retry で再試行する。

例:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  export PATH="$HOME/.local/bin:$HOME/.genspark-tool-cli/bin:$PATH"

  ~/selenium_env/venv/bin/python scripts/friday_family_meeting_weekly.py --dry-run
  ~/selenium_env/venv/bin/python scripts/friday_family_meeting_weekly.py --date 2026-10-18
  ~/selenium_env/venv/bin/python scripts/friday_family_meeting_weekly.py --retry
  ~/selenium_env/venv/bin/python scripts/friday_family_meeting_weekly.py --check-config  # 設定の有無だけ

launchd からは launchd/friday_family_meeting_weekly_runner.sh 経由で呼ぶ（設定・秘密の読み方・--check はそちらの先頭）。
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import date as Date
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import friday_notion_ops as nops  # noqa: E402
import jarvis_family_meeting_weekly as fmw  # noqa: E402
import jarvis_genspark_meeting_fetch as gsk  # noqa: E402

FAMILY_YAML = REPO / "config" / "notion_family_coaching.yaml"
STUDIO_YAML = REPO / "config" / "notebooklm_studio.yaml"
STATE_PATH = REPO / ".jarvis_state" / "friday_family_meeting_weekly.json"
LOCK_PATH = REPO / ".jarvis_state" / "friday_family_meeting_weekly.lock"
PY = Path(sys.executable)
JST = timezone(timedelta(hours=9))
# Slack 通知で「715」が何の社員か分かるように添える一言
ROLE_LINE = "715＝家族会議週次係（日曜の家族会議の議事録とインフォを Notion の当日ページに入れる係）"

FAMILY_HINTS = (
    "家族",
    "円香",
    "珠己",
    "紗和",
    "まどか",
    "たまき",
    "さわ",
    "チケット",
    "家事",
    "試験",
    "勉強",
    "宿題",
    "子ども",
    "子供",
)
BUSINESS_HINTS = (
    "不動産",
    "物件",
    "賃貸",
    "管理会社",
    "業務",
    "営業",
    "事業",
    "開発",
    "人員",
    "会場",
    "設備",
    "投資",
    "報道",
    "パートナー",
    "会議総括",
    "グルコン",
    "勉強会",
    "セミナー",
    "研修",
    "長時間",
    "長時間",
)

DEFAULT_ALIASES = {
    "さあちゃん": "さわ",
    "さーちゃん": "さわ",
    "まーくん": "たまき",
}

# 複製で残る旧週の見出し（当該週以外を削除してから挿入する）
WEEKLY_HEADING_RE = re.compile(
    r"^(週次インフォグラフィック|Genspark 議事録要約)（(\d{4}-\d{2}-\d{2})）"
)


# --------------------------------------------------------------------------
# 設定・状態
# --------------------------------------------------------------------------
def load_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {}


def settings() -> dict[str, Any]:
    family = load_yaml(FAMILY_YAML)
    studio = load_yaml(STUDIO_YAML)
    auto = family.get("automation") if isinstance(family.get("automation"), dict) else {}
    notebooks = studio.get("notebooks") if isinstance(studio.get("notebooks"), dict) else {}
    key = str(auto.get("notebook_key") or "family_meeting_weekly")
    nb = notebooks.get(key) if isinstance(notebooks.get(key), dict) else {}
    return {
        "hub_page_id": str(family.get("root_page_id") or ""),
        "notebook_key": key,
        "notebook_url": str(nb.get("url") or ""),
        "drive_folder": str(nb.get("drive_folder") or auto.get("drive_folder") or "13_家族会議_週次"),
        "prompt_file": str(
            auto.get("prompt_file")
            or nb.get("revise_prompt")
            or "docs/N1_NotebookLM/13_家族会議_週次/Studioプロンプト_家族会議_週次インフォ.md"
        ),
        "keyword": str(auto.get("keyword") or "家族会議"),
        "aliases": {**DEFAULT_ALIASES, **(auto.get("speaker_aliases") or {})},
        "window_start": int(auto.get("window_start_hour") or 17),
        "window_end": int(auto.get("window_end_hour") or 24),
    }


def load_state() -> dict[str, Any]:
    if not STATE_PATH.is_file():
        return {"version": 1, "dates": {}}
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"version": 1, "dates": {}}
    if not isinstance(data, dict):
        return {"version": 1, "dates": {}}
    data.setdefault("version", 1)
    data.setdefault("dates", {})
    return data


def entry_for(state: dict[str, Any], iso: str) -> dict[str, Any]:
    dates = state.setdefault("dates", {})
    ent = dates.get(iso)
    if not isinstance(ent, dict):
        ent = {}
        dates[iso] = ent
    return ent


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE_PATH)


class lock:
    def __init__(self, path: Path):
        self.path = path
        self.fh = None

    def __enter__(self) -> "lock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = self.path.open("w")
        try:
            fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.fh.close()
            self.fh = None
            raise SystemExit("既に実行中です（lock）")
        return self

    def __exit__(self, *exc: Any) -> None:
        if self.fh:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()
            self.fh = None


# --------------------------------------------------------------------------
# 日付・会議
# --------------------------------------------------------------------------
def latest_sunday(today: Date | None = None) -> Date:
    d = today or Date.today()
    # Python: Monday=0 ... Sunday=6
    return d - timedelta(days=(d.weekday() - 6) % 7)


def parse_date(raw: str | None) -> Date:
    if not raw:
        return latest_sunday()
    s = raw.strip().replace("/", "-")
    if re.fullmatch(r"\d{8}", s):
        return Date(int(s[:4]), int(s[4:6]), int(s[6:]))
    return Date.fromisoformat(s)


def _parse_created(raw: str) -> datetime | None:
    s = (raw or "").strip().replace("Z", "+00:00")
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(JST)


def _jst_date(raw: str) -> Date | None:
    dt = _parse_created(raw)
    return dt.date() if dt else None


def _hours(raw: str) -> int | None:
    dt = _parse_created(raw)
    return dt.hour if dt else None


def _score(note: dict[str, Any], shaped: dict[str, Any] | None, s: dict[str, Any]) -> int:
    title = str((shaped or note).get("title") or "")
    summary = str((shaped or {}).get("summary") or "")
    hay = f"{title}\n{summary}"
    score = 0
    if any(h in hay for h in FAMILY_HINTS):
        score += 10
    if any(h in title for h in FAMILY_HINTS):
        score += 6
    if any(h in title for h in BUSINESS_HINTS) and not any(h in title for h in FAMILY_HINTS):
        score -= 12
    hour = _hours(str(note.get("created_at") or ""))
    if hour is not None and s["window_start"] <= hour < s["window_end"]:
        score += 6
    dur = shaped.get("duration_seconds") if shaped else note.get("duration_seconds")
    try:
        score += min(int(float(dur or 0)) // 600, 6)
    except (TypeError, ValueError):
        pass
    return score


def _is_family_candidate(note: dict[str, Any], shaped: dict[str, Any] | None) -> bool:
    title = str((shaped or note).get("title") or "")
    summary = str((shaped or {}).get("summary") or "")
    hay = f"{title}\n{summary}"
    title_family = any(h in title for h in FAMILY_HINTS)
    title_business = any(h in title for h in BUSINESS_HINTS)
    # 「家族」や家族固有の呼び名が題名にあれば、題名に勉強会等の語が
    # 混じっていても家庭の会議として残す（広い単語だけの題名は下で判定）。
    specific_title_family = any(
        h in title for h in ("家族", "円香", "珠己", "紗和", "まどか", "たまき", "さわ", "子ども", "子供", "家事")
    )
    if specific_title_family or (title_family and not title_business):
        return True
    # 題名に家庭の手がかりがない場合は、本文の単発語（例: 家族・勉強）で
    # 業務会を拾わないよう複数の独立した家庭語を要求する。業務題名は常に除外。
    if title_business:
        return False
    return sum(1 for hint in set(FAMILY_HINTS) if hint in summary) >= 2


class NoMeetingRecord(Exception):
    """その週の会議記録（Genspark の録音・議事録）がそもそも無い。失敗ではなく「記録なし」。"""


def find_meeting(target: Date, s: dict[str, Any]) -> dict[str, Any]:
    """Search a 3-day window and pick the family-meeting candidate."""
    date_from = (target - timedelta(days=1)).isoformat()
    date_to = (target + timedelta(days=1)).isoformat()
    raw = gsk.run_gsk(
        [
            "search",
            "--keyword",
            s["keyword"],
            "--date_from",
            date_from,
            "--date_to",
            date_to,
            "--page_size",
            "30",
        ]
    )
    notes = (gsk.shape_list_or_search(raw).get("notes") or [])
    same_day = [n for n in notes if _jst_date(str(n.get("created_at") or "")) == target]
    if not same_day:
        # list fallback（search が内容一致で拾えない場合）
        raw = gsk.run_gsk(["list", "--page_size", "50"])
        notes = (gsk.shape_list_or_search(raw).get("notes") or [])
        same_day = [n for n in notes if _jst_date(str(n.get("created_at") or "")) == target]
    if not same_day:
        raise NoMeetingRecord(
            f"{target} の会議が見つかりません。Genspark の録音・議事録を確認するか "
            f"--meeting-id で指定してください。"
        )

    best: tuple[int, dict[str, Any]] | None = None
    detail_failures = 0
    for n in same_day:
        mid = n.get("id")
        if not mid:
            continue
        try:
            shaped = gsk.shape_get(
                gsk.run_gsk(["get", "--task_id", str(mid), "--detail_level", "full"]),
                "full",
            )
        except SystemExit:
            detail_failures += 1
            shaped = None
        if not _is_family_candidate(n, shaped):
            continue  # 題名・要約に家族会議の手がかりが無い会議は候補にしない
        sc = _score(n, shaped, s)
        if best is None or sc > best[0]:
            best = (sc, shaped or n)
    if best is None:
        if detail_failures:
            raise RuntimeError(
                f"{target} の会議詳細を {detail_failures} 件取得できず、家族会議候補を判定できません"
            )
        raise NoMeetingRecord(
            f"{target} の会議は {len(same_day)} 件ありましたが、家族会議と言える物がありません"
            "（題名・要約に家族会議の手がかり無し）。家族会議だった場合は --meeting-id で指定してください。"
        )
    shaped = best[1]
    shaped.setdefault("candidate_count", len(same_day))
    shaped.setdefault("score", best[0])
    return shaped


# --------------------------------------------------------------------------
# 議事録 MD
# --------------------------------------------------------------------------
def correct_text(text: str, aliases: dict[str, str]) -> tuple[str, list[str]]:
    used: list[str] = []
    out = text
    # 長いキーから置換（部分一致の取り違え防止）
    for key in sorted(aliases, key=len, reverse=True):
        alias = str(aliases[key])
        if not key or key == alias:
            continue
        count = out.count(key)
        if count:
            out = out.replace(key, alias)
            used.append(f"{key}→{alias}×{count}")
    return out, used


def build_minutes_md(
    shaped: dict[str, Any],
    target: Date,
    aliases: dict[str, str],
    *,
    dry_run: bool = False,
) -> tuple[Path, str, list[str]]:
    raw_md = fmw.meeting_to_markdown(shaped)
    md, used = correct_text(raw_md, aliases)
    stamp = target.strftime("%Y%m%d")
    if dry_run:
        dest = Path("/tmp") / f"{stamp}_家族会議_Genspark議事録.md"
    else:
        dest = fmw.resolve_drive_minutes_dir() / f"{stamp}_家族会議_Genspark議事録.md"
    dest = _safe_minutes_dest(dest, str(shaped.get("id") or ""))
    dest.write_text(md, encoding="utf-8")
    return dest, md, used


_MEETING_ID_RE = re.compile(r"^- Meeting ID:\s*(\S+)", re.MULTILINE)


def _safe_minutes_dest(dest: Path, mid: str) -> Path:
    """既存の議事録が別の会議IDから作られていたら上書きせず、別名の保存先を返す。"""
    if not dest.is_file() or not mid:
        return dest
    try:
        existing = _MEETING_ID_RE.search(dest.read_text(encoding="utf-8"))
    except OSError:
        return dest
    old = existing.group(1) if existing else ""
    if old == mid:
        return dest
    alt = dest.with_name(f"{dest.stem}_会議{mid[:8]}{dest.suffix}")
    print(
        f"# 既存の議事録は別の会議ID({old or '不明'})のため上書きしません → {alt.name}",
        file=sys.stderr,
    )
    return alt


MINUTES_GUIDE = REPO / "docs" / "AIエージェントチーム" / "52_議事録のまとめ方_20261029.md"

# 52_ の指示文に足す、家族会議だけの差分と、md_to_blocks が扱える書式の制約
FAMILY_FORMAT_NOTES = """
追加の条件（家族会議）:
・家庭の話が本題なので、家庭の話題は除外しない（本筋から外れた雑談だけ省く）
・ToDoの「誰が」は家族の呼び名で書く。不明なら「担当未定」
・出力は Markdown の見出し（##）と箇条書き（- ）だけ。表・太字・トグルは使わない
・ToDo は「- 誰が｜何を｜いつまでに」の形の箇条書きにする
・見出しは「ひとことで」「決まったこと」「ToDo」「次回までに決めること・確認すること」「次回」「参考：議題ごとのメモ」
・元の議事録の全文へのリンクは別に付くので、本文には書かない
"""


def _guide_prompt() -> str:
    """52_ の「AI に仕上げを頼むときの指示文」をそのまま使う（型の重複を持たない）。"""
    text = MINUTES_GUIDE.read_text(encoding="utf-8")
    m = re.search(r"## AI に仕上げを頼むときの指示文\s*```text\n(.*?)```", text, re.S)
    if not m:
        raise RuntimeError("52_ の指示文が見つかりません")
    return m.group(1).strip()


def format_summary_with_template(summary: str) -> str:
    """Genspark 要約を 52_ の型に仕上げる（Mac の定額AI。2026-11-13 から従量の Gemini は使わない）。
    失敗は呼び出し側で元の要約に戻す。"""
    import jarvis_flat_ai as flat  # noqa: E402

    prompt = f"{_guide_prompt()}\n{FAMILY_FORMAT_NOTES}\n--- 自動議事録 ---\n{summary}"
    out = flat.generate(prompt).text.strip()
    out = re.sub(r"^```(?:markdown)?\s*|\s*```$", "", out).strip()
    if "決まったこと" not in out or "ToDo" not in out:
        raise RuntimeError("型の見出しが出力にない")
    return out.replace("**", "")


def summary_for_notion(shaped: dict[str, Any], aliases: dict[str, str]) -> tuple[str, list[str]]:
    summary = shaped.get("summary") or ""
    if not isinstance(summary, str):
        summary = json.dumps(summary, ensure_ascii=False, indent=2)
    out, used = correct_text(summary.strip(), aliases)
    # Notion 掲載分は 52_議事録のまとめ方 の型で仕上げる（Drive の MD は元の要約のまま）
    if (os.environ.get("FRIDAY_FAMILY_MEETING_FORMAT_DISABLE") or "").strip() != "1":
        try:
            out = format_summary_with_template(out)
            out, _ = correct_text(out, aliases)
            used.append("52_の型で仕上げ（自動）")
        except Exception as e:  # noqa: BLE001
            used.append(f"型での仕上げに失敗し元の要約を掲載（{type(e).__name__}）")
    # 実名へ直せなかった話者ラベルは、勝手に推測せず要確認として残す（Jarvis回答 2026-10-19）
    if re.search(r"(?:Speaker|スピーカー)\s*\d+", out):
        used.append("Speaker N が残存（実名補正は要確認）")
    return out, used


# --------------------------------------------------------------------------
# NotebookLM / Studio
# --------------------------------------------------------------------------
def _run(cmd: list[str], *, timeout: int, label: str) -> None:
    print(f"# {label}: {' '.join(cmd[:4])} …", file=sys.stderr)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-12:]
        raise RuntimeError(f"{label} failed exit={proc.returncode}: " + " / ".join(tail))
    tail = (proc.stdout or "").strip().splitlines()[-3:]
    for line in tail:
        print(f"# {label}: {line}", file=sys.stderr)


def add_notebook_source(md_path: Path, s: dict[str, Any]) -> None:
    _run(
        [
            str(PY),
            str(REPO / "scripts/jarvis_notebooklm_add_source.py"),
            "--notebook-url",
            s["notebook_url"],
            "--file",
            str(md_path),
        ],
        timeout=600,
        label="NotebookLM source",
    )


def generate_infographic(target: Date, s: dict[str, Any], meeting_id: str) -> Path:
    # 日付だけの出力名だと、会議を切り替えた時に以前の画像をglobで拾う。
    # IDそのものはファイル名に出さず、会議ごとの短いハッシュで分ける。
    meeting_key = hashlib.sha256(meeting_id.encode("utf-8")).hexdigest()[:10]
    stem = f"{target.strftime('%Y%m%d')}_家族会議_週次インフォ_{meeting_key}"
    prompt = REPO / s["prompt_file"]
    if not prompt.is_file():
        raise RuntimeError(f"Studio プロンプトがありません: {prompt}")
    _run(
        [
            str(PY),
            str(REPO / "scripts/jarvis_notebooklm_studio_run.py"),
            "--notebook-key",
            s["notebook_key"],
            "--artifact",
            "infographic",
            "--mode",
            "create",
            "--prompt-file",
            str(prompt),
            "--prompt-section",
            "full",
            "--confirm-generate",
            "--wait-and-save",
            "--output-name",
            stem,
        ],
        timeout=1800,
        label="Studio infographic",
    )

    out_dir = fmw.DRIVE_ROOT / s["drive_folder"] / "★アウトプット"
    candidates: list[Path] = []
    for ext in (".png", ".pdf"):
        candidates.extend(out_dir.glob(f"{stem}*{ext}"))
    if not candidates:
        downloads = Path.home() / "Downloads"
        for ext in (".png", ".pdf"):
            candidates.extend(downloads.glob(f"{stem}*{ext}"))
    if not candidates:
        raise RuntimeError(f"インフォ出力が見つかりません: {out_dir}/{stem}*")
    newest = max(candidates, key=lambda p: p.stat().st_mtime)
    if newest.suffix.lower() == ".pdf":
        png = newest.with_suffix(".png")
        _pdf_to_png(newest, png)
        newest = png
    return newest


def _pdf_to_png(pdf: Path, png: Path) -> None:
    try:
        import fitz  # type: ignore
    except ImportError as e:
        raise RuntimeError("PDF→PNG には PyMuPDF(fitz) が必要です") from e
    doc = fitz.open(str(pdf))
    page = doc.load_page(0)
    pix = page.get_pixmap(matrix=fitz.Matrix(2.5, 2.5), alpha=False)
    pix.save(str(png))
    doc.close()


# --------------------------------------------------------------------------
# Notion 挿入
# --------------------------------------------------------------------------
def cleanup_old_weekly_sections(
    page_id: str, target_iso: str, *, dry_run: bool
) -> list[dict[str, Any]]:
    """前週複製で残った旧週の『インフォ／議事録要約』を削除する。

    当該週（target_iso）の見出しは残す（再実行時の二重挿入防止）。
    旧見出しから次の heading_1/2 までを1かたまりとして消す。
    直前に divider があれば一緒に消す。
    """
    kids = nops.list_children(page_id)
    if not dry_run:
        backup_dir = REPO / ".jarvis_state" / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        (backup_dir / f"family_meeting_{target_iso}_before.json").write_text(
            json.dumps(kids, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    doomed: dict[int, dict[str, Any]] = {}
    i = 0
    while i < len(kids):
        b = kids[i]
        if b.get("type") != "heading_2":
            i += 1
            continue
        text = nops.plain_text(b).strip()
        m = WEEKLY_HEADING_RE.match(text)
        is_old = False
        if m:
            is_old = m.group(2) != target_iso
        elif text.startswith(("週次インフォグラフィック", "Genspark 議事録要約")):
            is_old = True  # 日付なしの旧形式
        if not is_old:
            i += 1
            continue

        if i > 0 and kids[i - 1].get("type") == "divider":
            doomed[i - 1] = kids[i - 1]
        j = i
        while j < len(kids):
            if j > i and kids[j].get("type") in ("heading_1", "heading_2"):
                break
            doomed[j] = kids[j]
            j += 1
        i = j

    removed = [
        {"index": idx, "type": b.get("type"), "text": nops.plain_text(b).strip()[:80]}
        for idx, b in sorted(doomed.items())
    ]
    if dry_run:
        return removed
    for idx, b in sorted(doomed.items()):
        nops.delete_block(b["id"])
        time.sleep(0.2)
    return removed


def insert_into_notion(
    target: Date,
    shaped: dict[str, Any],
    summary_md: str,
    corrections: list[str],
    infographic_png: Path,
    s: dict[str, Any],
    *,
    dry_run: bool,
) -> dict[str, Any]:
    page = nops.find_dated_child(
        s["hub_page_id"], target.year, target.month, target.day
    )
    if not page:
        raise RuntimeError(
            f"Notion に ({target.year:04d}/{target.month:02d}/{target.day:02d}) のページがありません。"
            " 対処: Notion で前週ページを複製して日付を変え、"
            "`friday_family_meeting_weekly.py --retry` を実行"
            "（月曜07:00の自動再試行でも通ります。会議は本番の回の選択を引き継ぎます）。"
        )
    iso = target.isoformat()
    removed = cleanup_old_weekly_sections(page["id"], iso, dry_run=dry_run)
    info_heading = f"週次インフォグラフィック（{iso}）"
    minutes_heading = f"Genspark 議事録要約（{iso}）"
    have_info = nops.has_heading(page["id"], info_heading)
    have_min = nops.has_heading(page["id"], minutes_heading)

    blocks: list[dict[str, Any]] = []
    upload_id = ""
    if not have_info:
        blocks.append(nops.divider())
        blocks.append(nops.heading_2(info_heading))
        if dry_run:
            blocks.append(nops.paragraph(f"[dry-run] image: {infographic_png.name}"))
        else:
            upload_id = nops.upload_file(infographic_png)
            blocks.append(nops.image_block(upload_id, caption=infographic_png.stem))
    if not have_min:
        blocks.append(nops.divider())
        blocks.append(nops.heading_2(minutes_heading))
        title = str(shaped.get("title") or "家族会議")
        dur = str(shaped.get("duration_human") or "—")
        pid = str(shaped.get("project_id") or "")
        share = (
            f"https://www.genspark.ai/meetingnotes/SharedMeetingNotes?id={pid}"
            if pid
            else ""
        )
        blocks.append(nops.bullet(f"タイトル: {title}"))
        meta = f"時間: {dur}"
        if share:
            meta += f" / 共有: {share}"
        blocks.append(nops.bullet(meta))
        blocks.append(nops.bullet(f"Meeting ID: {shaped.get('id') or '—'}"))
        if corrections:
            blocks.append(nops.bullet("注: " + "、".join(corrections) + "（自動補正・要確認）"))
        blocks.extend(nops.md_to_blocks(summary_md))

    inserted = 0
    if blocks and not dry_run:
        inserted = nops.append_blocks(page["id"], blocks)
        # 入ったつもりで入っていない、を拾う（見出し2つを読み直す）
        missing = [
            h for h in (info_heading, minutes_heading) if not nops.has_heading(page["id"], h)
        ]
        if missing:
            raise RuntimeError(
                "Notion 挿入後の確認で見出しが見つかりません: " + "、".join(missing)
            )
    return {
        "page_id": page["id"],
        "page_title": page["title"],
        "page_url": nops.page_url(page["id"]),
        "have_info": have_info,
        "have_minutes": have_min,
        "removed_old": removed,
        "blocks": len(blocks),
        "inserted": inserted,
        "upload_id": upload_id,
        "dry_run": dry_run,
    }


# --------------------------------------------------------------------------
# Slack
# --------------------------------------------------------------------------
def slack(channel: str, text: str) -> None:
    try:
        subprocess.run(
            [
                str(PY),
                str(REPO / "scripts/jarvis_slack_webhook_post.py"),
                "--channel",
                channel,
                "--username",
                "FRIDAY 715 家族会議週次係",
                "--agent",
                "715",
                "--text",
                text,
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except Exception as e:
        print(f"# slack soft-fail: {e}", file=sys.stderr)


# --------------------------------------------------------------------------
# 失敗の分類と引き継ぎ（#ai-hub【要手当て】）
# --------------------------------------------------------------------------
# (正規表現, 原因, 誰が・何を, 人の手当てが要るか)
# 人の手当てが要るもの（ページ未作成・認証切れ・録音なし）は月曜 retry でも直らないので
# 初回失敗の時点で #ai-hub へ出す。それ以外は月曜 retry でも失敗したら出す。
FAILURE_RULES: tuple[tuple[str, str, str, bool], ...] = (
    (
        r"のページがありません",
        "Notion の当日ページが未作成",
        "松野さん: 前週ページを複製して日付を {slash} に → 再実行",
        True,
    ),
    (
        r"クレジット|(?i:insufficient[ _-]?credit|out of credit|credits? (?:exhausted|balance))",
        "Genspark のクレジット不足（gsk は API 利用扱いで残高を使う）",
        "松野さん: Genspark のクレジットを補充（またはプラン確認）→再実行",
        True,
    ),
    (
        r"HTTP 401|token rejected|invalid or expired|gsk login|unknown command 'meeting'",
        "Genspark の認証切れ",
        "松野さん: Mac で `gsk login` → 再実行",
        True,
    ),
    (
        r"会議が見つかりません|会議 ID を特定できません",
        "Genspark に当日の家族会議の録音が見つからない",
        "松野さん: 録音の有無を確認。あれば会議IDを添えて再実行（--meeting-id）",
        True,
    ),
    (
        r"NotebookLM source",
        "NotebookLM へのソース追加が失敗（画面変化かログイン切れ）",
        "Jarvis / Miss Lemon: Mac で NotebookLM のログインと add_source を確認",
        False,
    ),
    (
        r"Studio|インフォ",
        "インフォグラフィックの生成が失敗（枠切れ等）",
        "Jarvis / Miss Lemon: 枠の回復を待って再実行。続くなら Studio 手順を確認",
        False,
    ),
    (
        r"Notion|HTTP \d{3}",
        "Notion への書き込みが失敗",
        "Jarvis / Miss Lemon: Notion トークンとページ権限を確認して再実行",
        False,
    ),
)

_NOISE_RE = re.compile(
    r"^\s*(\[(INFO|WARN|DEBUG)\]|\(node:|\(Use `node|Usage:|Options:|-[-\w]|error: unknown option|$)"
)


def short_error(raw: str, limit: int = 240) -> str:
    """CLI の長い stderr から意味のある行だけを残す（Slack 本文用）。"""
    text = str(raw or "").strip()
    head, sep, rest = text.partition(": ")
    lines = [ln.strip() for ln in (rest if sep else text).splitlines()]
    keep = [ln for ln in lines if ln and not _NOISE_RE.match(ln)]
    # 認証切れの WARN は原因そのものなので残す
    warn = [ln for ln in lines if "HTTP 401" in ln or "token rejected" in ln]
    picked = (warn[:1] + keep)[:2] or lines[:1]
    out = " / ".join(dict.fromkeys(picked))
    if sep:
        out = f"{head}: {out}"
    return out[:limit]


def classify_failure(err: str, target: Date) -> dict[str, Any]:
    slash = f"({target.year:04d}/{target.month:02d}/{target.day:02d})"
    for pattern, cause, action, human in FAILURE_RULES:
        if re.search(pattern, err or ""):
            return {"cause": cause, "action": action.format(slash=slash), "human": human}
    return {
        "cause": "原因不明の失敗",
        "action": "Jarvis / Miss Lemon: Mac のログを確認して手当て",
        "human": False,
    }


def _progress_line(ent: dict[str, Any]) -> str:
    def mark(v: Any) -> str:
        return "済" if v else "未"

    md_ok = bool(ent.get("md_path")) and Path(str(ent.get("md_path"))).is_file()
    return (
        f"議事録MD {mark(md_ok)} → NLMソース {mark(ent.get('source_added'))}"
        f" → インフォ {mark(ent.get('infographic_png'))} → Notion {mark(ent.get('notion_inserted'))}"
    )


def report_failure(target: Date, err: str, *, retry: bool, stopped: bool = False) -> None:
    """#ops へ短く出し、必要なら #ai-hub へ【要手当て】を1回だけ出す。"""
    iso = target.isoformat()
    state = load_state()
    ent = entry_for(state, iso)
    info = classify_failure(err, target)
    short = short_error(err)
    rerun = f"scripts/friday_family_meeting_weekly.py --date {iso}"

    kind = "停止" if stopped else "失敗"
    if info["human"] or retry:
        next_line = f"- 次: {info['action']}（#ai-hub に【要手当て】）"
    else:
        next_line = "- 次: 月曜07:00 自動リトライ（直らなければ #ai-hub に【要手当て】）"
    slack(
        "ops",
        f"【ops】715 家族会議週次 {iso} {kind}\n{ROLE_LINE}\n"
        + (f"- 会議: {ent.get('meeting_title')}\n" if ent.get("meeting_title") else "")
        + f"- 原因: {info['cause']}\n"
        f"- エラー: {short}\n"
        f"- 進み: {_progress_line(ent)}\n"
        f"{next_line}",
    )

    escalate = info["human"] or retry
    done_causes = ent.get("escalated_causes") or []
    if escalate and info["cause"] not in done_causes:
        slack(
            "hub",
            f"【要手当て】715 家族会議週次 {iso} — Notion へ議事録・インフォが入っていません\n"
            f"{ROLE_LINE}\n"
            f"- 原因: {info['cause']}\n"
            f"- 進み: {_progress_line(ent)}\n"
            f"- 次: {info['action']}\n"
            f"- 再実行: `{rerun}`（済んだ段は飛ばす・二重挿入しない）\n"
            f"- 番頭さん: 次の巡回で #report に【報告】715 {iso} が出たかを見て、このスレで解決確認\n"
            f"- ホーク: 朝の確認で Todoist（AIエージェントチーム）へ起票。完了は #report の成功報告を根拠に",
        )
        ent["escalated_causes"] = [*done_causes, info["cause"]]
        ent["escalated_at"] = datetime.now(timezone.utc).isoformat()
    ent["status"] = "pending"
    ent["error"] = short
    ent["cause"] = info["cause"]
    ent["updated_at"] = datetime.now(timezone.utc).isoformat()
    save_state(state)


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
# 定時の見張り（config/schedule_watch.yaml）の定時ID。launchd のラベルから launchd_prefix を外した残りと同じ
WATCH_JOB_IDS = {False: "launchd:friday.family-meeting-weekly", True: "launchd:friday.family-meeting-weekly-retry"}


def _heartbeat(job_id: str, result: str, note: str, seen: int | None = None) -> None:
    """定時の見張り（schedule_heartbeats）へ1行書く。書けなくても本体は止めない。"""
    cmd = [sys.executable, str(Path(__file__).with_name("jarvis_heartbeat.py")), "--job", job_id,
           "--result", result, "--note", note]
    if seen is not None:
        cmd += ["--seen", str(seen)]
    try:
        subprocess.run(cmd, timeout=60, check=False, capture_output=True)
    except Exception as e:  # noqa: BLE001
        print(f"# heartbeat soft-fail: {e}", file=sys.stderr)


def _heartbeat_skip(retry: bool) -> None:
    """家族会議が無い週は失敗ではなく「空振り」。定時の見張りへ zero＋理由で書く
    （表の結果は ok/zero/alert/error だけ。zero は config/schedule_watch.yaml の zero_ok で 🟡 にもならない）。
    再試行で「会議なし」と分かった週は、先に失敗した日曜の本番にも書く（_heartbeat_done と同じ理由。
    書かないと本番だけ次の日曜まで 🔴 のまま残る）。"""
    for job_id in (WATCH_JOB_IDS.values() if retry else [WATCH_JOB_IDS[False]]):
        _heartbeat(job_id, "zero", "今週は家族会議なし", seen=0)


def _heartbeat_done(iso: str) -> None:
    """その週が完了したら、本番・再試行の両方へ ok を書く。日曜の本番や月曜の再試行が失敗したあと、
    手で走り直して済ませた週も、次の予定（1週間後）まで 🔴 のまま残らないようにする。"""
    for job_id in WATCH_JOB_IDS.values():
        _heartbeat(job_id, "ok", f"{iso} 週は完了（Notion 反映済み）", seen=1)


MEETING_PROGRESS_KEYS = (
    "created_at",
    "md_path",
    "corrections",
    "summary_notes",
    "source_added",
    "infographic_png",
    "notion",
    "notion_inserted",
    "status",
    "error",
    "cause",
    "escalated_causes",
    "escalated_at",
)


def _clear_meeting_progress(ent: dict[str, Any]) -> None:
    """Remove date-entry progress tied to the old meeting without deleting its files."""
    for key in MEETING_PROGRESS_KEYS:
        ent.pop(key, None)


def run(args: argparse.Namespace) -> int:
    if (os.environ.get("FRIDAY_FAMILY_MEETING_WEEKLY_DISABLE") or "").strip() == "1":
        print("# disabled by FRIDAY_FAMILY_MEETING_WEEKLY_DISABLE=1", file=sys.stderr)
        return 0
    s = settings()
    family = load_yaml(FAMILY_YAML)
    auto = family.get("automation") if isinstance(family.get("automation"), dict) else {}
    if auto.get("enabled") is False:
        print("# disabled by automation.enabled=false", file=sys.stderr)
        return 0
    if not s["hub_page_id"] or not s["notebook_url"]:
        raise SystemExit("設定不足: root_page_id / notebook url を確認してください")

    state = load_state()
    target = parse_date(args.date)
    iso = target.isoformat()
    ent = entry_for(state, iso)

    if args.retry and ent.get("status") == "done":
        print(f"# {iso} は完了済み。retry 不要", file=sys.stderr)
        return 0

    shaped: dict[str, Any]
    pinned_id = args.meeting_id
    if not pinned_id and args.retry and ent.get("meeting_id"):
        # state 由来のIDにも現行判定を適用し、古い誤選定を再利用しない。
        saved_id = str(ent["meeting_id"])
        saved = gsk.shape_get(
            gsk.run_gsk(["get", "--task_id", saved_id, "--detail_level", "full"]),
            "full",
        )
        if _is_family_candidate(saved, saved):
            pinned_id = saved_id
            print(f"# retry: 保存済み会議ID {pinned_id} は現行判定を通過", file=sys.stderr)
        else:
            print("# retry: 保存済み会議IDは家族会議候補外。再検索します", file=sys.stderr)
            _clear_meeting_progress(ent)
            ent.pop("meeting_id", None)
            ent.pop("meeting_title", None)
            if not args.dry_run:
                save_state(state)
    if args.meeting_id:
        # 人が明示した会議IDは判定で差し替えない。
        shaped = gsk.shape_get(
            gsk.run_gsk(["get", "--task_id", args.meeting_id, "--detail_level", "full"]),
            "full",
        )
    elif pinned_id:
        shaped = saved
    else:
        try:
            shaped = find_meeting(target, s)
        except NoMeetingRecord as e:
            # 記録が無い週は失敗に数えない（314 週次の「715 の録音なしは失敗に数えない」と同じ考え）。
            # 一覧の取得自体が失敗した場合は NoMeetingRecord にならず、従来どおり失敗になる。
            print(f"# 今週は家族会議なし（正常終了）: {e}", file=sys.stderr)
            if not args.dry_run:
                _heartbeat_skip(args.retry)
            return 0

    mid = str(shaped.get("id") or "")
    previous_mid = str(ent.get("meeting_id") or "")
    if previous_mid and previous_mid != mid:
        _clear_meeting_progress(ent)
    print(f"# meeting: {mid} {shaped.get('title')}", file=sys.stderr)
    print(f"# created_at(UTC): {shaped.get('created_at')} duration={shaped.get('duration_human')}", file=sys.stderr)

    md_path, _raw_md, corrections = build_minutes_md(
        shaped, target, s["aliases"], dry_run=args.dry_run
    )
    summary_md, summary_notes = summary_for_notion(shaped, s["aliases"])
    print(f"# summary: {summary_notes}", file=sys.stderr)
    print(f"# minutes: {md_path} corrections={corrections}", file=sys.stderr)

    ent.update(
        {
            "meeting_id": mid,
            "meeting_title": shaped.get("title"),
            "created_at": shaped.get("created_at"),
            "md_path": str(md_path),
            "corrections": corrections,
            "summary_notes": summary_notes,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    if not args.dry_run:
        save_state(state)  # 会議IDを先に残す（再試行がこれを読む）

    if args.dry_run:
        page = nops.find_dated_child(s["hub_page_id"], target.year, target.month, target.day)
        blocks = nops.md_to_blocks(summary_md)
        removed = (
            cleanup_old_weekly_sections(page["id"], iso, dry_run=True) if page else []
        )
        plan = {
            "date": iso,
            "meeting": {"id": mid, "title": shaped.get("title"), "score": shaped.get("score")},
            "minutes_md": str(md_path),
            "corrections": corrections,
            "notebook_url": s["notebook_url"],
            "page": page,
            "removed_old_blocks": removed,
            "summary_blocks": len(blocks),
            "summary_head": blocks[:6],
            "summary_md": summary_md,
        }
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0

    try:
        if not args.skip_source and not ent.get("source_added"):
            add_notebook_source(md_path, s)
            ent["source_added"] = True
            save_state(state)

        if not args.skip_infographic and not ent.get("infographic_png"):
            png = generate_infographic(target, s, mid)
            ent["infographic_png"] = str(png)
            save_state(state)

        png_path = Path(str(ent.get("infographic_png") or ""))
        if not png_path.is_file():
            raise RuntimeError(f"インフォ画像がありません: {png_path}")

        result = insert_into_notion(
            target, shaped, summary_md, corrections, png_path, s, dry_run=False
        )
        ent["notion"] = result
        ent["notion_inserted"] = bool(result["have_info"] and result["have_minutes"]) or result["inserted"] > 0
        ent["status"] = "done"
        ent["updated_at"] = datetime.now(timezone.utc).isoformat()
        ent.pop("error", None)
        save_state(state)

        slack(
            "report",
            f"【報告】715 家族会議週次 {iso}\n{ROLE_LINE}\n"
            f"- 会議: {shaped.get('title')}（{shaped.get('duration_human')}）\n"
            f"- Notion: {result['page_url']}\n"
            f"- 挿入: インフォ{'済' if not result['have_info'] else '既存'} → 議事録{'済' if not result['have_minutes'] else '既存'}"
            f"（{result['inserted']} blocks）\n"
            f"- 補正: {'、'.join(corrections) if corrections else 'なし'}\n"
            + (
                f"- 解決: #ai-hub【要手当て】（{'、'.join(ent.get('escalated_causes') or [])}）\n"
                if ent.get("escalated_causes")
                else ""
            )
            + "- 次回: 日曜21:30 自動",
        )
        print(f"# done page={result['page_url']} blocks={result['inserted']}", file=sys.stderr)
        _heartbeat_done(iso)
        return 0
    except Exception as e:
        save_state(state)
        report_failure(target, str(e), retry=args.retry)
        print(f"# FAILED: {e}", file=sys.stderr)
        return 1


# --------------------------------------------------------------------------
# 設定の確かめ（--check-config。通信・送信・ブラウザ・記録の書き込みなし）
# --------------------------------------------------------------------------
def _studio_profile_dir() -> Path:
    raw = (os.environ.get("NOTEBOOKLM_STUDIO_PROFILE") or "").strip() or str(
        load_yaml(STUDIO_YAML).get("profile_dir") or ""
    ).strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / "Library/Application Support/notebooklm-studio/chrome_profile"


def _has_module(name: str) -> bool:
    """import せずに入っているかだけ見る（仮の物が sys.modules にあると find_spec が ValueError を出す）。"""
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return name in sys.modules


def check_config() -> dict[str, Any]:
    """設定・秘密・道具がそろっているかだけを見る。値・ID・パスは出さず「あり／無い」で返す。

    NotebookLM のログインが生きているか・Notion の当日ページがあるかは、ブラウザや通信が要るので見ない。
    """
    items: dict[str, str] = {}
    ng: list[str] = []

    def put(key: str, ok: bool, yes: str = "あり", no: str = "無い", *, required: bool = True) -> None:
        items[key] = yes if ok else no
        if required and not ok:
            ng.append(key)

    put("config/notion_family_coaching.yaml", FAMILY_YAML.is_file())
    put("config/notebooklm_studio.yaml", STUDIO_YAML.is_file())
    s = settings()
    put("Notion の親ページ（root_page_id）", bool(s["hub_page_id"]), "設定あり", "未設定")
    put(f"ノート（notebooks.{s['notebook_key']}.url）", bool(s["notebook_url"]), "設定あり", "未設定")
    # 既定のプロンプトは .gitignore 対象（本番の checkout にだけある）。子ワークツリーでは「無い」になる
    put("Studio のプロンプト", (REPO / s["prompt_file"]).is_file(), no="無い（リポに入らない手元の資料。本番の checkout に置く）")
    family = load_yaml(FAMILY_YAML)
    auto = family.get("automation") if isinstance(family.get("automation"), dict) else {}
    items["止める設定"] = (
        "止めてある（FRIDAY_FAMILY_MEETING_WEEKLY_DISABLE=1）"
        if (os.environ.get("FRIDAY_FAMILY_MEETING_WEEKLY_DISABLE") or "").strip() == "1"
        else "止めてある（automation.enabled=false）"
        if auto.get("enabled") is False
        else "動かす"
    )
    put(
        "NOTION_API_TOKEN",
        bool((os.environ.get("NOTION_API_TOKEN") or os.environ.get("NOTION_TOKEN") or "").strip()),
        "設定あり",
        "未設定",
    )
    gsk.ensure_env()
    put("GSK_API_KEY", bool((os.environ.get("GSK_API_KEY") or "").strip()), "設定あり", "未設定")
    try:
        gsk.find_gsk()
        put("gsk コマンド", True)
    except SystemExit:
        put("gsk コマンド", False)
    for name in ("SLACK_WEBHOOK_AI_TEAM_REPORT", "SLACK_WEBHOOK_AI_TEAM_OPS", "SLACK_WEBHOOK_AI_TEAM_HUB"):
        # 無くても本体は止まらない（短報が出ないだけ）
        put(name, bool((os.environ.get(name) or "").strip()), "設定あり", "未設定（短報が出ない）", required=False)
    try:
        put("Drive の根（議事録・インフォの置き場）", fmw.minutes_drive_root().is_dir() and fmw.studio_drive_root().is_dir())
    except Exception:  # noqa: BLE001 - 設定の誤りも「無い」として返す
        put("Drive の根（議事録・インフォの置き場）", False, no="未設定")
    put("Python の playwright（NotebookLM の2工程）", _has_module("playwright"))
    put("NotebookLM 専用プロファイル（ログインの中身は見ない）", _studio_profile_dir().is_dir())
    items["ブラウザの出し方"] = (os.environ.get("NOTEBOOKLM_BROWSER_DISPLAY") or "").strip() or "headless（既定）"
    return {"ok": not ng, "ng": ng, "items": items}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="家族会議・週次（FRIDAY/715）")
    ap.add_argument("--date", default=None, help="YYYY-MM-DD（既定: 直近の日曜）")
    ap.add_argument("--meeting-id", default=None, help="Genspark meeting task id")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--retry", action="store_true", help="未完了の直近日曜のみ実行")
    ap.add_argument("--skip-source", action="store_true")
    ap.add_argument("--skip-infographic", action="store_true")
    ap.add_argument(
        "--check-config",
        action="store_true",
        help="設定・秘密の有無・道具だけ確かめる（通信・送信・ブラウザ・記録の書き込みなし。足りなければ 2）",
    )
    args = ap.parse_args(argv)

    if args.check_config:
        # 本番が走っていても確かめられるよう lock は取らない
        res = check_config()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 2

    with lock(LOCK_PATH):
        try:
            return run(args)
        except SystemExit as e:
            msg = str(e)
            if "既に実行中" in msg:
                return 0
            target = parse_date(args.date)
            if not args.dry_run:
                report_failure(target, msg, retry=args.retry, stopped=True)
            print(f"# STOP: {msg}", file=sys.stderr)
            return 1
        except Exception as e:  # noqa: BLE001
            target = parse_date(args.date)
            if not args.dry_run:
                report_failure(target, str(e), retry=args.retry)
            print(f"# FAILED: {e}", file=sys.stderr)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
