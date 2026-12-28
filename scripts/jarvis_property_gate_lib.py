#!/usr/bin/env python3
"""物件進行ゲート共有（114 振分 / 511 送信 / Slack Yes No）。

正本: docs/AIエージェントチーム/23_物件進行ゲート_Grok調査_20261012.md

何をする:
  114 物件一次判定（scripts/jarvis_property_gate_114.py ほか）と 511 送信・Slack の Yes/No が共用する部品集。
  単体では動かさない（import して使う。__main__ は無い）。
  - 案件（Supabase の deals 行の dict）から振分け（A/B/C）・判断カードの文面・Slack blocks を組み立てる
  - Yes/No・判断材料表の署名つきリンクを作る（鍵は jarvis_action_keys が読む）
  - Slack へ投稿する（consult＋blocks は Bot、それ以外・失敗時は Webhook）
  - 状態ファイルの読み書き（並列実行でも潰さないよう排他つき）
  - Supabase の読み書き（案件・イベント・問い合わせジョブの積み込み）

入力:
  関数の引数（deal の dict・Supabase クライアント）と、下の環境変数・非公開設定。

出力:
  <リポ>/.jarvis_state/property_gate.json   ゲートの状態（同じ場所に .json.lock）
  Slack 投稿（post_slack。dry_run=True なら標準出力に出すだけで送らない）
  Supabase の更新（mark_* / enqueue_inquiry_job など、呼び出し側が呼んだ時だけ）

必要な設定（値はリポに書かない。名前の見本は config/personal.example.env）:
  JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY（秘密）  sb_client() が環境変数から読む。
  SLACK_BOT_TOKEN / SLACK_SIGNING_SECRET（秘密・任意）  揃えば Bot とアプリ内ボタン。無ければ URL ボタン＋Webhook。
  SLACK_WEBHOOK_AI_TEAM_REPORT / _CONSULT / _OPS / _HUB / _DEAL_ACTIVE（秘密）  Webhook 投稿先。
  SLACK_CONSULT_CHANNEL_ID  Bot で出す #consult の ID。環境変数 → 非公開 env（.env.jarvis_private）の順。
      無ければ Bot は使わず Webhook に回る（以前はコードに ID を直書きしていた）。
  JARVIS_DASHBOARD_URL  署名つきリンクの土台。環境変数 → 非公開 env → 従来の既定 URL。
  JARVIS_TRADE_DESK_URL（任意）  DEALS_UI（案件一覧画面）の土台。無ければ従来の既定 URL。
  JARVIS_PYTHON_MAC（任意）  Webhook CLI を子プロセスで動かす Python。環境変数 → 非公開 env →
      $HOME/selenium_env/venv/bin/python（従来どおり）→ それも無ければこの Python。
  JARVIS_PROPERTY_GATE_URL_BUTTONS=1（任意）  ボタンを URL 形式に固定。
  秘密は launchd/property_gate_114_runner.sh が <リポ>/.env.jarvis_private を読み込んでから渡す。値は表示しない。

画面:
  ブラウザ・Selenium・画面ロック解除は使わない（HTTP と子プロセスだけ）。ssh・launchd からも同じに動く。
  上の Python 名が selenium_env なのは家の共通 venv の置き場というだけ。

テスト:
  python3 -m unittest discover -s scripts/tests -p 'test_property_gate_*.py'
  （設定の解決は test_property_gate_lib_config_20261222.py。通信・Supabase・秘密なし）
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jarvis_action_keys import sign_link  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402
import jarvis_slack_captain as captain  # noqa: E402

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore

REPO = Path(__file__).resolve().parents[1]
JST = ZoneInfo("Asia/Tokyo")
STATE_PATH = REPO / ".jarvis_state" / "property_gate.json"
DEFAULT_TRADE_DESK_URL = "https://jarvis-trade-desk.vercel.app"
DEFAULT_DASHBOARD_URL = "https://jarvis-dashboard-amber.vercel.app"
# Webhook CLI 用の Python: JARVIS_PYTHON_MAC → $HOME/selenium_env/venv/bin/python → この Python
PYTHON_ENV = "JARVIS_PYTHON_MAC"
PYTHON_REL_DEFAULT = Path("selenium_env/venv/bin/python")


def resolve_dashboard_url() -> str:
    """署名つきリンクの土台。JARVIS_DASHBOARD_URL（環境変数→非公開 env）→ 従来の既定。"""
    return (personal_value("JARVIS_DASHBOARD_URL") or "").strip().rstrip("/") or DEFAULT_DASHBOARD_URL


def resolve_deals_ui() -> str:
    """案件一覧画面。JARVIS_TRADE_DESK_URL（無ければ従来の既定）＋ /realestate/deals。"""
    base = (os.environ.get("JARVIS_TRADE_DESK_URL") or "").strip().rstrip("/") or DEFAULT_TRADE_DESK_URL
    return f"{base}/realestate/deals"


def resolve_python(home: Path | None = None) -> str:
    """子プロセス用の Python。指定（または従来の置き場）が在ればそれ、無ければ今の Python。"""
    val = (personal_value(PYTHON_ENV) or "").strip()
    cand = Path(val).expanduser() if val else (home or Path.home()) / PYTHON_REL_DEFAULT
    return str(cand) if cand.is_file() else sys.executable


DEALS_UI = resolve_deals_ui()
DASHBOARD = resolve_dashboard_url()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def now_jst_date() -> str:
    return datetime.now(JST).strftime("%Y-%m-%d")


def sb_client() -> Any:
    url = os.environ.get("JARVIS_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    return create_client(url, key)


def py() -> str:
    return resolve_python()


def load_state() -> dict[str, Any]:
    if not STATE_PATH.is_file():
        return {"deals": {}, "by_fp": {}, "digest_c_date": "", "disabled": False}
    try:
        st = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if not isinstance(st.get("deals"), dict):
            st["deals"] = {}
        if not isinstance(st.get("by_fp"), dict):
            st["by_fp"] = {}
        return st
    except Exception:
        return {"deals": {}, "by_fp": {}, "digest_c_date": "", "disabled": False}


def save_state(st: dict[str, Any]) -> None:
    """並列 114 実行でも潰さないよう排他付きで保存。"""
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(st, ensure_ascii=False, indent=2) + "\n"
    if fcntl is None:
        STATE_PATH.write_text(payload, encoding="utf-8")
        return
    lock_path = STATE_PATH.with_suffix(".json.lock")
    with open(lock_path, "a+", encoding="utf-8") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            # 他プロセスが先に書いた内容をマージ（deals / by_fp）
            cur = load_state()
            deals = dict(cur.get("deals") or {})
            deals.update(st.get("deals") or {})
            by_fp = dict(cur.get("by_fp") or {})
            by_fp.update(st.get("by_fp") or {})
            merged = {
                **cur,
                **{k: v for k, v in st.items() if k not in ("deals", "by_fp")},
                "deals": deals,
                "by_fp": by_fp,
            }
            STATE_PATH.write_text(
                json.dumps(merged, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            st.clear()
            st.update(merged)
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def sj_of(deal: dict[str, Any]) -> dict[str, Any]:
    sj = deal.get("summary_json")
    return dict(sj) if isinstance(sj, dict) else {}


def grok_of(deal: dict[str, Any]) -> dict[str, Any]:
    sj = sj_of(deal)
    g = sj.get("grok") or sj.get("grok_result") or {}
    return dict(g) if isinstance(g, dict) else {}


def inquiry_status(deal: dict[str, Any]) -> str:
    col = str(deal.get("inquiry_status") or "").strip()
    sj = sj_of(deal)
    sj_st = str(sj.get("inquiry_status") or "").strip()
    # 列 CHECK 未適用時のフォールバック: sj の first_inquiry を優先
    if sj_st == "awaiting_first_inquiry" and (
        col in ("", "awaiting_grok") or bool(sj.get("awaiting_kurashift_first_inquiry"))
    ):
        return "awaiting_first_inquiry"
    return col or sj_st or "none"


def listen_value(deal: dict[str, Any]) -> str:
    g = grok_of(deal)
    for k in ("listen_value", "聞く", "listen"):
        v = g.get(k)
        if v:
            return str(v).strip()
    sj = sj_of(deal)
    for k in ("listen_value", "grok_listen"):
        v = sj.get(k)
        if v:
            return str(v).strip()
    return ""


def inquiry_action(deal: dict[str, Any]) -> str:
    sj = sj_of(deal)
    for k in ("s1_inquiry_action", "inquiry_action"):
        v = sj.get(k)
        if v:
            return str(v).strip()
    g = grok_of(deal)
    v = g.get("inquiry_action")
    return str(v).strip() if v else ""


def deal_url(deal_id: str) -> str:
    """判断材料表（署名つき・期限あり。長い trade-desk URL を Slack に出さない）。"""
    return f"{DASHBOARD}/api/g/d/{deal_id}?s={sign_link('gate', f'{deal_id}:detail')}"


def action_sig(deal_id: str, action: str) -> str:
    """s= に入れる期限つきの署名（`<署名>.<期限>`）。鍵が無ければ空（照合で拒否される）。"""
    act = "yes" if str(action).lower() in ("yes", "y") else "no"
    return sign_link("gate", f"{deal_id}:{act}")


def action_url(deal_id: str, action: str) -> str:
    """Slack Free 向け短縮リンク（HMAC。フル token を URL に載せない）。"""
    act = "yes" if str(action).lower() in ("yes", "y") else "no"
    kind = "y" if act == "yes" else "n"
    sig = action_sig(deal_id, act)
    return f"{DASHBOARD}/api/g/{kind}/{deal_id}?s={sig}"



# 判断カードには Yes/No の署名つきリンクが入る。Slack のリンク展開（Slackbot-LinkExpanding）に
# 開かせないよう、Bot・Webhook とも展開を止める（アイテム391。確定はリンク先の POST だけ）。
NO_UNFURL: dict[str, bool] = {"unfurl_links": False, "unfurl_media": False}

GATE_ACTION_IDS = {
    "yes": "property_gate_yes",
    "no": "property_gate_no",
}


def _bot_token() -> str:
    return (os.environ.get("SLACK_BOT_TOKEN") or "").strip()


def _consult_channel_id() -> str:
    """#consult の ID。SLACK_CONSULT_CHANNEL_ID（環境変数→非公開 env）。無ければ空（Bot は使わない）。"""
    return (personal_value("SLACK_CONSULT_CHANNEL_ID") or "").strip()


def gate_action_buttons(deal_id: str, *, url_mode: bool = False) -> list[dict[str, Any]]:
    """Yes/No。本線は action_id（アプリ内）。url_mode はブラウザ予備。"""
    yes_u = action_url(deal_id, "yes")
    no_u = action_url(deal_id, "no")
    if url_mode:
        return [
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "問合せする（Yes）", "emoji": True},
                "style": "primary",
                "url": yes_u,
            },
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "見送り（No）", "emoji": True},
                "style": "danger",
                "url": no_u,
            },
        ]
    return [
        {
            "type": "button",
            "text": {"type": "plain_text", "text": "問合せする（Yes）", "emoji": True},
            "style": "primary",
            "action_id": GATE_ACTION_IDS["yes"],
            "value": f"yes:{deal_id}",
        },
        {
            "type": "button",
            "text": {"type": "plain_text", "text": "見送り（No）", "emoji": True},
            "style": "danger",
            "action_id": GATE_ACTION_IDS["no"],
            "value": f"no:{deal_id}",
        },
    ]


def _chunk_mrkdwn(text: str, limit: int = 2800) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    rest = text
    while rest:
        if len(rest) <= limit:
            parts.append(rest)
            break
        cut = rest.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        parts.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip("\n")
    return parts


