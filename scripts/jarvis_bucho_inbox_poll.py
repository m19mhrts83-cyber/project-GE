#!/usr/bin/env python3
"""部長 → Jarvis: 部長ボックス（10_inbox_from_grok）をポーリング。

未処理 MD を検知し .jarvis_state/grok_bridge_inbox.json を更新。
situation_watch（id: grok_bridge_inbox）→ dashboard に載る。
`action: todoist_tasks` は既定で自動 apply（Todoist 反映＋成功時 archive）。
`action: slack_report` も既定で自動 apply（Slack 定型報告＋成功時 archive）。
`action: send_gate_311` も既定で自動 apply（311 input/ へ enqueue＋成功時 archive）。
`action: app_dev_cards` も既定で自動 apply（Todoist apps 起票＋成功時 archive）。

  cd ~/git-repos
  ~/selenium_env/venv/bin/python scripts/jarvis_bucho_inbox_poll.py
  ~/selenium_env/venv/bin/python scripts/jarvis_bucho_inbox_poll.py --push
  ~/selenium_env/venv/bin/python scripts/jarvis_bucho_inbox_poll.py --skip-todoist-apply
  ~/selenium_env/venv/bin/python scripts/jarvis_bucho_inbox_poll.py --skip-slack-report-apply
  ~/selenium_env/venv/bin/python scripts/jarvis_bucho_inbox_poll.py --skip-send-gate-311-apply
  ~/selenium_env/venv/bin/python scripts/jarvis_bucho_inbox_poll.py --skip-app-dev-cards-apply
  ~/selenium_env/venv/bin/python scripts/jarvis_bucho_inbox_poll.py --mark-seen FILE.md
  ~/selenium_env/venv/bin/python scripts/jarvis_bucho_inbox_poll.py --archive FILE.md
  ~/selenium_env/venv/bin/python scripts/jarvis_bucho_inbox_poll.py --check   # 設定の確かめだけ（何も書かない）

設定（任意。見本 config/bucho_inbox_poll_runner.example.env）:
  JARVIS_PYTHON_MAC        子スクリプトを動かす Python（既定: ホーム直下 selenium_env/venv/bin/python）
  JARVIS_GROK_BRIDGE_ROOT  部長ボックスの親フォルダ（既定: config/kurashift_grok_bridge_folders.yaml の local_root）
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_bucho_bridge_lib import (  # noqa: E402
    INBOX_STATE_PATH,
    STATE_DIR,
    bridge_root,
    folder,
    load_bridge_cfg,
    list_queue_files,
)

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
PY = Path(
    os.environ.get("JARVIS_PYTHON_MAC") or Path.home() / "selenium_env" / "venv" / "bin" / "python"
).expanduser()
WEEKLY_SUMMARY_STATE_PATH = STATE_DIR / "hawk_weekly_summary.json"
TODOIST_APPLY = REPO / "scripts" / "jarvis_hawk_todoist_tasks_apply.py"
SLACK_REPORT_APPLY = REPO / "scripts" / "jarvis_grok_slack_report_apply.py"
SEND_GATE_311_APPLY = REPO / "scripts" / "jarvis_hawk_send_gate_311_apply.py"
APP_DEV_CARDS_APPLY = REPO / "scripts" / "jarvis_app_dev_cards_apply.py"
S9_CANDIDATES_APPLY = REPO / "scripts" / "jarvis_s9_candidates_apply.py"
VENDOR_OUTREACH_STALL = REPO / "scripts" / "jarvis_vendor_outreach_stall_runner.py"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_state() -> dict[str, Any]:
    if not INBOX_STATE_PATH.is_file():
        return {
            "level": "ok",
            "summary": "部長ボックス: 未処理なし",
            "detail": "",
            "pending": [],
            "seen": {},
            "last_poll_at": None,
        }
    try:
        data = json.loads(INBOX_STATE_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not dict")
        data.setdefault("seen", {})
        data.setdefault("pending", [])
        return data
    except Exception as e:
        # 週報の配信済み rev も含むため、壊れた state の自動リセットは再配信につながる。
        raise ValueError("inbox state unreadable; restore state before polling") from e


def save_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    # poll が読み取った後に手動 apply が配信しても、古いスナップショットで rev を戻さない。
    with INBOX_STATE_PATH.with_suffix(".slack-report.lock").open("a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        current = load_state()
        versions = dict(state.get("slack_report_versions", {}))
        for key, record in current.get("slack_report_versions", {}).items():
            if record["rev"] >= versions.get(key, {}).get("rev", 0):
                versions[key] = record
        if versions:
            state["slack_report_versions"] = versions
        state["last_poll_at"] = now_iso()
        INBOX_STATE_PATH.write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


BODY_LIMIT = 8000
PREVIEW_LIMIT = 160
PENDING_UI_MAX = 8


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    raw = text[3:end].strip()
    meta: dict[str, str] = {}
    for line in raw.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        meta[k.strip()] = v.strip()
    return meta, text[end + 4 :].lstrip("\n")


def first_heading(body: str) -> str:
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("#"):
            return s.lstrip("#").strip()
    return ""


def one_line_preview(body: str, limit: int = PREVIEW_LIMIT) -> str:
    for line in body.splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            collapsed = " ".join(s.split())
            return collapsed[:limit] + ("…" if len(collapsed) > limit else "")
    collapsed = " ".join(body.split())
    if not collapsed:
        return ""
    return collapsed[:limit] + ("…" if len(collapsed) > limit else "")


def clip_body(body: str, limit: int = BODY_LIMIT) -> str:
    text = body.strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n\n…"


def read_inbox_item(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        st = path.stat()
        mtime = datetime.fromtimestamp(st.st_mtime, tz=JST).isoformat()
    except OSError:
        text = ""
        mtime = ""
    meta, body = parse_frontmatter(text)
    title = first_heading(body) or path.stem
    return {
        "name": path.name,
        "path": str(path),
        "mtime": mtime,
        "action": (meta.get("action") or "").strip(),
        "priority": (meta.get("priority") or "").strip(),
        "target": (meta.get("target") or "").strip(),
        "title": title,
        "body_md": clip_body(body),
        "preview": one_line_preview(body),
        "period_key": (meta.get("period_key") or "").strip(),
        "source": (meta.get("source") or "").strip() or "hawk",
    }


def preview(path: Path, limit: int = 240) -> str:
    """互換: 1行要約。ダッシュボード本文には使わない。"""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    _, body = parse_frontmatter(text)
    return one_line_preview(body, limit)


def format_detail_md(items: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for it in items[:PENDING_UI_MAX]:
        name = str(it.get("name") or "")
        title = str(it.get("title") or name)
        bits: list[str] = []
        body = str(it.get("body_md") or "").strip()
        if not body.lstrip().startswith("#"):
            bits.append(f"### {title}")
        if name:
            bits.append(f"`{name}`")
        meta_bits: list[str] = []
        if it.get("action"):
            meta_bits.append(f"action: {it['action']}")
        if it.get("priority"):
            meta_bits.append(f"priority: {it['priority']}")
        if meta_bits:
            bits.append(" · ".join(f"`{x}`" for x in meta_bits))
        if body:
            bits.append(body)
        parts.append("\n\n".join(bits))
    return "\n\n---\n\n".join(parts)


def item_for_watch_payload(item: dict[str, Any]) -> dict[str, str]:
    """Supabase 向け。ローカル path は載せない。"""
    return {
        "name": str(item.get("name") or ""),
        "mtime": str(item.get("mtime") or ""),
        "action": str(item.get("action") or ""),
        "priority": str(item.get("priority") or ""),
        "title": str(item.get("title") or ""),
        "body_md": str(item.get("body_md") or "")[:BODY_LIMIT],
    }


def load_weekly_summary_state() -> dict[str, Any]:
    if not WEEKLY_SUMMARY_STATE_PATH.is_file():
        return {
            "level": "ok",
            "summary": "ホーク週次サマリー: 未着",
            "detail": "",
            "items": [],
            "last_poll_at": None,
        }
    try:
        data = json.loads(WEEKLY_SUMMARY_STATE_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("items", [])
            return data
    except Exception:
        pass
    return {
        "level": "ok",
        "summary": "ホーク週次サマリー: state 読取失敗",
        "detail": "",
        "items": [],
        "last_poll_at": None,
    }


def save_weekly_summary_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state["last_poll_at"] = now_iso()
    WEEKLY_SUMMARY_STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def poll_weekly_summaries(seen: dict[str, Any], inbox: Path) -> dict[str, Any]:
    """action: weekly_summary の未処理 MD を検知 → hawk_weekly_summary.json"""
    items: list[dict[str, Any]] = []
    for p in list_queue_files(inbox):
        if p.name in seen:
            continue
        it = read_inbox_item(p)
        if it.get("action") != "weekly_summary":
            continue
        items.append(it)

    n = len(items)
    if n == 0:
        level = "ok"
        summary = "ホーク週次サマリー: 未着"
        detail = ""
    elif n == 1:
        level = "warn"
        it = items[0]
        summary = f"ホーク週次サマリー未処理: {it['name']}"
        detail = format_detail_md(items)
    else:
        level = "attention"
        names = ", ".join(x["name"] for x in items[:3])
        summary = f"ホーク週次サマリー未処理 {n}件: {names}"
        detail = format_detail_md(items)

    state = {
        "level": level,
        "summary": summary,
        "detail": detail,
        "items": items,
        "inbox_dir": str(inbox),
    }
    save_weekly_summary_state(state)
    return state


def poll() -> dict[str, Any]:
    state = load_state()
    seen: dict[str, Any] = dict(state.get("seen") or {})
    inbox = folder("inbox_from_grok")
    pending: list[dict[str, Any]] = []
    for p in list_queue_files(inbox):
        if p.name in seen:
            continue
        pending.append(read_inbox_item(p))

    n = len(pending)
    if n == 0:
        level = "ok"
        summary = "部長ボックス: 未処理なし"
        detail = f"inbox={inbox}"
    elif n == 1:
        level = "warn"
        summary = f"部長ボックス未処理: {pending[0]['name']}"
        detail = format_detail_md(pending)
    else:
        level = "attention" if n >= 3 else "warn"
        names = ", ".join(x["name"] for x in pending[:5])
        more = f" 他{n - 5}件" if n > 5 else ""
        summary = f"部長ボックス未処理 {n}件: {names}{more}"
        detail = format_detail_md(pending)

    # Google ドキュメント（*.gdoc）は Mac から本文を読めず list_queue_files に乗らない。
    # 黙って放置されないよう件数だけ出す（部長に .md で出し直してもらう）
    gdocs = sorted(
        p.name for p in inbox.glob("*.gdoc") if p.name not in seen
    ) if inbox.is_dir() else []
    if gdocs:
        summary += f" · Googleドキュメント形式で読めない {len(gdocs)}件（部長に .md で再提出を依頼）"
        if level == "ok":
            level = "warn"
        detail += "\n\n読めない（.gdoc）:\n" + "\n".join(f"- {g}" for g in gdocs)

    state["level"] = level
    state["summary"] = summary
    state["detail"] = detail
    state["pending"] = pending
    state["unreadable_gdocs"] = gdocs
    state["inbox_dir"] = str(inbox)
    save_state(state)

    weekly = poll_weekly_summaries(seen, inbox)
    state["weekly_summary"] = {
        "level": weekly.get("level"),
        "count": len(weekly.get("items") or []),
    }
    save_state(state)
    return state


def mark_seen(name: str) -> dict[str, Any]:
    state = load_state()
    seen = dict(state.get("seen") or {})
    seen[name] = now_iso()
    state["seen"] = seen
    save_state(state)
    return poll()


def archive_file(name: str) -> dict[str, Any]:
    inbox = folder("inbox_from_grok")
    arch = folder("archive")
    src = inbox / name
    if not src.is_file():
        raise FileNotFoundError(f"not in inbox: {src}")
    dest = arch / name
    if dest.exists():
        stem, suf = dest.stem, dest.suffix
        dest = arch / f"{stem}_archived{suf}"
    src.rename(dest)
    state = load_state()
    seen = dict(state.get("seen") or {})
    seen[name] = now_iso()
    state["seen"] = seen
    save_state(state)
    print(f"📎 archive: {dest}")
    return poll()


def apply_todoist_tasks(*, dry_run: bool = False) -> dict[str, Any]:
    """inbox の action: todoist_tasks を Todoist へ反映（成功分 archive）。soft-fail 用。"""
    if not TODOIST_APPLY.is_file():
        return {"ok": False, "skipped": True, "reason": "script missing"}
    if (os.environ.get("JARVIS_TODOIST_INBOX_AUTO_APPLY") or "1").strip() in (
        "0",
        "false",
        "no",
    ):
        return {"ok": True, "skipped": True, "reason": "JARVIS_TODOIST_INBOX_AUTO_APPLY=0"}
    cmd = [str(PY), str(TODOIST_APPLY)]
    if dry_run:
        cmd.append("--dry-run")
    else:
        cmd.extend(["--apply", "--archive-done"])
    try:
        r = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, timeout=180)
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}
    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    parsed: dict[str, Any] = {}
    try:
        parsed = json.loads(out) if out.startswith("{") else {}
    except json.JSONDecodeError:
        parsed = {}
    return {
        "ok": r.returncode == 0,
        "returncode": r.returncode,
        "count": parsed.get("count"),
        "stdout_tail": out[-500:] if out else "",
        "stderr_tail": err[-300:] or _fail_reason(parsed)[-300:],
        "stale": parsed.get("stale") or [],
    }


def run_vendor_outreach_stall(*, dry_run: bool = False) -> dict[str, Any]:
    """S2 キュー補給（inbox 再生成依頼の消化含む）。soft-fail 用。"""
    if os.environ.get("JARVIS_VENDOR_OUTREACH_STALL_DISABLE", "").strip() in (
        "1",
        "true",
        "yes",
    ):
        return {"ok": True, "skipped": True, "reason": "disabled"}
    if not VENDOR_OUTREACH_STALL.is_file():
        return {"ok": True, "skipped": True, "reason": "script missing"}
    exe = str(PY if PY.is_file() else sys.executable)
    cmd = [exe, str(VENDOR_OUTREACH_STALL), "--lane", "all"]
    if dry_run:
        cmd.append("--dry-run")
    else:
        cmd.append("--apply")
    try:
        r = subprocess.run(
            cmd,
            cwd=str(REPO),
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=180,
        )
    except Exception as e:
        return {"ok": False, "error": str(e)}
    if r.stdout:
        print(r.stdout.rstrip())
    if r.returncode != 0:
        return {
            "ok": False,
            "returncode": r.returncode,
            "stderr_tail": (r.stderr or "")[-400:],
        }
    return {"ok": True, "returncode": 0}


def apply_send_gate_311(*, dry_run: bool = False) -> dict[str, Any]:
    """inbox の action: send_gate_311 を 311 input/ へ enqueue（成功分 archive）。"""
    if not SEND_GATE_311_APPLY.is_file():
        return {"ok": False, "skipped": True, "reason": "script missing"}
    if (os.environ.get("JARVIS_SEND_GATE_311_HAWK_APPLY_DISABLE") or "").strip() in (
        "1",
        "true",
        "yes",
    ):
        return {
            "ok": True,
            "skipped": True,
            "reason": "JARVIS_SEND_GATE_311_HAWK_APPLY_DISABLE",
        }
    if (os.environ.get("JARVIS_SEND_GATE_311_INBOX_AUTO_APPLY") or "1").strip() in (
        "0",
        "false",
        "no",
    ):
        return {
            "ok": True,
            "skipped": True,
            "reason": "JARVIS_SEND_GATE_311_INBOX_AUTO_APPLY=0",
        }
    cmd = [str(PY), str(SEND_GATE_311_APPLY), "--json"]
    if dry_run:
        cmd.append("--dry-run")
    else:
        cmd.extend(["--apply", "--archive-done"])
    try:
        r = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, timeout=120)
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}
    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    parsed: dict[str, Any] = {}
    try:
        parsed = json.loads(out) if out.startswith("{") else {}
    except json.JSONDecodeError:
        parsed = {}
    return {
        "ok": r.returncode == 0,
        "returncode": r.returncode,
        "count": parsed.get("count"),
        "stdout_tail": out[-500:] if out else "",
        "stderr_tail": err[-300:] or _fail_reason(parsed)[-300:],
        "stale": parsed.get("stale") or [],
    }


def apply_slack_reports(*, dry_run: bool = False) -> dict[str, Any]:
    """inbox の action: slack_report を Slack へ投稿（成功分 archive）。soft-fail 用。"""
    if not SLACK_REPORT_APPLY.is_file():
        return {"ok": False, "skipped": True, "reason": "script missing"}
    if (os.environ.get("JARVIS_GROK_SLACK_REPORT_DISABLE") or "").strip() in (
        "1",
        "true",
        "yes",
    ):
        return {"ok": True, "skipped": True, "reason": "JARVIS_GROK_SLACK_REPORT_DISABLE"}
    if (os.environ.get("JARVIS_SLACK_REPORT_INBOX_AUTO_APPLY") or "1").strip() in (
        "0",
        "false",
        "no",
    ):
        return {
            "ok": True,
            "skipped": True,
            "reason": "JARVIS_SLACK_REPORT_INBOX_AUTO_APPLY=0",
        }
    cmd = [str(PY), str(SLACK_REPORT_APPLY), "--json"]
    if dry_run:
        cmd.append("--dry-run")
    else:
        cmd.extend(["--apply", "--archive-done"])
    try:
        r = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, timeout=180)
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}
    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    parsed: dict[str, Any] = {}
    try:
        parsed = json.loads(out) if out.startswith("{") else {}
    except json.JSONDecodeError:
        parsed = {}
    return {
        "ok": r.returncode == 0,
        "returncode": r.returncode,
        "count": parsed.get("count"),
        "quiet": parsed.get("quiet") or 0,  # #report に出さず実行ログへ回した正常の定型報告（アイテム885）
        "stdout_tail": out[-500:] if out else "",
        "stderr_tail": err[-300:] or _fail_reason(parsed)[-300:],
        "stale": parsed.get("stale") or [],
    }


def apply_s9_candidates() -> dict[str, Any]:
    """inbox の action: s9_candidates を管理会社台帳へ（判断待ちは #consult）。soft-fail 用。"""
    if not S9_CANDIDATES_APPLY.is_file():
        return {"ok": False, "skipped": True, "reason": "script missing"}
    cmd = [str(PY), str(S9_CANDIDATES_APPLY), "--apply", "--archive-done", "--post", "--json"]
    try:
        r = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, timeout=180)
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}
    out = (r.stdout or "").strip().splitlines()
    parsed: dict[str, Any] = {}
    try:
        parsed = json.loads(out[-1]) if out and out[-1].startswith("{") else {}
    except json.JSONDecodeError:
        parsed = {}
    return {
        "ok": r.returncode == 0,
        "returncode": r.returncode,
        "files": len(parsed.get("files") or []),
        "added": len(parsed.get("add") or []),
        "consult": len(parsed.get("consult") or []),
        "stale": parsed.get("stale") or [],
        "stderr_tail": (r.stderr or "")[-300:],
    }


