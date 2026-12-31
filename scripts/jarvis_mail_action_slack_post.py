#!/usr/bin/env python3
"""メール要対応 triage → Slack #consult（返信／見送り／Todoist）.

  Block Kit action_id → consult-action（業者返信・物件ゲートと同型）
  見送りが続く送信者は sync_meta mail_action_skip_mute で Slack 再掲除外。

  投稿形（2026-10-20〜 / スレ縮約 2026-10-20）:
    - バッチ1回あたりスコア上位 N 件（既定5）
    - 本線ダイジェストは短索引のみ（partner＋件名）。要旨・ボタンはスレのカードへ
    - Bot 投稿時はカードを digest の thread_ts 配下へ（Webhook 時は本線に短カード）
    - 要約は抽出（Plan A・LLMなし）。メール原文をカードと同じスレッドに全文表示し、成功した最後の投稿に判断ボタンを置く
    - Slack に出した件は Gmail 既読（物件取込と同型。失敗時は morning catchup）
    - 各カードに digest_ts/channel を保存。見送り等で残 pending 更新／残0でダイジェスト削除
    - スレ投稿オフ: JARVIS_MAIL_ACTION_THREAD_CARDS=0

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_slack_post.py --from-triage --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_slack_post.py --from-triage
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_slack_post.py --id gha-xxxx

正本: docs/Jarvis_メール要対応_Slack操作_20261019.md
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jarvis_mail_full_text import (
    original_body_confirmed, body_sections, plain_section, is_inquiry_reminder,
    redact_slack_payload, SECRET_LINE_RE, SLACK_MAX_BODY_PARTS, original_ready_for_slack,
)
from jarvis_action_keys import sign_link, signing_key  # noqa: E402
import jarvis_slack_captain as captain  # noqa: E402
from jarvis_mail_account import mailbox_of as _mailbox_of  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
MANUAL_DIR = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
MUTE_META_KEY = "mail_action_skip_mute"
DEFAULT_CONSULT_CHANNEL = "C0C7R0UF3MM"
DEFAULT_MUTE_THRESHOLD = 2
DEFAULT_LIMIT = 5
# 判断C（2026-11-15）: ルール帳を読めなかった回の #ops 通知（連投防止）
RULES_UNAVAILABLE_META_KEY = "mail_action_rules_unavailable_ops"
RULES_UNAVAILABLE_OPS_HOURS = 6.0
# 判断B（2026-11-15）: スター付き・Todoist済の確認で外れる分を見越して多めに並べる
STAR_CHECK_EXTRA = 5
TODOIST_DONE_LABEL = "Todoist済"
# 変更直後の1週間だけ #report に毎回の結果を🟢で出す（2026-11-15 松野さん）。以後は #ops だけ
GREEN_REPORT_UNTIL_DEFAULT = "2026-11-22"
# main() の結果を #report の1通にまとめるための入れ物（--from-triage の時だけ使う）
RUN_SUMMARY: dict[str, Any] = {}

# アカウント → Gmail token（物件取込・triage catchup と同系）
TOKEN_BY_ACCOUNT = {
    "admin": "token_livingsupport.json",
    "mail_admin": "token_livingsupport.json",
    "estate": "token_estate.json",
    "mail_estate": "token_estate.json",
    "m19m": "token_m19m.json",
    "mail_m19m": "token_m19m.json",
}

# Slack 再掲前の軽いノイズ除外（見送り学習の前段・GenMail/night_triage と同趣旨）
NOISE_SUBJECT_RE = re.compile(
    r"(newsletter|キャンペーン|セール|配信停止|unsubscribe|"
    r"お知らせ\]|定期預金|ポイント付与|クーポン|広告|"
    r"プライバシーポリシー|利用規約.*(改訂|変更)|改訂のお知らせ)",
    re.I,
)

# 返信義務なしの定型（投稿対象から外す）
NO_REPLY_SUBJECT_RE = re.compile(
    r"(ご請求額のお知らせ|ご利用明細|ご利用金額|"
    r"認証コード|ワンタイム|OTP|確認コード|"
    r"お申し込み完了|申込受付|仮登録完了|本登録完了|"
    r"Meeting Notes:|AI Meeting Notes|"
    r"領収書のお知らせ|決済完了|お支払い完了|"
    r"カード追加完了|Apple Pay|パス・サイン|"
    r"メール送信$)",
    re.I,
)

# 販促・セミナー案内など（見送り学習前に再掲しない）
PROMO_SUBJECT_RE = re.compile(
    r"(Experiences|先行(先着)?販売|まだお席|開催\d+週間前|"
    r"エキスパ|vol\.\d|セミナー(ご案内|開催|招待)|"
    r"改定のお知らせ|交付書面|キャンペーン|"
    r"特別な体験|観戦チケット|HTMLメールの受信設定|"
    r"\d{4}年\d{1,2}月号|どう変わる|未来の自分に相談)",
    re.I,
)
PROMO_PARTNER_RE = re.compile(r"(エキスパ|newsletter|メルマガ)", re.I)

# 物件定例・紹介系（対応優先を下げる。完全除外はしない）
PROPERTY_DIGEST_RE = re.compile(
    r"(物件紹介|物件情報|新着物件|収益物件|投資用(不動産|物件)|"
    r"表面利回り|想定利回り|戸建て投資|一棟(アパート|マンション))",
    re.I,
)

# 返信／手配が要りそうなシグナル（OTP・ログイン促しだけでは加点しない）
ACTION_RE = re.compile(
    r"(ご確認|ご返信|お願い|至急|期限|締切|までに|"
    r"ご検討|ご指示|ご判断|署名|押印|見積|"
    r"要確認|折り返し|別途メール|ご連絡ください|"
    r"\?|？)",
)
TODO_ACTION_RE = re.compile(
    r"(電話|お電話|アップロード|提出|振込|送金|日程調整|予約)",
)
# 「手続き／ログイン」単体は定型メールに多いので弱シグナル扱い
WEAK_TODO_RE = re.compile(r"(ポータル|マイページ|手続|手続き|ログイン)")

OTP_LINE_RE = SECRET_LINE_RE

PLACEHOLDER_SUMMARY_RE = re.compile(
    r"^(（本文\s*\d+\s*文字|本文\s*\d+\s*文字|（要約なし）)",
)

MA_ACTION_IDS = {
    "reply": "mail_action_reply",
    "skip": "mail_action_skip",
    "todoist": "mail_action_todoist",
    "done": "mail_action_done",
    "prep": "mail_action_prep",
    "chatdraft": "mail_action_chatdraft",
    # 2026-11-14: 届いた本文の全文をモーダルで見る（Slack に開閉トグルが無いのでボタンでドリルダウン）
    "full": "mail_action_full",
}
FULL_LABEL = "📄 全文を見る"
CHAT_DRAFT_LABEL = "✍️ 返信案を作る"
# メール: 後回しボタン（過去資料を探して回答案を作り、Todoist にも入れる。新しい資料は作らない）
PREP_LABEL = "📎 資料を集めて後回し"
# メール: 返信不要・別経路で返信済み。見送りと違い送信者は学習で除外しない（次回も判断に出す）
DONE_LABEL = "回答不要・回答済み"
CHAT_KINDS = {"chat"}
CHAT_APP_URLS = {"Chatwork": "https://www.chatwork.com/"}
# 2026-11-13 松野さん: LINE にも開くボタン。個人トークを外から直接開く URL は LINE に無いのでトーク一覧を開く
LINE_CHATS_URL = "https://line.me/R/nv/chat"
# 2026-11-11 松野さん: Chatwork に「返信する」ボタンが無い → ルームを直接開く URL ボタンを先頭に置く
CHATWORK_ROOM_URL = "https://www.chatwork.com/#!rid{rid}"
_CONTACT_PARTNERS_CACHE: list[dict[str, Any]] | None = None


def _contact_partners() -> list[dict[str, Any]]:
    """連絡先一覧.yaml（OneDrive → リポジトリ内コピー）。読めなければ空（ボタンは Chatwork トップへ）。"""
    global _CONTACT_PARTNERS_CACHE
    if _CONTACT_PARTNERS_CACHE is None:
        try:
            from jarvis_comm_hub import load_contact_partners

            _CONTACT_PARTNERS_CACHE = load_contact_partners()
        except BaseException as e:  # noqa: BLE001  SystemExit（yaml 無し）も含めて soft-fail
            print(f"# contact yaml skip (chatwork room link): {e}", file=sys.stderr)
            _CONTACT_PARTNERS_CACHE = []
    return _CONTACT_PARTNERS_CACHE


def _as_id_list(v: Any) -> list[str]:
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    s = str(v or "").strip()
    return [s] if s else []


def chatwork_room_id(row: dict[str, Any], partners: list[dict[str, Any]] | None = None) -> str:
    """行の folder と「Chatwork・ルーム名」から room_id を引く。決められなければ空。"""
    pl = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    folder = str(row.get("folder") or pl.get("folder") or "").strip()
    if not folder:
        return ""
    raw = str(pl.get("channel_raw") or row.get("channel") or "")
    m = re.search(r"Chatwork[・･\s]*([^）)\]]+)", raw)
    room_name = m.group(1).strip() if m else ""
    for p in partners if partners is not None else _contact_partners():
        if str(p.get("folder") or "").strip() != folder:
            continue
        ids = _as_id_list(p.get("chatwork_room_id")) + _as_id_list(p.get("chatwork_room_ids"))
        rooms = p.get("chatwork_rooms") if isinstance(p.get("chatwork_rooms"), dict) else {}
        if room_name:
            for k, v in rooms.items():
                k, v = str(k).strip(), str(v).strip()
                if k.isdigit() and v == room_name:
                    return k
            if str(p.get("chatwork_room_name") or "").strip() == room_name and len(ids) == 1:
                return ids[0]
        if len(ids) == 1:
            return ids[0]
        return ""
    return ""


def chat_app_url(row: dict[str, Any], partners: list[dict[str, Any]] | None = None) -> str:
    """チャット行の「アプリで返信」先。Chatwork はルームが分かればそのルーム。"""
    channel = str(row.get("channel") or "").strip()
    if channel.startswith("Chatwork"):
        rid = chatwork_room_id(row, partners)
        return CHATWORK_ROOM_URL.format(rid=rid) if rid else CHAT_APP_URLS["Chatwork"]
    if channel.startswith("LINE"):
        return LINE_CHATS_URL
    return CHAT_APP_URLS.get(channel, "")


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def _bot_token() -> str:
    return (os.environ.get("SLACK_BOT_TOKEN") or "").strip()


def _webhook_consult() -> str:
    return (
        (os.environ.get("SLACK_WEBHOOK_AI_TEAM_CONSULT") or "").strip()
        or (os.environ.get("SLACK_WEBHOOK_AI_TEAM_REPORT") or "").strip()
    )


def _consult_channel() -> str:
    return (
        (os.environ.get("SLACK_CONSULT_CHANNEL_ID") or "").strip()
        or DEFAULT_CONSULT_CHANNEL
    )


def _action_secret() -> str:
    """メール窓口の署名の鍵（MAIL_ACTION_TOKEN。移行中は PROPERTY_GATE_ACTION_TOKEN）。"""
    return signing_key("mail")


def _dashboard_base() -> str:
    return (
        (os.environ.get("JARVIS_DASHBOARD_URL") or "").strip().rstrip("/")
        or "https://jarvis-dashboard-amber.vercel.app"
    )


def ma_sig(triage_id: str, action: str) -> str:
    """s= に入れる期限つきの署名（`<署名>.<期限>`）。鍵が無ければ nosig（照合で拒否される）。"""
    return sign_link("mail", f"ma:{triage_id}:{action}") or "nosig"


def ma_url(triage_id: str, action: str) -> str:
    return f"{_dashboard_base()}/api/g/ma/{action}/{triage_id}?s={ma_sig(triage_id, action)}"


def loopware_url(triage_id: str) -> str:
    """ループウェアの判断デスクへ（ダッシュボードが入場用 t= を付けて転送する）"""
    return f"{_dashboard_base()}/api/g/lw/{triage_id}?s={ma_sig(triage_id, 'loopware')}"


def _loopware_links_on() -> bool:
    return (os.environ.get("JARVIS_MAIL_ACTION_LOOPWARE_LINK") or "1").strip().lower() not in {
        "0", "false", "no", "off",
    }


def mail_detail_url(triage_id: str) -> str:
    return f"{_dashboard_base()}/mail/{triage_id}"


def mute_key(from_email: str) -> str | None:
    e = (from_email or "").strip().lower()
    if not e or "@" not in e:
        return None
    return f"from:{e}"


def load_mute_registry(sb: Any) -> dict[str, Any]:
    th = int(
        os.environ.get("JARVIS_MAIL_ACTION_MUTE_THRESHOLD") or DEFAULT_MUTE_THRESHOLD
    )
    base = {"threshold": max(1, th), "entries": {}}
    try:
        r = (
            sb.table("sync_meta")
            .select("value")
            .eq("key", MUTE_META_KEY)
            .limit(1)
            .execute()
        )
        rows = r.data or []
        if not rows:
            return base
        raw = rows[0].get("value")
        if isinstance(raw, str) and raw.strip():
            obj = json.loads(raw)
        elif isinstance(raw, dict):
            obj = raw
        else:
            return base
        entries = obj.get("entries") if isinstance(obj.get("entries"), dict) else {}
        t = int(obj.get("threshold") or th)
        return {"threshold": max(1, t), "entries": entries}
    except Exception as e:
        print(f"# mute registry load skip: {e}", file=sys.stderr)
        return base


POLICY_META_KEY = "loopware_sender_policy"


def load_sender_policies(sb: Any) -> dict[str, str]:
    """判断デスクで選んだ「この送り手は次回から」（hide / auto_done / always）。読めなければ空。"""
    try:
        r = sb.table("sync_meta").select("value").eq("key", POLICY_META_KEY).limit(1).execute()
        rows = r.data or []
        raw = rows[0].get("value") if rows else None
        obj = json.loads(raw) if isinstance(raw, str) and raw.strip() else raw
        entries = obj.get("entries") if isinstance(obj, dict) else None
        out: dict[str, str] = {}
        for k, v in (entries or {}).items():
            pol = v.get("policy") if isinstance(v, dict) else None
            if pol in ("hide", "auto_done", "always"):
                out[str(k)] = pol
        return out
    except Exception as e:
        print(f"# sender policy load skip: {e}", file=sys.stderr)
        return {}


def sender_policy(policies: dict[str, str], from_email: str) -> str | None:
    key = mute_key(parse_from_addr(from_email))
    return policies.get(key) if key else None


def parse_from_addr(raw: str) -> str:
    s = (raw or "").strip()
    m = re.search(r"<([^>]+)>", s)
    return (m.group(1) if m else s).strip()


def auto_close_by_policy(sb: Any, row: dict[str, Any]) -> bool:
    """「出さずに自動で回答不要」の送り手のメールを回答不要（done）で閉じる。印は payload に残す。"""
    try:
        pl = dict(row.get("payload") or {})
        now = datetime.now(timezone.utc).isoformat()
        pl["loopware_auto_policy"] = {"policy": "auto_done", "at": now, "source": "auto_policy"}
        # DB トリガーが判断ログの source_detail にこの名前を残す（本人の判断と分けて数えるため）
        pl["loopware_action"] = {"action": "done", "at": now, "source": "auto_policy"}
        sb.table("triage_items").update(
            {"status": "done", "payload": pl, "updated_at": now}
        ).eq("id", row.get("id")).eq("status", "pending").execute()
        return True
    except Exception as e:
        print(f"# auto close skip id={row.get('id')}: {e}", file=sys.stderr)
        return False


def is_muted(reg: dict[str, Any], from_email: str) -> bool:
    key = mute_key(from_email)
    if not key:
        return False
    ent = (reg.get("entries") or {}).get(key) or {}
    return bool(ent.get("muted"))


def material_items(row: dict[str, Any]) -> list[str]:
    from jarvis_material_request import extract_material_requests

    if is_chat_row(row):
        return []
    return extract_material_requests(str(row.get("original_body") or ""))


def is_chat_row(row: dict[str, Any]) -> bool:
    return str(row.get("kind") or "").lower() in CHAT_KINDS


def _app_reply_button(chat_url: str, chat_label: str) -> list[dict[str, Any]]:
    if not chat_url:
        return []
    return [
        {
            "type": "button",
            "text": {"type": "plain_text", "text": f"{chat_label}で返信", "emoji": True},
            "style": "primary",
            "url": chat_url,
            "action_id": "mail_action_open_app",
        }
    ]


def _button_elements(
    tid: str,
    *,
    url_mode: bool,
    chat: bool = False,
    materials: bool = False,
    chat_url: str = "",
    chat_label: str = "",
    extra: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    # extra: 末尾に足すボタン（空室対策のメールの「ディオに依頼」。アプリ内ボタンの時だけ）
    # チャット（LINE／Chatwork 等）は Gmail で送れないので「アプリで返信 → 返信済みにする」
    # 2026-11-11: アプリ（ルーム）を開く「○○で返信」ボタンを先頭に置く（送信はアプリで本人）
    first_action, first_label = ("done", "返信済みにする") if chat else ("reply", "返信する")
    app_btn = _app_reply_button(chat_url, chat_label) if chat else []
    first_style = {} if app_btn else {"style": "primary"}
    # チャットは「✍️ 返信案を作る」で案をカードに出し、コピーしてアプリに貼る（2026-11-13）
    draft_btn = [{
        "type": "button",
        "text": {"type": "plain_text", "text": CHAT_DRAFT_LABEL, "emoji": True},
        "action_id": MA_ACTION_IDS["chatdraft"],
        "value": f"ma:chatdraft:{tid}",
    }] if chat else []
    # 資料依頼は「集めてから返信」なので Todoist（資料待ち・品目リスト付き）へ
    todoist_label = "資料待ちで後回し" if materials else "Todoist追加"
    if url_mode:
        return app_btn + [
            {
                "type": "button",
                "text": {"type": "plain_text", "text": first_label, "emoji": True},
                **first_style,
                "url": ma_url(tid, first_action),
            },
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "見送り", "emoji": True},
                "style": "danger",
                "url": ma_url(tid, "skip"),
            },
            {
                "type": "button",
                "text": {"type": "plain_text", "text": todoist_label, "emoji": True},
                "url": ma_url(tid, "todoist"),
            },
        ] + ([] if chat else [{
            "type": "button",
            "text": {"type": "plain_text", "text": DONE_LABEL, "emoji": True},
            "url": ma_url(tid, "done"),
        }])
    full_btn = [{
        "type": "button",
        "text": {"type": "plain_text", "text": FULL_LABEL, "emoji": True},
        "action_id": MA_ACTION_IDS["full"],
        "value": f"ma:full:{tid}",
    }]
    # 読んでから決める: 全文ボタンは先頭（チャットはアプリを開くボタンの次）
    return app_btn + full_btn + draft_btn + [
        {
            "type": "button",
            "text": {"type": "plain_text", "text": first_label, "emoji": True},
            **first_style,
            "action_id": MA_ACTION_IDS[first_action],
            "value": f"ma:{first_action}:{tid}",
        },
        {
            "type": "button",
            "text": {"type": "plain_text", "text": "見送り", "emoji": True},
            "style": "danger",
            "action_id": MA_ACTION_IDS["skip"],
            "value": f"ma:skip:{tid}",
        },
        # 2026-11-13: メールは「資料を集めて後回し」= 過去資料探し＋回答案＋Todoist（ma:prep）
        # チャットは添付できないので従来どおり Todoist だけ
        {
            "type": "button",
            "text": {"type": "plain_text", "text": todoist_label, "emoji": True},
            "action_id": MA_ACTION_IDS["todoist"],
            "value": f"ma:todoist:{tid}",
        } if chat else {
            "type": "button",
            "text": {"type": "plain_text", "text": PREP_LABEL, "emoji": True},
            "action_id": MA_ACTION_IDS["prep"],
            "value": f"ma:prep:{tid}",
        },
    ] + ([] if chat else [{
        "type": "button",
        "text": {"type": "plain_text", "text": DONE_LABEL, "emoji": True},
        "action_id": MA_ACTION_IDS["done"],
        "value": f"ma:done:{tid}",
    }]) + list(extra or [])


def _clean_body_lines(body: str) -> list[str]:
    lines: list[str] = []
    for raw in (body or "").replace("\r", "\n").splitlines():
        s = raw.strip()
        if not s:
            continue
        if re.match(r"^(from|to|cc|sent|date|件名|差出人|宛先)\s*[:：]", s, re.I):
            continue
        if re.match(r"^[-_]{3,}$", s):
            continue
        if re.search(r"(配信停止|unsubscribe|このメールは)", s, re.I):
            continue
        if OTP_LINE_RE.search(s):
            # 秘密を Slack に載せない
            continue
        if len(s) < 4:
            continue
        # HTML 残骸の軽い除去
        s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
        s = re.sub(r"<[^>]+>", "", s)
        s = re.sub(r"\s+", " ", s).strip()
        if s:
            lines.append(s)
    return lines


def _sanitize_summary_text(text: str) -> str:
    s = (text or "").replace("\r", " ")
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def extract_summary(row: dict[str, Any], *, max_len: int = 140) -> str:
    """Plan A: LLMなしの抽出要約。"""
    existing = _sanitize_summary_text(str(row.get("summary") or ""))
    if (
        existing
        and not PLACEHOLDER_SUMMARY_RE.search(existing)
        and not OTP_LINE_RE.search(existing)
        and existing not in ("本文", "summary")
    ):
        return existing[:max_len]

    subject = str(row.get("subject") or "").strip()
    body = str(row.get("original_body") or "").strip()
    lines = _clean_body_lines(body)

    picked: list[str] = []
    for ln in lines:
        if ACTION_RE.search(ln) or TODO_ACTION_RE.search(ln):
            picked.append(ln)
            if len(picked) >= 2:
                break
    if not picked:
        picked = lines[:2]

    blob = " / ".join(picked).strip()
    if not blob:
        blob = subject or "(要旨なし)"
    elif subject and subject not in blob and len(blob) < 80:
        blob = f"{subject} — {blob}"

    if len(blob) > max_len:
        blob = blob[: max_len - 1].rstrip() + "…"
    return blob


def _age_hours(received_at: str) -> float:
    s = (received_at or "").strip()
    if not s:
        return 999.0
    try:
        # support "2026-10-19T12:00:00+09:00" / "...Z" / naive
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)
        return max(0.0, (datetime.now(JST) - dt.astimezone(JST)).total_seconds() / 3600.0)
    except Exception:
        return 999.0


def is_loopware_miss_due(pl: dict[str, Any] | None) -> bool:
    """ループウェアの見落とし画面で「要対応だった」とされ、まだ Slack に出し直していない。"""
    pl = pl if isinstance(pl, dict) else {}
    return bool(pl.get("loopware_miss")) and not pl.get("slack_ma_miss_posted_at")


def score_row(row: dict[str, Any]) -> tuple[int, list[str]]:
    """対応優先度スコア（高いほど先に通知）。reasons は dry-run 用。"""
    score = 0
    reasons: list[str] = []
    if is_loopware_miss_due(row.get("payload")):
        # 松野さんが「出すべきだった」と判断したもの → 先頭に出す
        score += 100
        reasons.append("loopware:miss")
    pri = str(row.get("priority") or "").lower()
    kind = str(row.get("kind") or "").lower()
    lane = str(row.get("lane") or "").lower()
    subj = str(row.get("subject") or "")
    body = str(row.get("original_body") or "")
    blob = f"{subj}\n{body[:2000]}"
    draft = str(row.get("draft_text") or "").strip()

    if pri == "high":
        score += 50
        reasons.append("pri:high")
    elif pri in ("medium", "med"):
        score += 25
        reasons.append("pri:med")
    elif pri == "low":
        score += 5
        reasons.append("pri:low")

    if kind == "mail":
        score += 30
        reasons.append("kind:mail")
    elif kind == "skim":
        score -= 25
        reasons.append("kind:skim")

    if lane == "partner":
        score += 20
        reasons.append("lane:partner")
    elif lane == "general":
        score += 8
        reasons.append("lane:general")

    if draft:
        score += 20
        reasons.append("has_draft")

    if ACTION_RE.search(blob):
        score += 25
        reasons.append("action_signal")
    if TODO_ACTION_RE.search(blob):
        score += 15
        reasons.append("todo_signal")
    elif WEAK_TODO_RE.search(blob):
        score += 5
        reasons.append("weak_todo")

    if PROPERTY_DIGEST_RE.search(blob) and not draft:
        score -= 35
        reasons.append("property_digest")

    if NOISE_SUBJECT_RE.search(subj):
        score -= 40
        reasons.append("noise_subj")
    if NO_REPLY_SUBJECT_RE.search(subj):
        score -= 80
        reasons.append("no_reply_subj")

    age = _age_hours(str(row.get("received_at") or ""))
    if age <= 6:
        score += 12
        reasons.append("fresh<=6h")
    elif age <= 24:
        score += 6
        reasons.append("fresh<=24h")
    elif age >= 72:
        score -= 8
        reasons.append("stale>=72h")

    return score, reasons


def rank_candidates(rows: list[dict[str, Any]], *, limit: int) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    for row in rows:
        sc, reasons = score_row(row)
        # ルール帳（116 learned_rules.md）の boost / demote
        delta = int(row.get("_rule_delta") or 0)
        if delta:
            sc += delta
            reasons = [*reasons, f"rules:{delta:+d}"]
        summary = extract_summary(row)
        item = dict(row)
        item["_score"] = sc
        item["_score_reasons"] = reasons
        item["_extract_summary"] = summary
        enriched.append(item)
    enriched.sort(
        key=lambda r: (
            -int(r.get("_score") or 0),
            str(r.get("received_at") or ""),
        ),
    )
    deduped, _dropped = dedupe_candidates(enriched)
    return deduped[: max(0, limit)]


def _thread_cards_enabled() -> bool:
    return (os.environ.get("JARVIS_MAIL_ACTION_THREAD_CARDS") or "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def digest_index_line(row: dict[str, Any], *, index: int) -> str:
    """本線ダイジェスト用の1行索引（要旨・本文は載せない）。"""
    partner = str(row.get("partner") or "").strip() or "—"
    subject = str(row.get("subject") or "(件名なし)").strip()
    if len(subject) > 48:
        subject = subject[:47] + "…"
    mark = "⏰後回し " if row.get("_reply_wait") else ""
    return f"{index}. {mark}*{partner}* — {subject}"


def digest_fingerprint(ranked: list[dict[str, Any]]) -> str:
    """同一案件セットの再投稿を防ぐ指紋（id 昇順）。"""
    ids = sorted(str(r.get("id") or "") for r in ranked if r.get("id"))
    raw = "|".join(ids)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


DIGEST_DEDUPE_PATH = REPO / ".jarvis_state" / "mail_action_slack_digest.json"
DIGEST_DEDUPE_META_KEY = "mail_action_slack_digest"
DIGEST_DEDUPE_HOURS = 6


def content_dedupe_key(row: dict[str, Any]) -> str:
    """同一メールの二重投稿を防ぐ鍵。

    優先: gmail_message_id（GHA と night_triage の id / gha-* 二重行を潰す）
    次点: partner + subject + received_at + from（LINE 等で gmail_id が空のとき）
    """
    gid = str(row.get("gmail_message_id") or "").strip()
    if gid:
        return f"gid:{gid}"
    partner = str(row.get("partner") or "").strip().lower()
    subject = str(row.get("subject") or "").strip().lower()
    if subject in {"(件名なし)", "(no subject)", "件名なし"}:
        subject = ""
    received = str(row.get("received_at") or "").strip()[:16]
    from_e = str(row.get("from_email") or "").strip().lower()
    body = str(row.get("original_body") or "").strip()
    body_fp = hashlib.sha256(body[:800].encode("utf-8")).hexdigest()[:12] if body else ""
    raw = f"{partner}|{subject}|{received}|{from_e}|{body_fp}"
    return f"body:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]}"


def _prefer_canonical_id(tid: str) -> int:
    """同一内容のとき残す優先度（高いほど残す）。gha- より本体 id を優先。"""
    t = (tid or "").strip()
    if t.startswith("gha-"):
        return 0
    if t.startswith("re-"):
        return 1
    return 2


def _prefer_row(row: dict[str, Any], prev: dict[str, Any]) -> bool:
    """同じメールの2行のうち row を残すなら True。"""
    cur_score = int(row.get("_score") or 0)
    prev_score = int(prev.get("_score") or 0)
    cur_id = str(row.get("id") or "")
    prev_id = str(prev.get("id") or "")
    # 原文の完全性 → Gmail id の有無（取込の経路違いの双子だけで差が出る。返信・既読に要る）
    # → スコア → 非 gha- id → received_at が新しい方。
    if decision_ready(row) != decision_ready(prev):
        return decision_ready(row)
    cur_gid = bool(str(row.get("gmail_message_id") or "").strip())
    prev_gid = bool(str(prev.get("gmail_message_id") or "").strip())
    if cur_gid != prev_gid:
        return cur_gid
    if cur_score != prev_score:
        return cur_score > prev_score
    if _prefer_canonical_id(cur_id) != _prefer_canonical_id(prev_id):
        return _prefer_canonical_id(cur_id) > _prefer_canonical_id(prev_id)
    return str(row.get("received_at") or "") > str(prev.get("received_at") or "")


# ---- 取込の経路が違う同じメール（2026-12-27・アイテム660）--------------------------
# 見分けは jarvis_mail_twin.same_mail_twin（TypeScript の lib/mailTwin.ts と同じ決まり）。
from jarvis_mail_twin import (  # noqa: E402
    TWIN_BODY_MIN,
    TWIN_BODY_PREFIX,
    TWIN_SELECT,
    load_twin_rows,
    same_mail_twin,
    twin_body as _twin_body,
    twin_eligible,
    twin_received as _twin_received,
    twin_subject as _twin_subject,
)


def dedupe_candidates(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """同じ鍵は原文がそろった1件を優先し、同条件ならスコアで選ぶ。

    鍵が違っても same_mail_twin（GHA と Mac の取込の双子）なら1件にまとめる。
    """
    best: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    dropped = 0
    for row in rows:
        key = content_dedupe_key(row)
        if key not in best:
            twin_key = next(
                (k for k in order if k in best and same_mail_twin(row, best[k])), None
            )
            if twin_key is not None:
                key = twin_key
        prev = best.get(key)
        if prev is None:
            best[key] = row
            order.append(key)
            continue
        dropped += 1
        if _prefer_row(row, prev):
            best[key] = row
    return [best[k] for k in order if k in best], dropped


def _load_digest_dedupe_state(sb: Any | None = None) -> dict[str, Any]:
    """sync_meta を正本、ローカル JSON をフォールバック（Mac↔GHA 共有）。"""
    if sb is not None:
        try:
            r = (
                sb.table("sync_meta")
                .select("value")
                .eq("key", DIGEST_DEDUPE_META_KEY)
                .limit(1)
                .execute()
            )
            rows = r.data or []
            if rows:
                raw = rows[0].get("value")
                if isinstance(raw, str) and raw.strip():
                    obj = json.loads(raw)
                elif isinstance(raw, dict):
                    obj = raw
                else:
                    obj = {}
                if isinstance(obj, dict):
                    return obj
        except Exception as e:
            print(f"# digest dedupe meta load skip: {e}", file=sys.stderr)
    try:
        if DIGEST_DEDUPE_PATH.is_file():
            data = json.loads(DIGEST_DEDUPE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def should_skip_duplicate_digest(
    ranked: list[dict[str, Any]], *, sb: Any | None = None
) -> tuple[bool, str]:
    """直近に同じ id セットを出していればスキップ（同一メッセージ連投防止）。"""
    if os.environ.get("JARVIS_MAIL_ACTION_REPOST"):
        return False, "repost_env"
    fp = digest_fingerprint(ranked)
    if not fp:
        return False, "empty"
    data = _load_digest_dedupe_state(sb)
    last_fp = str(data.get("fingerprint") or "")
    last_at = str(data.get("at") or "")
    if last_fp == fp and last_at:
        try:
            ts = datetime.fromisoformat(last_at.replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            age_h = (datetime.now(timezone.utc) - ts.astimezone(timezone.utc)).total_seconds() / 3600
            if age_h < DIGEST_DEDUPE_HOURS:
                return True, f"same_set age={age_h:.1f}h fp={fp}"
        except ValueError:
            pass
    return False, fp


def remember_digest_fingerprint(
    ranked: list[dict[str, Any]], *, sb: Any | None = None
) -> None:
    fp = digest_fingerprint(ranked)
    if not fp:
        return
    payload = {
        "fingerprint": fp,
        "at": datetime.now(timezone.utc).isoformat(),
        "ids": [str(r.get("id") or "") for r in ranked],
        "count": len(ranked),
    }
    DIGEST_DEDUPE_PATH.parent.mkdir(parents=True, exist_ok=True)
    DIGEST_DEDUPE_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if sb is None:
        return
    try:
        sb.table("sync_meta").upsert(
            {
                "key": DIGEST_DEDUPE_META_KEY,
                "value": json.dumps(payload, ensure_ascii=False),
                "updated_at": now_iso(),
            },
            on_conflict="key",
        ).execute()
    except Exception as e:
        print(f"# digest dedupe meta save skip: {e}", file=sys.stderr)


def build_digest_payload(ranked: list[dict[str, Any]]) -> dict[str, Any]:
    """本線は短索引のみ。要旨・操作はスレのカード側。案件間は空行（見やすさ FB）。"""
    n = len(ranked)
    when = datetime.now(JST).strftime("%m/%d %H:%M")
    unconfirmed = sum(not decision_ready(row) for row in ranked)
    lines = [digest_index_line(row, index=i) for i, row in enumerate(ranked, 1)]
    # 案件の間は一行空けてダイジェストを読みやすくする（Slack FB 2026-10-22）
    body = "\n\n".join(lines) if lines else "(対象なし)"
    text = f"【メール要対応】{n}件（{when}）— スレを開いて操作"
    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": f"メール要対応 — {n}件",
                "emoji": True,
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*{when}* · スコア順\n"
                    "👉 *スレッドを開く* → 各カードで返信／見送り／Todoist\n"
                    "メール原文はカードと同じスレッド（チャットは「📄 全文を見る」）"
                ),
            },
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": body[:2900]},
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": (
                        "本線は索引のみ · カードはスレ · 件数既定5 · "
                        "残り pending は次バッチ"
                        + (f" · 判断可能{n - unconfirmed}件／原文未確認{unconfirmed}件（通常枠の外）" if unconfirmed else "")
                    ),
                }
            ],
        },
    ]
    if any(r.get("_rules_unavailable") for r in ranked):
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": "⚠ ルール未適用（ルール帳を読めなかったため、この回は確定ルールを効かせていません）",
                    }
                ],
            }
        )
    return {"text": text, "blocks": blocks, "username": "Jarvis メール要対応"}


def retire_old_card(channel: str, ts: str, *, new_channel: str, new_ts: str) -> bool:
    """出し直した時、前のカードを1行の案内に差し替える（同じメールの生きたカードを2枚にしない）。"""
    if not channel or not ts or ts == new_ts or not _bot_token():
        return False
    link = f"https://slack.com/archives/{new_channel}/p{new_ts.replace('.', '')}" if new_channel else ""
    text = "↪ このカードは出し直しました。新しいカードで操作してください" + (f"（<{link}|開く>）" if link else "")
    body = {"channel": channel, "ts": ts, "text": text,
            "blocks": [{"type": "context", "elements": [{"type": "mrkdwn", "text": text}]}]}
    req = urllib.request.Request(
        "https://slack.com/api/chat.update",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {_bot_token()}", "Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            ok = bool(json.loads(resp.read().decode("utf-8", errors="replace")).get("ok"))
    except Exception:  # noqa: BLE001 — 前のカードを直せなくても出し直しは成立
        ok = False
    print(f"# retire old card ts={ts} ok={ok}")
    return ok


def dio_buttons(row: dict[str, Any]) -> list[dict[str, Any]]:
    """空室対策のメールに足す［🎨 ディオに依頼］（2026-12-23・アイテム593）。

    見分け方と止め方は config/mail_action_dio.yaml。読めない・失敗した時は出さない（カードは今までどおり）。
    """
    try:
        from jarvis_mail_action_dio import card_buttons_for

        return card_buttons_for(row)
    except Exception as e:  # noqa: BLE001 — ボタン1つのためにカードを止めない
        print(f"# dio button soft-fail: {type(e).__name__}", file=sys.stderr)
        return []


def mgmt_move_buttons(row: dict[str, Any]) -> list[dict[str, Any]]:
    """［#管理会社 へ移す］（アイテム738）。失敗してもカードは出す。"""
    try:
        import jarvis_mail_action_mgmt as mgmt

        return mgmt.move_buttons(row)
    except Exception as e:  # noqa: BLE001
        print(f"# mgmt button soft-fail: {type(e).__name__}", file=sys.stderr)
        return []


