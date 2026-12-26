#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""116 メール要対応 →「ディオに依頼」の Mac 側（2026-12-23 松野さん依頼・アイテム593）。

空室対策のメール（管理会社・客付け会社とのやり取り）を、Slack のカードのボタンから
Orca のボット（空室対策の専門）へ渡し、返信案を作ってもらう。案は同じスレッドに出し、
松野さんが［送る］を押した1通だけ送る。

流れ:
  1. カードの［🎨 ディオに依頼］→ ダッシュボードが triage_items.payload.dio を queued にする
     （apps/jarvis-dashboard/lib/maDioSlack.ts。ダッシュボードから Orca は呼べないので、ここが橋）
  2. worker: queued／revise_queued を拾い、`orca orchestration send --to bot:… --type handoff` で渡す（handed）
  3. ボットが案を書き、propose で Gmail の下書き＋同じ Slack スレッドに案と［送る／直す／見送る］を出す（proposed）
  4. ［送る］→ 確認ダイアログの「送信する」= 1通ごとの了承。送るのはダッシュボード（116 の返信と同じ経路）
     ［直す］→ 直しの一言を付けて 2 へ戻る。［見送る］→ 案を閉じる（元のカードはそのまま）

安全:
  - このスクリプトは送信しない。下書きを作る・Slack に出す・ボットへ渡すだけ
  - 松野さんが押していないメール（payload.dio が無い）には propose できない
  - --dry-run は Gmail・Slack・DB・Orca に書かない（読むだけ）
  - 件名・本文・相手の名前はログに出さない（id と状態だけ）

設定: config/mail_action_dio.yaml（渡す先のボット・見分ける言葉・上限。ここ1か所）
停止: JARVIS_MAIL_ACTION_DIO=0（または yaml の enabled: false）
launchd: launchd/install_mail_action_dio_launchd.sh（5 分ごとに worker --once。動くのは yaml の worker.active_hours＝8〜21時だけ）

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  PY=~/selenium_env/venv/bin/python
  $PY scripts/jarvis_mail_action_dio.py worker --once --dry-run --force  # 拾う候補と渡す文を見るだけ（時間外でも）
  $PY scripts/jarvis_mail_action_dio.py show --triage-id <id>            # ボットが元メールを読む
  $PY scripts/jarvis_mail_action_dio.py propose --triage-id <id> --body-file 案.txt --note '考え方を一言'
  $PY scripts/jarvis_mail_action_dio.py decline --triage-id <id> --reason '作れない理由'
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from email.utils import getaddresses
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

REPO = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO / "config" / "mail_action_dio.yaml"
HEARTBEAT_KEY = "mail_action_dio_worker_at"
ACTION_ID = "mail_action_dio"
ACTION_IDS = {
    "diosend": "mail_action_dio_send",
    "diorevise": "mail_action_dio_revise",
    "dioskip": "mail_action_dio_skip",
}
SENDABLE_ACCOUNTS = ("estate", "m19m")
ORCA_FALLBACKS = [
    "/Applications/Orca.app/Contents/Resources/bin/orca",
    "/opt/homebrew/bin/orca",
    "/usr/local/bin/orca",
    str(Path.home() / ".local" / "bin" / "orca"),
]
TRIAGE_COLS = (
    "id,status,subject,original_body,from_email,partner,account,lane,kind,channel,"
    "gmail_message_id,gmail_thread_id,received_at,payload"
)

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "bot": {"name": "", "nickname": "ディオ"},
    "topic": {"keywords": [], "exclude_keywords": [], "exclude_subject_keywords": [], "require_sender": True,
              "body_chars": 2000},
    "handoff": {"body_chars": 6000, "stale_hours": 6, "send_timeout_sec": 60,
                "sender_handle": "jarvis-116-mail-action-dio"},
    "worker": {"active_hours": [8, 21]},
    "proposal": {"slack_chars": 2600, "default_account": "estate", "thread_channel": ""},
}


# ---------- 設定 ----------