def apply_app_dev_cards(*, dry_run: bool = False) -> dict[str, Any]:
    """inbox の action: app_dev_cards を Todoist へ（成功分 archive）。soft-fail 用。"""
    if not APP_DEV_CARDS_APPLY.is_file():
        return {"ok": False, "skipped": True, "reason": "script missing"}
    if (os.environ.get("JARVIS_APP_DEV_CARDS_DRIVE_APPLY_DISABLE") or "").strip().lower() in (
        "1",
        "true",
        "yes",
    ):
        return {
            "ok": True,
            "skipped": True,
            "reason": "JARVIS_APP_DEV_CARDS_DRIVE_APPLY_DISABLE",
        }
    if (os.environ.get("JARVIS_APP_DEV_CARDS_INBOX_AUTO_APPLY") or "1").strip() in (
        "0",
        "false",
        "no",
    ):
        return {
            "ok": True,
            "skipped": True,
            "reason": "JARVIS_APP_DEV_CARDS_INBOX_AUTO_APPLY=0",
        }
    cmd = [str(PY), str(APP_DEV_CARDS_APPLY), "--json"]
    if dry_run:
        cmd.append("--dry-run")
    else:
        cmd.extend(["--apply", "--archive-done"])
    try:
        r = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, timeout=180)
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}
    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    parsed: dict[str, Any] = {}
    try:
        parsed = json.loads(out) if out.startswith("{") else {}
    except json.JSONDecodeError:
        parsed = {}
    return {
        "ok": r.returncode == 0,
        "returncode": r.returncode,
        "count": parsed.get("count"),
        "created": parsed.get("created"),
        "stdout_tail": out[-500:] if out else "",
        "stderr_tail": err[-300:] or _fail_reason(parsed)[-300:],
        "stale": parsed.get("stale") or [],
    }


