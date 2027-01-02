#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""317 コメント起動 — Slack FB＋Todoist Webhook を拾い Ack／分類／任意 L2。

何をする:
  Slack #report の FB スレと Todoist Webhook の受け箱（Supabase todoist_webhook_events）を見て、
  L1（Ack・分類・報告）を行い、--phase-b のときは許可リストに当たるコメントだけ L2（Local／Cloud Agent）を起こす。
  中身は Slack Webhook・Todoist・Supabase の REST と副次スクリプトの呼び出しだけ。
  ブラウザ（Selenium など）・画面・ロック解除は使わない＝画面なしで動く
  （既定の Python が selenium_env の venv なのは、Mac の共通 venv を使い回しているだけ）。

呼び出し元（挙動は変えない）:
  - Mac 本線: launchd/comment_dispatch_runner.sh（300秒ごと・--apply。秘密の .env はランナーが読む）
  - 冗長: .github/workflows/comment-dispatch-failover.yml（--apply --failover-only。秘密は GHA Secret）

手で動かす（秘密の .env は下の「秘密」のとおり自動で読む。source してもよい）:
  python3 scripts/jarvis_comment_dispatch.py --dry-run          # 送信・書込なし（読むだけ）
  python3 scripts/jarvis_comment_dispatch.py --apply
  python3 scripts/jarvis_comment_dispatch.py --apply --phase-b
  python3 scripts/jarvis_comment_dispatch.py --apply --failover-only
  --dry-run: 副次スクリプトは呼ばず（611 配車だけは --dry-run を付けて呼ぶ）、heartbeat・Slack・状態ファイルは
  書かずに表示だけ。Supabase の未処理メモと重複防止の印は読む（鍵が無ければ読まずに空で進む）。

秘密（値はログに出さない）:
  JARVIS_SUPABASE_URL（または NEXT_PUBLIC_SUPABASE_URL）／JARVIS_SUPABASE_SERVICE_ROLE_KEY（または _SECRET_KEY）。
  Slack・Todoist の鍵は副次スクリプト側が読む。
  環境変数に無い分だけ、秘密の .env から補う（既に入っている値は上書きしない）:
    JARVIS_PRIVATE_ENV_FILE（指定時はそれだけ）→ <リポ>/.env.jarvis_private → ~/git-repos/.env.jarvis_private
  補わない: JARVIS_COMMENT_DISPATCH_ENV_FILE_DISABLE=1

設定（環境変数・どれも省略時は従来どおり）:
  JARVIS_PYTHON                       副次スクリプトを呼ぶ Python
                                      （既定 ~/selenium_env/venv/bin/python、無ければ今の Python＝GHA）
  JARVIS_COMMENT_DISPATCH_STATE       状態ファイル（既定 <リポ>/.jarvis_state/comment_dispatch.json）
  停止: JARVIS_COMMENT_DISPATCH_DISABLE=1
  冗長だけ止める: JARVIS_COMMENT_DISPATCH_FAILOVER=0
  stale 閾値分: JARVIS_COMMENT_DISPATCH_STALE_MIN（既定10）
  夜間除外（JST）: 既定 0:00〜6:00。JARVIS_COMMENT_DISPATCH_QUIET_START/END（時 0-23）
    除外をやめる: JARVIS_COMMENT_DISPATCH_QUIET_DISABLE=1
  L2: JARVIS_COMMENT_DISPATCH_PHASE_B_CMD／_PHASE_B_MAX（既定3）／_CLOUD_L2=0
  611 配車の呼び出しを止める: JARVIS_COMMENT_DISPATCH_611=0
  同一内容でも再掲: JARVIS_COMMENT_DISPATCH_SLACK_REPOST=1
  Slack に出すのは「判断待ち」のコメントと Phase B の失敗・failover だけ（受付・メモはログと Todoist に残る）。
    受付・メモも出す元の形に戻す: JARVIS_COMMENT_DISPATCH_REPORT_ALL=1

入口: todoist_webhook_events／Slack FB スレ
確認: L1 Ack 自動。L2 は許可リスト＋--phase-b。対外・金は人
履歴: .jarvis_state/comment_dispatch.json／sync_meta heartbeat／Slack
テスト: scripts/tests/test_comment_dispatch_config.py ほか test_comment_dispatch_*.py
正本: docs/AIエージェントチーム/44_コメント常駐起動_317_20261022.md
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
from jarvis_todoist_webhook_handle import (  # noqa: E402  （AI 記録コメント・自分の投稿の見分け）
    _jarvis_uids,
    is_agent_comment,
)
STATE = Path(
    os.path.expanduser(
        os.environ.get("JARVIS_COMMENT_DISPATCH_STATE")
        or str(REPO / ".jarvis_state" / "comment_dispatch.json")
    )
)
EXAMPLE = REPO / ".jarvis_state" / "comment_dispatch.example.json"
# Mac の共通 venv（ホーム基準）。GHA 冗長では無いので、いま動いている python で副次スクリプトを呼ぶ
_MAC_PY = Path.home() / "selenium_env" / "venv" / "bin" / "python"


def resolve_python() -> Path:
    """副次スクリプト用の Python: JARVIS_PYTHON → ~/selenium_env の venv → 今の Python。"""
    explicit = (os.environ.get("JARVIS_PYTHON") or "").strip()
    if explicit:
        return Path(os.path.expanduser(explicit))
    return _MAC_PY if _MAC_PY.exists() else Path(sys.executable)


PY = resolve_python()
_ENV_FILE_NAME = ".env.jarvis_private"