def load_config(path: Path | None = None) -> dict[str, Any]:
    """yaml を読む。読めない時は enabled=False（ボタンを出さない・係も動かない）。"""
    p = path or CONFIG_PATH
    out = json.loads(json.dumps(DEFAULTS))
    try:
        import yaml

        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001 — 設定が読めない時は止める側に倒す
        out["enabled"] = False
        return out
    for k, v in raw.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def enabled(cfg: dict[str, Any]) -> bool:
    if (os.environ.get("JARVIS_MAIL_ACTION_DIO") or "").strip() == "0":
        return False
    return bool(cfg.get("enabled")) and bool(str((cfg.get("bot") or {}).get("name") or "").strip())


JST = ZoneInfo("Asia/Tokyo")


def in_active_hours(cfg: dict[str, Any], now: datetime | None = None) -> bool:
    """係が動く時間か（JST。[8, 21] なら 8:00〜20:59）。設定が変な時は動かさない。"""
    hours = (cfg.get("worker") or {}).get("active_hours")
    try:
        start, end = int(hours[0]), int(hours[1])
    except (TypeError, ValueError, IndexError):
        return False
    h = (now or datetime.now(JST)).astimezone(JST).hour
    return start <= h < end


def nickname(cfg: dict[str, Any]) -> str:
    return str((cfg.get("bot") or {}).get("nickname") or "ディオ")


# ---------- カードのボタン（jarvis_mail_action_slack_post.py から呼ぶ） ----------

def is_vacancy_topic(row: dict[str, Any], cfg: dict[str, Any]) -> bool:
    """空室対策の話らしいか。件名か本文の先頭に言葉が1つあれば True（迷う物は出す。押すかは本人）。"""
    if str(row.get("kind") or "").lower() != "mail":
        return False
    # 業者返信（re-vendor-*）は 516 の持ち物。116 のボタンの受け口も受けないので出さない
    if str(row.get("id") or "").lower().startswith("re-vendor-") or as_payload(row.get("payload")).get("re_vendor_reply"):
        return False
    t = cfg.get("topic") or {}
    if t.get("require_sender", True) and "@" not in str(row.get("from_email") or ""):
        return False
    subject = str(row.get("subject") or "")
    if any(str(w) and str(w) in subject for w in t.get("exclude_subject_keywords") or []):
        return False
    n = int(t.get("body_chars") or 2000)
    text = f"{row.get('subject') or ''}\n{str(row.get('original_body') or '')[:n]}"
    if any(str(w) and str(w) in text for w in t.get("exclude_keywords") or []):
        return False
    return any(str(w) and str(w) in text for w in t.get("keywords") or [])


def card_button(tid: str, cfg: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "button",
        "text": {"type": "plain_text", "text": f"🎨 {nickname(cfg)}に依頼", "emoji": True},
        "action_id": ACTION_ID,
        "value": f"ma:dio:{tid}",
    }