def push_dashboard() -> int:
    if not PY.is_file():
        print("# push skip: python venv missing", file=sys.stderr)
        return 1
    # situation_watch 再集約 → watch-only push
    sw = REPO / "scripts" / "jarvis_situation_watch.py"
    push = REPO / "scripts" / "jarvis_dashboard_push.py"
    rc1 = subprocess.call([str(PY), str(sw)], cwd=str(REPO))
    rc2 = subprocess.call(
        [str(PY), str(push), "--watch-only"],
        cwd=str(REPO),
    )
    return 0 if rc1 == 0 and rc2 == 0 else 1


def print_block(state: dict[str, Any]) -> None:
    n = len(state.get("pending") or [])
    print("📎 部長ボックス（inbox poll）")
    print(f"- level: {state.get('level')}")
    print(f"- summary: {state.get('summary')}")
    print(f"- pending: {n}")
    for it in state.get("pending") or []:
        print(f"  - {it.get('name')}")
    ws = state.get("weekly_summary") or {}
    if ws.get("count"):
        print(f"- weekly_summary: {ws.get('count')}件 (level={ws.get('level')})")
    print(f"- state: {INBOX_STATE_PATH}")

    weekly_state = load_weekly_summary_state()
    wn = len(weekly_state.get("items") or [])
    if wn:
        print("📎 ホーク週次サマリー（weekly_summary）")
        print(f"- level: {weekly_state.get('level')}")
        print(f"- summary: {weekly_state.get('summary')}")
        for it in weekly_state.get("items") or []:
            print(f"  - {it.get('name')}")
        print(f"- state: {WEEKLY_SUMMARY_STATE_PATH}")