def b_card_blocks(
    deal: dict[str, Any],
    lane: dict[str, Any],
    *,
    url_mode: bool = False,
    pre: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """#consult Bカード用 Block Kit（Yes/No は action_id 本線）。"""
    deal_id = str(deal["id"])
    body = format_b_card(deal, lane, include_action_links=False, pre=pre)
    yes_u = action_url(deal_id, "yes")
    no_u = action_url(deal_id, "no")
    detail = deal_url(deal_id)
    mode = "アプリ内ボタン" if not url_mode else "URLボタン"
    blocks: list[dict[str, Any]] = []
    for i, chunk in enumerate(_chunk_mrkdwn(body)):
        blocks.append(
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": chunk},
            }
        )
        if i >= 4:
            # Slack メッセージはブロック数上限があるので打ち切り
            blocks.append(
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"…続きは <{detail}|全文ページ>",
                    },
                }
            )
            break
    blocks.append(
        {
            "type": "actions",
            "block_id": f"gate_{deal_id[:20]}",
            "elements": gate_action_buttons(deal_id, url_mode=url_mode),
        }
    )
    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": (
                        f"{mode} · deal=`{deal_id}`\n"
                        f"予備URL: <{yes_u}|Yes> · <{no_u}|No> · <{detail}|全文>"
                    ),
                }
            ],
        }
    )
    return blocks


SEND_BLOCKED_LABEL = {
    "sibling_passed": "同じ物件の別の案件が見送り済み",
    "sibling_sent": "同じ物件の別の案件で、同じ業者へ問合せ済み",
    "sibling_check_failed": "同じ物件の別の案件を読めなかった",
}


def send_blocked_line(deal: dict[str, Any]) -> str:
    """Slack ゲートの Yes が送信前の判定で止まった印（apps/jarvis-dashboard/lib/siblingDeals.ts と同じ文言）。"""
    gate = sj_of(deal).get("property_gate")
    blocked = gate.get("send_blocked") if isinstance(gate, dict) else None
    if not isinstance(blocked, dict):
        return ""
    reason = str(blocked.get("reason") or "")
    return f"送れませんでした（{SEND_BLOCKED_LABEL.get(reason) or reason or '理由不明'}）"


def reminder_blocks(
    items: list[dict[str, Any]],
    *,
    cleaned: dict[str, int] | None = None,
    date_str: str | None = None,
    limit: int = 10,
    url_mode: bool = False,
) -> list[dict[str, Any]]:
    """保留リマインド用。各案件に Yes/No ボタン。"""
    date_str = date_str or now_jst_date()
    header = (
        f"*【物件進行ゲート】保留リマインド（{date_str}・{len(items)}件）*\n"
        "未判断のBカードです（古い順）。ボタンで Yes/No。"
    )
    blocks: list[dict[str, Any]] = [
        {"type": "section", "text": {"type": "mrkdwn", "text": header}}
    ]
    for i, it in enumerate(items[:limit], 1):
        deal = it["deal"]
        did = str(deal["id"])
        title = str(deal.get("title") or "物件")[:60]
        rb = land_ratio_brief(deal)
        meta = f"｜土地値率 {rb}" if rb else ""
        blocked = send_blocked_line(deal)
        warn = f"⚠️ {blocked}\n" if blocked else ""
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"*{i}) {title}*\n{warn}"
                        f"理由：{it.get('reason') or '—'}{meta}\n"
                        f"<{deal_url(did)}|全文>"
                    ),
                },
            }
        )
        blocks.append(
            {
                "type": "actions",
                "block_id": f"gate_rm_{did[:18]}_{i}",
                "elements": gate_action_buttons(did, url_mode=url_mode),
            }
        )
    if len(items) > limit:
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"…他 {len(items) - limit} 件",
                    }
                ],
            }
        )
    if cleaned:
        parts = []
        if cleaned.get("already_inquired"):
            parts.append(f"問合せ済み {cleaned['already_inquired']}")
        if cleaned.get("duplicate"):
            parts.append(f"重複 {cleaned['duplicate']}")
        if cleaned.get("receipt"):
            parts.append(f"{RECEIPT_REASON} {cleaned['receipt']}")
        if parts:
            blocks.append(
                {
                    "type": "context",
                    "elements": [
                        {
                            "type": "mrkdwn",
                            "text": "保留から外したもの: " + "／".join(parts),
                        }
                    ],
                }
            )
    return blocks


def prefer_url_buttons() -> bool:
    """Yes/No ボタン形式。

    - 明示 `JARVIS_PROPERTY_GATE_URL_BUTTONS=1` → URL
    - `SLACK_BOT_TOKEN` と `SLACK_SIGNING_SECRET` が揃う → アプリ内 action_id
    - どちらか欠ける（現状 Mac は Webhook のみ）→ URL 自動フォールバック

    Webhook＋action_id は Slack 上で無反応になりやすい（メール要対応と同型の教訓）。
    成功時のカード置換（✅/❌）はアプリ内ボタン＋ Interactivity 本線のときだけ。
    URL ボタンはブラウザで判定完了（カードは手動で消す／次回投稿で更新）。
    """
    if (os.environ.get("JARVIS_PROPERTY_GATE_URL_BUTTONS") or "").strip() in (
        "1",
        "true",
        "yes",
    ):
        return True
    has_bot = bool(_bot_token())
    has_signing = bool((os.environ.get("SLACK_SIGNING_SECRET") or "").strip())
    if has_bot and has_signing:
        return False
    return True


def _post_slack_bot(
    text: str,
    blocks: list[dict[str, Any]] | None,
    *,
    dry_run: bool,
    agent: str = "114",
) -> dict[str, Any]:
    token = _bot_token()
    channel = _consult_channel_id()
    body: dict[str, Any] = {
        "channel": channel,
        "text": text or "物件進行ゲート",
        **NO_UNFURL,
    }
    if blocks:
        body["blocks"] = blocks
    if dry_run:
        print(f"[dry-run] chat.postMessage #{channel} blocks={len(blocks or [])}")
        print(json.dumps(body, ensure_ascii=False)[:1200])
        return {"ok": True, "dry_run": True, "via": "bot"}
    if not token:
        return {"ok": False, "error": "no_bot_token"}
    if not channel:
        return {"ok": False, "error": "no_consult_channel_id", "via": "bot"}
    body.update(captain.face_fields(agent, token))
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        "https://slack.com/api/chat.postMessage",
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            j = json.loads(resp.read().decode("utf-8", errors="replace"))
            if not j.get("ok"):
                return {"ok": False, "error": j.get("error") or "slack_api", "via": "bot"}
            return {"ok": True, "via": "bot", "ts": j.get("ts"), "channel": channel}
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")
        return {"ok": False, "error": f"http_{e.code}", "out": err, "via": "bot"}


def _post_slack_webhook(
    channel: str,
    text: str,
    blocks: list[dict[str, Any]] | None,
    *,
    dry_run: bool,
    username: str | None,
    agent: str = "114",
) -> dict[str, Any]:
    if dry_run:
        print(f"[dry-run] slack webhook #{channel} blocks={len(blocks or [])}:\n{text[:800]}")
        return {"ok": True, "dry_run": True, "via": "webhook"}
    # blocks 付きは webhook へ直接 POST（CLI は text のみ）
    if blocks:
        env_map = {
            "report": "SLACK_WEBHOOK_AI_TEAM_REPORT",
            "consult": "SLACK_WEBHOOK_AI_TEAM_CONSULT",
            "ops": "SLACK_WEBHOOK_AI_TEAM_OPS",
            "hub": "SLACK_WEBHOOK_AI_TEAM_HUB",
            "deal": "SLACK_WEBHOOK_AI_TEAM_DEAL_ACTIVE",
        }
        ch = (channel or "report").strip().lstrip("#").lower()
        url = (os.environ.get(env_map.get(ch, "SLACK_WEBHOOK_AI_TEAM_REPORT")) or "").strip()
        if not url:
            url = (os.environ.get("SLACK_WEBHOOK_AI_TEAM_REPORT") or "").strip()
        if not url:
            return {"ok": False, "error": "webhook_missing", "via": "webhook"}
        payload: dict[str, Any] = {
            "text": text,
            "blocks": blocks,
            "username": username or "114 物件一次判定",
            **NO_UNFURL,
        }
        cap = captain.post_as_captain(url, payload, agent)
        if cap.sent:
            return {"ok": True, "via": "captain"}
        if cap.unknown:
            return {"ok": False, "error": f"delivery_unknown:{cap.reason}", "via": "captain"}
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                return {"ok": True, "via": "webhook", "out": body}
        except urllib.error.HTTPError as e:
            err = e.read().decode("utf-8", errors="replace")
            return {"ok": False, "error": f"http_{e.code}", "out": err, "via": "webhook"}

    script = REPO / "scripts" / "jarvis_slack_webhook_post.py"
    if not script.is_file():
        return {"ok": False, "error": "webhook_post missing"}
    cmd = [py(), str(script), "--channel", channel, "--agent", agent, "--text", text, "--no-unfurl"]
    if username:
        cmd += ["--username", username]
    r = subprocess.run(
        cmd,
        cwd=str(REPO),
        capture_output=True,
        text=True,
        env=os.environ.copy(),
        timeout=60,
    )
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    return {"ok": r.returncode == 0, "code": r.returncode, "out": out, "via": "webhook"}


def post_slack(
    channel: str,
    text: str,
    *,
    dry_run: bool = False,
    username: str | None = None,
    blocks: list[dict[str, Any]] | None = None,
    force_webhook: bool = False,
    agent: str = "114",
) -> dict[str, Any]:
    """Slack 投稿。consult + blocks は Bot chat.postMessage 優先。

    agent は社員番号（名前とアイコンを室の隊長にする）。
    """
    ch = (channel or "report").strip().lstrip("#").lower()
    use_bot = (
        ch == "consult"
        and bool(blocks)
        and bool(_bot_token())
        and not force_webhook
    )
    if use_bot:
        pr = _post_slack_bot(text, blocks, dry_run=dry_run, agent=agent)
        if pr.get("ok") or dry_run:
            return pr
        # Bot 失敗時は Webhook へ
    return _post_slack_webhook(
        channel, text, blocks, dry_run=dry_run, username=username, agent=agent
    )


def heal_handoff_status(sb: Any, deal: dict[str, Any]) -> dict[str, Any] | None:
    """旧 mislabel: kurashift_handoff → awaiting_grok を awaiting_first_inquiry へ。"""
    col = str(deal.get("inquiry_status") or "").strip()
    sj = sj_of(deal)
    action = inquiry_action(deal)
    flag = bool(sj.get("awaiting_kurashift_first_inquiry"))
    sj_st = str(sj.get("inquiry_status") or "").strip()
    needs = col == "awaiting_grok" and (
        action == "kurashift_handoff" or flag or sj_st == "awaiting_first_inquiry"
    )
    if not needs:
        return None
    sj["inquiry_status"] = "awaiting_first_inquiry"
    sj["awaiting_kurashift_first_inquiry"] = True
    sj["handoff_status_healed_at"] = now_iso()
    payload = {
        "inquiry_status": "awaiting_first_inquiry",
        "summary_json": sj,
        "updated_at": now_iso(),
    }
    try:
        sb.table("kurashift_re_deals").update(payload).eq("id", deal["id"]).execute()
    except Exception as e:
        print(f"# heal column fail deal={deal.get('id')}: {e}", file=sys.stderr)
        sb.table("kurashift_re_deals").update(
            {"summary_json": sj, "updated_at": now_iso()}
        ).eq("id", deal["id"]).execute()
        return None
    deal = {**deal, **payload}
    return deal


def owner_requeue_of(deal: dict[str, Any]) -> dict[str, Any] | None:
    """summary_json.owner_requeue（true または {active, reason, at, by}）。無効・未設定は None。"""
    v = sj_of(deal).get("owner_requeue")
    if v is True:
        return {"active": True}
    if isinstance(v, dict) and v.get("active", True) is not False:
        return dict(v)
    return None