def card_buttons_for(row: dict[str, Any], *, cfg: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """カードに足すボタン（0 か 1 個）。もう依頼中・案が出ている物には出さない。"""
    cfg = cfg if cfg is not None else load_config()
    if not enabled(cfg) or not is_vacancy_topic(row, cfg):
        return []
    d = dio_state(row)
    if d and d.get("status") in ("queued", "handed", "proposed", "revise_queued", "sent"):
        return []
    return [card_button(str(row.get("id") or ""), cfg)]


# ---------- 状態（triage_items.payload.dio） ----------

def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return now_utc().isoformat(timespec="seconds")


def parse_ts(s: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def as_payload(raw: Any) -> dict[str, Any]:
    return dict(raw) if isinstance(raw, dict) else {}


def dio_state(row: dict[str, Any]) -> dict[str, Any] | None:
    d = as_payload(row.get("payload")).get("dio")
    return dict(d) if isinstance(d, dict) and d.get("status") else None


def client() -> Any:
    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    return create_client(url, key)


def fetch_row(sb: Any, tid: str) -> dict[str, Any] | None:
    r = sb.table("triage_items").select(TRIAGE_COLS).eq("id", tid).limit(1).execute()
    rows = r.data or []
    return rows[0] if rows else None


def fetch_by_status(sb: Any, statuses: list[str], limit: int = 10) -> list[dict[str, Any]]:
    r = (
        sb.table("triage_items")
        .select(TRIAGE_COLS)
        .in_("payload->dio->>status", statuses)
        .limit(limit)
        .execute()
    )
    return list(r.data or [])


def patch_dio(sb: Any, tid: str, patch: dict[str, Any]) -> dict[str, Any]:
    """payload.dio だけを書き換える（直前に読み直して、ほかのキーを巻き戻さない）。"""
    r = sb.table("triage_items").select("payload").eq("id", tid).limit(1).execute()
    rows = r.data or []
    if not rows:
        raise SystemExit(f"triage_items に id={tid} がありません")
    payload = as_payload(rows[0].get("payload"))
    cur = payload.get("dio") if isinstance(payload.get("dio"), dict) else {}
    payload["dio"] = {**cur, **patch}
    sb.table("triage_items").update({"payload": payload}).eq("id", tid).execute()
    return payload["dio"]


# ---------- Slack ----------

def slack_api(method: str, body: dict[str, Any]) -> dict[str, Any]:
    token = (os.environ.get("SLACK_BOT_TOKEN") or "").strip()
    if not token:
        return {"ok": False, "error": "SLACK_BOT_TOKEN 未設定"}
    req = urllib.request.Request(
        f"https://slack.com/api/{method}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


def post_thread(d: dict[str, Any], text: str, blocks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "channel": d.get("channel"),
        "thread_ts": d.get("thread_ts") or d.get("card_ts"),
        "text": text,
        "unfurl_links": False,
    }
    if blocks:
        body["blocks"] = blocks
    try:
        import jarvis_slack_captain as captain

        body.update(captain.face_fields("116", (os.environ.get("SLACK_BOT_TOKEN") or "").strip()))
    except Exception:  # noqa: BLE001 — 顔が付かなくても投稿はする
        pass
    return slack_api("chat.postMessage", body)


def _fence(body: str, n: int) -> str:
    t = (body or "").strip().replace("```", "'''")
    return "```" + (t[: n - 1] + "…" if len(t) > n else t) + "```"


def proposal_blocks(
    *,
    tid: str,
    who: str,
    round_no: int,
    proposal: dict[str, Any],
    cfg: dict[str, Any],
    done: str = "",
) -> list[dict[str, Any]]:
    """案のメッセージ（apps/jarvis-dashboard/lib/maDioRequest.ts の dioProposalBlocks と同じ形）。"""
    nick = nickname(cfg)
    n = int((cfg.get("proposal") or {}).get("slack_chars") or 2600)
    body = str(proposal.get("body") or "")
    head = (
        f"🎨 *{nick}の返信案*（{who[:40]}・第{round_no or 1}案）\n"
        f"*宛先:* `{proposal.get('to')}` · *差出人:* `{proposal.get('from')}`\n"
        f"*件名:* {str(proposal.get('subject') or '')[:120]}"
    )
    blocks: list[dict[str, Any]] = [
        {"type": "section", "text": {"type": "mrkdwn", "text": head[:2900]}},
        {"type": "section", "text": {"type": "mrkdwn", "text": _fence(body, n)}},
    ]
    note = str(proposal.get("note") or "").strip()
    if note:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": f"💬 {nick}のメモ: {note[:600]}"}]})
    if done:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": done[:2900]}})
        return blocks
    preview = body.strip()
    preview = preview[:200] + "…" if len(preview) > 200 else preview
    elements: list[dict[str, Any]] = [
        {
            "type": "button",
            "text": {"type": "plain_text", "text": "送る", "emoji": True},
            "style": "primary",
            "action_id": ACTION_IDS["diosend"],
            "value": f"ma:diosend:{tid}",
            "confirm": {
                "title": {"type": "plain_text", "text": "この案を送信"},
                "text": {
                    "type": "plain_text",
                    "text": f"{proposal.get('to')} に、この文面をそのまま送ります。\n\n{preview}"[:300],
                },
                "confirm": {"type": "plain_text", "text": "送信する"},
                "deny": {"type": "plain_text", "text": "やめる"},
            },
        },
        {
            "type": "button",
            "text": {"type": "plain_text", "text": "直す", "emoji": True},
            "action_id": ACTION_IDS["diorevise"],
            "value": f"ma:diorevise:{tid}",
        },
        {
            "type": "button",
            "text": {"type": "plain_text", "text": "見送る", "emoji": True},
            "style": "danger",
            "action_id": ACTION_IDS["dioskip"],
            "value": f"ma:dioskip:{tid}",
        },
    ]
    if proposal.get("draft_open"):
        elements.append(
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "Gmailで開く", "emoji": True},
                "url": proposal["draft_open"],
                "action_id": "mail_action_open_app",
            }
        )
    blocks.append({"type": "actions", "block_id": f"ma_dio_actions_{tid[:24]}", "elements": elements})
    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": "送るのは［送る］→「送信する」を押したこの1通だけ。同じ文が Gmail の下書きにもあります（Gmail で直した分はここからは送りません）",
                }
            ],
        }
    )
    return blocks