def mgmt_router(sb: Any, *, route: str = "consult") -> Any:
    """row → 'mgmt'／'consult' の関数。止めている・読めない時は None（全部 #consult。route=mgmt なら例外）。"""
    import jarvis_mail_action_mgmt as mgmt

    if not mgmt.channel():
        return None
    try:
        from jarvis_mail_action_dio import load_config

        ctx = mgmt.load_context(sb, load_config())
    except Exception as e:  # noqa: BLE001 — 見分けられない時は今までどおり #consult
        if route == "mgmt":
            raise
        print(f"# mgmt route soft-fail: {type(e).__name__}", file=sys.stderr)
        return None
    if ctx is None:
        return None
    now = datetime.now(timezone.utc)
    alive = route == "mgmt" or ctx.worker_alive(now)
    return lambda row: mgmt.destination(row, ctx, worker_alive=alive, now=now)


def purchase_move_buttons(row: dict[str, Any]) -> list[dict[str, Any]]:
    """［#物件購入 へ移す］（アイテム740）。失敗してもカードは出す。"""
    try:
        import jarvis_purchase_route as purchase

        return purchase.move_buttons(row)
    except Exception as e:  # noqa: BLE001
        print(f"# purchase button soft-fail: {type(e).__name__}", file=sys.stderr)
        return []