def _private_env_candidates() -> list[Path]:
    explicit = (os.environ.get("JARVIS_PRIVATE_ENV_FILE") or "").strip()
    if explicit:
        return [Path(os.path.expanduser(explicit))]
    return [REPO / _ENV_FILE_NAME, Path.home() / "git-repos" / _ENV_FILE_NAME]


def load_private_env() -> str:
    """環境変数に無い鍵だけを秘密の .env から補う。値は出さない。返り値は読んだ所の説明（ログ用）。

    launchd ランナー（読込済み）・GHA（ファイル無し）では何も変わらない。手で動かすときの source 忘れ対策。
    """
    if (os.environ.get("JARVIS_COMMENT_DISPATCH_ENV_FILE_DISABLE") or "").strip() in (
        "1",
        "true",
        "yes",
        "on",
    ):
        return "disabled"
    for env in _private_env_candidates():
        if not env.is_file():
            continue
        added = 0
        try:
            text = env.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return "unreadable"
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            line = line.removeprefix("export ").strip()
            k, sep, v = line.partition("=")
            k = k.strip()
            if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
                continue
            if os.environ.get(k):
                continue
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                v = v[1:-1]
            os.environ[k] = v
            added += 1
        return f"loaded({added} keys)"
    return "none"
JST = timezone(timedelta(hours=9))
LOG = "📎 317 コメント起動"
HEARTBEAT_KEY = "comment_dispatch_heartbeat_at"
META_KEY = "comment_dispatch_last"
# #report 同一内容の連投防止（Mac／GHA 共有）
SLACK_FP_META_KEY = "comment_dispatch_slack_fp"
# 就寝帯（JST）: [start, end) — 既定 0:00 以上 6:00 未満
QUIET_START_DEFAULT = 0
QUIET_END_DEFAULT = 6

# Phase B 許可リスト（コメント本文の部分一致・小文字化後）
ALLOWLIST_PATTERNS = (
    r"表確認",
    r"確認だけ",
    r"確認のみ",
    r"launchd.*resume",
    r"resume.*launchd",
    r"オーナー確認",
    r"状態教えて",
    r"内容教えて",
    r"heartbeat",
    r"docs/.*\.md",
)

PHASE_B_HOOK = (os.environ.get("JARVIS_COMMENT_DISPATCH_PHASE_B_CMD") or "").strip()


def _now() -> datetime:
    return datetime.now(JST)


def _now_iso() -> str:
    return _now().isoformat(timespec="seconds")


def _disabled() -> bool:
    return (os.environ.get("JARVIS_COMMENT_DISPATCH_DISABLE") or "").strip() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _failover_allowed() -> bool:
    return (os.environ.get("JARVIS_COMMENT_DISPATCH_FAILOVER") or "1").strip() not in (
        "0",
        "false",
        "no",
        "off",
    )


def _stale_minutes() -> int:
    try:
        return max(1, int(os.environ.get("JARVIS_COMMENT_DISPATCH_STALE_MIN") or "10"))
    except ValueError:
        return 10


def _quiet_hours_disabled() -> bool:
    return (os.environ.get("JARVIS_COMMENT_DISPATCH_QUIET_DISABLE") or "").strip() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _quiet_hour_bounds() -> tuple[int, int]:
    """Return (start, end) hours in JST; window is [start, end) with wrap support."""
    try:
        start = int(os.environ.get("JARVIS_COMMENT_DISPATCH_QUIET_START") or QUIET_START_DEFAULT)
    except ValueError:
        start = QUIET_START_DEFAULT
    try:
        end = int(os.environ.get("JARVIS_COMMENT_DISPATCH_QUIET_END") or QUIET_END_DEFAULT)
    except ValueError:
        end = QUIET_END_DEFAULT
    start = max(0, min(23, start))
    end = max(0, min(24, end))
    return start, end


def in_quiet_hours(now: datetime | None = None) -> bool:
    """True while JST local time is in the sleeping window (default 00:00–06:00)."""
    if _quiet_hours_disabled():
        return False
    dt = now or _now()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=JST)
    else:
        dt = dt.astimezone(JST)
    hour = dt.hour
    start, end = _quiet_hour_bounds()
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    # wrap past midnight e.g. 22–6
    return hour >= start or hour < end


def load_state() -> dict[str, Any]:
    if STATE.is_file():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    if EXAMPLE.is_file():
        try:
            return json.loads(EXAMPLE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "disabled": False,
        "last_run_at": None,
        "last_path": None,
        "processed_phase_b": {},
        "last_summary": None,
    }


def save_state(st: dict[str, Any]) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(
        json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _sb_creds() -> tuple[str, str] | None:
    url = (
        os.environ.get("JARVIS_SUPABASE_URL")
        or os.environ.get("NEXT_PUBLIC_SUPABASE_URL")
        or ""
    ).rstrip("/")
    key = (
        os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
        or os.environ.get("JARVIS_SUPABASE_SECRET_KEY")
        or ""
    ).strip()
    if not url or not key:
        return None
    return url, key


def _sb_req(
    method: str,
    path_qs: str,
    *,
    body: dict[str, Any] | list[Any] | None = None,
) -> Any:
    creds = _sb_creds()
    if not creds:
        raise RuntimeError("JARVIS_SUPABASE_* missing")
    url, key = creds
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates,return=representation",
    }
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/rest/v1/{path_qs}",
        data=data,
        headers=headers,
        method=method,
    )
    with urllib.request.urlopen(req, timeout=45) as r:
        raw = r.read()
        if not raw:
            return None
        return json.loads(raw.decode("utf-8"))