# ---------- Orca のボットへ渡す ----------

def find_orca() -> str | None:
    env = os.environ.get("ORCA_CLI_COMMAND")
    if env and os.access(env, os.X_OK):
        return env
    w = shutil.which("orca")
    if w:
        return w
    for c in ORCA_FALLBACKS:
        if os.access(c, os.X_OK):
            return c
    return None


def _cut(text: str, n: int) -> str:
    t = (text or "").strip()
    return t if len(t) <= n else t[:n] + f"\n…（ここで切りました。全文は show で読む。全{len(t)}字）"


def handoff_message(row: dict[str, Any], d: dict[str, Any], cfg: dict[str, Any]) -> tuple[str, str]:
    """ボットへ渡す件名と本文。本文は Mac の中（Orca）だけに渡る。"""
    tid = str(row.get("id") or "")
    revise = d.get("status") == "revise_queued"
    prev = d.get("proposal") if isinstance(d.get("proposal"), dict) else {}
    n = int((cfg.get("handoff") or {}).get("body_chars") or 6000)
    subject = f"【116→{nickname(cfg)}】空室対策メールの返信案{'（直し）' if revise else ''} {tid}"
    lines = [
        "116 メール要対応のカードで、松野さんが「ディオに依頼」を押しました。"
        + ("前の案への直しです。直して出し直してください。" if revise else "このメールへの返信案を作ってください。"),
        "",
        f"- triage_id: {tid}",
        f"- 相手: {row.get('partner') or '—'}（{row.get('from_email') or '—'}）",
        f"- 件名: {row.get('subject') or '（件名なし）'}",
        f"- 届いた日時: {row.get('received_at') or '—'}",
        f"- 届いた箱: {row.get('account') or '—'}",
        f"- Gmail: message={row.get('gmail_message_id') or '—'} thread={row.get('gmail_thread_id') or '—'}",
        f"- Slack のカード: channel={d.get('channel') or '—'} thread_ts={d.get('thread_ts') or '—'}",
        "",
        "届いた本文:",
        "-----",
        _cut(str(row.get("original_body") or "（本文なし）"), n),
        "-----",
    ]
    if revise:
        lines += [
            "",
            f"前の案（第{d.get('round') or 1}案）:",
            "-----",
            _cut(str(prev.get("body") or ""), n),
            "-----",
            "",
            "松野さんの直し（この通りに。理由を足して解釈しない）:",
            str(d.get("revise_note") or "").strip() or "（記載なし）",
        ]
    lines += [
        "",
        "やること:",
        f"1. 全文と状態を読む: ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_dio.py show --triage-id {tid}",
        "   必要ならその相手のやり取り記録・物件の資料も読む。",
        "2. 返信の本文だけをファイルに書く（宛名から署名まで。件名・宛先は自動で付く）。",
        "3. 案を出す（Gmail に下書き＋同じ Slack スレッドに案と［送る／直す／見送る］が出る）:",
        "   cd ~/git-repos && set -a && source .env.jarvis_private && set +a && "
        f"~/selenium_env/venv/bin/python scripts/jarvis_mail_action_dio.py propose --triage-id {tid} "
        "--body-file <本文のファイル> --note '<考え方を一言>'",
        *((["   管理会社とのやり取りのチャンネルに、その会社・案件のスレッドがある時は --thread-ts <そのスレッドの ts> を足す"
            "（案がそのスレッドに出る。無ければ足さない＝カードのスレッドに出る）。"])
          if str((cfg.get("proposal") or {}).get("thread_channel") or "").strip() else []),
        "4. 送信はしない。--send-draft・--i-confirm-send は使わない。送るのは松野さんが Slack で［送る］を押した時だけ。",
        "5. 案を作れない時（材料が足りない・空室対策の話でない）:",
        f"   ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_dio.py decline --triage-id {tid} --reason '<理由>'",
    ]
    return subject, "\n".join(lines) + "\n"