def channel_router(sb: Any, *, route: str = "consult") -> Any:
    """row → 'purchase'／'mgmt'／'consult'。購入（アイテム740）→ 管理会社（738）→ #consult の順。"""
    import jarvis_purchase_route as purchase

    to_purchase = purchase.router(sb, route=route)
    to_mgmt = mgmt_router(sb, route=route)
    if to_purchase is None:
        return to_mgmt
    return lambda row: ("purchase" if to_purchase(row) == "purchase" else to_mgmt(row) if to_mgmt else "consult")


def _build_chat_payload(
    row: dict[str, Any],
    *,
    url_mode: bool,
    rank: int,
    total: int,
) -> dict[str, Any]:
    """スレ用コンパクトカード。下書き全文・長いメタは載せない。"""
    tid = str(row.get("id") or "")
    partner = str(row.get("partner") or "").strip() or "—"
    subject = str(row.get("subject") or "(件名なし)").strip()
    from_email = str(row.get("from_email") or "").strip()
    summary = str(row.get("_extract_summary") or extract_summary(row)).strip()
    if len(summary) > 280:
        summary = summary[:279] + "…"
    draft = str(row.get("draft_text") or "").strip()
    score = int(row.get("_score") or 0)
    chat = is_chat_row(row)
    channel = str(row.get("channel") or "").strip() or "チャット"
    chat_url = chat_app_url(row) if chat else ""
    chat_label = (
        "Chatwork" if channel.startswith("Chatwork") else "LINE" if channel.startswith("LINE") else channel
    )
    if chat:
        draft_note = (
            f"📱 「✍️ 返信案を作る」→ 案をコピー →「{chat_label}で返信」で開いて貼り付け → 「返信済みにする」"
            if chat_url
            else f"📱 {channel}アプリで返信 → 「返信済みにする」"
        )
    else:
        draft_note = "下書きあり → 返信で編集" if draft else "「返信する」で下書きを自動作成"
    materials = material_items(row)
    material_line = ""
    if materials:
        shown = " / ".join(m[:30] for m in materials[:4])
        more = f" ほか{len(materials) - 4}件" if len(materials) > 4 else ""
        material_line = f"📎 *資料依頼（{len(materials)}件）:* {shown}{more}\n"
    mode_note = "アプリ内ボタン" if not url_mode else "URLボタン"
    detail = mail_detail_url(tid)
    from_short = from_email
    if len(from_short) > 42:
        from_short = from_short[:41] + "…"
    text = (
        f"【メール要対応 {rank}/{total}】{partner}\n件名: {subject}\n"
        f"要旨: {summary}"
    )
    blocks: list[dict[str, Any]] = [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*{rank}/{total} · {partner}*\n"
                    f"*件名:* {subject[:100]}\n"
                    f"*From:* `{from_short}` · score=`{score}`\n"
                    f"*要旨:* {summary}\n"
                    f"{material_line}"
                    + (f"<{detail}|本文の詳細（Dashboard）> · " if url_mode else f"全文は「{FULL_LABEL}」 · ")
                    + (f"<{loopware_url(tid)}|ループウェアで見る> · " if _loopware_links_on() else "")
                    + f"{draft_note}"
                ),
            },
        },
        *(
            [
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        # 長押しでコピーしやすいようコードブロックで下書きを出す（チャットのみ）
                        "text": "*下書き（コピーして貼り付け）*\n```" + draft[:2500] + "```",
                    },
                }
            ]
            if chat and draft
            else []
        ),
        {
            "type": "actions",
            "block_id": f"ma_actions_{tid[:24]}",
            "elements": _button_elements(
                tid,
                url_mode=url_mode,
                chat=chat,
                materials=bool(materials),
                chat_url=chat_url,
                chat_label=chat_label,
                # URL ボタンの回（Bot・署名なし）は受け口が無いので出さない
                extra=[] if (chat or url_mode) else dio_buttons(row),
            ),
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    # Bot 本線では予備URLを載せない（Slackのリンク展開が GET 見送りを踏んで
                    # カードごと消える事故があった。URLモード時のみ予備を付ける）
                    "text": (
                        (
                            f"{mode_note} · Todoist＝電話・ポータル等の手配\n"
                            f"予備: <{ma_url(tid, 'reply')}|返信> · "
                            f"<{ma_url(tid, 'skip')}|見送り> · "
                            f"<{ma_url(tid, 'todoist')}|Todoist>"
                        )
                        if url_mode
                        else f"{mode_note} · Todoist＝電話・ポータル等の手配"
                    ),
                }
            ],
        },
    ]
    return {"text": text, "blocks": blocks, "username": "Jarvis メール要対応"}


# 既存の呼出元300秒・GHA10分に対し、投稿は180秒で打ち切り後処理の時間を残す。
POST_BUDGET_SECONDS = 180
MAX_CARD_MESSAGES = SLACK_MAX_BODY_PARTS + 1
MAX_429_RETRIES = 2
MAX_RETRY_WAIT = 5