# --- 受付控え（Web フォームからの問合せ済み）の再問合せ止め（2026-12-27） ---
# 会社の Web フォームから送った問合せは Gmail の送信に残らない。受付控えが届いている事が問合せ済みの証拠。
# 戻し方: 全体は環境変数 JARVIS_RECEIPT_GUARD_DISABLE=1、1件だけは summary_json.owner_requeue。
RECEIPT_CODE = "own_form_receipt"
RECEIPT_REASON = "受付控えあり・再問合せしない"
RECEIPT_LOOKBACK_DAYS = 180


def receipt_reason(deal: dict[str, Any]) -> str:
    """この案件のメール自体が受付控えなら理由（通信なし）。違う・止めている・本人が聞き直し指定なら ""。"""
    from jarvis_kurashift_mail_not_listing import is_form_receipt, receipt_guard_on

    sj = sj_of(deal)
    if not receipt_guard_on() or sj.get("kamiooya_intro") or owner_requeue_of(deal):
        return ""
    if is_form_receipt(str(deal.get("title") or ""), str(sj.get("snippet") or "")):
        return f"{RECEIPT_REASON}（この案件のメールが自分の問合せの受付控え）"
    return ""


def _domains_of(*raws: Any) -> set[str]:
    """アドレスのドメイン（フリーメールはアドレスそのもの）。"""
    from jarvis_property_gate_precheck import FREE_MAIL

    out: set[str] = set()
    for raw in raws:
        for a in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", str(raw or "").lower()):
            dom = a.split("@")[-1]
            out.add(a if dom in FREE_MAIL else dom)
    return out


