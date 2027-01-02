#!/usr/bin/env python3
"""714 議事録整理係 — Genspark の会議メモから Notion Inbox へ残す候補を提案し、了承後に作成。

無言の Notion 作成・Todoist 起票はしない（scan は提案だけ。apply は本人が番号を選んだ時だけ）。

目的:
  Genspark AI Meeting Notes の一覧と要約を読み、取引先・物件・宿題を含む会議を点数順に並べて
  「Notion に残すか」を本人に聞く。了承された分だけ、整理済み本文（prepare で置いた物）を
  Notion Inbox に1ページずつ作り、Obsidian の録音メモ索引に1行足し、ToDo 候補を 312 へ渡す。

サブコマンドと入出力:
  scan [--page-size N] [--mark-prompted]
    入力: jarvis_genspark_meeting_fetch.py（gsk CLI）の list / get（要約）。
    出力: 標準出力に候補一覧。state（.jarvis_state/meeting_minutes_curate.json）の proposals。
    家族会議らしいもの・保存済み・短すぎるものは外す。外部への書き込みなし。
  prepare --file <json>
    入力: AI が整理した本文と ToDo 候補の JSON（非公開）。
    出力: .jarvis_state/meeting_minutes_prepared/<sha256>.json。外部への書き込みなし。
  apply (--run <run_id> --select N|all | --id <会議ID>) [--place key] [--dry-run] [--no-voice-fix]
    番号は試運転（承認待ち）の番号。見送り分と二重の恐れが強い物は外す。置き場は承認した回の案（消えた・読めない時は書かない）。
    入力: state の proposals と prepare 済みの本文、config の Notion 設定と置き場の一覧。
    出力: Notion ページ作成、Obsidian 索引の追記、312 への受け渡し、
      ~/.jarvis_state/714/<日付>_applied.md（checkout には残さない）。--dry-run は何も書かない。
  recover
    入力: 保存済みで prepare 済みの会議。出力: 312 へ未送分を渡し直す。
  終了コード: 0 成功・2 引数の誤りや候補なし。apply/recover の失敗時は 315 系の通知（notify_ops）。

必要な設定（名前は config/personal.example.env。実値は .env.jarvis_private。
  環境変数 → .env.jarvis_private の順で読む。値は表示・ログに出さない）:
  NOTION_API_TOKEN … Notion の鍵（config の token_env で別名にできる）。apply だけで使う。
  GSK_API_KEY … Genspark の鍵。子スクリプト jarvis_genspark_meeting_fetch.py が読む。
  MEETING_MINUTES_FAMILY_TERMS … 家族会議として外す語（家族の呼び名など。| 区切り。任意）。
    コードには「家族会議」「family meeting」「Journal週次」だけを持つ。
  MEETING_MINUTES_PARTNER_TERMS … 点数を足す取引先・物件の名前（| 区切り。任意）。
    コードには「銀行」「税理士」「仲介」「融資」「修繕」「退去」「空室」「パートナー」だけを持つ。
  MEETING_MINUTES_PYTHON … 子スクリプトを動かす Python（任意。無ければ JARVIS_PYTHON_MAC、
    それも無ければ $HOME/selenium_env/venv/bin/python、それも無ければ今の Python）。
  MEETING_MINUTES_OBSIDIAN_INDEX … 索引を足すフォルダ（任意。無ければ JARVIS_OBSIDIAN_VAULT の下、
    それも無ければ $HOME/Documents/500_Obsidian_r1 の下の「03_Literature Note(まとめノート)/録音メモ」）。
  MEETING_MINUTES_NOTION_YAML … Notion の置き場の YAML（任意。無ければ config/notion_phone_meeting.yaml）。
  JARVIS_MEETING_MINUTES_CURATE_DISABLE=1 … 止める（state の disabled でも止まる）。

画面: ブラウザは開かない（Selenium・Playwright を使わない）。Genspark は gsk CLI、Notion は HTTP。
  画面なし・SSH・launchd でそのまま動き、headless の切替やロック解除は要らない。
  Python は PyYAML の入った物なら何でもよい（無くても簡易読みで動く）。

実行例（リポの checkout で。朝の Mac 更新 jarvis_morning_mac_refresh.py が scan と recover を呼ぶ）:
  set -a; source .env.jarvis_private; set +a
  PY="${JARVIS_PYTHON_MAC:-python3}"
  "$PY" scripts/jarvis_meeting_minutes_curate.py scan
  "$PY" scripts/jarvis_meeting_minutes_curate.py scan --mark-prompted
  "$PY" scripts/jarvis_meeting_minutes_curate.py prepare --file .jarvis_state/approved_minutes.json
  "$PY" scripts/jarvis_meeting_minutes_curate.py apply --select 1 --dry-run
  "$PY" scripts/jarvis_meeting_minutes_curate.py apply --run <run_id> --select 1
  "$PY" scripts/jarvis_meeting_minutes_curate.py recover
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_meeting_todo as mt  # noqa: E402
import voice_fix  # noqa: E402
import jarvis_minutes_714_blocks as blocks714  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

REPO = Path(__file__).resolve().parents[1]

PYTHON_ENV = "MEETING_MINUTES_PYTHON"
PYTHON_FALLBACK_ENV = "JARVIS_PYTHON_MAC"
OBSIDIAN_INDEX_ENV = "MEETING_MINUTES_OBSIDIAN_INDEX"
VAULT_ENV = "JARVIS_OBSIDIAN_VAULT"
NOTION_YAML_ENV = "MEETING_MINUTES_NOTION_YAML"
FAMILY_TERMS_ENV = "MEETING_MINUTES_FAMILY_TERMS"
PARTNER_TERMS_ENV = "MEETING_MINUTES_PARTNER_TERMS"

VAULT_REL_DEFAULT = Path("Documents/500_Obsidian_r1")
INDEX_REL = Path("03_Literature Note(まとめノート)") / "録音メモ"
SELENIUM_PY_REL = Path("selenium_env/venv/bin/python")


def _setting(key: str, env: Mapping[str, str] | None) -> str:
    """env を渡したらそれだけを見る（テスト用）。省くと環境変数 → .env.jarvis_private。"""
    if env is not None:
        return (env.get(key) or "").strip()
    return (personal_value(key) or "").strip()


def default_python(env: Mapping[str, str] | None = None, home: Path | None = None) -> Path:
    """MEETING_MINUTES_PYTHON → JARVIS_PYTHON_MAC → $HOME/selenium_env/venv/bin/python → 今の Python。"""
    for key in (PYTHON_ENV, PYTHON_FALLBACK_ENV):
        val = _setting(key, env)
        if val:
            return Path(val).expanduser()
    legacy = (home or Path.home()) / SELENIUM_PY_REL
    if legacy.exists():
        return legacy
    return Path(sys.executable)


def default_vault(env: Mapping[str, str] | None = None, home: Path | None = None) -> Path:
    """JARVIS_OBSIDIAN_VAULT → $HOME/Documents/500_Obsidian_r1。"""
    vault = _setting(VAULT_ENV, env)
    if vault:
        return Path(vault).expanduser()
    return (home or Path.home()) / VAULT_REL_DEFAULT


def default_obsidian_index(env: Mapping[str, str] | None = None, home: Path | None = None) -> Path:
    """MEETING_MINUTES_OBSIDIAN_INDEX → <vault>/03_Literature Note(まとめノート)/録音メモ。"""
    explicit = _setting(OBSIDIAN_INDEX_ENV, env)
    if explicit:
        return Path(explicit).expanduser()
    return default_vault(env, home) / INDEX_REL


def default_notion_yaml(env: Mapping[str, str] | None = None) -> Path:
    explicit = _setting(NOTION_YAML_ENV, env)
    return Path(explicit).expanduser() if explicit else REPO / "config" / "notion_phone_meeting.yaml"


def _terms(raw: str) -> list[str]:
    return [t.strip() for t in re.split(r"[|,、\n]", raw or "") if t.strip()]


# 一般の語だけをコードに持つ。家族の呼び名・取引先・物件の名前は設定から足す（公開リポに書かない）
FAMILY_BASE = (r"家族会議", r"family[_\s-]?meeting", r"Journal週次")
PARTNER_BASE = (r"銀行", r"税理士", r"仲介", r"融資", r"修繕", r"退去", r"空室", r"パートナー")


def build_pattern(base: tuple[str, ...], extra_key: str, env: Mapping[str, str] | None = None) -> re.Pattern[str]:
    """base（正規表現）＋設定の語（文字どおり一致）を | でつなぐ。"""
    parts = list(base) + [re.escape(t) for t in _terms(_setting(extra_key, env))]
    return re.compile("|".join(parts), re.I)


def has_extra_terms(key: str, env: Mapping[str, str] | None = None) -> bool:
    return bool(_terms(_setting(key, env)))


PY = default_python()
STATE_PATH = REPO / ".jarvis_state" / "meeting_minutes_curate.json"
YAML_PATH = default_notion_yaml()
FETCH = REPO / "scripts" / "jarvis_genspark_meeting_fetch.py"
SB_PROPOSE = REPO / "scripts" / "jarvis_todoist_sb_propose.py"
# apply の報告 md は本人だけが読む手元に置く（題とリンクを含むので checkout に残さない）
REPORTS_DIR = Path.home() / ".jarvis_state" / "714"
OBSIDIAN_VAULT = default_vault()
OBSIDIAN_INDEX = default_obsidian_index()
JST = timezone(timedelta(hours=9))
NOTION_VERSION = "2022-06-28"
API = "https://api.notion.com/v1"

FAMILY_RE = build_pattern(FAMILY_BASE, FAMILY_TERMS_ENV)
PARTNER_RE = build_pattern(PARTNER_BASE, PARTNER_TERMS_ENV)
ACTION_RE = re.compile(r"(?im)^##\s*Action\s*Items?\b")
MIN_SUMMARY_CHARS = 80


def _now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def _disabled(state: dict[str, Any]) -> bool:
    if os.environ.get("JARVIS_MEETING_MINUTES_CURATE_DISABLE", "").strip() in (
        "1",
        "true",
        "yes",
    ):
        return True
    return bool(state.get("disabled"))


def _load_state() -> dict[str, Any]:
    if not STATE_PATH.is_file():
        return {
            "proposals": [],
            "saved": {},
            "last_prompted_at": None,
            "disabled": False,
        }
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("714 state is unreadable; stopping to preserve saved history") from exc


def _load_state_from(path: Path | None) -> dict[str, Any]:
    """dry-run で別の checkout の控えを読む時だけ path を使う。"""
    if path is None:
        return _load_state()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("714 state is unreadable; stopping to preserve saved history") from exc


def _save_state(state: dict[str, Any]) -> None:
    mt.atomic_json(STATE_PATH, state)


def _load_yaml() -> dict[str, Any]:
    if not YAML_PATH.is_file():
        return {}
    try:
        import yaml  # type: ignore

        return yaml.safe_load(YAML_PATH.read_text(encoding="utf-8")) or {}
    except Exception:
        text = YAML_PATH.read_text(encoding="utf-8")
        out: dict[str, Any] = {}
        for key in ("inbox_page_id", "hub_page_id", "token_env", "inbox_url"):
            m = re.search(rf"^{key}:\s*[\"']?([^\"'\n]+)", text, re.M)
            if m:
                out[key] = m.group(1).strip()
        return out


def _normalize_page_id(raw: str) -> str:
    page_id = (raw or "").replace("-", "").strip()
    if len(page_id) == 32:
        return (
            f"{page_id[:8]}-{page_id[8:12]}-{page_id[12:16]}-"
            f"{page_id[16:20]}-{page_id[20:]}"
        )
    return (raw or "").strip()


def _notion_token(cfg: dict[str, Any]) -> str:
    env_key = (cfg.get("token_env") or "NOTION_API_TOKEN").strip()
    tok = (os.environ.get(env_key) or os.environ.get("NOTION_API_TOKEN") or "").strip()
    if not tok:
        raise SystemExit(f"ERROR: {env_key} 未設定")
    return tok


def _notion_req(
    method: str, path: str, body: dict[str, Any] | None, token: str
) -> dict[str, Any]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{API}{path}",
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")
        raise SystemExit(f"Notion HTTP {e.code}: {err[:500]}") from e


def _list_meetings(page_size: int = 15) -> list[dict[str, Any]]:
    notes = []
    continuation = None
    for _ in range(100):
        cmd=[str(PY),str(FETCH),"list","--page-size",str(page_size),"--json","--shaped"]
        if continuation: cmd.extend(["--continuation-token",continuation])
        proc=subprocess.run(cmd,capture_output=True,text=True,cwd=str(REPO))
        if proc.returncode: raise RuntimeError("Genspark list failed")
        data=json.loads(proc.stdout)
        notes.extend(data.get("notes") or [])
        if not data.get("has_more"): return notes
        token=data.get("continuation_token")
        if not token or token==continuation: raise RuntimeError("Genspark pagination incomplete")
        continuation=token
    raise RuntimeError("Genspark pagination limit exceeded")


def _get_summary(meeting_id: str) -> dict[str, Any]:
    cmd = [
        str(PY),
        str(FETCH),
        "get",
        "--task-id",
        meeting_id,
        "--detail-level",
        "summary",
        "--json",
        "--shaped",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(REPO))
    if proc.returncode != 0:
        return {}
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {}


def _meeting_id(note: dict[str, Any]) -> str:
    return str(
        note.get("id")
        or note.get("task_id")
        or note.get("meeting_id")
        or note.get("note_id")
        or ""
    ).strip()


def _title_of(note: dict[str, Any]) -> str:
    return str(
        note.get("title") or note.get("name") or note.get("subject") or "(無題)"
    ).strip()


def _score_candidate(
    note: dict[str, Any], summary: dict[str, Any], state: dict[str, Any]
) -> tuple[int, list[str]]:
    mid = _meeting_id(note)
    title = _title_of(note)
    body = str(
        summary.get("summary")
        or summary.get("text")
        or summary.get("content")
        or ""
    )
    blob = f"{title}\n{body}"
    reasons: list[str] = []
    score = 0

    if FAMILY_RE.search(blob):
        return -100, ["家族会議系のため除外"]
    saved = state.get("saved") or {}
    if mid and mid in saved:
        return -100, ["既に Notion 保存済"]

    if PARTNER_RE.search(blob):
        score += 3
        reasons.append("パートナー／物件語")
    if ACTION_RE.search(body) or "Action Item" in body or "宿題" in body:
        score += 2
        reasons.append("Action Items")
    if len(body) >= MIN_SUMMARY_CHARS:
        score += 1
        reasons.append(f"要約長≥{MIN_SUMMARY_CHARS}")
    if score <= 0 and len(body) < 40:
        return -100, ["短すぎ／信号なし"]
    if score <= 0:
        score = 0
        reasons.append("要目視（弱い候補）")
    return score, reasons


def cmd_scan(args: argparse.Namespace) -> int:
    state = _load_state()
    if _disabled(state):
        print("📎 714: disabled — skip")
        return 0
    if not has_extra_terms(FAMILY_TERMS_ENV):
        print(f"⚠️ 714: {FAMILY_TERMS_ENV} 未設定（家族の呼び名での除外なし。「家族会議」等の語だけで外す）",
              file=sys.stderr)

    notes = _list_meetings(page_size=args.page_size)
    proposals: list[dict[str, Any]] = []
    for note in notes:
        mid = _meeting_id(note)
        if not mid or mid in (state.get("saved") or {}):
            continue
        summary = _get_summary(mid)
        score, reasons = _score_candidate(note, summary, state)
        if score < 0:
            continue
        title = _title_of(note)
        created = note.get("created_at") or note.get("date") or ""
        proposals.append(
            {
                "meeting_id": mid,
                "title": title,
                "created": created,
                "score": score,
                "reasons": reasons,
                "summary_preview": str(
                    summary.get("summary") or summary.get("text") or ""
                )[:240],
                "project_url": note.get("project_url") or note.get("url") or "",
            }
        )

    proposals.sort(
        key=lambda x: (-int(x["score"]), str(x.get("created") or "")),
    )
    state["proposals"] = proposals
    state["last_scan_at"] = _now_iso()
    if args.mark_prompted:
        state["last_prompted_at"] = _now_iso()
    _save_state(state)

    if not proposals:
        print("📎 議事録整理（714）: 新規候補なし")
        return 0

    print("📎 議事録整理（714）— Notion 残し候補")
    for i, p in enumerate(proposals, 1):
        print(
            f"- [{i}] score={p['score']} {p['title'][:60]}\n"
            f"  id={p['meeting_id']} reasons={', '.join(p['reasons'])}\n"
            f"  preview: {(p.get('summary_preview') or '')[:120]}"
        )
    print("この一覧の番号は apply で使わない。残すかは試運転の番号で決める:")
    print("  jarvis_minutes_714_trial.py trial → apply --run <run_id> --select N")
    print("※家族会議は除外済。無言作成はしない。")
    return 0


def _page_children(body: str, meeting_id: str, project_url: str,
                   recording_title: str = "") -> list[dict[str, Any]]:
    """承認済みの本文を Notion のブロックにする（通信なし。apply と 714 試運転で同じ形）。"""
    meta = f"meeting_id: {meeting_id}" + (f"\nurl: {project_url}" if project_url else "")
    if recording_title:
        meta += f"\n録音の題: {recording_title}"
    children = [{"object": "block", "type": "paragraph",
                 "paragraph": {"rich_text": [{"type": "text", "text": {"content": meta[:1900]}}]}}]
    children += blocks714.to_blocks(body)
    if len(children) > 100:
        raise ValueError("approved minutes exceed 100 blocks; reduce before saving")
    total = blocks714.count(children)
    if total > blocks714.TOTAL_MAX:
        raise ValueError(f"approved minutes have {total} blocks with children (limit {blocks714.TOTAL_MAX}); "
                         "reduce before saving")
    return children


def page_plan(body: str, meeting_id: str, project_url: str, recording_title: str,
              day: str) -> tuple[str, list[dict[str, Any]]]:
    """題とブロック。題は本文の見出し（無ければ録音の題）。録音の題は本文の先頭に残す。"""
    title, rest = blocks714.split_title(body)
    title = (title or f"[SB] {day} {recording_title}")[:200]
    return title, _page_children(rest, meeting_id, project_url, recording_title)


def _create_notion_page(
    *,
    title: str,
    body: str,
    meeting_id: str,
    project_url: str,
    cfg: dict[str, Any],
    children: list[dict[str, Any]] | None = None,
    parent: dict[str, str] | None = None,
    title_prop: str = "title",
) -> dict[str, Any]:
    token = _notion_token(cfg)
    if parent is None:
        parent = {"page_id": _normalize_page_id(str(cfg.get("inbox_page_id") or ""))}
    if not all(parent.values()):
        raise SystemExit("書き先の id が空（config/notion_phone_meeting.yaml の inbox_page_id か置き場の一覧）")
    if children is None:
        children = _page_children(body, meeting_id, project_url)
    return _notion_req(
        "POST",
        "/pages",
        {
            "parent": parent,
            "properties": {title_prop: {"title": [{"type": "text", "text": {"content": title[:2000]}}]}},
            "children": children,
        },
        token,
    )


def _append_obsidian_index(line: str) -> Path | None:
    try:
        OBSIDIAN_INDEX.mkdir(parents=True, exist_ok=True)
        day = datetime.now(JST).strftime("%Y%m%d")
        path = OBSIDIAN_INDEX / f"{day}_議事録索引追記.md"
        with path.open("a", encoding="utf-8") as f:
            if path.stat().st_size == 0:
                f.write(f"# 録音メモ索引追記 {day}\n\n")
            f.write(f"- {line}\n")
        return path
    except OSError as e:
        print(f"⚠️ Obsidian 索引失敗: {e}", file=sys.stderr)
        return None


def _write_apply_report(created: list[dict[str, Any]]) -> Path:
    """書いた分を日ごとの md に足す（同じ日の前の分は消さない）。本人だけ読める。"""
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(REPORTS_DIR, 0o700)
    day = datetime.now(JST).strftime("%Y-%m-%d")
    path = REPORTS_DIR / f"{day}_applied.md"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        if f.tell() == 0:
            f.write(f"# 714 apply {day}\n\n")
        f.write("".join(f"- {c['title']}: {c['url']}\n" for c in created))
    return path


def _prepared_path(mid: str) -> Path:
    import hashlib
    return REPO / ".jarvis_state" / "meeting_minutes_prepared" / (hashlib.sha256(mid.encode()).hexdigest()+".json")


def cmd_prepare(args: argparse.Namespace) -> int:
    data = json.loads(Path(args.file).read_text())
    artifact = mt.prepared(data, str(data.get("meeting_id") or ""))
    if artifact["meeting_id"] in (_load_state().get("saved") or {}):
        raise ValueError("already saved: do not change the source artifact; use extraction-only backtest")
    mt.atomic_json(_prepared_path(artifact["meeting_id"]),artifact)
    print(f"714 prepared candidates={len(artifact['candidates'])}; Notion approval is still required")
    return 0


def cmd_recover(args: argparse.Namespace) -> int:
    state = _load_state()
    if _disabled(state): return 0
    # Only saved meetings with a prepared artifact: never backfill historical six automatically.
    for mid,saved in (state.get("saved") or {}).items():
        if not saved.get("prepared"): continue
        artifact = mt.prepared(mt.load_json(_prepared_path(mid)),mid)
        mt.enqueue(artifact,saved)
    result=mt.dispatch(limit=3)
    print("714->312 recover",result)
    return 0


def _voice_fix(body: str, title: str, *, count: bool, enabled: bool) -> tuple[str, str, dict[str, Any]]:
    """confirmed だけ置き換え、proposed は印を付けずに数える（Notion に〔→?〕を出さない）。
    実在の語（real_word）は confirmed でも置き換えず〔→?〕の印だけ（2026-12-08 松野さん決定）。

    辞書が読めない時は本文をそのまま使い、status=unavailable と理由を残す（「辞書なし」と扱わない）。
    """
    if not enabled:
        return body, title, {"status": "off"}
    new_body, hits, err = voice_fix.fix_text(body, count=count, mark_proposed=False)
    if err:
        return body, title, {"status": "unavailable", "error": err}
    new_title, title_hits, _ = voice_fix.fix_text(title, count=False, mark_proposed=False)
    # fix_text は辞書を2回読むが、件数が少ないので許容（題名は数えない）
    rows = hits + [h for h in title_hits if h["replaced"] and h["count"]]
    return new_body, new_title, {
        "status": "applied",
        "replaced": [f"{h['wrong_text']}→{h['correct_text']}×{h['count']}" for h in rows if h["replaced"] and h["count"]],
        "proposed_seen": [f"{h['wrong_text']}→{h['correct_text']}?×{h['count']}" for h in hits if not h["replaced"] and h["count"]],
        "skipped_by_context": [f"{h['wrong_text']}×{h['skipped']}" for h in hits if h.get("skipped")],
    }


def _voice_fix_line(v: dict[str, Any]) -> str:
    if v.get("status") != "applied":
        return f"{v.get('status')}" + (f"（{v.get('error')}）" if v.get("error") else "")
    parts = [f"置換 {len(v['replaced'])}", f"確かめ待ち {len(v['proposed_seen'])}"]
    if v["skipped_by_context"]:
        parts.append(f"文脈で外した {len(v['skipped_by_context'])}")
    return "・".join(parts)


def _plan_apply(args: argparse.Namespace, state: dict[str, Any], prepared_dir: Path | None) -> list[dict[str, Any]]:
    """書く予定を全部そろえてから書く（途中の指定違いで半端に残さない）。"""
    import jarvis_minutes_714_apply as plan714

    state_dir = getattr(args, "state_dir", None) or plan714.trial.DEFAULT_STATE_DIR
    chosen = getattr(args, "place", None)
    ids, approved = plan714.select_ids(args.select, getattr(args, "ids", None) or [], getattr(args, "run", None),
                                       state_dir, args.dry_run, chosen)
    if chosen and len(ids) != 1:
        raise plan714.SelectionError("--place は1件だけ指定した時に使う")
    if not ids:
        return []
    ctx = plan714.Context(state_dir, getattr(args, "places", None), getattr(args, "reader", None))
    proposals = {p["meeting_id"]: p for p in state.get("proposals") or []}
    saved = state.get("saved") or {}
    plans: list[dict[str, Any]] = []
    for mid in ids:
        short = mid[:8]
        if mid in saved:
            print(f"skip already saved: {mid}")
            continue
        if mid in ctx.skipped:
            print(f"対象外（見送りの控えにある）: {short}")
            continue
        p = proposals.get(mid)
        if p is None:
            raise plan714.SelectionError(f"控えに無い会議: {short}。scan と試運転をやり直す")
        dup = ctx.duplicates(p)
        if any(h["level"] == "strong" for h in dup["hits"]):
            print(f"対象外（二重の恐れが強い）: {short} {dup['hits'][0]['url']}")
            continue
        if dup["status"] != "none":
            print(f"⚠️ {short}: 二重の確かめ {dup['status']}（弱い当たり {len(dup['hits'])}・未確認 {dup['gaps']}）")
        path = (prepared_dir / _prepared_path(mid).name) if prepared_dir else _prepared_path(mid)
        artifact = mt.prepared(mt.load_json(path), mid)
        day = (p.get("created") or _now_iso())[:10]
        # 音声入力の読み替え辞書を、Notion/Obsidian に載せる直前に当てる（原文の prepared は書き換えない）
        body, recording, vfix = _voice_fix(artifact["body"], str(p.get("title") or ""), count=not args.dry_run,
                                           enabled=not getattr(args, "no_voice_fix", False))
        title, children = page_plan(body, mid, str(p.get("project_url") or ""), recording, day)
        if chosen:
            key, why = chosen, "本人の指定"
        elif approved is not None:
            key, why = approved.get(mid), "承認した回の案"
        else:
            key, why = ctx.proposed_key(f"{p.get('title', '')}\n{p.get('summary_preview', '')}\n{body}"), "dry-run の案"
        place = ctx.place(key)
        parent, title_prop = ctx.parent(place)
        plans.append({"p": p, "artifact": artifact, "body": body, "title": title, "children": children,
                      "vfix": vfix, "place": place, "why": why, "parent": parent, "title_prop": title_prop})
    return plans


def _rejected_reason(message: str) -> str | None:
    """作られていないと言える失敗なら理由を返す（送る前の停止・Notion の 4xx）。分からなければ None。"""
    m = re.match(r"Notion HTTP (\d+)", message)
    if m and not 400 <= int(m[1]) < 500:
        return None
    return message[:300]


def cmd_apply(args: argparse.Namespace) -> int:
    state = _load_state_from(getattr(args, "state", None))
    if _disabled(state):
        print("📎 714: disabled — skip")
        return 0
    if not state.get("proposals"):
        print("候補がありません。先に scan してください。", file=sys.stderr)
        return 2
    prepared_dir = getattr(args, "prepared_dir", None)
    if (getattr(args, "state", None) or prepared_dir) and not args.dry_run:
        print("--state・--prepared-dir は --dry-run の時だけ", file=sys.stderr)
        return 2
    try:
        plans = _plan_apply(args, state, prepared_dir)
    except ValueError as e:
        print(f"714 apply を止めた: {e}", file=sys.stderr)
        return 2
    if not plans:
        print("書く対象はありません。")
        return 2

    cfg = _load_yaml()
    saved = dict(state.get("saved") or {})
    created: list[dict[str, Any]] = []
    attempts = state.setdefault("notion_attempts", {})

    failed = 0
    for plan in plans:
        p, artifact, title, vfix = plan["p"], plan["artifact"], plan["title"], plan["vfix"]
        mid = p["meeting_id"]
        if args.dry_run:
            print(f"DRY-RUN would create: {title}")
            print(f"   place: {plan['place']['key']}（{plan['why']}）")
            print(f"   blocks:\n{blocks714.shape(plan['children'])}")
            print(f"   voice_fix: {_voice_fix_line(vfix)}")
            continue
        if mid in attempts and attempts[mid].get("status") != "failed":
            raise RuntimeError("prior Notion attempt unresolved; reconcile page_id before retry (no automatic re-create)")
        attempts[mid] = {"at":_now_iso(),"status":"saving"}
        _save_state(state)
        try:
            page = _create_notion_page(
                title=title,
                body=plan["body"],
                meeting_id=mid,
                project_url=str(p.get("project_url") or ""),
                cfg=cfg,
                children=plan["children"],
                parent=plan["parent"],
                title_prop=plan["title_prop"],
            )
        except SystemExit as e:
            reason = _rejected_reason(str(e))
            if reason is None:
                raise  # 結果が分からない（5xx など）。saving のまま残して人が照合する
            attempts[mid] = {"at": _now_iso(), "status": "failed", "reason": reason}
            _save_state(state)
            print(f"714 Notion に書けなかった: {mid[:8]} {reason}", file=sys.stderr)
            failed += 1
            continue
        url = page.get("url") or ""
        saved[mid] = {
            "notion_url": url,
            "page_id": page.get("id"),
            "title": title,
            "at": _now_iso(),
            "prepared": True,
            "voice_fix": vfix,
            "place": plan["place"]["key"],
        }
        state["saved"] = saved
        attempts[mid] = {"status":"saved","page_id":page.get("id")}
        _save_state(state)  # per-meeting durability before any downstream operation
        mt.enqueue(artifact,saved[mid])
        idx = _append_obsidian_index(f"{title} — {url} (id={mid})")
        created.append({"title": title, "url": url, "index": str(idx) if idx else ""})
        print(f"✅ Notion: {title}\n   {url}\n   place: {plan['place']['key']}（{plan['why']}）\n   voice_fix: {_voice_fix_line(vfix)}")
        # Dispatch is now mandatory after a saved prepared meeting. A failure leaves the outbox.
        try:
            mt.dispatch(limit=3)
        except Exception:
            print("714 saved; 312 handoff pending (recover will retry known-unsent records)",file=sys.stderr)
            raise

    if not args.dry_run:
        state["saved"] = saved
        _save_state(state)
        if created:
            _write_apply_report(created)
        # ogd retag for obsidian if any
        for c in created:
            if c.get("index"):
                rel = Path(c["index"])
                try:
                    rel_s = str(rel.relative_to(OBSIDIAN_VAULT))
                    subprocess.run(
                        [
                            str(PY),
                            str(REPO / "scripts" / "jarvis_obsidian_ogd_retag.py"),
                            rel_s,
                        ],
                        cwd=str(REPO),
                        capture_output=True,
                    )
                except Exception:
                    pass
    return 1 if failed else 0


def _main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sc = sub.add_parser("scan", help="候補を列挙")
    sc.add_argument("--page-size", type=int, default=15)
    sc.add_argument("--mark-prompted", action="store_true")

    ap_apply = sub.add_parser("apply", help="了承後に Notion 作成")
    ap_apply.add_argument("--select", default="", help="試運転（承認待ち）の番号 or all")
    ap_apply.add_argument("--id", action="append", default=[], dest="ids", help="会議 ID（何回でも）")
    ap_apply.add_argument("--run", help="承認した試運転の run_id（書き込みで --select を使う時は必須）")
    ap_apply.add_argument("--place", help="本人が選んだ置き場の key（inbox も可。省くと案）")
    ap_apply.add_argument("--state", type=Path, help="scan の控え（dry-run だけ）")
    ap_apply.add_argument("--prepared-dir", type=Path, help="整理済み本文の置き場（dry-run だけ）")
    ap_apply.add_argument("--dry-run", action="store_true")
    ap_apply.add_argument("--no-voice-fix", action="store_true", help="音声入力の読み替え辞書を当てない")
    ap_apply.add_argument(
        "--with-todoist",
        action="store_true",
        help="互換オプション（保存済み構造化候補は常に312へ渡す。起票は別途個別了承）",
    )

    prep = sub.add_parser("prepare", help="stage AI-curated 52_ minutes and extracted candidates; no external write")
    prep.add_argument("--file", required=True)
    sub.add_parser("recover", help="recover saved prepared meetings and post known-unsent candidates")
    args = ap.parse_args()
    if args.cmd == "prepare": return cmd_prepare(args)
    if args.cmd == "recover": return cmd_recover(args)
    if args.cmd == "scan":
        return cmd_scan(args)
    if args.cmd == "apply":
        return cmd_apply(args)
    return 2


def main() -> int:
    import fcntl
    lock = REPO / ".jarvis_state" / "meeting_minutes_curate.lock"
    lock.parent.mkdir(parents=True,exist_ok=True)
    with lock.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            return _main()
        except (Exception, SystemExit):
            if len(sys.argv)>1 and sys.argv[1] in {"apply","recover"}:
                mt.notify_ops()
            raise


if __name__ == "__main__":
    raise SystemExit(main())