def decision_ready(row: dict[str, Any]) -> bool:
    if is_inquiry_reminder(row):
        draft = str(row.get("draft_text") or "")
        return bool(draft.strip()) and len(body_sections(draft)) + 1 <= MAX_CARD_MESSAGES
    if is_chat_row(row):
        return True
    return original_ready_for_slack(row)


def _reminder_payload(row: dict[str, Any], *, url_mode: bool) -> dict[str, Any]:
    tid = str(row.get("id") or "")
    draft = str(row.get("draft_text") or "")
    blocks = [plain_section(f"511 問合せ催促\n件名: {str(row.get('subject') or '')[:500]}\n決めてほしいこと: 催促文を確認して送信を了承"),
              plain_section("こちらから送る催促文（相手からの受信原文ではありません）"), *body_sections(draft)]
    if not draft.strip() or len(body_sections(draft)) + 1 > MAX_CARD_MESSAGES:
        return {"text": "511 問合せ催促・下書き未確認", "blocks": [*blocks[:2], plain_section("下書きを確認できないため判断を止めています。")], "_decision_ready": False}
    button = {"type": "button", "text": {"type": "plain_text", "text": "催促文を確認して送る"},
              "action_id": MA_ACTION_IDS["reply"], "value": f"ma:reply:{tid}"}
    if url_mode:
        button = {**_button_elements(tid, url_mode=True)[0], "action_id": MA_ACTION_IDS["reply"]}
    blocks.append({"type": "actions", "elements": [button]})
    return {"text": "511 問合せ催促", "blocks": blocks, "_decision_ready": True}


def build_compact_payload(row: dict[str, Any], *, url_mode: bool, rank: int, total: int) -> dict[str, Any]:
    """原文を先に表示し、最後の投稿だけに判断ボタンを置く。"""
    if is_inquiry_reminder(row):
        return _reminder_payload(row, url_mode=url_mode)
    if is_chat_row(row):
        return _build_chat_payload(row, url_mode=url_mode, rank=rank, total=total)
    tid = str(row.get("id") or "")
    header = plain_section(
        f"116 メール要対応\n差出人: {str(row.get('from_email') or row.get('partner') or '不明')[:200]}"
        f"\n日時: {str(row.get('received_at') or '不明')[:80]}\n件名: {str(row.get('subject') or '(件名なし)')[:500]}"
        "\n決めてほしいこと: 返信・見送り・後回しの選択")
    confirmed = decision_ready(row)
    sections = body_sections(str(row.get("original_body") or "")) if confirmed else []
    if not confirmed:
        return {"text": "116 メール要対応・原文未確認", "blocks": [header, plain_section(
            f"原文未確認（欠落・途中切れ、または1件{MAX_CARD_MESSAGES}投稿の上限超過）。最初に受けた担当が原文をそろえ直し、この札で出し直します。残りは Dashboard で確認: {mail_detail_url(tid)}") ], "_decision_ready": False}
    summary = str(row.get("_extract_summary") or extract_summary(row) or "要点未作成")
    draft = str(row.get("draft_text") or "")
    footer = [plain_section("要点\n" + summary[:2500]),
              plain_section("AI の読みと案\n" + ((draft[:2500] + ("\n（案の冒頭のみ）" if len(draft) > 2500 else "")) if draft else "案は未作成。全文を読んでから返信案を作成できます。")),
              {"type": "actions", "block_id": f"ma_actions_{tid[:24]}",
               "elements": _button_elements(tid, url_mode=url_mode, materials=bool(material_items(row)),
                                            extra=[] if url_mode else [*dio_buttons(row), *mgmt_move_buttons(row), *purchase_move_buttons(row)])}]
    title = "116 メール要対応"
    if len(sections) == 1:
        return {"text": title, "blocks": [header, plain_section("受け取った文面（全文）"), *sections, *footer], "_decision_ready": True}
    # 続きが失敗した場合は footer（判断ボタン）を投稿しない。
    return {"text": title, "blocks": [header, plain_section("受け取った文面（全文・続きは同じスレッド）"), sections[0]], "_decision_ready": True,
            "_continuations": [{"text": "116 メール原文（続き）", "blocks": [part]} for part in sections[1:]]
                              + [{"text": "116 メール要対応・判断", "blocks": footer}]}


def _slack_request(req: urllib.request.Request, *, deadline: float) -> dict[str, Any]:
    for attempt in range(MAX_429_RETRIES + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Slack posting budget exceeded")
        try:
            with urllib.request.urlopen(req, timeout=min(8, remaining)) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw != "ok" else {"ok": True}
        except urllib.error.HTTPError as exc:
            if exc.code != 429 or attempt == MAX_429_RETRIES:
                raise
            delay = max(1, float(exc.headers.get("Retry-After", "1")))
            if delay > MAX_RETRY_WAIT or delay >= deadline - time.monotonic():
                raise
            time.sleep(delay)
    raise RuntimeError("Slack retry budget exceeded")


def post_bot_message(
    payload: dict[str, Any],
    *,
    dry_run: bool,
    thread_ts: str | None = None,
) -> tuple[int, str | None, str | None]:
    """Returns (rc, channel_id, message_ts). ts は見送り時の chat.delete 用。"""
    token = _bot_token()
    channel = payload.get("_channel") or _consult_channel()
    body: dict[str, Any] = {
        "channel": channel,
        "text": payload.get("text") or "メール要対応",
        "blocks": payload.get("blocks") or [],
    }
    if thread_ts:
        body["thread_ts"] = thread_ts
    body = redact_slack_payload(body)
    if dry_run:
        where = f"thread_ts={thread_ts}" if thread_ts else "channel"
        print(f"# dry-run chat.postMessage ({where})")
        print(json.dumps(body, ensure_ascii=False, indent=2)[:4000])
        return 0, channel, ("dry-run-ts" if not thread_ts else f"dry-run-card-{thread_ts}")
    if not token:
        return 3, None, None
    body.update(captain.face_fields("116", token))
    if payload.get("_replace_ts"):
        body["ts"] = payload["_replace_ts"]
        body.pop("thread_ts", None)
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        "https://slack.com/api/" + ("chat.update" if body.get("ts") else "chat.postMessage"),
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        },
        method="POST",
    )
    try:
        j = _slack_request(req, deadline=payload.get("_deadline") or time.monotonic() + POST_BUDGET_SECONDS)
        if not j.get("ok"):
            print(f"# Slack post failed: {j.get('error')}", file=sys.stderr)
            return 1, None, None
        return 0, str(j.get("channel") or channel), str(j.get("ts") or body.get("ts") or "") or None
    except (OSError, ValueError) as exc:
        print(f"# Slack post failed: {type(exc).__name__}", file=sys.stderr)
        return 1, None, None


def post_webhook(payload: dict[str, Any], *, dry_run: bool) -> tuple[int, str | None, str | None]:
    payload = redact_slack_payload({k: v for k, v in payload.items() if not k.startswith("_")})
    url = _webhook_consult()
    if dry_run:
        print("# dry-run Slack webhook payload")
        print(json.dumps(payload, ensure_ascii=False, indent=2)[:4000])
        return 0, None, None
    if not url:
        print("❌ SLACK_WEBHOOK_AI_TEAM_CONSULT（or REPORT）未設定", file=sys.stderr)
        return 2, None, None
    data = json.dumps({k: v for k, v in payload.items() if not k.startswith("_")}).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        result = _slack_request(req, deadline=payload.get("_deadline") or time.monotonic() + POST_BUDGET_SECONDS)
        return (0 if result.get("ok") else 1), None, None
    except (OSError, ValueError) as exc:
        print(f"# Slack webhook failed: {type(exc).__name__}", file=sys.stderr)
        return 1, None, None