def push_heartbeat(*, dry_run: bool, path: str, summary: dict[str, Any]) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if dry_run:
        print(f"# dry-run heartbeat {ts} path={path}")
        return
    if not _sb_creds():
        print(f"{LOG}: heartbeat skip (no supabase)", file=sys.stderr)
        return
    try:
        _sb_req(
            "POST",
            "sync_meta?on_conflict=key",
            body=[
                {"key": HEARTBEAT_KEY, "value": ts, "updated_at": ts},
                {
                    "key": META_KEY,
                    "value": json.dumps(
                        {"at": ts, "path": path, **summary}, ensure_ascii=False
                    ),
                    "updated_at": ts,
                },
            ],
        )
        print(f"{LOG}: heartbeat ok at {ts} path={path}")
    except Exception as exc:
        print(f"{LOG}: heartbeat FAIL: {exc}", file=sys.stderr)


def read_heartbeat_age_minutes() -> float | None:
    if not _sb_creds():
        return None
    try:
        rows = _sb_req(
            "GET",
            f"sync_meta?key=eq.{urllib.parse.quote(HEARTBEAT_KEY)}&select=value,updated_at",
        )
        if not rows:
            return 1e9
        row = rows[0] if isinstance(rows, list) else rows
        raw = str(row.get("value") or row.get("updated_at") or "").strip()
        if not raw:
            return 1e9
        # tolerate Z / +00:00
        raw = raw.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            return 1e9
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).total_seconds() / 60.0
    except Exception as exc:
        print(f"{LOG}: heartbeat read FAIL: {exc}", file=sys.stderr)
        return None


def run_py(script: str, args: list[str], *, dry_run: bool, timeout: int = 180) -> int:
    cmd = [str(PY), str(SCRIPTS / script), *args]
    if dry_run:
        print("# dry-run:", " ".join(cmd))
        return 0
    try:
        r = subprocess.run(cmd, cwd=str(REPO), timeout=timeout)
        return int(r.returncode)
    except Exception as exc:
        print(f"{LOG}: {script} FAIL: {exc}", file=sys.stderr)
        return 1


def classify_todoist_comment(text: str) -> str:
    t = (text or "").strip()
    low = t.lower()
    if not t:
        return "無関係"
    if re.search(r"確認のみ|確認だけ|表確認|クローズして|完了して", t):
        return "確認のみ"
    if re.search(r"方針|どうする|判断|相談|見送り\?", t):
        return "要判断"
    if any(re.search(p, t, re.I) for p in ALLOWLIST_PATTERNS) or re.search(
        r"直して|実装|直してくれ|やって", t
    ):
        return "要実装"
    if len(t) < 4:
        return "無関係"
    if "？" in t or "?" in t or "教えて" in t or "どう" in low:
        return "要判断"
    return "要判断"


def allowlisted(text: str) -> bool:
    t = text or ""
    return any(re.search(p, t, re.I) for p in ALLOWLIST_PATTERNS)


def fetch_unprocessed_notes(limit: int = 15) -> list[dict[str, Any]]:
    if not _sb_creds():
        return []
    qs = (
        "todoist_webhook_events"
        "?select=id,delivery_id,event_name,event_data,initiator,created_at,processed_at"
        "&event_name=eq.note%3Aadded"
        "&processed_at=is.null"
        "&order=created_at.asc"
        f"&limit={limit}"
    )
    try:
        rows = _sb_req("GET", qs) or []
        return list(rows) if isinstance(rows, list) else []
    except Exception as exc:
        print(f"{LOG}: fetch notes FAIL: {exc}", file=sys.stderr)
        return []


def summarize_note(row: dict[str, Any]) -> dict[str, Any]:
    ed = row.get("event_data") or {}
    if not isinstance(ed, dict):
        ed = {}
    item = ed.get("item") if isinstance(ed.get("item"), dict) else {}
    initiator = row.get("initiator") if isinstance(row.get("initiator"), dict) else {}
    return {
        "row_id": row.get("id"),
        "task_id": str(ed.get("item_id") or item.get("id") or ""),
        "task_title": str(item.get("content") or "")[:80],
        "comment": str(ed.get("content") or "").strip(),
        "from_name": str(initiator.get("full_name") or ""),
        "posted_uid": str(ed.get("posted_uid") or initiator.get("id") or ""),
        "kind": classify_todoist_comment(str(ed.get("content") or "")),
    }


_PHASE_B_OK_PREFIXES = ("local_ok", "cloud_ok", "skip_not_allowlisted", "dry-run", "hook_rc=0")


def _phase_b_ok(result: str) -> bool:
    # main は「row_id:結果」で渡すので、行番号を外した形でも見る
    r = str(result)
    return r.startswith(_PHASE_B_OK_PREFIXES) or r.partition(":")[2].startswith(_PHASE_B_OK_PREFIXES)