def _receipts_on_file(sb: Any) -> list[tuple[str, str, str, set[str], str]]:
    """直近の受付控え全部（案件id・件名・本文・ドメイン・置き場所）。1回の実行で1度だけ読む。"""
    cached = getattr(sb, "_jarvis_receipts", None)
    if isinstance(cached, list):
        return cached
    from jarvis_kurashift_mail_not_listing import is_form_receipt

    since = (datetime.now(timezone.utc) - timedelta(days=RECEIPT_LOOKBACK_DAYS)).isoformat()
    words = ("合わせ", "合せ", "送信", "受付", "リクエスト", "申込", "申し込み")

    def read(table: str, cols: str, subject: str, day: str, where: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        try:
            while True:
                q = sb.table(table).select(cols).gte(day, since)
                if table == "comm_items":
                    q = q.eq("direction", "inbound")
                q = q.or_(",".join(f"{subject}.ilike.%{w}%" for w in words)).order("id")
                page = q.range(len(rows), len(rows) + 499).execute().data or []
                rows += page
                if len(page) < 500:
                    return rows
        except Exception as e:  # noqa: BLE001
            print(f"⚠️ 受付控えの照合: {where}を読めなかった（{type(e).__name__}）", file=sys.stderr)
            return rows

    out: list[tuple[str, str, str, set[str], str]] = []
    for r in read("comm_items", "id,subject,body_text,source_ref", "subject", "occurred_at", "やり取り台帳"):
        ref = r.get("source_ref") if isinstance(r.get("source_ref"), dict) else {}
        subject, body = str(r.get("subject") or ""), str(r.get("body_text") or "")
        if is_form_receipt(subject, body):
            out.append(("", subject, body, _domains_of(ref.get("from_email")), "やり取り台帳"))
    cols = "id,title,mail_from:summary_json->>from,reply_to:summary_json->>reply_to,snippet:summary_json->>snippet"
    for r in read("kurashift_re_deals", cols, "title", "first_seen_at", "取込済みメール"):
        subject, body = str(r.get("title") or ""), str(r.get("snippet") or "")
        if is_form_receipt(subject, body):
            out.append((str(r.get("id") or ""), subject, body,
                        _domains_of(r.get("mail_from"), r.get("reply_to")), "取込済みメール"))
    try:
        sb._jarvis_receipts = out
    except AttributeError:
        pass
    return out


def ledger_receipt_reason(
    sb: Any, deal: dict[str, Any], *, location: str = "", price_man: Any = None
) -> str:
    """同じ会社・同じ物件の受付控えが、やり取り台帳か取込済みメールにあれば理由。無ければ ""。

    会社＝差出人（返信先・掲載ページ）のドメインが同じ。物件＝掲載URLが控えの本文にある、または町名の全体が
    控えの本文にあり、番地・価格が食い違わない。117 が作った行は差出人が無いので掲載URLが頼り。
    会社だけ同じ時は外さない（問合せた会社から後で届く、別の物件の紹介を落とさないため）。
    読めない時は外さない（標準エラーに残す）。
    """
    from jarvis_kurashift_mail_not_listing import receipt_guard_on
    from jarvis_property_gate_precheck import (
        _norm_place, listing_url_of, parse_listing_facts, price_to_man, town_key,
    )

    sj = sj_of(deal)
    if sb is None or not receipt_guard_on() or owner_requeue_of(deal):
        return ""
    view = (sj.get("gate_precheck") or {}).get("view") if isinstance(sj.get("gate_precheck"), dict) else {}
    view = view if isinstance(view, dict) else {}
    location = location or str(view.get("location") or grok_of(deal).get("location") or "")
    if price_man in (None, ""):
        price_man = deal.get("price_man") or view.get("price_man")
    key, full, num = town_key(re.sub(r"\s*周辺の物件.*$", "", location))  # 掲載ページのボタンの文字を除く
    url = re.sub(r"^https?://(www\.)?|[?#].*$", "", listing_url_of(deal) or str(view.get("url") or "")).rstrip("/")
    if "/" not in url:  # トップページだけの URL は物件を指さない
        url = ""
    mine = _domains_of(sj.get("from"), sj.get("reply_to"))
    if url:
        mine.add(url.split("/")[0].lower())
    if not mine or not (key or url):
        return ""
    for did, subject, body, domains, where in _receipts_on_file(sb):
        if did == str(deal.get("id")) or not (mine & domains):
            continue
        hit = f"{RECEIPT_REASON}（同じ会社・同じ物件の受付控えが{where}にある）"
        if url and re.search(re.escape(url) + r"(?![\w-])", body):
            return hit
        place = _norm_place(f"{subject} {body}")
        if not full or full not in place:
            continue
        nums = re.findall(rf"{re.escape(full)}(\d+)", place)
        if num and nums and num not in nums:
            continue
        theirs = price_to_man(str(parse_listing_facts(f"{subject}\n{body}").get("price") or ""))
        try:
            ours = float(price_man) if price_man not in (None, "") else None
        except (TypeError, ValueError):
            ours = None
        if theirs is not None and ours is not None:
            if abs(theirs - ours) > max(1.0, ours * 0.01):
                continue
        elif not (num and num in nums):
            continue  # 価格も番地も照らせない時は「同じ物件」と言い切らない
        return hit
    return ""


def classify_lane(deal: dict[str, Any]) -> dict[str, Any]:
    """A / B / C 振分。Web 再調査しない。"""
    from jarvis_kurashift_re_inquiry_rules import evaluate_inquiry_candidate

    listen = listen_value(deal)
    action = inquiry_action(deal)
    inq = inquiry_status(deal)
    sj = sj_of(deal)
    g = grok_of(deal)
    ev = evaluate_inquiry_candidate(deal)
    has_to = bool(ev.get("has_to"))
    score = 0.0
    try:
        score = float(deal.get("match_score") or 0)
    except (TypeError, ValueError):
        score = 0.0

    land_disp = (
        g.get("land100_ratio")
        or g.get("land100")
        or sj.get("land100_ratio")
        or sj.get("land100")
        or "—"
    )
    haz_disp = g.get("hazard_eval") or sj.get("hazard_eval") or "—"
    three = [
        f"土地値: {land_disp}",
        f"ハザード: {haz_disp}",
        f"価格帯/スコア: {deal.get('price_man') or g.get('price_man') or '—'}万 / score={score}",
    ]

    # 自分の問合せの受付控え＝もう問合せ済み。117 代行分・聞く価値にかかわらず問合せ候補にしない（2026-12-27）
    rr = receipt_reason(deal)
    if rr:
        return {
            "lane": "C",
            "reason": rr,
            "reason_code": RECEIPT_CODE,
            "listen": listen,
            "inquiry_action": action,
            "inquiry_status": inq,
            "has_to": has_to,
            "tier3": False,
            "three_points": three,
            "eval": ev,
        }

    # 117 の代行分（source=orca）は A にせず必ず B（511 の送信前で止める。2026-12-05 決定）
    from jarvis_kurashift_re_inquiry_rules import is_orca_source

    if is_orca_source(deal):
        return {
            "lane": "B",
            "reason": "117代行（source=orca）は人ゲート",
            "listen": listen,
            "inquiry_action": action,
            "inquiry_status": inq,
            "has_to": has_to,
            "tier3": bool(ev.get("tier3")),
            "three_points": three,
            "eval": ev,
            "orca": True,
        }

    # 本人が「B で聞き直す」と決めた行（summary_json.owner_requeue）は、ふるい・聞く価値にかかわらず B。
    # 自動送信にはしない（Bカードの yes 待ち）。2026-12-09 松野さん決定（アイテム373）。
    rq = owner_requeue_of(deal)
    if rq:
        return {
            "lane": "B",
            "reason": f"本人が聞き直しを指定（{rq.get('reason') or '理由なし'}）",
            "reason_code": "owner_requeue",
            "listen": listen,
            "inquiry_action": action,
            "inquiry_status": inq,
            "has_to": has_to,
            "tier3": bool(ev.get("tier3")),
            "three_points": three,
            "eval": ev,
            "owner_requeue": rq,
        }

    # C: 保留・見送り・investigate_only
    if action == "investigate_only" or listen in ("保留", "見送り", "見送り候補"):
        return {
            "lane": "C",
            "reason": f"listen={listen or '—'} action={action or '—'}",
            "listen": listen,
            "inquiry_action": action,
            "inquiry_status": inq,
            "has_to": has_to,
            "tier3": bool(ev.get("tier3")),
            "three_points": three,
            "eval": ev,
        }

    base = {
        "listen": listen,
        "inquiry_action": action,
        "inquiry_status": inq,
        "has_to": has_to,
        "tier3": bool(ev.get("tier3")),
        "three_points": three,
        "eval": ev,
    }

    # A（送信しない）: ポータル送信済 → 返信待ち
    portal_sent = action == "portal_sent" or inq == "awaiting_reply" and (
        sj.get("s1_inquiry_action") == "portal_sent"
        or sj.get("portal_sent") is True
    )
    if listen == "聞く" and portal_sent:
        return {**base, "lane": "A", "reason": "portal_sent", "auto_send": False}

    # 聞く・送信待ち・handoff → ふるい線で A/B/C（2026-12-05 松野さん決定）
    if listen == "聞く" or inq == "awaiting_first_inquiry" or action == "kurashift_handoff":
        from jarvis_inquiry_sieve import decide_lane, evaluate_sieve, trial_status

        sv = evaluate_sieve(deal)
        ln, reason, code = decide_lane(sv)
        out = {**base, "lane": ln, "reason": reason, "reason_code": code, "sieve": sv}
        if ln != "A":
            return out
        if not has_to:
            return {**out, "lane": "B", "reason": "ふるい合格だが To 未解決", "reason_code": "sieve_pass_no_to"}
        tr = trial_status()
        if not tr.get("active"):
            return {
                **out,
                "lane": "B",
                "reason": f"ふるい合格・試し期間外のため提案（{tr.get('reason')}）",
                "reason_code": "sieve_pass_trial_off",
                "trial": tr,
            }
        return {**out, "auto_send": True, "trial": tr}

    return {
        "lane": "C",
        "reason": f"判定材料不足 listen={listen or '—'} inq={inq}",
        "listen": listen,
        "inquiry_action": action,
        "inquiry_status": inq,
        "has_to": has_to,
        "tier3": bool(ev.get("tier3")),
        "three_points": three,
        "eval": ev,
    }


def _clean_listing_url(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    # 「URL （注釈）」形式を落とす
    s = s.split("（")[0].split("(")[0].strip()
    try:
        from urllib.parse import parse_qs, urlparse

        u = urlparse(s)
        if u.hostname in ("www.google.com", "google.com") and u.path == "/url":
            q = (parse_qs(u.query).get("q") or [None])[0]
            if q:
                return str(q).strip()
    except Exception:
        pass
    return s


def judgment_rows(
    deal: dict[str, Any], *, max_cell: int = 120
) -> list[tuple[str, str]]:
    """Slack／詳細ページ共通の判断材料行（項目, 値）。"""
    g = grok_of(deal)
    sj = sj_of(deal)

    def pick(*keys: str, default: str = "—") -> str:
        for k in keys:
            v = g.get(k)
            if v is None or v == "":
                v = sj.get(k)
            if v is None or v == "":
                continue
            s = str(v).strip()
            if s:
                return s
        return default

    price = deal.get("price_man")
    if price is None:
        price = g.get("price_man")
    try:
        price_s = f"{int(round(float(price)))}万" if price is not None else "—"
    except (TypeError, ValueError):
        price_s = f"{price}万" if price is not None else "—"

    url = _clean_listing_url(pick("url", "listing_url", "inquiry_url", default=""))
    loc = pick("location")
    if loc == "—":
        loc = str(deal.get("area") or "—")
    lv = pick("listen_value")
    if lv == "—":
        lv = listen_value(deal) or "—"
    ia = pick("inquiry_action")
    if ia == "—":
        ia = inquiry_action(deal) or "—"
    value_s, ratio_s = _land_display(deal)
    y_num = _yield_pct_number(deal)
    y_s = (
        f"{f'{y_num:.2f}'.rstrip('0').rstrip('.')}%"
        if y_num is not None
        else "—"
    )
    rows: list[tuple[str, str]] = [
        ("所在", loc),
        ("価格", price_s),
        ("土地値", value_s or "—"),
        ("土地値率", ratio_s or "—"),
        ("表面利回り", y_s),
        ("土地", pick("land_area")),
        ("土地値倍率", pick("land100_ratio", "land100", "land_ratio")),
        ("土地評価(万)", pick("land_appraisal_man")),
        ("路線価手法", pick("land_method")),
        ("建物", pick("building")),
        ("ハザード総合", pick("hazard_eval")),
        ("洪水", pick("hazard_flood")),
        ("高潮", pick("hazard_storm_surge")),
        ("急傾斜", pick("hazard_landslide")),
        ("内水", pick("hazard_inland")),
        ("聞く/保留", lv),
        ("問合せ経路", ia),
        ("score", str(deal.get("match_score") if deal.get("match_score") is not None else "—")),
    ]
    if url:
        rows.append(("掲載URL", url))

    out: list[tuple[str, str]] = []
    for label, val in rows:
        v = val.replace("\n", " ").strip() or "—"
        if max_cell and len(v) > max_cell:
            v = v[: max_cell - 1] + "…"
        out.append((label, v))
    return out


_NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
_SCEN = re.compile(r"([\d,]+(?:\.\d+)?)\s*[（(]\s*([^）)]*)\s*[）)]")


def _first_number(raw: Any) -> float | None:
    m = _NUM.search(str(raw or ""))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _area_m2(raw: Any) -> float | None:
    """面積文字列を㎡へ。㎡表記優先、無ければ坪を㎡換算。"""
    s = str(raw or "")
    m = re.search(r"([\d,]+(?:\.\d+)?)\s*(?:㎡|m2|平米|m²)", s)
    if m:
        return float(m.group(1).replace(",", ""))
    m = re.search(r"([\d,]+(?:\.\d+)?)\s*坪", s)
    if m:
        return float(m.group(1).replace(",", "")) * 3.30578
    return _first_number(s)


_ROUTE_TSUBO_UNIT = re.compile(
    r"(?<![\d.,〜~－-])(\d+(?:\.\d+)?)\s*万円?\s*/\s*坪"
)
_ROUTE_TSUBO_LEAD = re.compile(
    r"^約?\s*(\d+(?:\.\d+)?)\s*[（(](?=[^）)]*(?:\d+\s*E|円\s*/\s*㎡))"
)


def _route_price_tsubo_man(raw: Any) -> float | None:
    """route_price_tsubo から万円/坪を取る。形が明確な時だけ（説明文・図番号・年号・㎡単価は None）。

    使う形: 「約4.8（91E=…）」「4.8（…円/㎡）」「…約4.8万/坪相当」「4.8万円/坪」、数字のみ。
    使わない: 先頭が「未確定」「（」の説明文、「1,234円/㎡」等の㎡単価。
    """
    s = str(raw or "").strip()
    if not s or s.startswith(("未確定", "（", "(")):
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s)
    m = _ROUTE_TSUBO_LEAD.match(s) or _ROUTE_TSUBO_UNIT.search(s)
    return float(m.group(1)) if m else None


def _scenarios(raw: Any) -> list[tuple[float, str]]:
    """「参考1,494（91E）／1,805（110E）」→ [(1494.0,'91E'), (1805.0,'110E')]。"""
    s = str(raw or "")
    out: list[tuple[float, str]] = []
    for num, tag in _SCEN.findall(s):
        try:
            out.append((float(num.replace(",", "")), tag.strip()))
        except ValueError:
            continue
    if not out:
        n = _first_number(s)
        if n is not None:
            out.append((n, ""))
    return out


def _ratio_scenarios(raw: Any) -> list[tuple[float, str]]:
    """率の欄。先頭（「参考」「約」を除く）が数字の時だけ率として読む。

    「算定不可」「未取得（…404…）」等の文章中の数字は率にしない。
    """
    s = str(raw or "").strip()
    if not re.match(r"^(?:参考|約|概ね)?\s*\d", s):
        return []
    return _scenarios(s)


def _land_display(deal: dict[str, Any]) -> tuple[str, str]:
    """(土地値の表示, 土地値率の表示)。無い項目は空文字。"""
    g = grok_of(deal)
    sj = sj_of(deal)

    def pick(*keys: str) -> str:
        for k in keys:
            v = g.get(k)
            if v in (None, ""):
                v = sj.get(k)
            if v not in (None, ""):
                return str(v).strip()
        return ""

    price = _first_number(
        deal.get("price_man")
        if deal.get("price_man") is not None
        else pick("price_man")
    )
    vals = _scenarios(pick("land_appraisal_man"))
    if not vals:  # 相続税路線価(万円/坪) × 面積(㎡) から算出
        rp = _route_price_tsubo_man(pick("route_price_tsubo"))
        area = _area_m2(pick("land_area"))
        if rp and area:
            vals = [(rp * area / 3.30578, "")]
    ratios = _ratio_scenarios(pick("land100_ratio", "land_ratio", "land100"))
    if not vals and ratios and price:  # 率しか無い時は価格×率で金額を逆算
        vals = [
            (price * (n / 100) if n >= 10 else price * n, t) for n, t in ratios
        ]

    value_s = "／".join(
        f"約{v:,.0f}万" + (f"（{t}）" if t else "") for v, t in vals
    )
    if price and vals:
        ratio_s = "／".join(f"{v / price * 100:.0f}%" for v, _ in vals)
    elif ratios:
        ratio_s = "／".join(
            f"{n * 100:.0f}%" if n < 10 else f"{n:.0f}%" for n, _ in ratios
        )
    else:
        ratio_s = ""
    return value_s, ratio_s


def land_value_lines(deal: dict[str, Any]) -> list[str]:
    """概要用: 土地値（相続税路線価×面積）と土地値率（＝土地値÷価格）。"""
    value_s, ratio_s = _land_display(deal)
    out: list[str] = []
    if value_s:
        out.append(f"• 土地値：{value_s}")
    if ratio_s:
        out.append(f"• 土地値率：{ratio_s}（＝土地値÷価格）")
    return out


def land_ratio_brief(deal: dict[str, Any]) -> str:
    _, ratio_s = _land_display(deal)
    return ratio_s.split("／")[0] if ratio_s else ""


def _is_apartment(deal: dict[str, Any]) -> bool:
    struct = str(deal.get("structure") or "")
    title = str(deal.get("title") or "")
    blob = f"{struct} {title}"
    return bool(re.search(r"AP|アパート|一棟|マンション|収益", blob, re.I))


def _yield_pct_number(deal: dict[str, Any]) -> float | None:
    """表面利回りを % 単位で返す（DBが 0.08 でも 8.0 でも可）。"""
    g = grok_of(deal)
    sj = sj_of(deal)
    raw = deal.get("yield_pct")
    if raw in (None, ""):
        for k in (
            "surface_yield_pct",
            "gross_yield_pct",
            "yield_pct",
            "表面利回り_%",
            "表面利回り",
        ):
            if g.get(k) not in (None, ""):
                raw = g.get(k)
                break
            if sj.get(k) not in (None, ""):
                raw = sj.get(k)
                break
    n = _first_number(raw)
    if n is None:
        return None
    return n * 100.0 if n < 1.5 else n


def _primary_land_ratio_pct(deal: dict[str, Any]) -> float | None:
    _, ratio_s = _land_display(deal)
    if not ratio_s:
        return None
    return _first_number(ratio_s.split("／")[0])


def land_eval_lines(deal: dict[str, Any]) -> list[str]:
    """土地値の評価（判断に使う段落）。"""
    g = grok_of(deal)
    sj = sj_of(deal)
    value_s, ratio_s = _land_display(deal)
    method = str(g.get("land_method") or sj.get("land_method") or "").strip()
    route = str(g.get("route_price_tsubo") or sj.get("route_price_tsubo") or "").strip()
    land100 = str(g.get("land100") or sj.get("land100") or "").strip()
    appraisal_note = str(g.get("land_appraisal_man") or "").strip()
    is_ap = _is_apartment(deal)
    threshold = 150.0 if is_ap else 100.0
    kind = "AP（目安150%前後）" if is_ap else "戸建（目安100%超）"
    primary = _primary_land_ratio_pct(deal)

    lines = ["*■ 土地値の評価*"]
    if value_s:
        lines.append(f"• 評価額：{value_s}")
    else:
        lines.append("• 評価額：—（路線価×面積が取れていない）")
    if ratio_s:
        lines.append(f"• 土地値率：{ratio_s}（＝土地値÷価格）")
    else:
        lines.append("• 土地値率：—")
    lines.append(f"• 判定基準：{kind}")
    if primary is not None:
        if primary >= threshold:
            verdict = f"クリア（{primary:.0f}% ≥ {threshold:.0f}%）→ 積算で価格を説明しやすい"
        elif primary >= threshold * 0.85:
            verdict = f"惜しい（{primary:.0f}%／基準{threshold:.0f}%）→ 交渉・補正で届くか確認"
        else:
            verdict = f"未達（{primary:.0f}% ＜ {threshold:.0f}%）→ 土地値だけでは弱い"
        lines.append(f"• 判定：{verdict}")
    elif land100:
        lines.append(f"• 判定（Grok）：{land100}")
    else:
        lines.append("• 判定：材料不足（率・判定が無い）")
    if method or route:
        extra = method or "—"
        if route:
            extra += f"／路線価 {route}万/坪"
        lines.append(f"• 手法：{extra}")
    if "擁壁" in appraisal_note or "高台" in appraisal_note or "補正" in appraisal_note:
        # 長文は切る
        note = appraisal_note
        if "※" in note:
            note = "※" + note.split("※", 1)[1]
        if len(note) > 80:
            note = note[:79] + "…"
        lines.append(f"• 注意：{note}")
    return lines


def _fmt_pct(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".") + "%"


def _annual_rent_man(deal: dict[str, Any]) -> float | None:
    g = grok_of(deal)
    sj = sj_of(deal)
    for src in (g, sj):
        for k in (
            "annual_rent_man",
            "満室年収_万",
            "満室想定年収_万",
            "rent_annual_man",
            "満室年収",
        ):
            v = src.get(k)
            if v not in (None, ""):
                n = _first_number(v)
                if n is not None:
                    return n
    return None


def _yield_info_dict(deal: dict[str, Any]) -> dict[str, Any]:
    sj = sj_of(deal)
    yi = sj.get("yield_info")
    return dict(yi) if isinstance(yi, dict) else {}


def _yield_estimate(deal: dict[str, Any]) -> tuple[str, str, str]:
    """(想定利回り表示, 想定家賃表示, 出典)。無ければ空文字。"""
    g = grok_of(deal)
    sj = sj_of(deal)
    yi = _yield_info_dict(deal)
    is_est = (
        str(yi.get("type") or "") == "estimated"
        or bool(yi.get("yield_range"))
        or bool(yi.get("monthly_rent_range"))
    )
    rng = str(yi.get("yield_range") or "").strip()
    rent = str(yi.get("monthly_rent_range") or "").strip()
    src = str(yi.get("source") or "").strip()
    if not is_est:
        rng = ""
    if not rng and is_est and yi.get("yield_pct") not in (None, ""):
        n = _first_number(yi.get("yield_pct"))
        if n is not None:
            rng = _fmt_pct(n)
    if not rng:  # 満室年収（想定）から
        ann = _annual_rent_man(deal)
        price = _first_number(
            deal.get("price_man")
            if deal.get("price_man") is not None
            else (g.get("price_man") or sj.get("price_man"))
        )
        if ann and price:
            rng = _fmt_pct(ann / price * 100)
            if not rent:
                rent = f"{ann / 12:.1f}万/月（満室年収{ann:g}万）"
    return rng, rent, src


def _yield_withheld(deal: dict[str, Any]) -> str:
    """想定利回りを出さない理由（114 の調べで「戸数不明のため出さない」等にした時）。"""
    yi = _yield_info_dict(deal)
    return str(yi.get("note") or "") if str(yi.get("type") or "") == "withheld" else ""


def _yield_summary_line(deal: dict[str, Any]) -> str:
    surf = _yield_pct_number(deal)
    est, _, _ = _yield_estimate(deal)
    left = f"表面 {_fmt_pct(surf)}" if surf is not None else "表面 —"
    held = _yield_withheld(deal)
    right = f"想定 {est}" if est else (f"想定 —（{held}）" if held else "想定 —")
    return f"• 利回り：{left} ／ {right}"


def yield_eval_lines(deal: dict[str, Any]) -> list[str]:
    """利回りの評価: ①マイソク賃料ベース（表面）と②独自調査ベース（想定）。"""
    g = grok_of(deal)
    sj = sj_of(deal)
    yi = _yield_info_dict(deal)
    price = _first_number(
        deal.get("price_man")
        if deal.get("price_man") is not None
        else (g.get("price_man") or sj.get("price_man"))
    )
    is_ap = _is_apartment(deal)
    gate = 8.0 if is_ap else 10.0
    kind = "AP（目安≥8%）" if is_ap else "戸建（目安≥10%）"

    surf = _yield_pct_number(deal)
    surf_rent = ""
    mr = yi.get("monthly_rent_yen")
    if mr not in (None, ""):
        m = _first_number(mr)
        if m:
            surf_rent = f"（家賃 {m / 10000:.1f}万/月）"
    elif surf is not None and price:
        surf_rent = f"（家賃 約{price * surf / 100 / 12:.1f}万/月・逆算）"

    est_rng, est_rent, est_src = _yield_estimate(deal)

    target = str(
        g.get("negotiate_target")
        or g.get("交渉後ターゲット")
        or sj.get("negotiate_target")
        or ""
    ).strip()
    repay = str(
        g.get("debt_service_note")
        or g.get("返済比率メモ")
        or sj.get("debt_service_note")
        or ""
    ).strip()
    reason = str(g.get("reason_line") or sj.get("reason_line") or "").strip()

    lines = ["*■ 利回り*"]
    lines.append(
        f"• 表面（マイソク賃料）：{_fmt_pct(surf)}{surf_rent}"
        if surf is not None
        else "• 表面（マイソク賃料）：未記載"
    )
    held = _yield_withheld(deal)
    if est_rng:
        extra = f"｜想定家賃 {est_rent}" if est_rent else ""
        if est_rent and re.search(r"÷|×", est_rent):  # 114 が戸数×家賃・レントロールで計算し直した時は式をそのまま
            extra = f"｜{est_rent}"
        src = f"｜{est_src}" if est_src else ""
        lines.append(f"• 想定（独自調査）：{est_rng}{extra}{src}")
    elif held:
        lines.append(f"• 想定（独自調査）：出さない（{held}）")
    else:
        lines.append("• 想定（独自調査）：未取得（S3需給／ペルソナ待ち）")
    lines.append(f"• 聞くゲート：{kind}")

    v = _first_number(est_rng) if est_rng else surf
    label = "想定" if est_rng else "表面"
    if v is not None:
        if v >= gate:
            lines.append(f"• 判定：クリア（{label} {_fmt_pct(v)} ≥ {gate:g}%）")
        elif v >= gate - 1.5:
            lines.append(
                f"• 判定：惜しい（{label} {_fmt_pct(v)}／基準{gate:g}%）→ 賃料・価格交渉で届くか"
            )
        else:
            lines.append(
                f"• 判定：未達（{label} {_fmt_pct(v)} ＜ {gate:g}%）→ 利回り単体では弱い"
            )
    else:
        lines.append(
            "• 判定：材料不足（賃料・利回りが無い。古家・更地寄りは土地値側を優先）"
        )
    if target:
        lines.append(f"• 交渉後ターゲット：{target}")
    if repay:
        lines.append(f"• 返済メモ：{repay[:90]}")
    if reason and ("利回" in reason or "賃料" in reason or "年収" in reason):
        lines.append(f"• 理由：{reason[:100]}")
    return lines


def format_judgment_card(
    deal: dict[str, Any], rows: list[tuple[str, str]]
) -> list[str]:
    """モバイル優先の判断材料カード（等幅表を使わず、iPhone で折返しても崩れない）。"""
    d: dict[str, str] = {}
    for label, val in rows:
        d[label] = (val or "").replace("\n", " ").strip() or "—"

    summary = ["*■ 概要*"]
    if "価格" in d:
        summary.append(f"• 価格：{d['価格']}")
    if "土地値率" in d and d["土地値率"] != "—":
        summary.append(f"• 土地値率：{d['土地値率']}（＝土地値÷価格）")
    summary.append(_yield_summary_line(deal))
    if "所在" in d:
        summary.append(f"• 所在：{d['所在']}")

    land = land_eval_lines(deal)
    yld = yield_eval_lines(deal)

    prop = ["*■ 物件*"]
    for label in ("土地", "建物"):
        if label in d and d[label] != "—":
            prop.append(f"• {label}：{d[label]}")

    risk = hazard_eval_lines(deal, d)

    tail = ["*■ 判定材料*"]
    tail += [f"• {k}：{d[k]}" for k in ("聞く/保留", "問合せ経路", "score") if k in d]
    if d.get("掲載URL"):
        tail.append(f"• 掲載URL：{d['掲載URL']}")

    sections = [summary, land, yld, prop, risk] + ([tail] if len(tail) > 1 else [])
    lines: list[str] = []
    for i, sec in enumerate(sections):
        if i:
            lines.append("")
        lines += sec
    return lines


def hazard_eval_lines(
    deal: dict[str, Any], row_map: dict[str, str] | None = None
) -> list[str]:
    """ハザード節。未調査／部分／完了をステータスで明示（—だけの羅列を避ける）。"""
    g = grok_of(deal)
    sj = sj_of(deal)
    d = row_map or {}

    def _v(*keys: str) -> str:
        for k in keys:
            if k in d and d[k] not in ("", "—", "None"):
                return d[k]
        for k in keys:
            for src in (g, sj):
                v = src.get(k)
                if v not in (None, "", "—"):
                    return str(v).strip()
        return ""

    # judgment_rows ラベル ↔ grok キー
    eval_s = _v("ハザード総合", "hazard_eval")
    flood = _v("洪水", "hazard_flood")
    storm = _v("高潮", "hazard_storm_surge")
    slide = _v("急傾斜", "hazard_landslide")
    inland = _v("内水", "hazard_inland")
    survey = _v("hazard_survey_url")
    basis = _v("hazard_basis_url")
    parts = [x for x in (flood, storm, slide, inland) if x]
    lines = ["*■ ハザード（足切り・先に確認）*"]

    if eval_s:
        status = f"調査済（総合={eval_s}）"
        if eval_s.upper() == "OK" or eval_s == "問題なし":
            status += " → ハザード足切りは通過"
        elif "除外" in eval_s:
            status += " → 原則見送り候補"
        elif "注意" in eval_s or "要確認" in eval_s:
            status += " → 番地確定後に再確認推奨"
        lines.append(f"• ステータス：{status}")
        lines.append(f"• 総合：{eval_s}")
        if parts:
            lines.append(
                "• 個別："
                + "・".join(
                    f"{lab}={val}"
                    for lab, val in (
                        ("洪水", flood),
                        ("高潮", storm),
                        ("急傾斜", slide),
                        ("内水", inland),
                    )
                    if val
                )
            )
    elif parts:
        lines.append(
            "• ステータス：部分のみ（総合判定なし。個別項目だけ取込済み）"
        )
        lines.append(
            "• 個別："
            + "・".join(
                f"{lab}={val}"
                for lab, val in (
                    ("洪水", flood),
                    ("高潮", storm),
                    ("急傾斜", slide),
                    ("内水", inland),
                )
                if val
            )
        )
        lines.append("• 次：総合評価（OK/注意/除外）がレポートに無い → 番地確定後に再調査")
    else:
        # 土地等はあるがハザードが空＝レポートに節が無かった／取込漏れ
        has_land = bool(
            g.get("land_appraisal_man")
            or g.get("land100_ratio")
            or sj.get("land_appraisal_man")
        )
        if has_land:
            lines.append(
                "• ステータス：*未着*（土地値はあるが、Grok調査にハザード項目が無い）"
            )
            lines.append(
                "• 意味：調べて「なし」ではなく、*レポート未記載／取込漏れ*の可能性"
            )
        else:
            lines.append("• ステータス：*未調査*（ハザード材料そのものが無い）")
        lines.append(
            "• 方針：基本はハザードを先に確認。Yes前に重ねるハザードマップ再確認を推奨"
        )
        lines.append(
            "• 参照：https://disaportal.gsi.go.jp/maps/"
        )
    if survey:
        lines.append(f"• 調査URL：{survey[:90]}")
    if basis and basis != survey:
        lines.append(f"• 根拠URL：{basis[:90]}")
    return lines


def prior_flag_lines(pre: dict[str, Any]) -> list[str]:
    """Bカードの題名のすぐ下に出す「⚠️ 同じ物件は ○/○ に見送り済み」と、記録にある理由の1行。"""
    flag = str(pre.get("prior_flag") or "").strip()
    if not flag:
        return []
    prior = pre.get("prior") or {}
    who = str(prior.get("who") or pre.get("prior_who") or "").strip()
    reason = re.sub(r"\s+", " ", str(prior.get("reason") or pre.get("prior_reason") or "")).strip()
    out = [f"⚠️ *{flag}*" + (f"（{who}）" if who else "") + "　くわしくは下の「これまでのやり取り」"]
    if reason:
        out.append(f"　前の理由：{reason[:80]}")
    return out


def format_b_card(
    deal: dict[str, Any],
    lane: dict[str, Any],
    *,
    include_action_links: bool = True,
    pre: dict[str, Any] | None = None,
) -> str:
    """#consult Bカード。コードブロック表は使わない（モバイル崩れ防止）。

    include_action_links=False のとき本文は判断材料のみ（ボタンは Block Kit）。
    pre は「最低限の調べ」（jarvis_property_gate_precheck.run_precheck）の結果。あれば、空の欄を
    調べで取れた値で埋めて見せ、取れなかった物・やり取り・案の節を足す（DB の行と振分は変えない）。
    """
    deal_id = str(deal["id"])
    title = str(deal.get("title") or "物件")[:80]
    title_disp = title.replace("[Grok調査]", "").strip() or title
    pre_lines: list[str] = []
    flag_lines: list[str] = []
    dt_lines: list[str] = []
    head = "【114・物件一次判定】Bレーン（要人判断）— 要あなたの判断"
    if pre:
        from jarvis_property_gate_precheck import card_sections, deal_type_line, view_deal

        if pre.get("deal_type"):  # 元付か（12/24 松野さん「元付との調整のほうが確度高い」）。判断軸のすぐ下に1行
            dt_lines = [f"*取引態様*　{deal_type_line(pre['deal_type'], short=True)}"]

        deal = view_deal(deal, pre)
        pre_lines = [*card_sections(pre), ""]
        if pre.get("prior_flag"):  # 同じ物件の前の判断（見送り・問合せ済み）は題名のすぐ下で目立たせる
            flag_lines = prior_flag_lines(pre)
        if not pre.get("sufficient"):
            head = "【114・物件一次判定】Bレーン（要人判断）— 材料不足：まず紹介元へ聞く案"
    rows = judgment_rows(deal, max_cell=160)
    # 建物はカードでは短く（全文は詳細HTML）
    for i, (lab, val) in enumerate(rows):
        if lab == "建物" and " · " in val:
            rows[i] = (lab, val.split(" · ")[0].strip())
            break
    # 先頭に土地値率・利回りの一行サマリ（スクロール前に判断軸が見える）
    rb = land_ratio_brief(deal)
    y = _yield_pct_number(deal)
    y_s = _fmt_pct(y) if y is not None else "未記載"
    est_rng, _, _ = _yield_estimate(deal)
    held = _yield_withheld(deal)
    y_all = f"表面 {y_s}" + (f" ／ 想定 {est_rng}" if est_rng else (f" ／ 想定 —（{held}）" if held else ""))
    land_s = rb or "未記載"
    # ハザード一行サマリ
    haz_lines = hazard_eval_lines(deal)
    haz_status = "—"
    for ln in haz_lines:
        if ln.startswith("• ステータス："):
            haz_status = ln.replace("• ステータス：", "").strip()
            break
    lines = [
        head,
        "調査=Grok S1 → 振分=114 → Yes後=511 ／ ※BotチャットでもCursorでもない",
        "",
        f"*{title_disp}*",
        *flag_lines,
        f"理由：{lane.get('reason')} ・ listen={lane.get('listen') or '—'}",
        f"*判断軸*　土地値率 {land_s} ／ 利回り {y_all}",
        f"*ハザード*　{haz_status}",
        *dt_lines,
        "",
        *pre_lines,
        *format_judgment_card(deal, rows),
        "",
        "*■ 判断*",
        "下のボタンで問合せ送信（Yes）／見送り（No）。押し間違え防止のため間を空けています。",
    ]
    if include_action_links:
        lines += [
            "",
            f"✅ <{action_url(deal_id, 'yes')}|問合せする（Yes）>",
            "",
            f"🚫 <{action_url(deal_id, 'no')}|見送り（No）>",
        ]
    lines += [
        "",
        f"🔎 <{deal_url(deal_id)}|表で全部見る（ログイン不要・推奨）>",
        "",
        "（このスレに `Yes` / `No` と返信でもOK）",
    ]
    return "\n".join(lines)


def format_a_line(deal: dict[str, Any], lane: dict[str, Any]) -> str:
    """#report A報告（詳細）。Cの羅列よりこちらを読む想定（2026-10-17 松野）。"""
    deal_id = str(deal["id"])
    title = str(deal.get("title") or "物件")[:80]
    title_disp = title.replace("[Grok調査]", "").strip() or title
    rows = judgment_rows(deal, max_cell=160)
    for i, (lab, val) in enumerate(rows):
        if lab == "建物" and " · " in val:
            rows[i] = (lab, val.split(" · ")[0].strip())
            break
    rb = land_ratio_brief(deal)
    y = _yield_pct_number(deal)
    y_s = _fmt_pct(y) if y is not None else "未記載"
    est_rng, _, _ = _yield_estimate(deal)
    y_all = f"表面 {y_s}" + (f" ／ 想定 {est_rng}" if est_rng else "")
    land_s = rb or "未記載"
    haz_status = "—"
    for ln in hazard_eval_lines(deal):
        if ln.startswith("• ステータス："):
            haz_status = ln.replace("• ステータス：", "").strip()
            break
    reason = str(lane.get("reason") or "—")
    next_step = (
        "ポータル送信済 → 返信待ち（511は送らない）"
        if reason == "portal_sent"
        else "511 が第一問合せを自動準備（要送信ジョブ）"
        if lane.get("auto_send")
        else "511／Tier 側へ自動進行"
    )
    lines = [
        "【114・物件一次判定】Aレーン（自動進行）— 判断不要（ここを読む）",
        "調査=Grok S1 → 振分=114 → 次=511 ／ ※人の Yes/No は不要",
        "",
        f"*{title_disp}*",
        f"理由：{reason} ・ listen={lane.get('listen') or '—'}",
        f"*判断軸*　土地値率 {land_s} ／ 利回り {y_all}",
        f"*ハザード*　{haz_status}",
        "",
        *format_judgment_card(deal, rows),
        "",
        f"*■ 次の一手*　{next_step}",
        f"🔎 <{deal_url(deal_id)}|表で全部見る（ログイン不要）>",
    ]
    return "\n".join(lines)


def _c_reason_bucket(lane: dict[str, Any]) -> str:
    listen = str(lane.get("listen") or "")
    reason = str(lane.get("reason") or "")
    action = str(lane.get("inquiry_action") or "")
    if lane.get("reason_code") == RECEIPT_CODE:
        return RECEIPT_REASON
    if listen in ("見送り", "見送り候補") or "見送り" in reason:
        return "見送り"
    if listen == "保留" or "保留" in reason:
        return "保留"
    if action == "investigate_only" or "investigate_only" in reason:
        return "調査のみ"
    if "判定材料不足" in reason:
        return "判定材料不足"
    if "物件ではない" in reason:
        return "物件ではない"
    if "まとめメール" in reason:
        return "まとめメール"
    if "材料不足" in reason:
        return "材料不足（聞く下書きあり）"
    return "その他"


def format_c_digest(
    items: list[tuple[dict[str, Any], dict[str, Any]]],
    *,
    detail: bool = False,
) -> str:
    """#report Cサマリ（報告のみレーン）。既定は件数のみ（羅列しない）。detail=True で旧タイトル列挙。"""
    from collections import Counter

    buckets = Counter(_c_reason_bucket(lane) for _, lane in items)
    order = ("見送り", "保留", "調査のみ", "判定材料不足", RECEIPT_REASON, "物件ではない", "まとめメール", "材料不足（聞く下書きあり）", "その他")
    lines = [
        f"【114・物件一次判定】Cレーン（報告のみ・見送り等）サマリ（{now_jst_date()}・{len(items)}件）",
        "人判断不要・一覧は読まなくてよい。詳細が必要なら deals／ログへ。",
        "内訳: "
        + "／".join(f"{k} {buckets[k]}" for k in order if buckets.get(k)),
    ]
    if detail:
        lines.append("")
        lines.append("（詳細モード）")
        for deal, lane in items[:30]:
            lines.append(
                f"・{str(deal.get('title') or '')[:40]} "
                f"[{lane.get('listen') or '—'}] {lane.get('reason')}"
            )
        if len(items) > 30:
            lines.append(f"…他 {len(items) - 30} 件")
    return "\n".join(lines)


# --- 保留リマインド・問合せ履歴 -------------------------------------------

EVENT_LABEL = {
    "created": "登録",
    "status_change": "状態変更",
    "inquiry_sent": "問合せ送信",
    "inquiry_reply": "返信受信",
    "grok_applied": "Grok反映",
    "grok_handoff_sent": "KURASHIFTへ引継ぎ",
    "grok_handoff_ready": "引継ぎ準備",
    "review_confirm": "確認",
    "review_pass": "見送り",
    "note": "メモ",
}

_OPEN_DECISIONS = ("yes", "no", "sent", "skipped")


def inquiry_done(deal: dict[str, Any]) -> bool:
    """問合せ送信済み／判断済み（＝リマインド対象外）か。"""
    sj = sj_of(deal)
    if sj.get("inquiry_sent_at"):
        return True
    if str(deal.get("status") or "") in ("passed", "archived"):
        return True
    gate = sj.get("property_gate") if isinstance(sj.get("property_gate"), dict) else {}
    if str(gate.get("decision") or "") in ("yes", "no", "sent"):
        return True
    return inquiry_status(deal) in ("sending", "awaiting_reply", "has_reply")


def fetch_deals_by_ids(sb: Any, ids: list[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    uniq = [i for i in dict.fromkeys(ids) if i]
    for i in range(0, len(uniq), 100):
        try:
            r = (
                sb.table("kurashift_re_deals")
                .select("*")
                .in_("id", uniq[i : i + 100])
                .execute()
            )
        except Exception:
            continue
        for d in r.data or []:
            out[str(d.get("id"))] = d
    return out


def reconcile_pending(
    sb: Any, st: dict[str, Any]
) -> tuple[dict[str, int], dict[str, dict[str, Any]]]:
    """保留B のうち「問合せ済み」「重複」を decision 付与で除外（履歴は消さない）。"""
    deals = st.setdefault("deals", {})
    ids = [
        did
        for did, d in deals.items()
        if ((d or {}).get("b_card_posted_at") or (d or {}).get("b_deferred_at"))
        and (d or {}).get("decision") not in _OPEN_DECISIONS
    ]
    deal_map = fetch_deals_by_ids(sb, ids)
    cleaned = {"already_inquired": 0, "duplicate": 0, "receipt": 0}
    for did in ids:
        cur = dict(deals.get(did) or {})
        deal = deal_map.get(did)
        if deal is None:
            continue
        if inquiry_done(deal):
            gate = sj_of(deal).get("property_gate")
            dec = str(gate.get("decision") or "") if isinstance(gate, dict) else ""
            cur["decision"] = dec if dec in ("yes", "no", "sent") else "sent"
            cur["cleaned_reason"] = "already_inquired"
            cur["cleaned_at"] = now_iso()
            deals[did] = cur
            cleaned["already_inquired"] += 1
            continue
        # 受付控えは decision を付けない（止めれば・本人が聞き直しを指定すれば、次の回に保留へ戻る）
        rr = receipt_reason(deal) or ledger_receipt_reason(sb, deal)
        if rr:
            if cur.get("cleaned_reason") != RECEIPT_CODE:
                cur.update(cleaned_reason=RECEIPT_CODE, cleaned_note=rr, cleaned_at=now_iso())
                deals[did] = cur
                cleaned["receipt"] += 1
                print(f"保留から外した: {did} {rr}")
            continue
        if cur.get("cleaned_reason") == RECEIPT_CODE:
            for k in ("cleaned_reason", "cleaned_note", "cleaned_at"):
                cur.pop(k, None)
            deals[did] = cur
            print(f"保留へ戻した: {did}（受付控えの扱いが外れた）")
        fp = deal_fp_key(deal)
        if fp:
            prev = (st.get("by_fp") or {}).get(fp) or {}
            if prev.get("decision") in _OPEN_DECISIONS and str(prev.get("deal_id")) != did:
                cur["decision"] = "skipped"
                cur["cleaned_reason"] = "duplicate"
                cur["cleaned_at"] = now_iso()
                deals[did] = cur
                cleaned["duplicate"] += 1
    return cleaned, deal_map


def pending_b_items(
    sb: Any,
    st: dict[str, Any],
    *,
    min_age_hours: float = 12.0,
    deal_map: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """未判断のBカード（古い順）。min_age_hours 未満の新着は除く。"""
    deals = st.get("deals") or {}
    rows = [
        (did, d)
        for did, d in deals.items()
        if ((d or {}).get("b_card_posted_at") or (d or {}).get("b_deferred_at"))
        and (d or {}).get("decision") not in _OPEN_DECISIONS
    ]
    if deal_map is None:
        deal_map = fetch_deals_by_ids(sb, [did for did, _ in rows])
    cutoff = datetime.now(timezone.utc) - timedelta(hours=min_age_hours)
    items: list[dict[str, Any]] = []
    for did, d in rows:
        deal = deal_map.get(did)
        if deal is None or inquiry_done(deal):
            continue
        if (d or {}).get("cleaned_reason") == RECEIPT_CODE or receipt_reason(deal):
            continue
        ts = str(
            (d or {}).get("b_card_posted_at") or (d or {}).get("b_deferred_at") or ""
        )
        try:
            posted = datetime.fromisoformat(ts)
        except ValueError:
            posted = None
        if posted is not None and posted.tzinfo is None:
            posted = posted.replace(tzinfo=timezone.utc)
        if posted is not None and posted > cutoff:
            continue
        items.append(
            {"deal_id": did, "deal": deal, "posted_at": ts, "reason": (d or {}).get("reason")}
        )
    items.sort(key=lambda x: x["posted_at"])
    return items


def format_reminder(
    items: list[dict[str, Any]],
    *,
    cleaned: dict[str, int] | None = None,
    date_str: str | None = None,
    limit: int = 10,
) -> str:
    date_str = date_str or now_jst_date()
    lines = [
        f"【物件進行ゲート】保留リマインド（{date_str}・{len(items)}件）",
        "未判断のBカードです（古い順）。Yes/No をお願いします。",
        "",
    ]
    for i, it in enumerate(items[:limit], 1):
        deal = it["deal"]
        did = str(deal["id"])
        title = str(deal.get("title") or "物件")[:60]
        rb = land_ratio_brief(deal)
        meta = f"｜土地値率 {rb}" if rb else ""
        lines.append(f"{i}) {title}")
        blocked = send_blocked_line(deal)
        if blocked:
            lines.append(f"   ⚠️ {blocked}")
        lines.append(f"   理由：{it.get('reason') or '—'}{meta}")
        lines.append(
            f"   ✅ <{action_url(did, 'yes')}|問合せYes> ／ "
            f"🚫 <{action_url(did, 'no')}|見送りNo> ／ "
            f"🔎 <{deal_url(did)}|全文>"
        )
    if len(items) > limit:
        lines.append(f"…他 {len(items) - limit} 件")
    if cleaned:
        parts = []
        if cleaned.get("already_inquired"):
            parts.append(f"問合せ済み {cleaned['already_inquired']}")
        if cleaned.get("duplicate"):
            parts.append(f"重複 {cleaned['duplicate']}")
        if cleaned.get("receipt"):
            parts.append(f"{RECEIPT_REASON} {cleaned['receipt']}")
        if parts:
            lines += ["", "（保留から外したもの: " + "／".join(parts) + "）"]
    return "\n".join(lines)


def fetch_deal_events(sb: Any, deal_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
    try:
        r = (
            sb.table("kurashift_re_deal_events")
            .select("event_type,actor,summary,occurred_at,payload")
            .eq("deal_id", deal_id)
            .order("occurred_at", desc=True)
            .limit(limit)
            .execute()
        )
        return list(r.data or [])
    except Exception:
        return []


def format_event_line(e: dict[str, Any]) -> str:
    t = str(e.get("occurred_at") or "")
    try:
        t = datetime.fromisoformat(t).astimezone(JST).strftime("%m-%d %H:%M")
    except ValueError:
        t = t[:16]
    label = EVENT_LABEL.get(str(e.get("event_type")), str(e.get("event_type")))
    src = str(e.get("actor") or "")
    summ = str(e.get("summary") or "").replace("\n", " ").strip()
    out = f"・{t} {label}"
    if src:
        out += f"（{src}）"
    if summ:
        out += f" {summ}"
    return out


def deal_fp_key(deal: dict[str, Any]) -> str:
    try:
        from jarvis_kurashift_re_deal_dedupe_merge import deal_fingerprint

        return deal_fingerprint(deal) or ""
    except Exception:
        return str(deal.get("property_fingerprint") or "")


def already_gated(
    st: dict[str, Any],
    deal_id: str,
    lane: str,
    *,
    deal: dict[str, Any] | None = None,
) -> bool:
    d = (st.get("deals") or {}).get(deal_id) or {}
    if d.get("decision") in ("yes", "no", "sent", "skipped"):
        return True
    if lane == "B" and d.get("b_card_posted_at"):
        return True
    if lane == "A" and d.get("a_done_at"):
        return True
    # 同一 fingerprint の別 deal が既に B 投稿済みなら再掲しない
    if lane == "B" and deal is not None:
        fp = deal_fp_key(deal)
        if fp:
            prev = (st.get("by_fp") or {}).get(fp) or {}
            if prev.get("b_card_posted_at") or prev.get("decision") in (
                "yes",
                "no",
                "sent",
            ):
                return True
        sj = sj_of(deal)
        gate = sj.get("property_gate") if isinstance(sj.get("property_gate"), dict) else {}
        if gate.get("decision") in ("yes", "no", "sent"):
            return True
        if sj.get("inquiry_sent_at") or inquiry_status(deal) in (
            "awaiting_reply",
            "has_reply",
            "sending",
        ):
            return True
    return False


def mark_deal_state(
    st: dict[str, Any],
    deal_id: str,
    *,
    deal: dict[str, Any] | None = None,
    **fields: Any,
) -> None:
    deals = st.setdefault("deals", {})
    cur = dict(deals.get(deal_id) or {})
    cur.update(fields)
    cur["updated_at"] = now_iso()
    if deal is not None:
        fp = deal_fp_key(deal)
        if fp:
            cur["fingerprint"] = fp
            by_fp = st.setdefault("by_fp", {})
            fp_cur = dict(by_fp.get(fp) or {})
            fp_cur.update(fields)
            fp_cur["deal_id"] = deal_id
            fp_cur["updated_at"] = cur["updated_at"]
            by_fp[fp] = fp_cur
    deals[deal_id] = cur


def fetch_gate_candidates(sb: Any, *, limit: int = 80) -> list[dict[str, Any]]:
    """Grok 由来・送信待ち近傍の deals。"""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for status in ("awaiting_first_inquiry", "awaiting_grok", "none", "draft"):
        try:
            resp = (
                sb.table("kurashift_re_deals")
                .select("*")
                .eq("inquiry_status", status)
                .order("updated_at", desc=True)
                .limit(limit)
                .execute()
            )
        except Exception:
            continue
        for r in resp.data or []:
            rid = str(r.get("id") or "")
            if not rid or rid in seen:
                continue
            seen.add(rid)
            rows.append(r)
    # source mail_grok も拾う
    try:
        resp = (
            sb.table("kurashift_re_deals")
            .select("*")
            .eq("source", "mail_grok")
            .order("updated_at", desc=True)
            .limit(limit)
            .execute()
        )
        for r in resp.data or []:
            rid = str(r.get("id") or "")
            if rid and rid not in seen:
                seen.add(rid)
                rows.append(r)
    except Exception:
        pass
    return rows


def _today_start_utc_iso() -> str:
    today = datetime.now(JST).replace(hour=0, minute=0, second=0, microsecond=0)
    return today.astimezone(timezone.utc).isoformat()


def _days_ago_start_utc_iso(days: int) -> str:
    start = datetime.now(JST).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
        days=days
    )
    return start.astimezone(timezone.utc).isoformat()


def _inquiry_jobs_since(sb: Any, since_iso: str) -> list[dict[str, Any]]:
    resp = (
        sb.table("kurashift_jobs")
        .select("id, status, payload")
        .eq("job_type", "re_deal_inquiry_send")
        .in_("status", ["queued", "running", "succeeded"])
        .gte("created_at", since_iso)
        .limit(1000)
        .execute()
    )
    return list(resp.data or [])


def _is_auto_job(j: dict[str, Any]) -> bool:
    p = j.get("payload") if isinstance(j.get("payload"), dict) else {}
    return bool(p.get("auto"))


def count_today_inquiry_jobs(sb: Any) -> int:
    """今日（JST）積まれた第一問合せジョブ数（失敗・取消を除く）。経路をまとめて数える。"""
    return len(_inquiry_jobs_since(sb, _today_start_utc_iso()))


def count_auto_inquiry_jobs(sb: Any) -> tuple[int, int]:
    """自動分（payload.auto）の (今日, 直近7日) 件数。JST の今日を含む7日。"""
    today = [j for j in _inquiry_jobs_since(sb, _today_start_utc_iso()) if _is_auto_job(j)]
    week = [j for j in _inquiry_jobs_since(sb, _days_ago_start_utc_iso(6)) if _is_auto_job(j)]
    return len(today), len(week)


def daily_send_cap() -> int:
    from jarvis_kurashift_re_inquiry_rules import load_config

    try:
        return int((load_config() or {}).get("daily_send_cap") or 5)
    except (TypeError, ValueError):
        return 5


def enqueue_inquiry_job(
    sb: Any,
    deal: dict[str, Any],
    *,
    source: str,
    dry_run: bool = False,
    auto: bool = False,
) -> dict[str, Any]:
    """既存 re_deal_inquiry_send ジョブを積む（Mac worker が送信）。送信経路は 511 のここ1本。

    auto=True（114 A レーン・Tier3 からの自動分）は、source=orca を拒否し、試し期間の外は積まない。
    1日の上限（daily_send_cap）は全経路のジョブ数で、試しの上限（日3・週10）は自動分だけで数える。
    積んだ自動分には試しの印（payload.trial_id・reason_code）を残す。
    人の Yes（B）は上限で止めない（数には入る）。全停止はどちらも止める。
    """
    from jarvis_kurashift_re_inquiry_rules import inquiry_send_stop_reason, is_orca_source

    deal_id = str(deal["id"])
    stop = inquiry_send_stop_reason()
    if stop:
        return {"ok": True, "skipped": "send_stopped", "reason": stop}
    if auto and is_orca_source(deal):
        return {"ok": True, "skipped": "orca_requires_b"}
    rr = receipt_reason(deal)
    if rr:  # 本人の Yes でも止めて理由を返す。送るなら owner_requeue を付ける
        return {"ok": True, "skipped": RECEIPT_CODE, "reason": rr}
    inq = inquiry_status(deal)
    if inq in ("sending", "awaiting_reply", "has_reply"):
        return {"ok": True, "skipped": "already_active", "inquiry_status": inq}

    # 二重ジョブ防止
    try:
        jobs = (
            sb.table("kurashift_jobs")
            .select("id, status, payload")
            .eq("job_type", "re_deal_inquiry_send")
            .in_("status", ["queued", "running", "succeeded"])
            .order("created_at", desc=True)
            .limit(40)
            .execute()
        )
        for j in jobs.data or []:
            p = j.get("payload") if isinstance(j.get("payload"), dict) else {}
            if p.get("deal_id") == deal_id or p.get("idempotency_key") == f"{deal_id}:first_inquiry":
                return {
                    "ok": True,
                    "skipped": "job_exists",
                    "job_id": j.get("id"),
                    "job_status": j.get("status"),
                }
    except Exception as e:
        return {"ok": False, "error": f"job_list: {e}"}

    trial: dict[str, Any] = {}
    if auto:
        from jarvis_inquiry_sieve import REASON_SIEVE_PASS, trial_status

        # 試し期間の外は自動分を積まない（2026-12-05 ふるい試し。終了後は自動しない側）
        trial = trial_status()
        if not trial.get("active"):
            return {"ok": True, "skipped": "trial_inactive", "reason": trial.get("reason")}
        cap = daily_send_cap()
        acap, awcap = int(trial.get("auto_daily_cap") or 0), int(trial.get("auto_weekly_cap") or 0)
        try:
            today_n = count_today_inquiry_jobs(sb)
            auto_today, auto_week = count_auto_inquiry_jobs(sb)
        except Exception as e:  # 数えられない時は自動分を積まない
            return {"ok": False, "error": f"daily_cap_count: {e}"}
        if today_n >= cap:
            return {"ok": True, "skipped": "daily_cap", "today": today_n, "cap": cap}
        if auto_today >= acap:
            return {"ok": True, "skipped": "auto_daily_cap", "today": auto_today, "cap": acap}
        if auto_week >= awcap:
            return {"ok": True, "skipped": "auto_weekly_cap", "week": auto_week, "cap": awcap}

    now = now_iso()
    title = str(deal.get("title") or "")[:60]
    payload = {
        "deal_id": deal_id,
        "ui_confirmed": True,
        "ui_confirmed_at": now,
        "slack_gate_yes": True,
        "confirm_source": source,
        "idempotency_key": f"{deal_id}:first_inquiry",
    }
    if auto:
        # 2週間後の見直し用の印（件数・返事の率・「送らなければよかった」を後で数える）
        payload["auto"] = True
        payload["trial_id"] = trial.get("trial_id")
        payload["reason_code"] = REASON_SIEVE_PASS
    if dry_run:
        return {"ok": True, "dry_run": True, "payload": payload}

    sj = sj_of(deal)
    sj["inquiry_status"] = "sending"
    sj["property_gate"] = {
        **(sj.get("property_gate") if isinstance(sj.get("property_gate"), dict) else {}),
        "decision": "yes",
        "at": now,
        "source": source,
    }
    if auto:
        sj["property_gate"].update(
            {"auto": True, "trial_id": payload["trial_id"], "reason_code": payload["reason_code"]}
        )
    try:
        sb.table("kurashift_re_deals").update(
            {
                "inquiry_status": "sending",
                "summary_json": sj,
                "updated_at": now,
            }
        ).eq("id", deal_id).execute()
    except Exception:
        sb.table("kurashift_re_deals").update(
            {"summary_json": sj, "updated_at": now}
        ).eq("id", deal_id).execute()

    from postgrest.exceptions import APIError

    try:
        ins = (
            sb.table("kurashift_jobs")
            .insert(
                {
                    "job_type": "re_deal_inquiry_send",
                    "title": f"第一問合せ(ゲート): {title}",
                    "status": "queued",
                    "payload": payload,
                    "created_by": "property_gate",
                }
            )
            .select("id")
            .execute()
        )
    except APIError as exc:
        if exc.code == "23505" and '"kurashift_jobs_active_inquiry_deal_uidx"' in (exc.message or ""):
            return {"ok": True, "skipped": "job_exists"}
        raise
    job_id = (ins.data or [{}])[0].get("id")
    return {"ok": True, "job_id": job_id, "inquiry_status": "sending"}


def trial_summary(sb: Any, trial_id: str) -> dict[str, Any]:
    """ふるい試しの見直し材料（読むだけ）。

    - queued: payload.trial_id が一致する送信ジョブ数（状態別は by_status）
    - sent: そのうち送信済み（succeeded）の物件数
    - replied / reply_rate: 送信済みの物件のうち返事が来た数と率
      （inquiry_status=has_reply か summary_json.agent_reply あり）
    - regret: 「送らなければよかった」の印（property_gate.trial_regret=true）の数。
      印は人が `--trial-regret` で付ける（自動では付けない）。
    """
    if not trial_id:
        return {"trial_id": "", "error": "trial_id_missing"}
    resp = (
        sb.table("kurashift_jobs")
        .select("id, status, payload, created_at")
        .eq("job_type", "re_deal_inquiry_send")
        .order("created_at", desc=True)
        .limit(2000)
        .execute()
    )
    jobs = [
        j for j in (resp.data or [])
        if isinstance(j.get("payload"), dict) and j["payload"].get("trial_id") == trial_id
    ]
    by_status: dict[str, int] = {}
    for j in jobs:
        k = str(j.get("status") or "?")
        by_status[k] = by_status.get(k, 0) + 1
    sent_ids = list(dict.fromkeys(
        str(j["payload"].get("deal_id"))
        for j in jobs
        if j["payload"].get("deal_id") and j.get("status") == "succeeded"
    ))
    deals = fetch_deals_by_ids(sb, sent_ids) if sent_ids else {}
    replied = 0
    regret_ids: list[str] = []
    for did in sent_ids:
        d = deals.get(did)
        if not d:
            continue
        sj = sj_of(d)
        if inquiry_status(d) == "has_reply" or sj.get("agent_reply"):
            replied += 1
        gate = sj.get("property_gate") if isinstance(sj.get("property_gate"), dict) else {}
        if gate.get("trial_regret") is True:
            regret_ids.append(did)
    sent = len(sent_ids)
    return {
        "trial_id": trial_id,
        "queued": len(jobs),
        "by_status": by_status,
        "sent": sent,
        "replied": replied,
        "reply_rate": round(replied / sent, 3) if sent else None,
        "regret": len(regret_ids),
        "regret_deal_ids": regret_ids,
    }


def sieve_stats(deals: list[dict[str, Any]]) -> dict[str, Any]:
    """候補をふるい線に当てた件数（読むだけ。物件名は出さない）。

    - lanes: 振分（物件ではないメールを B→C に回した後）
    - auto_send: A のうち自動で送信キューへ積む物（ポータル送信済みの A は入らない）
    - sieve_evaluated: ふるい線まで届いた件数。届かない物は not_evaluated に理由別
    - checks: 条件ごとの pass / fail / unknown
    - unknown_count: 不明の数ごとの件数（"0" が材料の揃った物）
    """
    import jarvis_property_gate_precheck as precheck
    from jarvis_inquiry_sieve import LABELS

    pcfg = precheck.load_config()
    lanes = {"A": 0, "B": 0, "C": 0}
    checks = {k: {"pass": 0, "fail": 0, "unknown": 0} for k in LABELS}
    unknown_count: dict[str, int] = {}
    not_evaluated: dict[str, int] = {}
    reason_codes: dict[str, int] = {}
    auto = evaluated = 0
    for deal in deals:
        ln = classify_lane(deal)
        lane = ln["lane"]
        if lane == "B" and pcfg["enabled"] and pcfg["non_listing_to_c"]:
            if precheck.mail_kind(deal) != precheck.KIND_LISTING:
                lane = "C"
        lanes[lane] = lanes.get(lane, 0) + 1
        if lane == "A" and ln.get("auto_send"):
            auto += 1
        sv = ln.get("sieve")
        if not sv:
            if ln.get("orca"):
                why = "orca"
            elif ln.get("reason_code"):
                why = str(ln["reason_code"])
            elif ln.get("reason") == "portal_sent":
                why = "portal_sent"
            elif ln.get("listen"):
                why = f"listen={ln['listen']}"
            else:
                why = "no_grok_verdict"  # 調査の判定（聞く価値）がまだ無い
            not_evaluated[why] = not_evaluated.get(why, 0) + 1
            continue
        evaluated += 1
        code = str(ln.get("reason_code") or "")
        reason_codes[code] = reason_codes.get(code, 0) + 1
        for c in sv["checks"]:
            checks[c["key"]][c["result"]] += 1
        n = str(len(sv["unknowns"]))
        unknown_count[n] = unknown_count.get(n, 0) + 1
    return {
        "ok": True,
        "count": len(deals),
        "lanes": lanes,
        "auto_send": auto,
        "sieve_evaluated": evaluated,
        "not_evaluated": not_evaluated,
        "reason_codes": reason_codes,
        "checks": checks,
        "unknown_count": dict(sorted(unknown_count.items())),
    }


def mark_trial_regret(
    sb: Any,
    deal_id: str,
    *,
    reason: str,
    by: str,
    undo: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """「送らなければよかった」の印を1件付ける（undo=True で外す）。見直し用で送信には関わらない。

    印は summary_json.property_gate に trial_regret / trial_regret_reason / _by / _at。
    試しの自動送信分（property_gate.trial_id あり）にだけ付ける。理由は本人の言葉をそのまま。
    """
    deal_id = str(deal_id or "").strip()
    if not deal_id:
        return {"ok": False, "error": "deal_id_missing"}
    if not undo and not str(reason or "").strip():
        return {"ok": False, "error": "reason_missing"}
    resp = sb.table("kurashift_re_deals").select("*").eq("id", deal_id).limit(1).execute()
    rows = resp.data or []
    if not rows:
        return {"ok": False, "error": "deal_not_found", "deal_id": deal_id}
    deal = rows[0]
    sj = sj_of(deal)
    gate = dict(sj.get("property_gate") if isinstance(sj.get("property_gate"), dict) else {})
    if not gate.get("trial_id"):
        return {"ok": False, "error": "not_trial_auto_send", "deal_id": deal_id}
    if undo:
        for k in ("trial_regret", "trial_regret_reason", "trial_regret_by", "trial_regret_at"):
            gate.pop(k, None)
    else:
        gate.update(
            {
                "trial_regret": True,
                "trial_regret_reason": str(reason).strip()[:500],
                "trial_regret_by": str(by or "").strip()[:60],
                "trial_regret_at": now_iso(),
            }
        )
    sj["property_gate"] = gate
    out = {
        "ok": True,
        "deal_id": deal_id,
        "trial_id": gate.get("trial_id"),
        "trial_regret": bool(gate.get("trial_regret")),
    }
    if dry_run:
        return {**out, "dry_run": True}
    # summary_json だけ直す（inquiry_status・status など送信の状態には触れない）
    sb.table("kurashift_re_deals").update(
        {"summary_json": sj, "updated_at": now_iso()}
    ).eq("id", deal_id).execute()
    return out


def mark_skip_no(sb: Any, deal: dict[str, Any], *, source: str) -> dict[str, Any]:
    deal_id = str(deal["id"])
    now = now_iso()
    sj = sj_of(deal)
    sj["inquiry_status"] = "none"
    sj["property_gate"] = {
        **(sj.get("property_gate") if isinstance(sj.get("property_gate"), dict) else {}),
        "decision": "no",
        "at": now,
        "source": source,
    }
    sj["auto_pass_reason"] = sj.get("auto_pass_reason") or "property_gate_no"
    try:
        sb.table("kurashift_re_deals").update(
            {
                "status": "passed",
                "inquiry_status": "none",
                "summary_json": sj,
                "updated_at": now,
            }
        ).eq("id", deal_id).execute()
    except Exception:
        sb.table("kurashift_re_deals").update(
            {"summary_json": sj, "updated_at": now}
        ).eq("id", deal_id).execute()
    try:  # 段階（依頼デッキ）。失敗しても見送りの処理を止めない
        from jarvis_deal_stage import safe_set_stage

        safe_set_stage(deal_id, "passed", actor="jarvis_property_gate_lib", note=f"gate_no:{source}")
    except Exception as e:  # noqa: BLE001
        print(f"# deal_stage import/書き込み失敗: {type(e).__name__}", file=sys.stderr)
    return {"ok": True, "decision": "no", "deal_id": deal_id}