def orca_error_text(text: str) -> str:
    """orca の失敗の理由（ログ用）。先頭の1行・200字まで。件名や本文は orca の error 行に入らない。"""
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line[:200]
    return "（出力なし）"


def send_to_bot(orca: str, subject: str, body: str, cfg: dict[str, Any]) -> None:
    fd, bp = tempfile.mkstemp(prefix="ma_dio_handoff_", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(body)
        os.chmod(bp, 0o600)
        bot = str((cfg.get("bot") or {}).get("name") or "")
        cmd = [orca, "orchestration", "send", "--to", f"bot:{bot}", "--chat", "new", "--type", "handoff",
               "--subject", subject, "--body-file", bp]
        # launchd など Orca のターミナルの外では差出人を名乗らないと渡せない（no_active_sender_terminal）
        sender = str((cfg.get("handoff") or {}).get("sender_handle") or "").strip()
        if sender:
            cmd += ["--from", sender]
        timeout = int((cfg.get("handoff") or {}).get("send_timeout_sec") or 60)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError(f"orca send 失敗 (exit {r.returncode}): {orca_error_text(r.stderr or r.stdout)}")
    finally:
        try:
            os.unlink(bp)
        except OSError:
            pass


def handoff_one(sb: Any, row: dict[str, Any], cfg: dict[str, Any], *, orca: str | None, dry_run: bool) -> str:
    """queued／revise_queued の1件をボットへ渡す。返り値は結果の1語（ログ用）。"""
    tid = str(row.get("id") or "")
    d = dio_state(row) or {}
    if d.get("status") not in ("queued", "revise_queued"):
        return "skip"
    if str(row.get("status") or "") == "sent":
        if not dry_run:
            patch_dio(sb, tid, {"status": "failed", "error": "already_sent"})
        return "already_sent"
    subject, body = handoff_message(row, d, cfg)
    if dry_run:
        print(f"[dry-run] 渡す先: bot:{(cfg.get('bot') or {}).get('name')}\n[dry-run] 件名: {subject}")
        print("[dry-run] 本文:\n" + "".join("  " + ln for ln in body.splitlines(True)))
        return "dry_run"
    if not orca:
        return "no_orca"  # 状態は変えない（Orca が戻ったら次の回で渡す）
    # 先に handed にしてから渡す（渡した後に書けず、次の回でもう一度渡すのを避ける）
    patch_dio(sb, tid, {"status": "handed", "handed_at": now_iso(), "handed_from": d.get("status"), "error": None})
    try:
        send_to_bot(orca, subject, body, cfg)
    except Exception as e:  # noqa: BLE001
        reason = str(e)[:300] or type(e).__name__
        patch_dio(sb, tid, {"status": d.get("status"), "handed_at": None, "error": f"handoff: {reason}"})
        print(f"# dio handoff id={tid} 失敗の理由: {reason}", file=sys.stderr)
        return "send_failed"
    return "handed"


def notify_stale(sb: Any, cfg: dict[str, Any], *, dry_run: bool, now: datetime | None = None) -> int:
    """渡してから長く案が無い物を、スレッドに1回だけ知らせる（黙って止まらないため）。"""
    hours = float((cfg.get("handoff") or {}).get("stale_hours") or 6)
    limit = (now or now_utc()) - timedelta(hours=hours)
    n = 0
    for row in fetch_by_status(sb, ["handed"], limit=20):
        d = dio_state(row) or {}
        at = parse_ts(d.get("handed_at"))
        if not at or at > limit or d.get("stale_notified_at"):
            continue
        n += 1
        if dry_run:
            continue
        res = post_thread(
            d,
            f"🎨 {nickname(cfg)}の案がまだ出ていません（渡してから{int(hours)}時間）。"
            "Orca で様子を見るか、カードの［返信する］で進めてください",
        )
        if res.get("ok"):
            patch_dio(sb, str(row.get("id")), {"stale_notified_at": now_iso()})
    return n


def run_worker(args: argparse.Namespace) -> int:
    cfg = load_config()
    if not enabled(cfg):
        print("# ディオに依頼: 停止中（JARVIS_MAIL_ACTION_DIO=0 か enabled: false）")
        return 0
    if not getattr(args, "force", False) and not in_active_hours(cfg):
        # 時間外（夜・早朝）は何もしない。押された依頼は朝の最初の回で渡る。動いた印にログへ1行だけ
        print(f"# dio worker: 時間外のため何もしない（{datetime.now(JST).strftime('%m/%d %H:%M')} JST）")
        return 0
    sb = client()
    orca = args.orca or find_orca()
    rows = fetch_by_status(sb, ["queued", "revise_queued"])
    counts: dict[str, int] = {}
    for row in rows:
        res = handoff_one(sb, row, cfg, orca=orca, dry_run=bool(args.dry_run))
        counts[res] = counts.get(res, 0) + 1
        print(f"# dio handoff id={row.get('id')} → {res}")
    stale = notify_stale(sb, cfg, dry_run=bool(args.dry_run))
    if not args.dry_run:
        ts = now_iso()
        try:
            sb.table("sync_meta").upsert({"key": HEARTBEAT_KEY, "value": ts, "updated_at": ts}, on_conflict="key").execute()
        except Exception:  # noqa: BLE001 — 心拍が書けなくても係は続ける
            pass
    if rows or stale:
        print(f"# dio worker: 候補={len(rows)} 内訳={counts} 長く案なし={stale}")
    return 1 if counts.get("send_failed") else 0


# ---------- ボットが使う: show / propose / decline ----------

def run_show(args: argparse.Namespace) -> int:
    row = fetch_row(client(), args.triage_id)
    if not row:
        raise SystemExit(f"triage_items に id={args.triage_id} がありません")
    d = dio_state(row) or {}
    prev = d.get("proposal") if isinstance(d.get("proposal"), dict) else {}
    print(
        f"triage_id: {row.get('id')}\n状態: {row.get('status')}／依頼: {d.get('status') or '（依頼なし）'}\n"
        f"相手: {row.get('partner') or '—'}（{row.get('from_email') or '—'}）\n件名: {row.get('subject') or ''}\n"
        f"届いた日時: {row.get('received_at') or '—'}\n届いた箱: {row.get('account') or '—'}\n"
        f"Gmail: message={row.get('gmail_message_id') or '—'} thread={row.get('gmail_thread_id') or '—'}\n"
        f"----- 届いた本文 -----\n{row.get('original_body') or '（本文なし）'}\n----- ここまで -----"
    )
    if prev.get("body"):
        print(f"----- 前の案（第{d.get('round') or 1}案）-----\n{prev.get('body')}\n----- ここまで -----")
    if d.get("revise_note"):
        print(f"松野さんの直し: {d.get('revise_note')}")
    return 0


def pick_account(row: dict[str, Any], cfg: dict[str, Any]) -> str:
    """差出人のアカウント。元メールの宛先の箱（estate／m19m）。それ以外は設定の既定。"""
    a = str(row.get("account") or "").strip().lower().removeprefix("mail_")
    return a if a in SENDABLE_ACCOUNTS else str((cfg.get("proposal") or {}).get("default_account") or "estate")


def first_address(to: str) -> str:
    for _, addr in getaddresses([to or ""]):
        if addr:
            return addr.strip()
    return ""


def reply_fields(gs: Any, service: Any, row: dict[str, Any]) -> dict[str, str]:
    """返信の宛先・件名・スレッド。元メールがその箱で見つからない時は triage の行から（スレッドなし）。"""
    ref = str(row.get("gmail_message_id") or "").strip()
    if ref:
        try:
            return gs.build_reply_fields(gs.find_reply_target(service, message_ref=ref))
        except (SystemExit, Exception):  # noqa: BLE001 — 転送で届いた物は別の箱にある
            pass
    to = str(row.get("from_email") or "").strip()
    if not to:
        raise SystemExit("宛先が分かりません（元メールが見つからず、from_email も空）。")
    return {
        "to": to,
        "subject": gs.reply_subject(str(row.get("subject") or "")),
        "thread_id": "",
        "in_reply_to": "",
        "references": "",
    }


def proposal_place(d: dict[str, Any], cfg: dict[str, Any], thread_ts: str) -> dict[str, Any]:
    """案を出す場所。--thread-ts があり、設定に thread_channel がある時だけそのスレッド。ほかはカードのスレッド。"""
    ts = (thread_ts or "").strip()
    if not ts:
        return {"channel": d.get("channel"), "thread_ts": d.get("thread_ts") or d.get("card_ts"), "external": False}
    ch = str((cfg.get("proposal") or {}).get("thread_channel") or "").strip()
    if not ch:
        raise SystemExit("--thread-ts は、config/mail_action_dio.yaml の proposal.thread_channel が入っている時だけ使えます。")
    return {"channel": ch, "thread_ts": ts, "external": True}


def run_propose(args: argparse.Namespace) -> int:
    cfg = load_config()
    body = args.body_file.read_text(encoding="utf-8").strip()
    if not body:
        raise SystemExit("本文が空です。")
    sb = client()
    row = fetch_row(sb, args.triage_id)
    if not row:
        raise SystemExit(f"triage_items に id={args.triage_id} がありません")
    d = dio_state(row)
    if not d:
        raise SystemExit("このメールは「ディオに依頼」が押されていません。案は出せません（松野さんが押した物だけ）。")
    if d.get("status") in ("sent", "dismissed") or str(row.get("status") or "") == "sent":
        raise SystemExit(f"この依頼はもう閉じています（{d.get('status')}／{row.get('status')}）。案は出しません。")
    place = proposal_place(d, cfg, getattr(args, "thread_ts", "") or "")
    if not place["channel"] or not place["thread_ts"]:
        raise SystemExit("Slack のスレッドの場所が記録にありません。案を出せません。")

    import jarvis_cloud_gmail_send as gs

    account = pick_account(row, cfg)
    tid = str(row.get("id"))
    who = str(row.get("partner") or row.get("from_email") or "相手")
    round_no = int(d.get("round") or 0) + 1
    prev = d.get("proposal") if isinstance(d.get("proposal"), dict) else {}

    if args.dry_run:
        to = first_address(str(row.get("from_email") or "")) or "（元メールの差出人）"
        proposal = {"to": to, "from": f"（{account}）", "subject": gs.reply_subject(str(row.get("subject") or "")),
                    "body": body, "note": args.note or "", "draft_open": ""}
        print(json.dumps(proposal_blocks(tid=tid, who=who, round_no=round_no, proposal=proposal, cfg=cfg),
                         ensure_ascii=False, indent=2))
        print("# dry-run（Gmail・Slack・DB には書いていません）", file=sys.stderr)
        return 0

    service, sender = gs.open_service(account)
    f = reply_fields(gs, service, row)
    to_addr = first_address(f["to"])
    if not to_addr:
        raise SystemExit("宛先のアドレスが取れません。")
    draft = gs.create_reply_draft(
        service, sender=sender, to=f["to"], subject=f["subject"], body=body,
        thread_id=f["thread_id"], in_reply_to=f["in_reply_to"], references=f["references"], dry_run=False,
    )
    proposal = {
        "draft_id": draft.get("draft_id") or "",
        "account": account,
        "from": sender,
        "to": to_addr,
        "subject": f["subject"],
        "body": body,
        "note": (args.note or "").strip()[:600],
        "draft_open": draft.get("open") or "",
        "at": now_iso(),
    }
    res = post_thread(
        place,
        f"{nickname(cfg)}の返信案（{who[:40]}）",
        proposal_blocks(tid=tid, who=who, round_no=round_no, proposal=proposal, cfg=cfg),
    )
    if not res.get("ok"):
        # Slack に出せない案の下書きは残さない（見えない下書きが溜まらないように）
        try:
            service.users().drafts().delete(userId="me", id=proposal["draft_id"]).execute()
        except Exception:  # noqa: BLE001
            pass
        raise SystemExit(f"Slack に案を出せませんでした（{res.get('error')}）。下書きは消しました。もう一度 propose してください。")
    proposal["msg_ts"] = str(res.get("ts") or "")
    # 案を出した場所（前の案の片付け・送った後の「送信済み」1行に使う）
    proposal["channel"] = str(place["channel"])
    proposal["thread_ts"] = str(place["thread_ts"])
    proposal["external_thread"] = bool(place["external"])
    patch_dio(sb, tid, {"status": "proposed", "round": round_no, "proposal": proposal, "proposed_at": now_iso(),
                        "revise_note": "", "error": None})
    # 前の案を片付ける: 前の下書きを消し、前のメッセージからボタンを外す（古い案を送れないように）
    if prev.get("draft_id") and prev.get("account") == account:
        try:
            service.users().drafts().delete(userId="me", id=prev["draft_id"]).execute()
        except Exception:  # noqa: BLE001 — もう無い下書きは気にしない
            pass
    if prev.get("msg_ts") and d.get("status") == "proposed":
        slack_api("chat.update", {
            "channel": prev.get("channel") or d.get("channel"), "ts": prev["msg_ts"], "text": "新しい案に差し替えました",
            "blocks": proposal_blocks(tid=tid, who=who, round_no=int(d.get("round") or 1), proposal=prev, cfg=cfg,
                                      done="♻️ *新しい案に差し替えました*（この版は送りません）"),
        })
    print(json.dumps({"ok": True, "triage_id": tid, "round": round_no, "account": account,
                      "draft_id": proposal["draft_id"], "slack_ts": proposal["msg_ts"]}, ensure_ascii=False))
    print("# 案を出しました（未送信）。送るのは松野さんが Slack で［送る］を押した時だけ。", file=sys.stderr)
    return 0


def run_decline(args: argparse.Namespace) -> int:
    cfg = load_config()
    sb = client()
    row = fetch_row(sb, args.triage_id)
    if not row:
        raise SystemExit(f"triage_items に id={args.triage_id} がありません")
    d = dio_state(row)
    if not d or d.get("status") in ("sent", "dismissed"):
        raise SystemExit("閉じた依頼・依頼の無いメールです。何もしません。")
    reason = (args.reason or "").strip()[:600] or "（理由の記載なし）"
    text = f"🎨 {nickname(cfg)}は案を作れませんでした: {reason}\n元のカードの［返信する］などで進めてください"
    if args.dry_run:
        print(text)
        return 0
    res = post_thread(d, text)
    patch_dio(sb, str(row.get("id")), {"status": "failed", "error": f"declined: {reason}", "declined_at": now_iso()})
    if not res.get("ok"):
        raise SystemExit(f"記録はしましたが、Slack に出せませんでした（{res.get('error')}）。")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="116 メール要対応 →「ディオに依頼」（渡す・案を出す。送信はしない）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("worker", help="依頼を拾って Orca のボットへ渡す")
    w.add_argument("--once", action="store_true", help="1回だけ見て終わる（launchd はこれ。今は常に1回）")
    w.add_argument("--dry-run", action="store_true")
    w.add_argument("--force", action="store_true", help="動く時間（worker.active_hours）の外でも見る（手で確かめる時）")
    w.add_argument("--orca", help="orca の実行ファイル（既定: ORCA_CLI_COMMAND → PATH → 既知の場所）")
    w.set_defaults(fn=run_worker)
    s = sub.add_parser("show", help="元メールと依頼の状態を出す（ボットが読む）")
    s.add_argument("--triage-id", required=True)
    s.set_defaults(fn=run_show)
    p = sub.add_parser("propose", help="案を出す（Gmail の下書き＋Slack のスレッド。送らない）")
    p.add_argument("--triage-id", required=True)
    p.add_argument("--body-file", type=Path, required=True)
    p.add_argument("--note", default="", help="考え方を一言（Slack の案の下に出る）")
    p.add_argument("--thread-ts", default="", help="案を出すスレッド（yaml の proposal.thread_channel のチャンネル内）。無ければカードのスレッド")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=run_propose)
    c = sub.add_parser("decline", help="案を作れない時に、理由をスレッドに出す")
    c.add_argument("--triage-id", required=True)
    c.add_argument("--reason", default="")
    c.add_argument("--dry-run", action="store_true")
    c.set_defaults(fn=run_decline)
    args = ap.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    raise SystemExit(main())