def _fail_reason(parsed: Any) -> str:
    """子スクリプトの JSON から最初の失敗の理由。stderr が空のまま FAIL とだけ残り、
    12/20〜12/26 に 541 回失敗しても理由が分からなかった（2026-12-26 314）。"""
    if isinstance(parsed, dict):
        if parsed.get("ok") is False:
            for key in ("error", "stderr"):
                if parsed.get(key):
                    return str(parsed[key])
        parsed = list(parsed.values())
    if isinstance(parsed, list):
        for x in parsed:
            if isinstance(x, (dict, list)) and (why := _fail_reason(x)):
                return why
    return ""


def _stale_note(result: dict[str, Any]) -> str:
    n = len(result.get("stale") or [])
    return f"（古い依頼 {n} 件は反映せず残しています）" if n else ""


def _err_line(tail: str | None, width: int = 160) -> str:
    """stderr の末尾から最後の非空行（例外の型と理由）を返す。先頭 120 字だと途中の ^^^ しか残らない。"""
    lines = [ln.strip() for ln in (tail or "").splitlines() if ln.strip()]
    return lines[-1][:width] if lines else ""


def check() -> int:
    """設定の確かめだけ。フォルダも state も作らない・子スクリプトも呼ばない。"""
    problems: list[str] = []
    try:
        cfg = load_bridge_cfg()
        root = bridge_root(cfg)
        for key in ("inbox_from_grok", "archive"):
            rel = (cfg.get("folders") or {}).get(key)
            if not rel or not (root / str(rel)).is_dir():
                problems.append(f"部長ボックスの {key} のフォルダが無い")
    except (Exception, SystemExit) as e:  # yaml が無い時は SystemExit
        # 例外の文には置き場（アカウント名入り）が出るので種類だけ
        problems.append(f"部長ボックスの置き場が読めない（{type(e).__name__}。JARVIS_GROK_BRIDGE_ROOT か yaml の local_root）")
    if not PY.is_file():
        problems.append("子スクリプトの Python が無い（JARVIS_PYTHON_MAC）")
    for script in (
        TODOIST_APPLY,
        SLACK_REPORT_APPLY,
        SEND_GATE_311_APPLY,
        APP_DEV_CARDS_APPLY,
        S9_CANDIDATES_APPLY,
        VENDOR_OUTREACH_STALL,
    ):
        if not script.is_file():
            problems.append(f"子スクリプトが無い: {script.name}")
    for p in problems:
        print(f"- NG {p}")
    if not problems:
        print("- OK 部長ボックスの置き場・子スクリプト・Python")
    return 1 if problems else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Poll 部長ボックス → state / dashboard")
    ap.add_argument("--push", action="store_true", help="situation_watch + dashboard push")
    ap.add_argument(
        "--mark-seen",
        metavar="FILE",
        help="処理済みとして記録（ファイルは残す）",
    )
    ap.add_argument(
        "--archive",
        metavar="FILE",
        help="90_archive へ移して seen にする",
    )
    ap.add_argument(
        "--skip-todoist-apply",
        action="store_true",
        help="action: todoist_tasks の自動 apply をしない",
    )
    ap.add_argument(
        "--skip-slack-report-apply",
        action="store_true",
        help="action: slack_report の自動 apply をしない",
    )
    ap.add_argument(
        "--skip-send-gate-311-apply",
        action="store_true",
        help="action: send_gate_311 の自動 apply をしない",
    )
    ap.add_argument(
        "--skip-app-dev-cards-apply",
        action="store_true",
        help="action: app_dev_cards の自動 apply をしない",
    )
    ap.add_argument(
        "--skip-vendor-stall",
        action="store_true",
        help="S2 業者開拓 stall runner を呼ばない",
    )
    ap.add_argument("--json", action="store_true", help="state を JSON で stdout")
    ap.add_argument("--check", action="store_true", help="設定の確かめだけ（反映・state 更新・push をしない）")
    args = ap.parse_args()
    if args.check:
        return check()

    apply_result: dict[str, Any] | None = None
    slack_apply_result: dict[str, Any] | None = None
    send_gate_311_result: dict[str, Any] | None = None
    app_dev_cards_result: dict[str, Any] | None = None
    stall_result: dict[str, Any] | None = None
    try:
        if args.archive:
            state = archive_file(args.archive)
        elif args.mark_seen:
            state = mark_seen(args.mark_seen)
        else:
            # Todoist / Slack / 311 を先に（成功分は archive）→ その後 pending 検知
            if not args.skip_todoist_apply:
                apply_result = apply_todoist_tasks()
                if apply_result.get("skipped"):
                    print(
                        f"📎 Todoist inbox apply: skipped ({apply_result.get('reason')})"
                    )
                elif apply_result.get("ok"):
                    n = apply_result.get("count")
                    print(f"📎 Todoist inbox apply: ok count={n}{_stale_note(apply_result)}")
                else:
                    print(
                        f"📎 Todoist inbox apply: FAIL rc={apply_result.get('returncode')} "
                        f"{_err_line(apply_result.get('stderr_tail'))}",
                        file=sys.stderr,
                    )
            if not args.skip_slack_report_apply:
                slack_apply_result = apply_slack_reports()
                if slack_apply_result.get("skipped"):
                    print(
                        f"📎 Slack report apply: skipped ({slack_apply_result.get('reason')})"
                    )
                elif slack_apply_result.get("ok"):
                    n = slack_apply_result.get("count")
                    print(f"📎 Slack report apply: ok count={n}{_stale_note(slack_apply_result)}")
                else:
                    print(
                        f"📎 Slack report apply: FAIL rc={slack_apply_result.get('returncode')} "
                        f"{_err_line(slack_apply_result.get('stderr_tail'))}",
                        file=sys.stderr,
                    )
            if not args.skip_send_gate_311_apply:
                send_gate_311_result = apply_send_gate_311()
                if send_gate_311_result.get("skipped"):
                    print(
                        f"📎 311 send_gate apply: skipped ({send_gate_311_result.get('reason')})"
                    )
                elif send_gate_311_result.get("ok"):
                    n = send_gate_311_result.get("count")
                    print(f"📎 311 send_gate apply: ok count={n}{_stale_note(send_gate_311_result)}")
                else:
                    print(
                        f"📎 311 send_gate apply: FAIL rc={send_gate_311_result.get('returncode')} "
                        f"{_err_line(send_gate_311_result.get('stderr_tail'))}",
                        file=sys.stderr,
                    )
            if not args.skip_app_dev_cards_apply:
                app_dev_cards_result = apply_app_dev_cards()
                if app_dev_cards_result.get("skipped"):
                    print(
                        f"📎 app_dev_cards apply: skipped ({app_dev_cards_result.get('reason')})"
                    )
                elif app_dev_cards_result.get("ok"):
                    n = app_dev_cards_result.get("count")
                    c = app_dev_cards_result.get("created")
                    print(f"📎 app_dev_cards apply: ok files={n} created={c}")
                else:
                    print(
                        f"📎 app_dev_cards apply: FAIL rc={app_dev_cards_result.get('returncode')} "
                        f"{_err_line(app_dev_cards_result.get('stderr_tail'))}",
                        file=sys.stderr,
                    )
            s9 = apply_s9_candidates()
            if s9.get("ok") and (s9.get("files") or s9.get("stale")):
                print(
                    f"📎 s9_candidates apply: files={s9['files']} added={s9['added']} consult={s9['consult']}{_stale_note(s9)}"
                )
            elif not s9.get("ok") and not s9.get("skipped"):
                print(
                    f"📎 s9_candidates apply: FAIL rc={s9.get('returncode')} {_err_line(s9.get('stderr_tail') or s9.get('error'))}",
                    file=sys.stderr,
                )
            state = poll()
            # S2 再生成依頼の消化・キュー補給（soft-fail）
            if not args.skip_vendor_stall:
                stall_result = run_vendor_outreach_stall()
                if stall_result.get("skipped"):
                    print(
                        f"📎 vendor_outreach_stall: skipped ({stall_result.get('reason')})"
                    )
                elif stall_result.get("ok"):
                    print("📎 vendor_outreach_stall: ok")
                else:
                    print(
                        f"📎 vendor_outreach_stall: FAIL "
                        f"rc={stall_result.get('returncode')} "
                        f"{(stall_result.get('stderr_tail') or stall_result.get('error') or '')[:120]}",
                        file=sys.stderr,
                    )
    except Exception as e:
        print(f"# inbox poll error: {e}", file=sys.stderr)
        return 1

    if args.json:
        if (
            apply_result is not None
            or slack_apply_result is not None
            or send_gate_311_result is not None
            or app_dev_cards_result is not None
            or stall_result is not None
        ):
            state = dict(state)
            if apply_result is not None:
                state["todoist_apply"] = apply_result
            if slack_apply_result is not None:
                state["slack_report_apply"] = slack_apply_result
            if send_gate_311_result is not None:
                state["send_gate_311_apply"] = send_gate_311_result
            if app_dev_cards_result is not None:
                state["app_dev_cards_apply"] = app_dev_cards_result
            if stall_result is not None:
                state["vendor_outreach_stall"] = stall_result
        print(json.dumps(state, ensure_ascii=False, indent=2))
    else:
        print_block(state)

    if args.push:
        rc = push_dashboard()
        if rc != 0:
            print("# dashboard push soft-fail", file=sys.stderr)
            return rc
    # apply 失敗でも poll 自体は成功扱い（soft-fail）
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