def slack_targets(
    notes: list[dict[str, Any]], phase_b: list[str]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Slack に出す分だけに絞る（通知は判断・答え・対応だけ・2027-01-02）。

    残す: 種別が「判断待ち」のコメント／Phase B の失敗。
    外す: 受付・メモ・確認のみ・実装依頼・成功した Phase B と、317 自身の受領返信の戻り（Webhook が自分の返信も拾う）。
    戻す: JARVIS_COMMENT_DISPATCH_REPORT_ALL=1（絞らない）。
    """
    if (os.environ.get("JARVIS_COMMENT_DISPATCH_REPORT_ALL") or "").strip() in ("1", "true", "yes", "on"):
        return notes, phase_b
    own = _jarvis_uids()
    judge = [
        n
        for n in notes
        if _report_kind(n) == "要判断"
        and str(n.get("posted_uid") or "") not in own
        and not str(n.get("comment") or "").lstrip().startswith("【AIチーム】")
    ]
    return judge, [r for r in phase_b if not _phase_b_ok(r)]


def report_signal(
    *,
    path: str,
    fb_rc: int,
    wh_rc: int,
    notes: list[dict[str, Any]],
    phase_b: list[str],
) -> str:
    """#report の判定色（共通部品の推定は report を常に🟢にするため、呼び出し側で明示）。

    red   = 処理できなかった・止まった（Phase B 失敗／Cloud枠なし／下流スクリプト rc≠0）
    yellow= 未処理メモ・要判断が残る、または Mac停止で GHA に切替（failover）
    green = 完了だけ
    """
    if fb_rc != 0 or wh_rc != 0:
        return "red"
    if any(not _phase_b_ok(r) for r in phase_b):
        return "red"
    if notes or path == "failover":
        return "yellow"
    return "green"


def report_channel(signal: str | None) -> str:
    """緑（正常・対応済み）は AI 間の #ai-hub。赤・黄（止まった・人の確認が要る）だけ #report。"""
    return "hub" if signal == "green" else "report"


def short_report(report: str) -> str:
    """#report に残す分は4行まで（共通部品が足す「判定:」行と合わせて5行）。全文はログに残る。"""
    lines = [ln.strip() for ln in report.splitlines() if ln.strip()]
    items: list[str] = []
    for i, ln in enumerate(lines):
        m = re.match(r"\d+\. ", ln)
        if m:
            detail = lines[i + 1] if i + 1 < len(lines) else ""
            items.append(_clip(f"{ln}｜{detail}", 60))
    if not items:
        return "\n".join(lines[:4])
    out = [lines[0], *items[:2]]
    next_line = next((ln for ln in lines if ln.startswith("次:")), "")
    more = len(items) > 2 or any(ln.startswith("他") for ln in lines)
    tail = "／".join(x for x in (next_line, "続きはTodoist" if more else "") if x)
    if tail:
        out.append(tail)
    return "\n".join(out)


def post_slack_report(text: str, *, dry_run: bool, signal: str | None = None) -> int:
    channel = report_channel(signal)
    if channel == "report":
        text = short_report(text)
    post = SCRIPTS / "jarvis_slack_webhook_post.py"
    if not post.is_file():
        print(text)
        return 0
    if dry_run:
        print(f"# dry-run slack #{channel}:\n", text)
        return 0
    r = subprocess.run(
        [
            str(PY),
            str(post),
            "--channel",
            channel,
            "--username",
            "317 コメント起動",
            "--agent",
            "317",
            *(["--signal", signal] if signal else []),
            "--text",
            text,
        ],
        cwd=str(REPO),
        timeout=60,
    )
    return int(r.returncode)


def _todoist_phase_b_comment(task_id: str, body: str) -> str:
    if not task_id:
        return "no_task_id"
    try:
        sys.path.insert(0, str(SCRIPTS))
        from jarvis_todoist_webhook_handle import _todoist_comment  # type: ignore

        _todoist_comment(task_id, body)
        return "ok"
    except Exception as exc:
        return f"fail:{exc}"


def _build_phase_b_prompt(item: dict[str, Any]) -> str:
    return (
        "あなたは Jarvis（317 コメント起動）。許可リスト内の安全な処置だけ行う。\n"
        "禁止: 対外送信・振込・解約・無確認 apply・秘密再掲・815返信。\n"
        f"task_id: {item.get('task_id')}\n"
        f"title: {item.get('task_title')}\n"
        f"kind: {item.get('kind')}\n"
        f"comment: {item.get('comment')}\n"
        "完了したら Todoist に【AIチーム】コメントと、可能なら Slack #ai-hub に"
        "『やりましたよ（317）』を残す。"
    )


def _run_local_agent(prompt: str) -> str:
    sys.path.insert(0, str(SCRIPTS))
    try:
        from jarvis_night_triage import find_cursor_agent  # type: ignore
    except Exception as exc:
        return f"local_import_fail:{exc}"
    exe = find_cursor_agent()
    if not exe:
        return "local_agent_missing"
    cmd = [
        exe,
        "-p",
        "--trust",
        "--force",
        "--workspace",
        str(REPO),
        "--output-format",
        "text",
        prompt,
    ]
    try:
        r = subprocess.run(
            cmd, cwd=str(REPO), capture_output=True, text=True, timeout=900
        )
        if r.returncode != 0:
            return f"local_rc={r.returncode}:{(r.stderr or r.stdout or '')[:200]}"
        return "local_ok"
    except Exception as exc:
        return f"local_fail:{exc}"


def _run_cloud_agent(prompt: str) -> str:
    """枠あり時のみ。limit なら consult 向け印を返す。"""
    if (os.environ.get("JARVIS_COMMENT_DISPATCH_CLOUD_L2") or "1").strip() in (
        "0",
        "false",
        "no",
        "off",
    ):
        return "cloud_l2_disabled"
    sys.path.insert(0, str(SCRIPTS))
    try:
        from jarvis_cloud_agent_launch import launch_cloud_agent  # type: ignore
    except Exception as exc:
        return f"cloud_import_fail:{exc}"
    res = launch_cloud_agent(
        prompt=prompt,
        name="jarvis-317-comment-dispatch",
        auto_create_pr=False,
    )
    if res.get("ok"):
        return f"cloud_ok:{res.get('url') or res.get('agent_id') or 'started'}"
    if res.get("limit"):
        return "cloud_limit"
    return f"cloud_fail:{res.get('error')}"


def post_slack_consult(text: str, *, dry_run: bool) -> int:
    post = SCRIPTS / "jarvis_slack_webhook_post.py"
    if not post.is_file():
        print(text)
        return 0
    if dry_run:
        print("# dry-run slack consult:\n", text)
        return 0
    r = subprocess.run(
        [
            str(PY),
            str(post),
            "--channel",
            "consult",
            "--username",
            "317 コメント起動",
            "--agent",
            "317",
            "--text",
            text,
        ],
        cwd=str(REPO),
        timeout=60,
    )
    return int(r.returncode)


def _done_text(label: str, item: dict[str, Any]) -> str:
    """対応完了の短報（41_: 先頭1行で分かる・項目は2行以内）。"""
    title = _clip(str(item.get("task_title") or item.get("task_id") or ""), 22)
    comment = _clip(str(item.get("comment") or ""), 36)
    return "\n".join(
        [f"【報告】317 {label}", "", f"・{title}", f"　{comment}"]
    )


def run_phase_b_hook(item: dict[str, Any], *, dry_run: bool, path: str) -> str:
    """許可リスト命中時。Mac=Local Agent 本線／failover=Cloud L2。"""
    comment = item.get("comment") or ""
    if not allowlisted(comment):
        return "skip_not_allowlisted"
    key = f"{item.get('task_id')}:{item.get('row_id')}"
    if dry_run:
        return f"dry-run phase-b {key} path={path}"
    if PHASE_B_HOOK:
        env = os.environ.copy()
        env["JARVIS_COMMENT_DISPATCH_ITEM"] = json.dumps(item, ensure_ascii=False)
        try:
            r = subprocess.run(
                PHASE_B_HOOK,
                shell=True,
                cwd=str(REPO),
                env=env,
                timeout=600,
            )
            return f"hook_rc={r.returncode}"
        except Exception as exc:
            return f"hook_fail:{exc}"

    prompt = _build_phase_b_prompt(item)
    tid = str(item.get("task_id") or "")

    if path == "mac":
        local_res = _run_local_agent(prompt)
        if local_res == "local_ok":
            _todoist_phase_b_comment(
                tid,
                "【AIチーム】対応したよ\n"
                "サマリ: 317 Phase B（Local Agent）処置しました。"
                f" kind={item.get('kind')}\nアウトプット:\n- 317 Local Agent",
            )
            post_slack_report(
                _done_text("対応したよ（Local）", item),
                dry_run=False,
                signal="green",
            )
            return local_res
        # Local 不可 → コメントキュー＋相談
        _todoist_phase_b_comment(
            tid,
            "【Jarvis】\nサマリ: 317 Phase B 許可リスト該当。Local Agent 未実行"
            f"（{local_res}）。次セッション／人確認。\nアウトプット:\n- 317 dispatch",
        )
        return f"queued_after_local:{local_res}"

    # failover path → Cloud L2
    cloud_res = _run_cloud_agent(prompt)
    if cloud_res.startswith("cloud_ok"):
        _todoist_phase_b_comment(
            tid,
            "【AIチーム】対応したよ\n"
            "サマリ: 317 Phase B（Cloud Agent・failover）起動しました。"
            f" {cloud_res}\nアウトプット:\n- 317 Cloud Agent",
        )
        post_slack_report(
            _done_text("対応したよ（Cloud・冗長）", item),
            dry_run=False,
            signal="green",
        )
        return cloud_res
    if cloud_res == "cloud_limit":
        post_slack_consult(
            "【相談】317 コメント起動｜Mac復帰待ち／Cloud枠なし\n"
            f"- task: {item.get('task_title') or tid}\n"
            f"- comment: {(comment or '')[:80]}\n"
            "次: 大佐に依頼\n担当メモ: 枠回復または Mac 復帰後に --phase-b",
            dry_run=False,
        )
        _todoist_phase_b_comment(
            tid,
            "【Jarvis】\nサマリ: 317 Phase B — Cloud 枠なし。キュー残留（failover）。\n"
            "アウトプット:\n- 317 queue",
        )
        return cloud_res
    _todoist_phase_b_comment(
        tid,
        f"【Jarvis】\nサマリ: 317 Phase B Cloud 未起動（{cloud_res}）。\n"
        "アウトプット:\n- 317 queue",
    )
    return cloud_res


def _clip(text: str, n: int) -> str:
    """1行に収める。文の途中で切ったら「…」を付ける（41_: 意味の切れ目優先）。"""
    t = " ".join((text or "").split())
    if len(t) <= n:
        return t
    cut = t[:n]
    for sep in ("。", "、", "／", " "):
        i = cut.rfind(sep)
        if i >= n // 2:
            cut = cut[:i]
            break
    return cut.rstrip("、。／ ") + "…"


_KIND_JA_REPORT = {
    "要判断": "判断待ち",
    "要実装": "実装依頼",
    "確認のみ": "確認のみ",
    "無関係": "メモ",
}


_CLOSURE_RE = re.compile(r"了承|クローズ|完了|対応済|確認済|見たよ|問題ありません")


# 問いの形: ？／丁寧な問いかけ／どちら／選択肢（A/B・案1と案2・①②・1) 2)）
_QUESTION_RE = re.compile(
    r"[？?]|(?:ます|ません|です)か(?!ら)|でしょうか|どちら"
    r"|(?<![A-Za-z])[AＡ]\s*(?:[/／・]|か|or)\s*[BＢ](?![A-Za-z])"
    r"|(?<![A-Za-z])[AＡ]\s*[:：)）].*(?<![A-Za-z])[BＢ]\s*[:：)）]"
    r"|案\s*[1１AＡ].*案\s*[2２BＢ]"
    r"|①.*②"
    r"|(?<![\d.])[1１]\s*[)）.．:：](?!\d).*(?<![\d.])[2２]\s*[)）.．:：](?!\d)",
    re.S,
)
_URL_RE = re.compile(r"https?://[!-~]+")


def _is_question(text: str) -> bool:
    # URL の ?key= は問いに数えない
    return bool(_QUESTION_RE.search(_URL_RE.sub(" ", text or "")))


def _report_kind(n: dict[str, Any]) -> str:
    """報告用の種別。締めの語だけのコメントはメモ扱い。

    締めの語があっても問いの形なら判断待ちに残す（判断の取りこぼしを防ぐ方を優先）。
    317 自身の受領返信（引用に問いが入る）は問いと見なさない。
    """
    kind = str(n.get("kind") or "")
    comment = str(n.get("comment") or "")
    if not _CLOSURE_RE.search(comment):
        return kind
    if not comment.lstrip().startswith("【AIチーム】") and _is_question(comment):
        return "要判断"
    return "無関係" if kind in ("要判断", "確認のみ") else kind


_HEADER_RE = re.compile(r"^(?:【[^】]*】\s*)+")
_LABEL_RE = re.compile(r"^(?:判定|サマリ|要約|結論|提案|質問|確認)\s*[:：]\s*")


def _decision_line(comment: str, n: int = 36) -> str:
    """コメントから「決めること」1行を取る。見出し【…】・定型語は剥がし、問い・選択肢の文を優先。"""
    t = " ".join((comment or "").split())
    t = _HEADER_RE.sub("", t)
    t = _LABEL_RE.sub("", t)
    sentences = [x for x in re.split(r"(?<=[。？?！!])", t) if x.strip()]
    for sent in sentences:
        if _is_question(sent) or re.search(r"どうする|か\s*$|[ABＡＢ①②]\s*[:：)）]", sent.strip()):
            return _clip(_LABEL_RE.sub("", sent.strip()), n)
    return _clip(t, n)


def _group_notes(
    notes: list[dict[str, Any]], kinds: dict[int, str]
) -> list[tuple[dict[str, Any], int, str]]:
    """決めること1行が同じ件（同種別）を1項目に畳む。(代表note, 件数, 決めること1行)。"""
    order: list[tuple[str, str]] = []
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for n in notes:
        key = (kinds[id(n)], _decision_line(str(n.get("comment") or "")))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(n)
    return [(groups[k][0], len(groups[k]), k[1]) for k in order]


def build_report(
    *,
    path: str,
    fb_rc: int,
    wh_rc: int,
    notes: list[dict[str, Any]],
    phase_b: list[str],
) -> str:
    """報告の全文（iPhone 向け・41_ 準拠。#report に出すときは short_report で縮める）。rc や path は本文に出さない（ログのみ）。

    先頭1行で内容が分かる → 項目ごとに2行以内＋空行 → 最後に次の一手。
    """
    if not notes and not phase_b and path != "failover":
        return ""
    head = f"【報告】317 コメント起動｜未処理 {len(notes)}件"
    if path == "failover":
        head += "（Mac停止中・GHA）"
    lines: list[str] = [head]

    if notes:
        kinds = {id(n): _report_kind(n) for n in notes}
        must = [n for n in notes if kinds[id(n)] in ("要判断", "確認のみ")]
        if must:
            lines += ["", f"📌要ボス {len(must)}件（判断待ち）"]
        for i, (n, count, rest) in enumerate(_group_notes(notes, kinds)[:5], 1):
            title = _clip(str(n.get("task_title") or n.get("task_id") or ""), 22)
            kind = _KIND_JA_REPORT.get(kinds[id(n)], "メモ")
            if count > 1:
                lines += [
                    "",
                    f"{i}. {title} ほか{count - 1}件",
                    f"　{kind}｜同じ内容の判断 {count}件 → 項目でまとめて",
                ]
            else:
                lines += ["", f"{i}. {title}", f"　{kind}｜{rest}"]
        groups_n = len(_group_notes(notes, kinds))
        if groups_n > 5:
            lines += ["", f"他{groups_n - 5}項目はTodoistで確認"]
        if must:
            lines += ["", "次: 判断待ちは大佐に一声（当面は人が橋）"]

    if phase_b:
        lines += ["", "対応済み（自動）"]
        for item in phase_b[:3]:
            lines.append(f"・{_clip(item, 34)}")
    return "\n".join(lines)


def slack_report_fingerprint(
    *,
    path: str,
    notes: list[dict[str, Any]],
    phase_b: list[str],
) -> str:
    """同一バックログの連投を止める鍵（rc は含めない）。"""
    note_keys = sorted(
        f"{n.get('row_id')}:{n.get('kind')}" for n in notes if n.get("row_id") is not None
    )
    pb = sorted(str(x) for x in phase_b)
    return "|".join([str(path), *note_keys, *pb])


def _load_slack_fp_meta() -> dict[str, Any]:
    if not _sb_creds():
        return {}
    try:
        rows = _sb_req(
            "GET",
            f"sync_meta?key=eq.{urllib.parse.quote(SLACK_FP_META_KEY)}&select=value",
        )
    except Exception as exc:
        print(f"{LOG}: slack_fp load skip: {exc}", file=sys.stderr)
        return {}
    if not rows:
        return {}
    row = rows[0] if isinstance(rows, list) else rows
    raw = row.get("value") if isinstance(row, dict) else None
    if isinstance(raw, str) and raw.strip():
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    elif isinstance(raw, dict):
        obj = raw
    else:
        return {}
    return obj if isinstance(obj, dict) else {}


def _save_slack_fp_meta(state: dict[str, Any], *, dry_run: bool) -> None:
    if dry_run:
        print(f"# dry-run slack_fp save {state.get('fingerprint')}")
        return
    if not _sb_creds():
        return
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        _sb_req(
            "POST",
            "sync_meta?on_conflict=key",
            body=[
                {
                    "key": SLACK_FP_META_KEY,
                    "value": json.dumps(state, ensure_ascii=False),
                    "updated_at": ts,
                }
            ],
        )
    except Exception as exc:
        print(f"{LOG}: slack_fp save FAIL: {exc}", file=sys.stderr)


def should_post_slack_report(
    *,
    path: str,
    notes: list[dict[str, Any]],
    phase_b: list[str],
    last_fp: str | None,
    force: bool = False,
) -> tuple[bool, str, str]:
    """Return (should_post, fingerprint, reason).

    未処理メモ／Phase B／failover のときだけ候補。同一 fingerprint は再掲しない。
    """
    interesting = bool(notes) or bool(phase_b) or path == "failover"
    fp = slack_report_fingerprint(path=path, notes=notes, phase_b=phase_b)
    if not interesting:
        return False, fp, "noop"
    if force or (os.environ.get("JARVIS_COMMENT_DISPATCH_SLACK_REPOST") or "").strip() in (
        "1",
        "true",
        "yes",
        "on",
    ):
        return True, fp, "force"
    if last_fp and fp == last_fp:
        return False, fp, "dedupe_same_fingerprint"
    return True, fp, "new_or_changed"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true", help="副次スクリプトを実行し heartbeat")
    ap.add_argument("--phase-b", action="store_true", help="許可リスト L2 フック")
    ap.add_argument(
        "--failover-only",
        action="store_true",
        help="Mac heartbeat が stale のときだけ L1（GHA 用）",
    )
    ap.add_argument("--no-slack", action="store_true")
    ap.add_argument("--force", action="store_true", help="stale 判定を無視して failover 実行")
    args = ap.parse_args()

    env_state = load_private_env()
    if env_state not in ("none", "disabled"):
        print(f"{LOG}: private env {env_state}（値は出さない）")
    # .env で補った JARVIS_PYTHON／L2 フックも効かせる（既に環境変数にあれば import 時と同じ値）
    global PY, PHASE_B_HOOK
    PY = resolve_python()
    PHASE_B_HOOK = (os.environ.get("JARVIS_COMMENT_DISPATCH_PHASE_B_CMD") or "").strip()

    if _disabled():
        print(f"{LOG}: disabled")
        return 0

    st = load_state()
    if st.get("disabled"):
        print(f"{LOG}: state disabled")
        return 0

    if in_quiet_hours():
        start, end = _quiet_hour_bounds()
        print(
            f"{LOG}: quiet hours JST {start:02d}:00–{end:02d}:00 — skip "
            f"(now {_now().strftime('%H:%M')})"
        )
        # Mac が生きている印だけ残し、夜間の GHA stale 発火を防ぐ
        if args.apply and not args.failover_only:
            push_heartbeat(
                dry_run=False,
                path="mac_quiet",
                summary={"quiet": True, "skip": True},
            )
        return 0

    path = "mac"
    if args.failover_only:
        if not _failover_allowed() and not args.force:
            print(f"{LOG}: failover disabled")
            return 0
        age = read_heartbeat_age_minutes()
        stale_m = _stale_minutes()
        if age is None:
            print(f"{LOG}: failover skip (no heartbeat read)")
            return 0
        if age < stale_m and not args.force:
            print(f"{LOG}: mac alive age_min={age:.1f} < {stale_m} → noop")
            return 0
        path = "failover"
        print(f"{LOG}: failover L1 (age_min={age:.1f})")

    do_run = args.apply or args.dry_run
    if not do_run:
        ap.print_help()
        return 2

    # L1: existing tools
    fb_args = ["--apply"] if args.apply else ["--dry-run"]
    wh_args = ["--reply"] if args.apply else []
    # dry-run for webhook_handle: just list via our fetch; still call without --reply
    fb_rc = run_py("jarvis_slack_report_fb_poll.py", fb_args, dry_run=args.dry_run)
    if args.apply and path == "mac":
        # 58_ 段階3: 日1回の補完照合（Webhook の取りこぼしを行として足す → 下の webhook_handle が処理）。
        # 前回から20時間未満なら何もしない。失敗は照合側が #ops に1通出すので、ここでは報告に数えない
        run_py(
            "jarvis_todoist_event_reconcile.py",
            ["--apply", "--if-due"],
            dry_run=False,
            timeout=120,
        )
    if args.dry_run:
        wh_rc = 0
        print("# dry-run: skip webhook_handle --reply")
    else:
        wh_rc = run_py(
            "jarvis_todoist_webhook_handle.py",
            wh_args or ["--limit", "10"],
            dry_run=False,
            timeout=180,
        )

    notes_raw = fetch_unprocessed_notes(limit=15)
    # AI 社員の記録コメント（【318】など）は人の依頼ではない。報告・Phase B の起動に数えない（webhook_handle が処理済みにする）
    notes = [n for n in (summarize_note(r) for r in notes_raw) if not is_agent_comment(str(n.get("comment") or ""))]
    # Also re-classify already-fetched for report even if handle marked some
    phase_b_results: list[str] = []
    if args.phase_b:
        # AI 使用量ガード: 起動済み row は再起動しない（5分 poll で同じコメントに
        # Cloud Agent を毎回立てない）＋1 回の実行で起動する件数に上限を置く。
        done_pb = st.get("processed_phase_b") or {}
        max_pb = int(os.environ.get("JARVIS_COMMENT_DISPATCH_PHASE_B_MAX") or "3")
        for n in notes:
            if len(phase_b_results) >= max_pb:
                print(f"# phase_b: 上限 {max_pb} 件に達したため残りは次回")
                break
            if str(n.get("row_id")) in done_pb:
                continue
            if n.get("kind") == "要実装" or allowlisted(str(n.get("comment") or "")):
                res = run_phase_b_hook(n, dry_run=args.dry_run, path=path)
                phase_b_results.append(f"{n.get('row_id')}:{res}")
                pb = dict(st.get("processed_phase_b") or {})
                pb[str(n.get("row_id"))] = {"at": _now_iso(), "res": res, "path": path}
                st["processed_phase_b"] = pb

    # 611 配車案の ✅ 起動（#consult の了承を拾う）。本当に起動するのは
    # JARVIS_DISPATCH_LAUNCH_ENABLE=1 のときだけ。失敗は記録・ログに残し、317 の後続は続ける。
    dispatch_rc = 0
    if (os.environ.get("JARVIS_COMMENT_DISPATCH_611") or "1").strip() not in ("0", "false", "no", "off"):
        dispatch_rc = run_py("jarvis_dispatch_launch.py", ["--apply"] if args.apply else ["--dry-run"],
                             dry_run=False, timeout=300)

    summary = {
        "fb_rc": fb_rc,
        "wh_rc": wh_rc,
        "dispatch_rc": dispatch_rc,
        "notes": len(notes),
        "phase_b": len(phase_b_results),
        "kinds": {n.get("kind"): 0 for n in notes},
    }
    for n in notes:
        k = str(n.get("kind") or "")
        summary["kinds"][k] = int(summary["kinds"].get(k) or 0) + 1

    # heartbeat: mac path always; failover also updates so we know failover ran
    if args.apply or args.dry_run:
        push_heartbeat(dry_run=args.dry_run, path=path, summary=summary)

    report = build_report(
        path=path,
        fb_rc=fb_rc,
        wh_rc=wh_rc,
        notes=notes,
        phase_b=phase_b_results,
    )
    print(report)

    # Slack: 内容が変わったときだけ（同一未処理バックログの 5 分連投を止める）
    fp_meta = _load_slack_fp_meta()
    last_fp = str(
        st.get("last_slack_fingerprint") or fp_meta.get("fingerprint") or ""
    ).strip() or None
    # Slack に出すのは判断が要る分だけ。全件は上の print（ログ）と Todoist の受領コメントに残る
    slack_notes, slack_phase_b = slack_targets(notes, phase_b_results)
    if len(slack_notes) != len(notes) or len(slack_phase_b) != len(phase_b_results):
        print(
            f"{LOG}: slack 対象外（受付・メモ等） notes={len(notes) - len(slack_notes)} "
            f"phase_b={len(phase_b_results) - len(slack_phase_b)}"
        )
    do_post, fp, post_reason = should_post_slack_report(
        path=path,
        notes=slack_notes,
        phase_b=slack_phase_b,
        last_fp=last_fp,
        force=bool(args.force),
    )
    if args.no_slack:
        print(f"{LOG}: slack skip (--no-slack) fp_reason={post_reason}")
    elif do_post:
        post_slack_report(
            build_report(
                path=path, fb_rc=fb_rc, wh_rc=wh_rc, notes=slack_notes, phase_b=slack_phase_b
            ),
            dry_run=args.dry_run,
            signal=report_signal(
                path=path, fb_rc=fb_rc, wh_rc=wh_rc, notes=slack_notes, phase_b=slack_phase_b
            ),
        )
        st["last_slack_fingerprint"] = fp
        st["last_slack_at"] = _now_iso()
        _save_slack_fp_meta(
            {
                "fingerprint": fp,
                "at": datetime.now(timezone.utc).isoformat(),
                "path": path,
                "notes": len(slack_notes),
            },
            dry_run=args.dry_run,
        )
        print(f"{LOG}: slack posted reason={post_reason}")
    else:
        print(f"{LOG}: slack skip ({post_reason})")

    st["last_run_at"] = _now_iso()
    st["last_path"] = path
    st["last_summary"] = summary
    if args.apply and not args.dry_run:
        save_state(st)
    elif args.dry_run:
        print("# dry-run: state not saved")

    # 副次の非0は summary に残す。heartbeat まで到達したら launchd は成功扱い（soft-fail）
    if fb_rc != 0 or wh_rc != 0:
        print(
            f"{LOG}: soft-fail fb_rc={fb_rc} wh_rc={wh_rc} (heartbeat/state は更新済)",
            file=sys.stderr,
        )
    if dispatch_rc != 0:
        print(
            f"{LOG}: soft-fail dispatch_rc={dispatch_rc} (後続処理・heartbeat/state は完了)",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