def post_slack(
    payload: dict[str, Any],
    *,
    dry_run: bool,
    force_webhook: bool,
    thread_ts: str | None = None,
) -> tuple[int, str | None, str | None]:
    parts = [payload, *(payload.get("_continuations") or [])]
    if len(parts) > MAX_CARD_MESSAGES:
        return 1, None, None
    use_bot = bool(_bot_token()) and not force_webhook
    if not use_bot:
        if len(parts) > 1:
            print("# 全文のスレッド分割には Slack Bot が必要。判断カードは投稿しません", file=sys.stderr)
            return 1, None, None
        return post_webhook(payload, dry_run=dry_run)
    fingerprint = hashlib.sha256(json.dumps(
        [{k: p[k] for k in ("text", "blocks") if k in p} for p in parts],
        ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    resume = payload.get("_resume") or {}
    same_plan = resume.get("fingerprint") == fingerprint
    start = int(resume.get("next_part") or 0) if same_plan else 0
    first_ts = resume.get("first_ts")
    last_ts = resume.get("last_ts")
    channel = resume.get("channel")
    parent_ts = resume.get("thread_ts") if first_ts else thread_ts
    deadline = payload.get("_deadline") or time.monotonic() + POST_BUDGET_SECONDS
    for i in range(start, len(parts)):
        if time.monotonic() >= deadline:
            return 1, channel, None
        if i > start and not dry_run:
            time.sleep(min(1.1, max(0, deadline - time.monotonic())))
        part = {**parts[i], "_deadline": deadline}
        if channel:
            part["_channel"] = channel
        if i == 0 and first_ts:
            part["_replace_ts"] = first_ts
        rc, channel, last_ts = post_bot_message(part, dry_run=dry_run,
            thread_ts=parent_ts if i == 0 else parent_ts or first_ts)
        if rc != 0 or not last_ts:
            return rc or 1, channel, None
        first_ts = first_ts or last_ts
        checkpoint = {"fingerprint": fingerprint, "next_part": i + 1, "first_ts": first_ts,
                      "last_ts": last_ts, "channel": channel, "thread_ts": parent_ts}
        if payload.get("_on_progress") and not dry_run:
            try:
                payload["_on_progress"](checkpoint)
            except Exception as exc:
                print(f"# Slack checkpoint failed: {type(exc).__name__}", file=sys.stderr)
                return 1, channel, None
    return 0, channel, last_ts


def _sb():
    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    return create_client(url, key)


def fetch_one(tid: str) -> dict[str, Any] | None:
    sb = _sb()
    r = (
        sb.table("triage_items")
        .select(
            "id,status,subject,draft_text,original_body,from_email,partner,"
            "account,lane,kind,summary,payload,received_at,priority,"
            "folder,gmail_thread_id,created_at,"
            "gmail_message_id"
        )
        .eq("id", tid)
        .limit(1)
        .execute()
    )
    rows = r.data or []
    return rows[0] if rows else None


def _gmail_service(token_name: str) -> Any:
    """Mac / GHA（token 展開後）で Gmail modify 用 service を返す。"""
    sys.path.insert(0, str(MANUAL_DIR))
    from gmail_api_scopes import GMAIL_SCOPES_READ_MODIFY  # type: ignore
    from gmail_to_yoritoori import build_service_for_token  # type: ignore

    token_env = (os.environ.get("GMAIL_ADMIN_TOKEN_PATH") or "").strip()
    if token_env and token_name in (
        "token_livingsupport.json",
        "token_admin.json",
    ):
        token = Path(token_env)
    else:
        token = MANUAL_DIR / token_name
    if not token.is_file():
        raise FileNotFoundError(f"token missing: {token}")
    service, _ = build_service_for_token(
        token, scopes=list(GMAIL_SCOPES_READ_MODIFY), open_browser=False
    )
    if not service:
        raise RuntimeError(f"failed gmail service for {token_name}")
    return service


def mark_gmail_read_after_slack(
    sb: Any,
    rows: list[dict[str, Any]],
    *,
    dry_run: bool = False,
) -> dict[str, int]:
    """Slack ダイジェスト／カードに出した件を Gmail 既読（物件取込と同型）。

    gmail_message_id がある行だけ。失敗しても Slack 投稿は成功のまま（soft-fail）。
    取りこぼしは morning の triage_gmail_read_catchup が埋める。
    """
    if os.environ.get("JARVIS_MAIL_ACTION_GMAIL_READ_DISABLE", "").strip() in {
        "1",
        "true",
        "yes",
    }:
        print("# gmail_read: disabled via JARVIS_MAIL_ACTION_GMAIL_READ_DISABLE")
        return {"ok": 0, "fail": 0, "skip": len(rows), "disabled": 1}

    ok = 0
    fail = 0
    skip = 0
    services: dict[str, Any] = {}

    for row in rows:
        tid = str(row.get("id") or "")
        gid = str(row.get("gmail_message_id") or "").strip()
        pl0 = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if pl0.get("gmail_read_at"):
            skip += 1
            continue
        if not gid:
            skip += 1
            continue
        account = _mailbox_of(row).lower()  # m19m 宛でも読む先は admin 受信箱（payload.mailbox_account）
        token_name = TOKEN_BY_ACCOUNT.get(account, "token_livingsupport.json")
        if dry_run:
            print(
                f"# dry-run gmail_read id={tid} gmail={gid} account={account}"
            )
            ok += 1
            continue
        try:
            if token_name not in services:
                services[token_name] = _gmail_service(token_name)
            services[token_name].users().messages().modify(
                userId="me",
                id=gid,
                body={"removeLabelIds": ["UNREAD"]},
            ).execute()
            # payload を再読して slack_ma_* を潰さない
            r = (
                sb.table("triage_items")
                .select("payload")
                .eq("id", tid)
                .limit(1)
                .execute()
            )
            raw = (r.data or [{}])[0].get("payload")
            pl = dict(raw) if isinstance(raw, dict) else {}
            pl["gmail_read_at"] = datetime.now(timezone.utc).isoformat()
            pl["gmail_read_on"] = "slack_ma_digest"
            pl.pop("gmail_read_pending", None)
            pl.pop("gmail_read_error", None)
            sb.table("triage_items").update(
                {"payload": pl, "updated_at": now_iso()}
            ).eq("id", tid).execute()
            ok += 1
            print(f"📎 gmail_read: id={tid} gmail={gid} account={account}")
        except Exception as e:
            fail += 1
            print(
                f"# gmail_read soft-fail id={tid} gid={gid[:16]}: {e}",
                file=sys.stderr,
            )
            try:
                r = (
                    sb.table("triage_items")
                    .select("payload")
                    .eq("id", tid)
                    .limit(1)
                    .execute()
                )
                raw = (r.data or [{}])[0].get("payload")
                pl = dict(raw) if isinstance(raw, dict) else {}
                pl["gmail_read_pending"] = True
                pl["gmail_read_error"] = str(e)[:200]
                pl["gmail_read_on"] = "slack_ma_digest"
                sb.table("triage_items").update({"payload": pl}).eq(
                    "id", tid
                ).execute()
            except Exception:
                pass

    return {"ok": ok, "fail": fail, "skip": skip, "dry_run": int(dry_run)}


def _star_check_enabled() -> bool:
    return (os.environ.get("JARVIS_MAIL_ACTION_STAR_CHECK") or "1").strip().lower() not in {
        "0",
        "false",
        "no",
    }


def filter_star_or_todoist_done(
    rows: list[dict[str, Any]],
    *,
    service_for: Any = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """判断B: Gmail でスター付き／ラベル「Todoist済」のメールは 116 に出さない。

    スター付き＝松野さんが選んだもの。予定タスク「スター付きメール→Todoist起票」が起票する。
    Gmail に繋がらない・ID が無い行は外さずに出す（出ないことの方が害が大きい）。
    service_for(token_name) は差し替え用（テスト）。既定は _gmail_service。
    """
    stats = {"star_excluded": 0, "star_check_unavailable": 0, "star_checked": 0}
    if not rows or not _star_check_enabled():
        return rows, stats
    get_service = service_for or _gmail_service
    services: dict[str, Any] = {}
    done_label_ids: dict[str, str] = {}
    broken: set[str] = set()
    kept: list[dict[str, Any]] = []
    for row in rows:
        gid = str(row.get("gmail_message_id") or "").strip()
        if not gid or row.get("_reply_wait"):
            kept.append(row)
            continue
        account = _mailbox_of(row).lower()  # m19m 宛でも読む先は admin 受信箱（payload.mailbox_account）
        token_name = TOKEN_BY_ACCOUNT.get(account, "token_livingsupport.json")
        if token_name in broken:
            stats["star_check_unavailable"] += 1
            kept.append(row)
            continue
        try:
            if token_name not in services:
                svc = get_service(token_name)
                labels = svc.users().labels().list(userId="me").execute().get("labels") or []
                done_label_ids[token_name] = next(
                    (str(lb.get("id")) for lb in labels if lb.get("name") == TODOIST_DONE_LABEL),
                    "",
                )
                services[token_name] = svc
            msg = (
                services[token_name]
                .users()
                .messages()
                .get(userId="me", id=gid, format="minimal")
                .execute()
            )
        except Exception as e:  # noqa: BLE001 — soft-fail: 外さずに出す
            if token_name not in services:
                broken.add(token_name)
            stats["star_check_unavailable"] += 1
            print(f"# star check soft-fail id={row.get('id')}: {str(e)[:120]}", file=sys.stderr)
            kept.append(row)
            continue
        stats["star_checked"] += 1
        label_ids = set(msg.get("labelIds") or [])
        done_id = done_label_ids.get(token_name) or ""
        if "STARRED" in label_ids or (done_id and done_id in label_ids):
            stats["star_excluded"] += 1
            print(f"# star/Todoist済 exclude id={row.get('id')}")
            continue
        kept.append(row)
    return kept, stats


def rules_unavailable_ops_due(sb: Any | None) -> bool:
    """判断C の #ops 1行を6時間に1回までにする（sync_meta 共有・読めなければ出す）。"""
    if sb is None:
        return True
    try:
        r = (
            sb.table("sync_meta")
            .select("value")
            .eq("key", RULES_UNAVAILABLE_META_KEY)
            .limit(1)
            .execute()
        )
        raw = ((r.data or [{}])[0] or {}).get("value")
        obj = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
        at = str((obj or {}).get("at") or "")
        if at:
            ts = datetime.fromisoformat(at.replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            age_h = (datetime.now(timezone.utc) - ts).total_seconds() / 3600
            if age_h < RULES_UNAVAILABLE_OPS_HOURS:
                return False
    except Exception as e:  # noqa: BLE001
        print(f"# rules_unavailable meta load skip: {e}", file=sys.stderr)
    return True


def rules_unavailable_ops_text(warnings: list[str]) -> str:
    lines = [
        "🟡【ops】116 メール要対応 — ルール帳を読めないまま投稿しました",
        "・この回は確定ルール（hide／boost 等）を効かせていません。ダイジェストにも印を付けています",
    ]
    if warnings:
        lines.append(f"・理由: {warnings[0][:120]}")
    lines.append(
        "・確認: python3 scripts/jarvis_learned_rules.py "
        "docs/AIエージェントチーム/100_連絡・物件動向把握室/116_メール要対応係/learned_rules.md"
    )
    return "\n".join(lines)


def notify_rules_unavailable_ops(sb: Any | None, warnings: list[str], *, dry_run: bool) -> bool:
    text = rules_unavailable_ops_text(warnings)
    if dry_run:
        print("# dry-run ops: " + text.replace("\n", " / "))
        return True
    if not rules_unavailable_ops_due(sb):
        print("# rules_unavailable ops skip（6時間以内に通知済み）", file=sys.stderr)
        return False
    post = REPO / "scripts" / "jarvis_slack_webhook_post.py"
    if not post.is_file():
        return False
    import subprocess

    subprocess.run(
        [sys.executable, str(post), "--channel", "ops", "--text", text, "--username", "116 メール要対応", "--agent", "116"],
        cwd=str(REPO),
        check=False,
    )
    if sb is not None:
        try:
            sb.table("sync_meta").upsert(
                {
                    "key": RULES_UNAVAILABLE_META_KEY,
                    "value": json.dumps({"at": now_iso()}, ensure_ascii=False),
                    "updated_at": now_iso(),
                },
                on_conflict="key",
            ).execute()
        except Exception as e:  # noqa: BLE001
            print(f"# rules_unavailable meta save skip: {e}", file=sys.stderr)
    return True


def green_report_due(today: str | None = None) -> bool:
    until = (os.environ.get("JARVIS_MAIL_ACTION_GREEN_UNTIL") or GREEN_REPORT_UNTIL_DEFAULT).strip()
    d = today or datetime.now(JST).strftime("%Y-%m-%d")
    return bool(until) and d <= until


def run_report_text(rc: int, s: dict[str, Any]) -> str:
    st = s.get("stats") or {}
    warn = rc != 0 or bool(st.get("rules_unavailable"))
    head = "🟡" if warn else "🟢"
    when = datetime.now(JST).strftime("%m/%d %H:%M")
    lines = [f"{head}【報告】116 メール要対応 — {when}"]
    if rc != 0:
        lines.append(f"・投稿が途中で止まりました（rc={rc}）。詳しくは #ops／実行ログ")
    if s.get("skipped_reason"):
        lines.append(f"・カード 0件（{s['skipped_reason']}）")
    else:
        lines.append(f"・カード {int(s.get('posted') or 0)}件を #consult に出しました")
    if st.get("star_excluded"):
        lines.append(f"・スター付き・Todoist済で外した {st['star_excluded']}件（スター起票の担当）")
    if st.get("star_check_unavailable"):
        lines.append(f"・スター確認できず {st['star_check_unavailable']}件（外さずに出した）")
    lines.append("・ルール帳: 未適用（読めず）" if st.get("rules_unavailable") else f"・ルール帳: 確定 {int(st.get('rules') or 0)}件を適用")
    until = (os.environ.get("JARVIS_MAIL_ACTION_GREEN_UNTIL") or GREEN_REPORT_UNTIL_DEFAULT).strip()
    lines.append(f"（変更直後の確認用。{until[5:].replace('-', '/')} まで毎回、以後は異常時の #ops だけ）")
    return "\n".join(lines)


def post_run_report(rc: int) -> None:
    s = RUN_SUMMARY
    if not s.get("from_triage") or s.get("dry_run") or s.get("disabled") or s.get("lock_busy") or not green_report_due():
        return
    post = REPO / "scripts" / "jarvis_slack_webhook_post.py"
    if not post.is_file():
        return
    import subprocess

    try:
        subprocess.run(
            [sys.executable, str(post), "--channel", "report", "--text", run_report_text(rc, s),
             "--username", "116 メール要対応", "--agent", "116"],
            cwd=str(REPO),
            check=False,
            timeout=60,
        )
    except Exception as e:  # noqa: BLE001 — 報告の失敗で本線を止めない
        print(f"# run report skip: {e}", file=sys.stderr)


FRESH_HOURS = 48
MORNING_ZERO_META_KEY = "mail_action_morning_zero_line_on"


def morning_zero_line_text(stats: dict[str, Any]) -> str:
    """朝の回でカード 0 件のとき #report に出す 1 行（止まったのか 0 件なのかを見分ける用）。"""
    return (
        f"🟢 116 要対応0件（流し読み{int(stats.get('skim_skip') or 0)}"
        f"・業者返信{int(stats.get('vendor_skip') or 0)}）"
    )


def morning_zero_line_due(*, morning: bool, from_triage: bool, posted: int, final_rows: int) -> bool:
    """朝の回・カード 0 件のときだけ 1 行を出す。

    2026-12-11〜（大佐の決定・松野さん了承）: 0件は #report に出さない。
    戻す時は scripts/jarvis_report_quiet_100.py の P116_POST_ZERO_LINE（差し替え）か env JARVIS_REPORT_QUIET_100=0。
    """
    import jarvis_report_quiet_100 as quiet  # noqa: PLC0415

    if not quiet.should_post_116_zero():
        return False
    return bool(morning and from_triage and posted == 0 and final_rows == 0)


def notify_morning_zero_line(sb: Any | None, stats: dict[str, Any], *, dry_run: bool) -> bool:
    """1日1回まで。dry-run は文だけ表示し、送信も記録もしない。"""
    text = morning_zero_line_text(stats)
    if dry_run:
        print("# dry-run morning zero line: " + text)
        return True
    today = datetime.now(JST).strftime("%Y-%m-%d")
    if sb is not None:
        try:
            r = sb.table("sync_meta").select("value").eq("key", MORNING_ZERO_META_KEY).limit(1).execute()
            raw = ((r.data or [{}])[0] or {}).get("value")
            obj = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
            if str((obj or {}).get("date") or "") == today:
                print("# morning zero line skip（今日は出し済み）", file=sys.stderr)
                return False
        except Exception as e:  # noqa: BLE001
            print(f"# morning zero meta load skip: {e}", file=sys.stderr)
    post = REPO / "scripts" / "jarvis_slack_webhook_post.py"
    if not post.is_file():
        return False
    import subprocess

    subprocess.run(
        [sys.executable, str(post), "--channel", "report", "--text", text, "--username", "116 メール要対応", "--agent", "116"],
        cwd=str(REPO),
        check=False,
        timeout=60,
    )
    if sb is not None:
        try:
            sb.table("sync_meta").upsert(
                {"key": MORNING_ZERO_META_KEY, "value": json.dumps({"date": today}, ensure_ascii=False),
                 "updated_at": now_iso()},
                on_conflict="key",
            ).execute()
        except Exception as e:  # noqa: BLE001
            print(f"# morning zero meta save skip: {e}", file=sys.stderr)
    return True
ALL_EXCLUDED_META_KEY = "mail_action_all_excluded_ops_at"


def _is_fresh(row: dict[str, Any]) -> int:
    """直近 FRESH_HOURS 以内に届いた行なら 1（除外の「黙って落ちた」判定用）。"""
    try:
        return 1 if _age_hours(str(row.get("received_at") or "")) <= FRESH_HOURS else 0
    except Exception:  # noqa: BLE001
        return 0


def skip_summary_line(stats: dict[str, Any], *, posted: int) -> str:
    """除外の内訳を1行で（night_triage のログ末尾切れ対策で短い key=value 形式）。"""
    keys = (
        "pending_loaded", "pool", "ranked", "skim_skip", "self_skip", "muted",
        "policy_hidden", "rule_hidden", "vendor_skip", "already_posted", "twin_posted",
        "star_excluded", "fresh_excluded", "mute_entries", "original_unconfirmed", "unconfirmed_cards",
    )
    body = " ".join(f"{k}={int(stats.get(k) or 0)}" for k in keys)
    return f"# skip_summary: posted={posted} {body}"


def all_excluded_ops_needed(stats: dict[str, Any], *, final_rows: int) -> bool:
    """新着の候補があったのに、除外で投稿 0 件になったか。"""
    return final_rows == 0 and int(stats.get("fresh_excluded") or 0) > 0


def all_excluded_ops_text(stats: dict[str, Any]) -> str:
    return "\n".join(
        [
            "🟡【ops】116 メール要対応 — 新着の候補があったのに全て除外され 0 件でした",
            f"・直近{FRESH_HOURS}時間の新着 {int(stats.get('fresh_excluded') or 0)}件が除外"
            f"（流し読み {int(stats.get('skim_skip') or 0)}・ミュート {int(stats.get('muted') or 0)}"
            f"・送信元設定 {int(stats.get('policy_hidden') or 0)}・ルール {int(stats.get('rule_hidden') or 0)}）",
            "・本当に不要な通知なら対応不要。大事なメールが流し読み扱いになっていないかだけ確認してください",
            "・判定は 100室側で見直し（このメッセージは1日1回まで）",
        ]
    )


def notify_all_excluded_ops(sb: Any | None, stats: dict[str, Any], *, dry_run: bool) -> bool:
    text = all_excluded_ops_text(stats)
    if dry_run:
        print("# dry-run ops: " + text.replace("\n", " / "))
        return True
    if sb is not None:
        try:
            r = sb.table("sync_meta").select("value").eq("key", ALL_EXCLUDED_META_KEY).limit(1).execute()
            raw = ((r.data or [{}])[0] or {}).get("value")
            obj = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
            at = str((obj or {}).get("at") or "")
            if at:
                ts = datetime.fromisoformat(at.replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                if (datetime.now(timezone.utc) - ts).total_seconds() < 20 * 3600:
                    print("# all_excluded ops skip（20時間以内に通知済み）", file=sys.stderr)
                    return False
        except Exception as e:  # noqa: BLE001
            print(f"# all_excluded meta load skip: {e}", file=sys.stderr)
    post = REPO / "scripts" / "jarvis_slack_webhook_post.py"
    if not post.is_file():
        return False
    import subprocess

    subprocess.run(
        [sys.executable, str(post), "--channel", "ops", "--text", text, "--username", "116 メール要対応", "--agent", "116"],
        cwd=str(REPO),
        check=False,
        timeout=60,
    )
    if sb is not None:
        try:
            sb.table("sync_meta").upsert(
                {"key": ALL_EXCLUDED_META_KEY, "value": json.dumps({"at": now_iso()}, ensure_ascii=False),
                 "updated_at": now_iso()},
                on_conflict="key",
            ).execute()
        except Exception as e:  # noqa: BLE001
            print(f"# all_excluded meta save skip: {e}", file=sys.stderr)
    return True


# 新しい pool 件の外にある「未提示」の要対応を何件まで足すか（古い順）
UNSHOWN_BACKLOG_LIMIT = 20
# 上の件数に絞る前に読む件数。業者返信・自動通知はカードに出ないまま残るので、
# 先に20件で切ると古いそれらだけで枠が埋まり、人の要対応が一度も出なかった（2026-12-31 アイテム589）
UNSHOWN_BACKLOG_SCAN = 300


def pick_unshown_backlog(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """未提示の古い順の行から、116 が要対応として数える物だけを枠の件数まで選ぶ。"""
    from jarvis_mail_ops_signal import is_human_item

    return [x for x in rows if is_human_item(x)][:UNSHOWN_BACKLOG_LIMIT]


def merge_unshown_backlog(
    rows_all: list[dict[str, Any]], backlog: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """新しい順の pool に、まだカードに出していない古い要対応を後ろに足す（重複は足さない）。

    足した物も下の仕分け（流し読み・ミュート・ルール帳・投稿済み）をそのまま通る。
    枠（limit）とスコア順は変えないので、新しい物より優先されるのはスコアが高い時だけ。
    """
    seen = {str(x.get("id")) for x in rows_all}
    extra = []
    for x in backlog:
        tid = str(x.get("id"))
        pl = x.get("payload") if isinstance(x.get("payload"), dict) else {}
        if tid in seen or pl.get("slack_ma_posted_at"):
            continue
        # 松野さんがループウェアで「待つ」にした物は聞き直さない（決まり⑤）
        if pl.get("loopware_hesitated_at") or pl.get("loopware_stay_reason"):
            continue
        seen.add(tid)
        extra.append(x)
    return rows_all + extra


def find_posted_twins(
    sb: Any, rows: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """rows のうち、同じメールの別の行がもう Slack に出ている物 → {row id: 出た行}。

    12/27 朝: GHA の行を 05:05 に出した後、05:07 に Mac の行（Gmail の id なし）が入り、
    05:10 にもう1枚出た。同じ回の候補どうししか比べていなかったため。
    出た行の status は問わない（返信・見送り済みでも、そのメールのカードは出ている）。
    """
    cands = [r for r in rows if twin_eligible(r)]
    if not cands:
        return {}
    others = load_twin_rows(sb, [str(r.get("received_at") or "") for r in cands])
    posted = [
        o
        for o in others
        if isinstance(o.get("payload"), dict) and o["payload"].get("slack_ma_posted_at")
    ]
    hits: dict[str, dict[str, Any]] = {}
    for r in cands:
        tw = next((o for o in posted if same_mail_twin(r, o)), None)
        if tw is not None:
            hits[str(r.get("id") or "")] = tw
    return hits


def mark_twin_sibling(sb: Any, row: dict[str, Any], twin: dict[str, Any]) -> bool:
    """出た行の双子に「出し済み（sibling_of）」の印だけ付ける。ダイジェストの鍵は写さない
    （写すと見送り後のダイジェストに同じ件が残る）。status は変えない。"""
    tid = str(row.get("id") or "")
    tpl = twin.get("payload") if isinstance(twin.get("payload"), dict) else {}
    try:
        cur = (
            sb.table("triage_items").select("id,payload,status").eq("id", tid).limit(1).execute()
        ).data or []
        if not cur:
            return False
        pl = cur[0].get("payload") if isinstance(cur[0].get("payload"), dict) else {}
        if pl.get("slack_ma_posted_at"):
            return False
        stamped = _stamp_posted_payload(
            pl,
            score=None,
            summary="",
            slack_channel=str(tpl.get("slack_ma_channel") or "") or None,
            slack_ts=str(tpl.get("slack_ma_ts") or "") or None,
            digest_channel=None,
            digest_ts=None,
            sibling_of=str(twin.get("id") or ""),
        )
        stamped["slack_ma_dedupe_via"] = "same_mail_twin"
        sb.table("triage_items").update({"payload": stamped, "updated_at": now_iso()}).eq(
            "id", tid
        ).execute()
        print(f"# twin sibling id={tid} of={twin.get('id')}")
        return True
    except Exception as e:  # noqa: BLE001 — 印の失敗で本線を止めない（次の回にまた見る）
        print(f"# twin sibling skip {tid}: {e}", file=sys.stderr)
        return False


def load_pending_from_supabase(
    *, limit: int, dry_run: bool = False, route: str = "consult", extra_rows: list[dict[str, Any]] | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """要対応の候補。route=mgmt は管理会社・仲介、purchase は購入の分だけ（呼ぶのは jarvis_mail_action_dio.py の係）。

    仕分け（ミュート・ルール帳・スター・双子）はどちらも同じ。出し先だけが違う。
    """
    sb = _sb()
    router = channel_router(sb, route=route)
    mgmt_routed = 0
    mute = load_mute_registry(sb)
    policies = load_sender_policies(sb)
    policy_hidden = 0
    policy_closed = 0
    pool = max(limit * 10, 60)
    r = (
        sb.table("triage_items")
        .select(
            "id,status,subject,draft_text,original_body,from_email,partner,"
            "account,lane,kind,summary,payload,received_at,priority,"
            "folder,gmail_thread_id,created_at,"
            "gmail_message_id"
        )
        .eq("status", "pending")
        .order("received_at", desc=True)
        .limit(pool)
        .execute()
    )
    rows_all: list[dict[str, Any]] = list(r.data or [])
    # 見落としで「要対応だった」と戻されたものは古くても拾う
    try:
        miss = (
            sb.table("triage_items")
            .select(
                "id,status,subject,draft_text,original_body,from_email,partner,"
                "account,lane,kind,summary,payload,received_at,priority,"
                "folder,gmail_thread_id,created_at,"
                "gmail_message_id"
            )
            .eq("status", "pending")
            .eq("payload->>loopware_miss", "true")
            .limit(20)
            .execute()
        )
        seen_ids = {str(x.get("id")) for x in rows_all}
        rows_all = [x for x in (miss.data or []) if str(x.get("id")) not in seen_ids] + rows_all
    except Exception as e:
        print(f"# loopware miss load soft-fail: {e}", file=sys.stderr)
    # まだ一度もカードに出していない古い要対応（流し読みが多い日は新しい pool 件に入らず、
    # 誰にも聞かないまま 116 の赤に残り続けていた・KPI アイテム589 2026-12-23）
    try:
        backlog = (
            sb.table("triage_items")
            .select(
                "id,status,subject,draft_text,original_body,from_email,partner,"
                "account,lane,kind,summary,payload,received_at,priority,"
                "folder,gmail_thread_id,created_at,"
                "gmail_message_id"
            )
            .eq("status", "pending")
            .in_("kind", ["mail", "chat"])
            .is_("payload->>slack_ma_posted_at", "null")
            .order("created_at", desc=False)
            .limit(UNSHOWN_BACKLOG_SCAN)
            .execute()
        )
        rows_all = merge_unshown_backlog(rows_all, pick_unshown_backlog(list(backlog.data or [])))
    except Exception as e:  # noqa: BLE001 — 補充の失敗で本線を止めない
        print(f"# unshown backlog load soft-fail: {e}", file=sys.stderr)
    if extra_rows:
        have = {str(x.get("id")) for x in rows_all}
        rows_all = [x for x in extra_rows if str(x.get("id")) not in have] + rows_all
    from jarvis_kurashift_re_inquiry_channel import is_mail_action_excluded
    from jarvis_learned_rules import apply_to_row, load_rulebook
    from jarvis_mail_human import has_strong_action_signal, looks_human_mail
    from jarvis_night_triage_general import NOISE_FROM_RE

    book = load_rulebook("116")
    for w in book.warnings:
        print(f"# learned_rules 116: {w}", file=sys.stderr)
    if book.unavailable:
        print("# learned_rules 116: ルール帳を読めません → 続行（ルール未適用の印）", file=sys.stderr)
    rule_hidden = 0
    pool_rows: list[dict[str, Any]] = []
    muted_n = 0
    skipped_vendor = 0
    skipped_skim = 0
    skipped_posted = 0
    skipped_self = 0
    loopware_miss_n = 0
    fresh_excluded = 0  # 直近 FRESH_HOURS の新着で、判定により除外された件数（黙って落ちた疑い）
    for row in rows_all:
        tid = str(row.get("id") or "")
        if tid.startswith("re-vendor-"):
            skipped_vendor += 1
            continue
        pl = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if pl.get("re_vendor_reply"):
            skipped_vendor += 1
            continue
        # estate 送信・BCC 誤ラベルの自分発信は要対応に出さない
        if is_mail_action_excluded(
            from_email=str(row.get("from_email") or ""),
            body=str(row.get("original_body") or ""),
        ):
            skipped_self += 1
            continue
        # 管理会社・仲介は専用チャンネルだけに出す（二重に出さない・アイテム738）
        dest = router(row) if router else "consult"
        if dest != route:
            mgmt_routed += dest == "mgmt"
            continue
        if route != "consult":
            state = str((pl.get({"mgmt": "mgmt_route", "purchase": "slack_purchase_route"}[route]) or {}).get("status") or "")
            if state == "posted":
                continue
            # 人が移すと決めた物と、係が途中まで持っている物は仕分けに掛けない
            if state == "requested" or (route == "purchase" and state in ("posting", "waiting")):
                pool_rows.append(row)
                continue
        # 見落とし → 仕分け・ミュート・投稿済みの判定を通さず1回だけ出し直す
        if is_loopware_miss_due(pl):
            loopware_miss_n += 1
            pool_rows.append(row)
            continue
        kind = str(row.get("kind") or "").lower()
        lane = str(row.get("lane") or "").lower()
        pri = str(row.get("priority") or "").lower()
        subj = str(row.get("subject") or "")
        if NOISE_SUBJECT_RE.search(subj) and not (row.get("draft_text") or "").strip():
            skipped_skim += 1
            fresh_excluded += _is_fresh(row)
            continue
        # OTP・請求通知・申込完了など返信不要定型は再掲しない
        if NO_REPLY_SUBJECT_RE.search(subj) and not (row.get("draft_text") or "").strip():
            skipped_skim += 1
            fresh_excluded += _is_fresh(row)
            continue
        partner_name = str(row.get("partner") or "")
        # ★Journal の関心で「要確認」に上げた物（intent_promoted_at）は販促の見分けで落とさない
        # （送信者名に販促の語が入るだけで落ち、聞かないまま 116 の赤に残っていた・KPI アイテム589）
        if (
            (
                PROMO_SUBJECT_RE.search(subj)
                or PROMO_PARTNER_RE.search(partner_name)
            )
            and not (row.get("draft_text") or "").strip()
            and not pl.get("intent_promoted_at")
        ):
            skipped_skim += 1
            fresh_excluded += _is_fresh(row)
            continue
        strong = bool(
            not NOISE_FROM_RE.search(str(row.get("from_email") or ""))
            and has_strong_action_signal(
                str(row.get("from_email") or ""),
                subj,
                str(row.get("original_body") or ""),
            )
        )
        if kind == "skim" and pri != "high" and not strong and not (row.get("draft_text") or "").strip():
            skipped_skim += 1
            fresh_excluded += _is_fresh(row)
            continue
        # 一般メールは人が書いたものだけ（カード・銀行・販促の自動送信は要約側）
        if (
            lane == "general"
            and not strong
            and not (row.get("draft_text") or "").strip()
            and not looks_human_mail(
                str(row.get("from_email") or ""),
                subj,
                str(row.get("original_body") or ""),
            )
        ):
            skipped_skim += 1
            fresh_excluded += _is_fresh(row)
            continue
        if lane == "openchat":
            continue
        pol = sender_policy(policies, str(row.get("from_email") or ""))
        if pol in ("hide", "auto_done"):
            policy_hidden += 1
            fresh_excluded += _is_fresh(row)
            if pol == "auto_done" and not dry_run and auto_close_by_policy(sb, row):
                policy_closed += 1
            continue
        if pol != "always" and is_muted(mute, str(row.get("from_email") or "")):
            muted_n += 1
            fresh_excluded += _is_fresh(row)
            continue
        ap = apply_to_row(book, row)
        if ap.hidden:
            rule_hidden += 1
            fresh_excluded += _is_fresh(row)
            continue
        if ap.rule_ids:
            row = {**row, "_rule_delta": ap.delta, "_applied_rules": ap.rule_ids}
        if pl.get("slack_ma_posted_at") and not os.environ.get(
            "JARVIS_MAIL_ACTION_REPOST"
        ):
            skipped_posted += 1
            continue
        pool_rows.append(row)

    # 同じメールの別の行（GHA / Mac の取込の双子）がもう出ていれば出さない（アイテム660）
    twin_posted = 0
    if not os.environ.get("JARVIS_MAIL_ACTION_REPOST"):
        check = [
            r
            for r in pool_rows
            if not is_loopware_miss_due(r.get("payload") if isinstance(r.get("payload"), dict) else {})
        ]
        try:
            twins = find_posted_twins(sb, check)
        except Exception as e:  # noqa: BLE001 — 読めない時は従来どおり（重複は出うる）
            print(f"# twin posted check soft-fail: {e}", file=sys.stderr)
            twins = {}
        if twins:
            kept: list[dict[str, Any]] = []
            for r in pool_rows:
                tw = twins.get(str(r.get("id") or ""))
                if tw is None:
                    kept.append(r)
                    continue
                twin_posted += 1
                print(f"# skip twin of posted id={r.get('id')} posted={tw.get('id')}")
                if not dry_run:
                    mark_twin_sibling(sb, r, tw)
            pool_rows = kept

    keys = [content_dedupe_key(r) for r in pool_rows]
    content_dupes = max(0, len(keys) - len(set(keys)))
    # Mac/GHA の双子を枠分け前にまとめ、原文がそろった方を残す。
    pool_rows = rank_candidates(pool_rows, limit=len(pool_rows))
    if route == "mgmt":  # 原文がそろっている物だけが来る（mgmt.destination）。長い物は係が分けて出す
        picked, star_stats = filter_star_or_todoist_done(pool_rows[: limit + STAR_CHECK_EXTRA])
        return picked[:limit], {"mgmt_ranked": len(picked[:limit]), **star_stats}
    ready_pool = [row for row in pool_rows if decision_ready(row)]
    unconfirmed_pool = [row for row in pool_rows if not decision_ready(row)]
    ready_ids = {str(row.get("id")) for row in ready_pool}
    extra = STAR_CHECK_EXTRA if _star_check_enabled() else 0
    selected = rank_candidates(ready_pool, limit=limit + near_miss_n() + extra)
    notice_limit = 5 if limit > 0 else 0
    selected += rank_candidates(unconfirmed_pool, limit=notice_limit + extra)
    selected, star_stats = filter_star_or_todoist_done(selected)
    ranked_all = [row for row in selected if str(row.get("id")) in ready_ids][:limit + near_miss_n()]
    notices = [row for row in selected if str(row.get("id")) not in ready_ids][:notice_limit]
    if book.unavailable:
        ranked_all = [{**r, "_rules_unavailable": True} for r in ranked_all]
        notices = [{**r, "_rules_unavailable": True} for r in notices]
    ranked = ranked_all[:limit]
    near = ranked_all[limit:]
    stats = {
        "pending_loaded": len(rows_all),
        "fresh_excluded": fresh_excluded,
        "pool": len(pool_rows),
        "ranked": len(ranked),
        "original_unconfirmed": len(unconfirmed_pool),
        "unconfirmed_cards": len(notices),
        "muted": muted_n,
        "policy_hidden": policy_hidden,
        "policy_closed": policy_closed,
        "rule_hidden": rule_hidden,
        "rules": len(book.confirmed) + len(book.exceptions),
        "rules_unavailable": bool(book.unavailable),
        "rules_warnings": list(book.warnings)[:3],
        **star_stats,
        "vendor_skip": skipped_vendor,
        "mgmt_routed": mgmt_routed,
        "skim_skip": skipped_skim,
        "self_skip": skipped_self,
        "already_posted": skipped_posted,
        "twin_posted": twin_posted,
        "loopware_miss": loopware_miss_n,
        "content_dupes": content_dupes,
        "mute_entries": len(mute.get("entries") or {}),
        "top_scores": [
            {
                "id": str(x.get("id")),
                "score": x.get("_score"),
                "reasons": x.get("_score_reasons"),
                "applied_rules": x.get("_applied_rules") or [],
                "dedupe": content_dedupe_key(x),
            }
            for x in ranked
        ],
        # 枠に入らなかった次点。ループウェア /misses に「惜しくも出なかった」として出す
        "near_miss": [
            {
                "id": str(x.get("id")),
                "score": x.get("_score"),
                "reasons": x.get("_score_reasons"),
                "rank": limit + i,
            }
            for i, x in enumerate(near, 1)
        ],
    }
    return ranked + notices, stats


NEAR_MISS_DEFAULT = 3


def near_miss_n() -> int:
    """次点として印を付ける件数（JARVIS_MAIL_ACTION_NEAR_MISS、0 で止める）"""
    try:
        return max(0, int(os.environ.get("JARVIS_MAIL_ACTION_NEAR_MISS") or NEAR_MISS_DEFAULT))
    except ValueError:
        return NEAR_MISS_DEFAULT


def near_miss_stamp(
    pl: dict[str, Any] | None, *, score: Any, reasons: Any, rank: Any, at: str
) -> dict[str, Any] | None:
    """次点の印。Slack に出たもの・判断済み・既に印ありは付けない（None）。"""
    p = pl if isinstance(pl, dict) else {}
    if p.get("slack_ma_posted_at") or p.get("loopware_miss_judged_at") or p.get("slack_ma_near_miss"):
        return None
    out = dict(p)
    out["slack_ma_near_miss"] = {"at": at, "score": score, "reasons": reasons, "rank": rank}
    return out


def mark_near_miss(sb: Any, items: list[dict[str, Any]]) -> int:
    n = 0
    for it in items:
        tid = str(it.get("id") or "")
        if not tid:
            continue
        try:
            r = sb.table("triage_items").select("id,payload,status").eq("id", tid).limit(1).execute()
            row = (r.data or [None])[0]
            if not row or row.get("status") != "pending":
                continue
            out = near_miss_stamp(
                row.get("payload"), score=it.get("score"), reasons=it.get("reasons"),
                rank=it.get("rank"), at=now_iso(),
            )
            if out is None:
                continue
            sb.table("triage_items").update({"payload": out}).eq("id", tid).execute()
            n += 1
        except Exception as e:  # noqa: BLE001 — soft-fail
            print(f"# near miss skip {tid}: {e}", file=sys.stderr)
    return n


# ---- 後回し（Todoist）にした返信の拾い直し（2026-10-28） ----
# Slack「Todoist追加」で後回しにした行（status=todoist）を、Todoist の期日が来たら
# 毎朝のバッチに「⏰ 後回し」として再掲し、同じカードから返信できるようにする。
REPLY_WAIT_LIMIT_DEFAULT = 3


def _todoist_token() -> str:
    return (os.environ.get("TODOIST_API_TOKEN") or "").strip()


def todoist_task_state(task_id: str) -> dict[str, Any] | None:
    """Todoist タスクの状態。取得不可（トークン無し・通信失敗）は None。"""
    tok = _todoist_token()
    if not tok or not task_id:
        return None
    req = urllib.request.Request(
        f"https://api.todoist.com/api/v1/tasks/{task_id}",
        headers={"Authorization": f"Bearer {tok}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            t = json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {"closed": True, "due": None}
        return None
    except Exception:
        return None
    closed = bool(t.get("checked") or t.get("is_completed") or t.get("is_deleted"))
    due = ((t.get("due") or {}).get("date") or "")[:10] or None
    return {"closed": closed, "due": due}


def load_reply_wait_from_supabase(*, limit: int, route: str = "consult") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """期日が来た後回し返信（status=todoist）を再掲候補にする。1日1回まで。"""
    stats = {"wait_pool": 0, "wait_due": 0, "wait_closed": 0, "wait_later": 0}
    if limit <= 0 or not _todoist_token():
        return [], stats
    from jarvis_kurashift_re_inquiry_channel import is_mail_action_excluded

    sb = _sb()
    r = (
        sb.table("triage_items")
        .select(
            "id,status,subject,draft_text,original_body,from_email,partner,"
            "account,lane,kind,summary,payload,received_at,priority,"
            "folder,gmail_thread_id,created_at,"
            "gmail_message_id"
        )
        .eq("status", "todoist")
        .order("updated_at", desc=True)
        .limit(60)
        .execute()
    )
    today = datetime.now(JST).strftime("%Y-%m-%d")
    router = channel_router(sb, route=route)
    out: list[dict[str, Any]] = []
    for row in r.data or []:
        pl = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        task_id = str(pl.get("todoist_task_id") or "")
        if not task_id or pl.get("todoist_closed_at"):
            continue
        if pl.get("slack_ma_wait_posted_on") == today:
            continue
        if is_mail_action_excluded(
            from_email=str(row.get("from_email") or ""),
            body=str(row.get("original_body") or ""),
        ):
            continue
        if (router({**row, "_reply_wait": True}) if router else "consult") != route:
            continue
        stats["wait_pool"] += 1
        st = todoist_task_state(task_id)
        if st is None:
            continue
        if st["closed"]:
            # Todoist 側で完了済み → 以後は拾わない
            stats["wait_closed"] += 1
            pl = dict(pl)
            pl["todoist_closed_at"] = now_iso()
            try:
                sb.table("triage_items").update({"payload": pl}).eq("id", row["id"]).execute()
            except Exception as e:
                print(f"# wait close stamp skip {row.get('id')}: {e}", file=sys.stderr)
            continue
        if st["due"] and st["due"] > today:
            stats["wait_later"] += 1
            continue
        item = dict(row)
        item["_reply_wait"] = True
        item["_reply_wait_due"] = st["due"] or ""
        item["_score"] = 0
        item["_score_reasons"] = ["reply_wait"]
        due_note = f"期日 {st['due']}" if st["due"] else "期日なし"
        item["_extract_summary"] = f"⏰ 後回し中（Todoist {due_note}）— {extract_summary(row)}"
        out.append(item)
        if len(out) >= limit:
            break
    stats["wait_due"] = len(out)
    return out, stats


def mark_reply_wait_posted(sb: Any, tid: str, *, slack_channel: str | None, slack_ts: str | None, confirmed: bool = True) -> None:
    try:
        r = sb.table("triage_items").select("payload").eq("id", tid).limit(1).execute()
        pl = (r.data or [{}])[0].get("payload") or {}
        pl = dict(pl) if isinstance(pl, dict) else {}
        if confirmed:
            pl.pop("slack_ma_pending", None)
        pl["slack_ma_wait_posted_on"] = datetime.now(JST).strftime("%Y-%m-%d")
        if slack_channel:
            pl["slack_ma_channel"] = slack_channel
        if slack_ts:
            pl["slack_ma_ts"] = slack_ts
        sb.table("triage_items").update({"payload": pl, "updated_at": now_iso()}).eq(
            "id", tid
        ).execute()
    except Exception as e:
        print(f"# mark wait posted skip {tid}: {e}", file=sys.stderr)


def _stamp_posted_payload(
    pl: dict[str, Any],
    *,
    score: int | None,
    summary: str,
    slack_channel: str | None,
    slack_ts: str | None,
    digest_channel: str | None,
    digest_ts: str | None,
    sibling_of: str | None = None,
    applied_rules: list[str] | None = None,
    rules_unavailable: bool = False,
) -> dict[str, Any]:
    out = dict(pl)
    out.pop("slack_ma_pending", None)
    # 判断C: ルール帳を読めなかった回の印（判断ログのトリガーが payload を写す）
    if rules_unavailable:
        out["rules_unavailable"] = True
    else:
        out.pop("rules_unavailable", None)
    if is_loopware_miss_due(pl):
        out["slack_ma_miss_posted_at"] = now_iso()
    # 初めてカードを出した日を残す（出し直しで slack_ma_posted_at が上書きされても判断待ちの日数を数えられる）
    if not out.get("slack_ma_first_posted_at"):
        out["slack_ma_first_posted_at"] = pl.get("slack_ma_posted_at") or now_iso()
    out["slack_ma_posted_at"] = now_iso()
    # 効かせたルール番号（DB トリガーが判断ログへ写す。効いたかを週次で数える）
    if applied_rules:
        out["applied_rules"] = list(applied_rules)
    else:
        out.pop("applied_rules", None)
    out["slack_ma_digest"] = {
        "at": now_iso(),
        "score": score,
        "summary_plan": "A_extractive",
        "summary": (summary or "")[:200],
    }
    if sibling_of:
        out["slack_ma_dedupe_sibling_of"] = sibling_of
    if slack_channel:
        out["slack_ma_channel"] = slack_channel
    if slack_ts:
        out["slack_ma_ts"] = slack_ts
    # 見送り等でダイジェストを更新／削除するためのバッチキー
    if digest_channel:
        out["slack_ma_digest_channel"] = digest_channel
    if digest_ts:
        out["slack_ma_digest_ts"] = digest_ts
    return out


def mark_posted(
    sb: Any,
    tid: str,
    *,
    score: int | None = None,
    summary: str = "",
    slack_channel: str | None = None,
    slack_ts: str | None = None,
    digest_channel: str | None = None,
    digest_ts: str | None = None,
    gmail_message_id: str | None = None,
    applied_rules: list[str] | None = None,
    rules_unavailable: bool = False,
) -> None:
    """投稿済み印。同一 gmail_message_id の姉妹行（gha-* 二重など）も一緒に印付け。"""
    try:
        r = (
            sb.table("triage_items")
            .select("id,payload,gmail_message_id,status,kind,subject,received_at,original_body")
            .eq("id", tid)
            .limit(1)
            .execute()
        )
        rows = r.data or []
        if not rows:
            return
        primary = rows[0]
        pl = primary.get("payload") if isinstance(primary.get("payload"), dict) else {}
        pl = _stamp_posted_payload(
            pl if isinstance(pl, dict) else {},
            score=score,
            summary=summary,
            slack_channel=slack_channel,
            slack_ts=slack_ts,
            digest_channel=digest_channel,
            digest_ts=digest_ts,
            applied_rules=applied_rules,
            rules_unavailable=rules_unavailable,
        )
        sb.table("triage_items").update(
            {"payload": pl, "updated_at": now_iso()}
        ).eq("id", tid).execute()

        # 取込の経路が違う双子（Gmail の id が片方に無い）にも印（アイテム660）
        if twin_eligible(primary):
            pgid = str(primary.get("gmail_message_id") or "").strip()
            try:
                for trow in load_twin_rows(
                    sb, [str(primary.get("received_at") or "")], pending_only=True
                ):
                    if pgid and str(trow.get("gmail_message_id") or "").strip() == pgid:
                        continue  # 同じ id の姉妹は下で印を付ける
                    if same_mail_twin(primary, trow):
                        mark_twin_sibling(sb, trow, {**primary, "payload": pl})
            except Exception as e:  # noqa: BLE001
                print(f"# mark posted twin skip {tid}: {e}", file=sys.stderr)

        gid = (gmail_message_id or str(primary.get("gmail_message_id") or "")).strip()
        if not gid:
            return
        sib = (
            sb.table("triage_items")
            .select("id,payload,status")
            .eq("gmail_message_id", gid)
            .eq("status", "pending")
            .limit(20)
            .execute()
        )
        for srow in sib.data or []:
            sid = str(srow.get("id") or "")
            if not sid or sid == tid:
                continue
            spl = srow.get("payload") if isinstance(srow.get("payload"), dict) else {}
            if isinstance(spl, dict) and spl.get("slack_ma_posted_at"):
                continue
            stamped = _stamp_posted_payload(
                spl if isinstance(spl, dict) else {},
                score=score,
                summary=summary,
                slack_channel=slack_channel,
                slack_ts=slack_ts,
                digest_channel=digest_channel,
                digest_ts=digest_ts,
                sibling_of=tid,
                applied_rules=applied_rules,
                rules_unavailable=rules_unavailable,
            )
            sb.table("triage_items").update(
                {"payload": stamped, "updated_at": now_iso()}
            ).eq("id", sid).execute()
            print(f"# mark posted sibling id={sid} of={tid} gid={gid[:24]}")
    except Exception as e:
        print(f"# mark posted skip {tid}: {e}", file=sys.stderr)


# 投稿の直列化（アイテム553）。夜の night_triage と朝の Mac refresh が同時に呼んでも、
# 「出し済みかを読む → 投稿 → 記録」が1本ずつになるようにこのスクリプト側で取る。
# 呼ぶ側は同じファイルをロックしない（親が持つと子が取れずに待ち切れになる）。
POST_LOCK_PATH = REPO / ".jarvis_state" / "night_triage" / "mail_action_t3.lock"
POST_LOCK_WAIT_SEC = 120.0  # 呼ぶ側の timeout はこれより長くする


@contextlib.contextmanager
def post_lock() -> Iterator[bool]:
    """取れたら True。POST_LOCK_WAIT_SEC 待っても取れなければ False。

    flock なのでプロセスが落ちれば OS が外す。
    """
    POST_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(POST_LOCK_PATH, "a+", encoding="utf-8") as fd:
        deadline = time.monotonic() + POST_LOCK_WAIT_SEC
        while True:
            try:
                fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(0.2)
        yield True


def main() -> int:
    ap = argparse.ArgumentParser(description="メール要対応 → Slack #consult")
    ap.add_argument("--from-triage", action="store_true")
    ap.add_argument("--id", type=str, default="")
    ap.add_argument(
        "--limit",
        type=int,
        default=int(os.environ.get("JARVIS_MAIL_ACTION_LIMIT") or DEFAULT_LIMIT),
        help=f"バッチあたり最大件数（既定{DEFAULT_LIMIT}・スコア上位）",
    )
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--thread-ts",
        default="",
        help="--id と一緒に: そのカードを #consult のこのスレッドへ出し直す（索引は出さない。前のカードは1行の案内に差し替える）",
    )
    ap.add_argument(
        "--morning",
        action="store_true",
        help="朝の回。カード 0 件の日だけ #report に 1 行（1日1回）",
    )
    ap.add_argument("--url-buttons", action="store_true")
    ap.add_argument("--webhook", action="store_true", help="Bot を使わず Webhook")
    ap.add_argument(
        "--no-digest",
        action="store_true",
        help="ダイジェストを出さずコンパクトカードのみ",
    )
    args = ap.parse_args()

    if os.environ.get("JARVIS_MAIL_ACTION_SLACK_DISABLE", "").strip() in {
        "1",
        "true",
        "yes",
    }:
        print("disabled via JARVIS_MAIL_ACTION_SLACK_DISABLE=1")
        RUN_SUMMARY["disabled"] = True
        return 0
    RUN_SUMMARY.update({"from_triage": bool(args.from_triage), "dry_run": bool(args.dry_run)})

    if args.dry_run:
        return _post(ap, args)
    # 候補と出し済みの記録はロックを取った後に読む（待つ間に別の回が出した分は載らない）
    with post_lock() as held:
        if not held:
            print(
                f"# mail_action_slack lock: 別の回が投稿中で {POST_LOCK_WAIT_SEC:.0f}秒待っても"
                "取れないため投稿せず終了",
                file=sys.stderr,
            )
            RUN_SUMMARY["lock_busy"] = True
            return 0
        return _post(ap, args)


def fresh_card_requested(row: dict[str, Any]) -> bool:
    pending = (row.get("payload") or {}).get("slack_ma_pending") or {}
    if pending.get("first_ts") and (pending.get("decision_ready") is False or not decision_ready(row)):
        return False  # 未確認の札は、原文がそろった後も同じ場所で更新する。
    return bool(row.get("_reply_wait")) or is_loopware_miss_due(row.get("payload"))


def resumable_card_progress(row: dict[str, Any]) -> dict[str, Any]:
    if fresh_card_requested(row):
        return {}
    return (row.get("payload") or {}).get("slack_ma_pending") or {}


def save_card_progress(sb: Any, row: dict[str, Any], checkpoint: dict[str, Any]) -> None:
    """同じ札の更新／途中からの再開だけを記録。投稿済み・既読の印は付けない。"""
    result = sb.table("triage_items").select("payload").eq("id", row["id"]).limit(1).execute()
    pl = dict((result.data or [{}])[0].get("payload") or {})
    # 未確認の札から復旧中に分割投稿が失敗しても、最後まで同じ札を再開する。
    was_unconfirmed = (pl.get("slack_ma_pending") or {}).get("decision_ready") is False
    pl["slack_ma_pending"] = {**checkpoint, "decision_ready": decision_ready(row) and not was_unconfirmed}
    sb.table("triage_items").update({"payload": pl, "updated_at": now_iso()}).eq("id", row["id"]).execute()
    row["payload"] = pl


def _post(ap: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    deadline = time.monotonic() + POST_BUDGET_SECONDS
    url_mode = bool(args.url_buttons)
    # 業者返信と同型: Bot / Signing が無いとアプリ内ボタンは無反応になる
    # （Webhook 投稿は ts が取れず見送り削除も不可 → URL ボタンへフォールバック）
    if not url_mode and (
        not _bot_token()
        or not (os.environ.get("SLACK_SIGNING_SECRET") or "").strip()
    ):
        print(
            "⚠️ SLACK_BOT_TOKEN / SLACK_SIGNING_SECRET なし "
            "→ URL ボタンにフォールバック（ブラウザで操作）",
            file=sys.stderr,
        )
        url_mode = True
    # URL ボタンは HMAC 必須。秘密が空だと s=nosig になり Vercel が「認証エラー」を返す
    if url_mode and not _action_secret():
        print(
            "ERROR: MAIL_ACTION_TOKEN（移行中は PROPERTY_GATE_ACTION_TOKEN）が未設定です。"
            " URL ボタンを署名できないため投稿を中止します"
            "（GHA Secrets / .env.jarvis_private を確認）。",
            file=sys.stderr,
        )
        return 2
    rows: list[dict[str, Any]] = []
    stats: dict[str, Any] = {}
    if args.id:
        one = fetch_one(args.id.strip())
        if not one:
            print(f"not found: {args.id}", file=sys.stderr)
            return 2
        rows = rank_candidates([one], limit=1)
    elif args.from_triage:
        rows, stats = load_pending_from_supabase(limit=args.limit, dry_run=args.dry_run)
        try:
            wait_limit = int(
                os.environ.get("JARVIS_MAIL_ACTION_WAIT_LIMIT") or REPLY_WAIT_LIMIT_DEFAULT
            )
        except ValueError:
            wait_limit = REPLY_WAIT_LIMIT_DEFAULT
        try:
            wait_rows, wait_stats = load_reply_wait_from_supabase(limit=wait_limit)
        except Exception as e:
            print(f"# reply wait load soft-fail: {e}", file=sys.stderr)
            wait_rows, wait_stats = [], {}
        seen = {str(r.get("id")) for r in rows}
        rows, _ = dedupe_candidates(rows + [w for w in wait_rows if str(w.get("id")) not in seen])
        stats.update(wait_stats)
        RUN_SUMMARY["stats"] = stats
    else:
        ap.print_help()
        return 2

    use_bot = bool(_bot_token()) and not args.webhook
    thread_ok = bool(use_bot and _thread_cards_enabled())
    print(
        f"📎 mail action slack — candidates={len(rows)} "
        f"limit={args.limit} score_rank=1 "
        f"mode={'url' if url_mode else 'interactive'} "
        f"via={'webhook' if not use_bot else 'bot'} "
        f"thread_cards={'yes' if thread_ok else 'no'} "
        f"stats={json.dumps(stats, ensure_ascii=False)}"
    )
    if not rows:
        print("投稿対象なし（pending 要対応が無い／ミュート除外）")
        RUN_SUMMARY["skipped_reason"] = "要対応の新着なし"
        if args.from_triage:
            print(skip_summary_line(stats, posted=0))
            if all_excluded_ops_needed(stats, final_rows=0):
                try:
                    notify_all_excluded_ops(None if args.dry_run else _sb(), stats, dry_run=args.dry_run)
                except Exception as e:  # noqa: BLE001 — 注意の失敗で本線を止めない
                    print(f"# all_excluded ops skip: {e}", file=sys.stderr)
            if morning_zero_line_due(
                morning=args.morning, from_triage=args.from_triage, posted=0, final_rows=0
            ):
                try:
                    notify_morning_zero_line(None if args.dry_run else _sb(), stats, dry_run=args.dry_run)
                except Exception as e:  # noqa: BLE001
                    print(f"# morning zero line skip: {e}", file=sys.stderr)
        return 0

    for i, row in enumerate(rows, 1):
        print(
            f"# rank {i}: id={row.get('id')} score={row.get('_score')} "
            f"reasons={row.get('_score_reasons')} "
            f"summary={(row.get('_extract_summary') or '')[:80]}"
        )

    sb = None if args.dry_run else _sb()
    posted = 0
    failures = 0
    completed_rows: list[dict[str, Any]] = []
    digest_ch: str | None = None
    digest_ts: str | None = None

    want_digest = (
        len(rows) >= 1
        and not args.no_digest
        and (args.from_triage or len(rows) > 1)
    )
    pending_cards = [resumable_card_progress(r) for r in rows]
    if want_digest and all(pending_cards):
        # 再試行は元の札／スレッドを使い、目次も重ねない。
        digest_ts = pending_cards[0].get("thread_ts")
        digest_ch = pending_cards[0].get("channel")
        want_digest = False
    if want_digest:
        skip_dup, dup_reason = should_skip_duplicate_digest(rows, sb=sb) if all(
            decision_ready(row) and not resumable_card_progress(row) and not fresh_card_requested(row) for row in rows
        ) else (False, "original_pending")
        if skip_dup:
            print(
                f"⏭ digest skip（同一案件セットの再投稿防止）: {dup_reason}",
                file=sys.stderr,
            )
            print("投稿対象なし（直近ダイジェストと同一セット）")
            RUN_SUMMARY["skipped_reason"] = "直近と同じ顔ぶれのため出し直さず"
            return 0
        digest = {**build_digest_payload(rows), "_deadline": deadline}
        rc, digest_ch, digest_ts = post_slack(
            digest, dry_run=args.dry_run, force_webhook=args.webhook
        )
        if rc != 0:
            return rc

    # Bot＋ダイジェストあり → カードはスレへ。Webhook／ダイジェスト無しは本線。
    card_thread_ts = digest_ts if (thread_ok and digest_ts) else None
    # 出し直し（--id ＋ --thread-ts）: 指定のスレッドへ。前のカードの場所を控えておく
    repost_thread = (args.thread_ts or "").strip() if (args.id and use_bot) else ""
    old_cards: dict[str, tuple[str, str]] = {}
    if repost_thread:
        card_thread_ts = repost_thread
        for row in rows:
            pl0 = row.get("payload") if isinstance(row.get("payload"), dict) else {}
            if pl0.get("slack_ma_channel") and pl0.get("slack_ma_ts"):
                old_cards[str(row.get("id"))] = (str(pl0["slack_ma_channel"]), str(pl0["slack_ma_ts"]))

    total = len(rows)
    for i, row in enumerate(rows, 1):
        tid = str(row.get("id") or "")
        payload = build_compact_payload(
            row, url_mode=url_mode, rank=i, total=total
        )
        payload["_deadline"] = deadline
        payload["_resume"] = {} if (repost_thread or os.environ.get("JARVIS_MAIL_ACTION_REPOST")) else resumable_card_progress(row)
        if sb is not None and not args.dry_run:
            payload["_on_progress"] = lambda state, row=row: save_card_progress(sb, row, state)
        rc, ch, ts = post_slack(
            payload,
            dry_run=args.dry_run,
            force_webhook=args.webhook,
            thread_ts=card_thread_ts,
        )
        if rc != 0:
            failures += 1
            continue  # 1件の失敗でほかのカードを止めない。
        posted += 1
        RUN_SUMMARY["posted"] = posted
        if not payload.get("_decision_ready", True):
            pending = (row.get("payload") or {}).get("slack_ma_pending") or {}
            if sb is not None and not args.dry_run and pending.get("first_ts") and "decision_ready" not in pending:
                save_card_progress(sb, row, pending)  # 旧版の未確認札も再開可能にする。
            if sb is not None and not args.dry_run and row.get("_reply_wait"):
                # 未確認は「今日案内した」だけ。再開用の札・未読状態を残す。
                mark_reply_wait_posted(sb, tid, slack_channel=None, slack_ts=None, confirmed=False)
            continue  # 未確認は再取得後に同じ札で更新。投稿済み・Gmail既読にしない。
        completed_rows.append(row)
        if sb and not args.dry_run and row.get("_reply_wait"):
            mark_reply_wait_posted(sb, tid, slack_channel=ch, slack_ts=ts)
        elif sb and not args.dry_run:
            mark_posted(
                sb,
                tid,
                score=int(row.get("_score") or 0),
                summary=str(row.get("_extract_summary") or ""),
                slack_channel=ch,
                slack_ts=ts,
                digest_channel=payload["_resume"].get("channel") or digest_ch,
                digest_ts=payload["_resume"].get("thread_ts") if payload["_resume"].get("first_ts") else digest_ts,
                gmail_message_id=str(row.get("gmail_message_id") or "") or None,
                applied_rules=list(row.get("_applied_rules") or []) or None,
                rules_unavailable=bool(row.get("_rules_unavailable")),
            )
        if repost_thread and not args.dry_run and tid in old_cards and ts:
            retire_old_card(*old_cards[tid], new_channel=ch or "", new_ts=ts)

    if not args.dry_run and not failures and len(completed_rows) == len(rows):
        try:
            remember_digest_fingerprint(rows, sb=sb)
        except OSError as exc:
            print(f"# digest fingerprint save skip: {exc}", file=sys.stderr)

    if stats.get("rules_unavailable") and posted:
        notify_rules_unavailable_ops(
            sb, list(stats.get("rules_warnings") or []), dry_run=args.dry_run
        )

    near_marked = 0
    if sb is not None and not args.dry_run and stats.get("near_miss"):
        near_marked = mark_near_miss(sb, list(stats.get("near_miss") or []))
        print(f"# near_miss marked={near_marked}")

    # Slack に出した＝目を通す動線に載せたので Gmail 既読（物件取込と同型）
    if args.dry_run:
        read_stats = mark_gmail_read_after_slack(None, completed_rows, dry_run=True)
    elif sb is not None:
        read_stats = mark_gmail_read_after_slack(sb, completed_rows, dry_run=False)
    else:
        read_stats = {"ok": 0, "fail": 0, "skip": 0}
    print(
        f"# posted_cards={posted} digest={'no' if not want_digest else 'yes'} "
        f"thread_cards={'yes' if card_thread_ts else 'no'} "
        f"gmail_read={json.dumps(read_stats, ensure_ascii=False)}"
    )
    if args.from_triage:
        print(skip_summary_line(stats, posted=posted))
    return 1 if failures else 0


if __name__ == "__main__":
    _rc = main()
    post_run_report(_rc)
    raise SystemExit(_rc)
