#!/usr/bin/env python3
"""113 物件買進め確認係 — 実装①: KURASHIFT → Slack #deal-active の書き込み。

正本は KURASHIFT（kurashift_re_deals）。#deal-active はその写し。
flow: docs/AIエージェントチーム/100_連絡・物件動向把握室/113_物件買進め確認係/flow.md

この実装①でやること（flow のステップ 1〜5）:
  1. 対象を読む: offer / loan、内見依頼中以降の viewing、summary_json.pursue のフォロー中、既にスレッドがある案件
     （step 無し・内見候補の viewing は物件メール照合の自動昇格なので写さない。2026-11-09 ドライランで 1000 件超）
  2. 「最後に動いた日」= deal_events / 台帳 comm_items（comm_links target_type=deal）/ updated_at の最新
  3. 未掲載 → 親メッセージを投稿し、ts を summary_json.slack_deal_active に保存
  4. 段階が変わった → 親メッセージを書き換え、スレッドに経緯を1行
  5. 内見日が明日 → スレッドに内見チェックリスト（1案件1回）

出す場所（アイテム740 PR4・2026-12-29）:
  ・既にスレッドがある案件 … 保存した channel＋ts の組へ。続き・書き換え・月曜カードも同じ組
  ・新しいスレッド … SLACK_CHANNEL_PURCHASE（#物件購入）がある時だけそこへ、席を取って1物件1本。空なら今までどおり #deal-active
  ・#deal-active 以外では7日後に消さない（「クローズ」表示で残す）。月曜カードは物件のスレッドの中に1物件1枚
  ・SLACK_CHANNEL_PURCHASE がある時は「業者の返信が来た案件」も対象
  ・--relink … 手で立てた #物件購入 のスレッドへ、今の記録を付け替える（Mac で1回。Slack には出さない）

やらないこと: 仲介・銀行への送信、削除、KURASHIFT status の変更。
「どうしますか？」カード・ボタン・休眠・削除は実装②③で足す。

既定はドライラン（Slack に投稿せず、DB も書かない）。--apply で実行。

実行:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python scripts/kurashift_deal_active_113.py            # ドライラン
  python scripts/kurashift_deal_active_113.py --apply    # 投稿・保存
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jarvis_slack_captain as captain  # noqa: E402

JST = dt.timezone(dt.timedelta(hours=9))
DEAL_ACTIVE_CHANNEL = "C0CAJQT7QQY"
PURCHASE_CHANNEL_ENV = "SLACK_CHANNEL_PURCHASE"
DEALS_UI = "https://jarvis-trade-desk.vercel.app/realestate/deals"
BOARD_API = "https://jarvis-trade-desk.vercel.app/api/re/summary?view=board"
AGENT_USERNAME = "113 物件買進め確認係"
SJ_KEY = "slack_deal_active"
CHECK_INTERVAL_DAYS = 14
TARGET_STATUSES = ("viewing", "offer", "loan")

STATUS_LABEL = {
    "info": "情報",
    "viewing": "内見",
    "offer": "買付",
    "loan": "融資",
    "purchased": "購入済",
    "passed": "見送り",
}
VIEWING_STEP_LABEL = {
    "candidate": "内見候補",
    "requested": "内見依頼中",
    "scheduled": "内見日確定",
    "done": "内見済",
}
ACQ_STAGE_LABEL = {
    "offer_prep": "買付準備",
    "offer_submitted": "買付提出",
    "offer_accepted": "買付通過",
    "loan_applied": "融資申込",
    "loan_approved": "融資承認",
    "contract": "売買契約",
    "settlement": "決済",
    "handover": "引渡し",
}
# 段階ごとの「次の一手」（ルール文。AI は使わない）
NEXT_STEP = {
    "replied": "返事を読み、内見するか決める",
    "pursue": "内見するか決める（内見候補に進めるなら KURASHIFT で）",
    "candidate": "仲介へ内見希望を連絡する（送信は本人）",
    "requested": "内見日時の確定を待つ／催促する",
    "scheduled": "内見の準備（持ち物・S3 ヒアリング項目）",
    "done": "内見メモを残し、買付へ進むか決める",
    "offer_prep": "指値の根拠を整理し、S6 に材料を渡す",
    "offer_submitted": "売主の回答を待つ",
    "offer_accepted": "融資用資料を依頼し、S7 に打診材料を渡す",
    "loan_applied": "融資審査の結果を待つ（融資特約の期限に注意）",
    "loan_approved": "売買契約の日程を決める",
    "contract": "決済の準備（残代金・登記）",
    "settlement": "引渡しの準備",
    "handover": "引渡し完了を確認し、KURASHIFT で購入済にする",
}
VIEWING_CHECKLIST = [
    "持ち物（メジャー・ライト・水平器・カメラ）",
    "建物: 雨漏り・傾き・シロアリ・設備年式",
    "周辺: 騒音・日当たり・駐車場・嫌悪施設",
    "S3 ヒアリング項目（KURASHIFT の回答欄に当日メモ）",
    "修繕の概算（S4 業者）を取る／依頼する",
]


# ------------------------------------------------------------------ 判定（純関数）


def sj_of(deal: dict[str, Any]) -> dict[str, Any]:
    sj = deal.get("summary_json")
    return sj if isinstance(sj, dict) else {}


def is_pursued(deal: dict[str, Any]) -> bool:
    """apps/trade-desk/lib/reDealPursue.ts の明示フォロー判定に合わせる。"""
    sj = sj_of(deal)
    if sj.get("pursue_exclude") is True:
        return False
    if sj.get("pursue") is True:
        return True
    return isinstance(sj.get("pursue_at"), str) and bool(sj.get("pursue_at"))


# 松野さんが自分で進めた印のある内見段階。step 無し / candidate は物件メール照合が
# match_score で自動昇格させたもの（2026-11-09 時点で 1000 件超）なので写さない。
VIEWING_MOVED_STEPS = ("requested", "scheduled", "done")


def is_mirrored(deal: dict[str, Any]) -> bool:
    """既に #deal-active にスレッドがあり、まだ閉じていない。"""
    st = sj_of(deal).get(SJ_KEY)
    return isinstance(st, dict) and bool(st.get("ts")) and st.get("state") != "closed"


def purchase_channel() -> str:
    """#物件購入。空なら今までどおり（新しいスレッドは #deal-active・返事ありは対象外）。"""
    return (os.environ.get(PURCHASE_CHANNEL_ENV) or "").strip()


def is_replied(deal: dict[str, Any]) -> bool:
    """業者の返信が来た案件。#物件購入 を使う時だけ数える。人が外した物・見送った物は入れない。"""
    sj = sj_of(deal)
    if not purchase_channel() or str(deal.get("status") or "") not in ("info", "viewing"):
        return False
    gate = sj.get("property_gate")
    if sj.get("pursue_exclude") is True or (isinstance(gate, dict) and gate.get("decision") == "no"):
        return False
    return (deal.get("inquiry_status") or sj.get("inquiry_status")) == "has_reply"


def is_target(deal: dict[str, Any]) -> bool:
    return is_moved(deal) or is_replied(deal)


def is_moved(deal: dict[str, Any]) -> bool:
    """人が進めた案件（買付・融資・フォロー・内見）と、もうスレッドがある案件。"""
    status = str(deal.get("status") or "")
    if status in ("passed", "purchased"):
        return False
    if status in ("offer", "loan"):
        return True
    if is_pursued(deal) or is_mirrored(deal):
        return True
    if status == "viewing":
        v = sj_of(deal).get("viewing")
        v = v if isinstance(v, dict) else {}
        return v.get("step") in VIEWING_MOVED_STEPS or bool(v.get("verdict"))
    return False


def stage_key(deal: dict[str, Any]) -> str:
    """段階の比較キー。親メッセージの書き換え判定に使う。"""
    status = str(deal.get("status") or "")
    sj = sj_of(deal)
    if status in ("offer", "loan"):
        acq = sj.get("acquisition") if isinstance(sj.get("acquisition"), dict) else {}
        return f"{status}:{acq.get('stage') or ''}"
    if status == "viewing":
        v = sj.get("viewing") if isinstance(sj.get("viewing"), dict) else {}
        step = v.get("step") or "candidate"
        return f"viewing:{'replied' if step == 'candidate' and is_replied(deal) else step}"
    return "info:replied" if is_replied(deal) else "info:pursue"


def stage_label(deal: dict[str, Any]) -> str:
    key = stage_key(deal)
    status, _, sub = key.partition(":")
    if sub == "replied":
        return "返事あり"
    if status == "viewing":
        return VIEWING_STEP_LABEL.get(sub, "内見候補")
    if status in ("offer", "loan"):
        return ACQ_STAGE_LABEL.get(sub) or STATUS_LABEL[status]
    return "フォロー中"


def next_step(deal: dict[str, Any]) -> str:
    _, _, sub = stage_key(deal).partition(":")
    return NEXT_STEP.get(sub) or NEXT_STEP.get("pursue", "")


def viewing_date(deal: dict[str, Any]) -> str | None:
    v = sj_of(deal).get("viewing")
    if isinstance(v, dict) and v.get("date"):
        return str(v["date"])[:10]
    return None


def deadline_text(deal: dict[str, Any]) -> str:
    vd = viewing_date(deal)
    if vd and str(deal.get("status")) == "viewing":
        t = (sj_of(deal).get("viewing") or {}).get("time")
        return f"内見 {vd}{' ' + str(t) if t else ''}"
    return "—"


def parse_ts(s: Any) -> dt.datetime | None:
    if not s:
        return None
    try:
        d = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        try:
            d = dt.datetime.fromisoformat(str(s)[:10])
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=JST)
    return d


def last_moved_at(
    deal: dict[str, Any], event_times: list[Any], comm_times: list[Any]
) -> dt.datetime | None:
    cands = [parse_ts(x) for x in [deal.get("updated_at"), *event_times, *comm_times]]
    cands = [c for c in cands if c]
    return max(cands) if cands else None


def deal_url(deal_id: str) -> str:
    return f"{DEALS_UI}?deal={deal_id}"


def title_line(deal: dict[str, Any]) -> str:
    title = str(deal.get("title") or "（無題）")[:60]
    bits = []
    if deal.get("area"):
        bits.append(str(deal["area"])[:20])
    if deal.get("price_man") not in (None, ""):
        bits.append(f"{deal['price_man']}万")
    if deal.get("yield_pct") not in (None, ""):
        bits.append(f"{deal['yield_pct']}%")
    return f"{title}（{' / '.join(bits)}）" if bits else title


def safe(text: str) -> str:
    """#物件購入 に出す文。鍵の番号などを伏せる（扱いが決まるまで書かない・アイテム740）。"""
    from jarvis_purchase_thread import safe_text  # noqa: PLC0415

    return safe_text(text).text


def for_purchase(deal: dict[str, Any]) -> dict[str, Any]:
    return {**deal, "title": safe(str(deal.get("title") or "（無題）"))}


def facts_of(deal: dict[str, Any], board: dict[str, dict[str, Any]] | None) -> dict[str, str]:
    """担当・次の一手・期限。/deals と同じ星取表の判定を使い、読めない・載っていない時は段階から出す。"""
    nxt = (board or {}).get(str(deal["id"])) or {}
    due = str(nxt.get("due") or "") or deadline_text(deal)
    return {
        "owner": str(nxt.get("owner") or ""),
        "next": safe(str(nxt.get("text") or "")) or next_step(deal),
        "due": "期限なし" if due == "—" else due,
    }


def facts_key(facts: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def build_parent(deal: dict[str, Any], facts: dict[str, str] | None = None) -> dict[str, Any]:
    """親メッセージ: タイトル＋4行（段階・次の一手・期限・KURASHIFT リンク）。facts は #物件購入 の時だけ。"""
    url = deal_url(str(deal["id"]))
    lines = [
        f"*{title_line(deal)}*",
        f"段階: {stage_label(deal)}",
        *([f"担当: {facts['owner']}"] if facts and facts["owner"] else []),
        f"次の一手: {facts['next'] if facts else next_step(deal)}",
        f"期限: {facts['due'] if facts else deadline_text(deal)}",
        f"<{url}|KURASHIFT で開く>",
        *(["この物件の連絡・返信案・判断は、このスレッドで進めます"] if facts else []),
    ]
    text = "\n".join(lines)
    return {
        "text": f"{title_line(deal)} — {stage_label(deal)}",
        "blocks": [
            {"type": "section", "text": {"type": "mrkdwn", "text": text}},
            {
                "type": "context",
                "elements": [
                    {"type": "mrkdwn", "text": "113 物件買進め確認係 · 正本は KURASHIFT"}
                ],
            },
        ],
    }


def build_checklist(deal: dict[str, Any]) -> str:
    items = "\n".join(f"• {x}" for x in VIEWING_CHECKLIST)
    return f"明日は内見です（{deadline_text(deal)}）。\n{items}\n<{deal_url(str(deal['id']))}|KURASHIFT のチェックリスト>"


def plan_actions(
    deal: dict[str, Any], *, today: dt.date, moved: dt.datetime | None
) -> list[dict[str, Any]]:
    """1案件ぶんの動きを決める。副作用なし。"""
    sj = sj_of(deal)
    st = sj.get(SJ_KEY) if isinstance(sj.get(SJ_KEY), dict) else {}
    if st.get("state") == "closed":
        return []
    key = stage_key(deal)
    moved_day = moved.astimezone(JST).date().isoformat() if moved else today.isoformat()
    user_owned = st.get("posted_by") == "user"  # 手で立てたスレッド。Bot は親を書き換えられない
    acts: list[dict[str, Any]] = []
    if not st.get("ts"):
        acts.append({"kind": "post"})
    elif st.get("stage_key") != key:
        if not user_owned:
            acts.append({"kind": "update"})
        acts.append(
            {"kind": "reply", "text": f"{today.month}/{today.day} {stage_label(deal)}になりました"}
        )
    elif st.get("state") == "dormant" and st.get("last_moved_at") != moved_day:
        # 休眠中に動きがあった → 親を通常表示に戻す
        if not user_owned:
            acts.append({"kind": "update"})
        acts.append({"kind": "reply", "text": f"{today.month}/{today.day} 動きがあったので休眠を解きました"})
    elif should_go_dormant(st, today):
        acts.append({"kind": "dormant", "user_owned": user_owned})
    vd = viewing_date(deal)
    tomorrow = (today + dt.timedelta(days=1)).isoformat()
    if (
        str(deal.get("status")) == "viewing"
        and vd == tomorrow
        and st.get("checklist_sent_for") != vd
    ):
        acts.append({"kind": "checklist", "date": vd})
    if not acts and st.get("last_moved_at") == moved_day:
        return []
    acts.append({"kind": "save", "stage_key": key, "last_moved_at": moved_day})
    return acts


DORMANT_ASKS = 2
DORMANT_IDLE_DAYS = 30
DELETE_AFTER_DAYS = 7


def should_go_dormant(st: dict[str, Any], today: dt.date) -> bool:
    """「どうしますか？」に2回答えがなく、30日動きがない。KURASHIFT の status は変えない。"""
    if st.get("state") not in ("needs_check",):
        return False
    if int(st.get("asked_count") or 0) < DORMANT_ASKS:
        return False
    try:
        moved = dt.date.fromisoformat(str(st.get("last_moved_at"))[:10])
    except ValueError:
        return False
    return (today - moved).days >= DORMANT_IDLE_DAYS


def build_parent_dormant(deal: dict[str, Any]) -> dict[str, Any]:
    url = deal_url(str(deal["id"]))
    text = f"💤 *{title_line(deal)}*　休眠（2回お聞きして返事がなく30日動きなし）\n<{url}|KURASHIFT で開く> · 動きがあれば自動で戻ります"
    return {"text": f"休眠: {title_line(deal)}", "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]}


def build_parent_closed(deal: dict[str, Any], st: dict[str, Any], *, keep: bool = False) -> dict[str, Any]:
    reason = "見送り" if st.get("closed_reason") == "pass" else "完了"
    closed = str(st.get("closed_at") or "")
    try:
        gone = (dt.date.fromisoformat(closed) + dt.timedelta(days=DELETE_AFTER_DAYS)).isoformat()
    except ValueError:
        gone = "—"
    after = "このスレッドは記録として残します。" if keep else f"{gone} にこのスレッドは消えます。KURASHIFT には残ります。"
    text = f"~{title_line(deal)}~\nクローズ（{reason}・{closed}）。{after}"
    return {"text": f"クローズ: {title_line(deal)}", "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]}


def plan_closed(deal: dict[str, Any], today: dt.date, *, keep: bool = False) -> list[str]:
    """ボタンで閉じた案件: 表示を「クローズ」にし、7日後に消す。手で立てたスレッドと keep（#deal-active 以外）は消さない。"""
    st = sj_of(deal).get(SJ_KEY)
    if not isinstance(st, dict) or st.get("state") != "closed" or not st.get("ts"):
        return []
    if st.get("deleted_at"):
        return []
    acts = []
    if not st.get("closed_shown"):
        acts.append("show_closed")
    try:
        due = dt.date.fromisoformat(str(st.get("closed_at"))[:10]) + dt.timedelta(days=DELETE_AFTER_DAYS)
    except ValueError:
        return acts
    if today >= due and st.get("posted_by") != "user" and not keep:
        acts.append("delete")
    return acts


def next_state(
    st: dict[str, Any], acts: list[dict[str, Any]], *, ts: str | None, today: dt.date,
    channel: str = DEAL_ACTIVE_CHANNEL,
) -> dict[str, Any]:
    new = dict(st)
    if any(a["kind"] == "post" for a in acts):
        new["channel"] = channel  # 実際に出した所
    new.setdefault("channel", channel)
    new.setdefault("state", "active")
    new.setdefault("asked_count", 0)
    new.setdefault("closed_at", None)
    if ts:
        new["ts"] = ts
    for a in acts:
        if a["kind"] == "save":
            new["stage_key"] = a["stage_key"]
            if new.get("last_moved_at") != a["last_moved_at"]:
                new["last_moved_at"] = a["last_moved_at"]
                moved = dt.date.fromisoformat(a["last_moved_at"])
                cand = (moved + dt.timedelta(days=CHECK_INTERVAL_DAYS)).isoformat()
                # ボタンで延ばした日（続ける+14／保留+30）より手前には戻さない
                new["next_check_at"] = max(cand, str(new.get("next_check_at") or ""))
                if new.get("state") in ("needs_check", "dormant"):
                    new["state"] = "active"
        if a["kind"] == "checklist":
            new["checklist_sent_for"] = a["date"]
        if a["kind"] == "dormant":
            new["state"] = "dormant"
            new["dormant_at"] = today.isoformat()
    new["synced_at"] = today.isoformat()
    return new


# ------------------------------------------------------------------ 「どうしますか？」（実装②）

# 署名の秘密。apps/jarvis-dashboard/lib/dealActive113Core.ts の D113_SECRET_NAMES と同じ順。
ACTION_SECRET_NAMES = ("DEAL_ACTIVE_113_ACTION_TOKEN", "PROPERTY_GATE_ACTION_TOKEN")
ASK_ACTIONS = (
    ("continue", "続ける（あと14日）", "primary"),
    ("hold", "保留（30日後）", None),
    ("pass", "見送り", "danger"),
    ("done", "完了（外す）", None),
)
ASK_LIMIT = 15  # 1枚に載せる上限（Slack の blocks 50 個制限の内側）


def action_secret(env: dict[str, str] | None = None) -> str:
    """窓口の鍵 → 移行中の予備（ACTION_KEYS_STRICT=1 で予備なし）。jarvis_action_keys と同じ規則。"""
    env = os.environ if env is None else env
    strict = str(env.get("ACTION_KEYS_STRICT") or "").strip().lower() in {"1", "true", "yes", "on"}
    for name in ACTION_SECRET_NAMES[:1] if strict else ACTION_SECRET_NAMES:
        v = (env.get(name) or "").strip()
        if v:
            return v
    return ""


def d113_sig(secret: str, action: str, deal_id: str) -> str:
    msg = f"d113:{action}:{deal_id}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:10]


def d113_value(secret: str, action: str, deal_id: str) -> str:
    return f"d113:{action}:{deal_id}:{d113_sig(secret, action, deal_id)}"


def is_due(deal: dict[str, Any], today: dt.date) -> bool:
    """聞く対象: スレッドがあり、閉じておらず、次に聞く日が今日以前。"""
    st = sj_of(deal).get(SJ_KEY)
    if not isinstance(st, dict) or not st.get("ts"):
        return False
    if st.get("state") in ("closed", "dormant"):
        return False
    nxt = str(st.get("next_check_at") or "")
    return bool(nxt) and nxt <= today.isoformat()


def idle_days(deal: dict[str, Any], today: dt.date) -> int | None:
    st = sj_of(deal).get(SJ_KEY) or {}
    try:
        return (today - dt.date.fromisoformat(str(st.get("last_moved_at"))[:10])).days
    except ValueError:
        return None


def build_ask_card(
    deals: list[dict[str, Any]], today: dt.date, secret: str, stall_line: str | None = None,
    *, in_thread: bool = False,
) -> dict[str, Any]:
    head = f"*どうしますか？*　{today.month}/{today.day}（{len(deals)}件）\n14日以上動きのない案件です。1件ずつ選んでください。"
    if stall_line:  # 見回りの1行要約（jarvis_deal_stall_113.monday_head・2026-12-21 Q3=A）
        head = f"{stall_line}\n{head}"
    if in_thread:  # 物件のスレッドの中の1枚。松野さんの判断待ちだと分かる頭にする
        owner = (os.environ.get("SLACK_OWNER_USER_ID") or "").strip()
        again = today + dt.timedelta(days=7)
        head = (f"{f'<@{owner}> ' if owner else ''}*【松野さんへ・判断】*\nこの物件をどうしますか？"
                f"\n返事がなければ {again.month}/{again.day} 以降にもう一度聞きます")
    blocks: list[dict[str, Any]] = [{"type": "section", "text": {"type": "mrkdwn", "text": head}}]
    for d in deals:
        did = str(d["id"])
        days = idle_days(d, today)
        st = sj_of(d).get(SJ_KEY) or {}
        note = []
        if days is not None:
            note.append(f"{days}日動きなし")
        if st.get("state") == "hold":
            note.append("保留の再確認")
        if int(st.get("asked_count") or 0) >= 1:
            note.append(f"{int(st['asked_count']) + 1}回目")
        line = f"*{title_line(d)}*\n{stage_label(d)} · {' · '.join(note) or '—'} · <{deal_url(did)}|KURASHIFT>"
        blocks.append({"type": "divider"})
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": line}})
        els = []
        for action, label, style in ASK_ACTIONS:
            b: dict[str, Any] = {
                "type": "button",
                "text": {"type": "plain_text", "text": label},
                "action_id": f"d113_{action}",
                "value": d113_value(secret, action, did),
            }
            if style:
                b["style"] = style
            els.append(b)
        blocks.append({"type": "actions", "block_id": f"d113_{did}", "elements": els})
    blocks.append(
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": "見送りを押すと KURASHIFT も見送りになります · 113 物件買進め確認係"}],
        }
    )
    return {"text": f"どうしますか？（{len(deals)}件）", "blocks": blocks}


def asked_state(st: dict[str, Any], today: dt.date, card_ts: str | None) -> dict[str, Any]:
    new = dict(st)
    new["state"] = "needs_check"
    new["asked_count"] = int(st.get("asked_count") or 0) + 1
    new["last_asked_at"] = today.isoformat()
    # 返事がなければ翌週また聞く
    new["next_check_at"] = (today + dt.timedelta(days=7)).isoformat()
    if card_ts:
        new["ask_card_ts"] = card_ts
    return new


def run_ask(
    sb: Any, slack: "Slack", *, today: dt.date, apply: bool, secret: str, stall_line: str | None = None
) -> dict[str, int]:
    due = [d for d in fetch_deals(sb) if is_due(d, today)]
    due.sort(key=lambda d: str((sj_of(d).get(SJ_KEY) or {}).get("last_moved_at") or ""))
    due = due[:ASK_LIMIT]
    counts = {"asked": len(due), "error": 0}
    # #deal-active の分は今までどおり1枚にまとめ、ほかは物件のスレッドの中に1物件1枚
    old = [d for d in due if is_legacy(channel_of(d, slack), slack)]
    cards = [(old, slack, build_ask_card(old, today, secret, stall_line), None)] if old else []
    for d in due:
        if d not in old:
            cards.append(([d], slack.at(channel_of(d, slack)),
                          build_ask_card([for_purchase(d)], today, secret, in_thread=True), str(sj_of(d)[SJ_KEY]["ts"])))
    for deals, target, card, thread_ts in cards:
        try:
            ts = target.post(card, thread_ts=thread_ts) if thread_ts else target.post(card)
        except Exception as e:
            print(f"❌ ask card: {e}", file=sys.stderr)
            counts["error"] += 1
            continue
        for d in deals:
            new = asked_state(dict(sj_of(d).get(SJ_KEY) or {}), today, None if ts == "dry-run" else ts)
            if apply:
                save_state(sb, d, new)
            else:
                print(f"# dry-run ask-save {d['id']}: {json.dumps(new, ensure_ascii=False)}")
    return counts


# ------------------------------------------------------------------ I/O


class Slack:
    """channel は #deal-active。ほかのチャンネルのスレッドへは at(channel) で向きを変えて使う。"""

    def __init__(self, token: str, channel: str, *, dry_run: bool, pause: float = 0) -> None:
        self.token = token
        self.channel = channel
        self.dry_run = dry_run
        self.pause = pause

    def at(self, channel: str) -> "Slack":
        return self if channel == self.channel else Slack(self.token, channel, dry_run=self.dry_run, pause=1.1)

    def _call(self, method: str, body: dict[str, Any]) -> dict[str, Any]:
        body = {"channel": self.channel, "username": AGENT_USERNAME, **body}
        if self.dry_run:
            print(f"# dry-run {method}")
            print(json.dumps(body, ensure_ascii=False, indent=2)[:3000])
            return {"ok": True, "ts": "dry-run"}
        if method == "chat.postMessage":  # chat.update・delete には足さない
            body.update(captain.face_fields("113", self.token))
        req = urllib.request.Request(
            f"https://slack.com/api/{method}",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json; charset=utf-8",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                j = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Slack HTTP {e.code}") from e
        if not j.get("ok"):
            raise RuntimeError(f"Slack {method}: {j.get('error')}")
        if self.pause and method == "chat.postMessage":
            time.sleep(self.pause)  # 同じチャンネルへ続けて出すため（Slack は1秒1通）
        return j

    def post(self, payload: dict[str, Any], thread_ts: str | None = None) -> str:
        body = dict(payload)
        if thread_ts:
            body["thread_ts"] = thread_ts
        return str(self._call("chat.postMessage", body).get("ts") or "")

    def update(self, ts: str, payload: dict[str, Any]) -> None:
        self._call("chat.update", {"ts": ts, **payload})

    def delete(self, ts: str) -> None:
        body = {"ts": ts}
        if self.dry_run:
            print(f"# dry-run chat.delete ts={ts}")
            return
        self._call("chat.delete", body)

    def replies(self, ts: str) -> list[dict[str, Any]]:
        """スレッド内の返信（Bot 自身のものだけ消すために使う）。"""
        if self.dry_run:
            return []
        url = f"https://slack.com/api/conversations.replies?channel={self.channel}&ts={ts}&limit=200"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.token}"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            j = json.loads(resp.read().decode("utf-8", errors="replace"))
        return [m for m in (j.get("messages") or []) if m.get("ts") != ts] if j.get("ok") else []


def channel_of(deal: dict[str, Any], slack: Any) -> str:
    """その案件のスレッドがあるチャンネル。記録に無い古い行は #deal-active。"""
    st = sj_of(deal).get(SJ_KEY)
    return str((st if isinstance(st, dict) else {}).get("channel") or slack.channel)


def is_legacy(channel: str, slack: Any) -> bool:
    return channel in (slack.channel, DEAL_ACTIVE_CHANNEL)


PAGE = 1000  # PostgREST の1回の上限


def _fetch_status(sb: Any, statuses: list[str]) -> list[dict[str, Any]]:
    cols = "id, title, status, area, price_man, yield_pct, updated_at, created_at, inquiry_status, summary_json"
    rows: list[dict[str, Any]] = []
    start = 0
    while True:
        page = (
            sb.table("kurashift_re_deals").select(cols).in_("status", statuses)
            .order("id").range(start, start + PAGE - 1).execute().data
            or []
        )
        rows += page
        if len(page) < PAGE:
            return rows
        start += PAGE


def fetch_candidates(sb: Any) -> list[dict[str, Any]]:
    """内見段階以降（自動昇格を含む）と、フォロー中の info。手作業スレッドの紐付けに使う。"""
    rows = _fetch_status(sb, list(TARGET_STATUSES))
    rows += [d for d in _fetch_status(sb, ["info"]) if is_pursued(d) or is_mirrored(d) or is_replied(d)]
    return rows


def fetch_deals(sb: Any) -> list[dict[str, Any]]:
    rows = fetch_candidates(sb)
    out = [d for d in rows if is_target(d)]
    skipped = sum(1 for d in rows if str(d.get("status")) == "viewing" and not is_target(d))
    print(f"113 targets: {len(out)}（自動の内見候補 {skipped} 件は対象外）")
    return out


def one_per_property(deals: list[dict[str, Any]], props: Any) -> list[dict[str, Any]]:
    """1物件1本: 同じ物件の行のうち、スレッドのある行だけ（無ければいちばん進んだ1行）を残す。"""
    groups: dict[str, list[dict[str, Any]]] = {}
    for d in deals:
        groups.setdefault(props.root.get(str(d["id"]), str(d["id"])), []).append(d)
    rank = {"loan": 0, "offer": 1, "viewing": 2}
    out = []
    for root, rows in groups.items():
        live = [d for d in rows if is_mirrored(d)]
        if live:
            out += live
            continue
        members = [props.deals[i] for i in props.members.get(root, [])]
        settled = any(
            str(x.get("status") or "") in ("passed", "purchased")
            or (sj_of(x).get(SJ_KEY) or {}).get("state") == "closed"
            for x in members
        )
        # 閉じた・見送った物件は、返事が来ただけでは開き直さない
        rows = [d for d in rows if is_moved(d) or not settled]
        if rows:
            rep = props.representative(root) if members else ""
            out.append(min(rows, key=lambda d: (
                not is_moved(d), rank.get(str(d.get("status")), 3), str(d["id"]) != rep, str(d["id"]))))
    return out


def fetch_board() -> dict[str, dict[str, Any]] | None:
    """星取表の次の一手（案件 id → text・owner・due）。鍵が無い・読めない時は None（段階から出す）。"""
    token = (os.environ.get("KURASHIFT_SUMMARY_TOKEN") or "").strip()
    if not token:
        print("113 board: KURASHIFT_SUMMARY_TOKEN が無いので、次の一手は段階から出します")
        return None
    try:
        req = urllib.request.Request(BOARD_API, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            got = json.loads(resp.read().decode("utf-8"))
        if isinstance(got.get("moving"), dict):  # /deals の「動いている物件」と同じ物（PR5 から）
            return got["moving"]
        board = got["board"]
        return {str(i): card["next"] for card in board["active"] for i in card["memberIds"]}
    except Exception as e:  # noqa: BLE001 — 読めなくても同期は続ける
        print(f"⚠️ 113 board: 読めません（{type(e).__name__}）。次の一手は段階から出します", file=sys.stderr)
        return None


def open_purchase_thread(sb: Any, props: Any, deal: dict[str, Any], payload: dict[str, Any]) -> tuple[str, bool, bool]:
    """(親の ts, 今立てたか, 人が立てた親か)。席は jarvis_purchase_thread。もう親があればそれを使う。"""
    import jarvis_purchase_route as route  # noqa: PLC0415

    channel = purchase_channel()
    made = []

    def post() -> str:
        made.append(True)
        ts = route.slack_post(channel, "", payload["text"], payload["blocks"], agent="113")
        time.sleep(1.1)
        return ts

    root = props.root[str(deal["id"])]
    _, ts = route.property_thread(sb, route.Context(channel), props, root, post)
    by_user = any(
        st.get("ts") == ts and st.get("posted_by") == "user"
        for st in (sj_of(props.deals[i]).get(SJ_KEY) or {} for i in props.members[root])
    )
    return ts, bool(made), by_user


def fetch_event_times(sb: Any, deal_id: str) -> list[str]:
    try:
        r = (
            sb.table("kurashift_re_deal_events")
            .select("occurred_at")
            .eq("deal_id", deal_id)
            .order("occurred_at", desc=True)
            .limit(1)
            .execute()
        )
        return [x["occurred_at"] for x in (r.data or [])]
    except Exception:
        return []


def fetch_comm_times(sb: Any, deal_id: str) -> list[str]:
    """台帳（comm_links target_type=deal）の最新のやり取り。表が無くても止めない。"""
    try:
        links = (
            sb.table("comm_links")
            .select("item_id")
            .eq("target_type", "deal")
            .eq("target_id", deal_id)
            .execute()
            .data
            or []
        )
        ids = [x["item_id"] for x in links][:50]
        if not ids:
            return []
        r = (
            sb.table("comm_items")
            .select("occurred_at")
            .in_("id", ids)
            .order("occurred_at", desc=True)
            .limit(1)
            .execute()
        )
        return [x["occurred_at"] for x in (r.data or [])]
    except Exception:
        return []


def save_state(sb: Any, deal: dict[str, Any], state: dict[str, Any]) -> None:
    sj = dict(sj_of(deal))
    sj[SJ_KEY] = state
    # updated_at は触らない（「動いた日」を 113 自身の書き込みで更新しないため）
    sb.table("kurashift_re_deals").update({"summary_json": sj}).eq("id", deal["id"]).execute()


def sb_client() -> Any:
    url = os.environ.get("JARVIS_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    return create_client(url, key)


def run(
    sb: Any,
    slack: Slack,
    *,
    today: dt.date,
    apply: bool,
    only: str | None,
    max_posts: int = 10,
) -> dict[str, int]:
    counts = {"target": 0, "posted": 0, "updated": 0, "checklist": 0, "saved": 0, "deferred": 0, "dormant": 0, "missing": 0, "error": 0}
    deals = fetch_deals(sb)
    purchase = purchase_channel()
    props = None
    if purchase:
        import jarvis_purchase_route as route  # noqa: PLC0415

        props = route.load_props(sb)
        before = len(deals)
        deals = one_per_property(deals, props)
        counts["same_property"] = before - len(deals)
    elsewhere = purchase or any(not is_legacy(channel_of(d, slack), slack) for d in deals)
    board = fetch_board() if elsewhere else None
    for deal in deals:
        if only and str(deal["id"]) != only:
            continue
        counts["target"] += 1
        did = str(deal["id"])
        moved = last_moved_at(deal, fetch_event_times(sb, did), fetch_comm_times(sb, did))
        acts = plan_actions(deal, today=today, moved=moved)
        st = dict(sj_of(deal).get(SJ_KEY) or {})
        ts = st.get("ts")
        ch = channel_of(deal, slack) if ts else (purchase or slack.channel)
        kept = not is_legacy(ch, slack)  # #物件購入 のスレッド
        shown = for_purchase(deal) if kept else deal
        facts = facts_of(deal, board) if kept else None
        fkey = facts_key(facts) if facts and board is not None else None
        if (
            ts and fkey and fkey != st.get("facts_key") and st.get("posted_by") != "user"
            and st.get("state") not in ("dormant", "missing")
            and not any(a["kind"] in ("update", "dormant") for a in acts)
        ):
            acts.append({"kind": "update"})  # 担当・次の一手・期限だけが変わった。知らせは出さず親だけ直す
        if not acts:
            continue
        if any(a["kind"] == "post" for a in acts) and counts["posted"] >= max_posts:
            counts["deferred"] += 1  # 新規掲載は1回あたり上限まで。残りは次回
            continue
        target = slack.at(ch) if kept else slack
        try:
            for a in acts:
                k = a["kind"]
                if k == "post" and kept and apply:
                    ts, made, by_user = open_purchase_thread(sb, props, deal, build_parent(shown, facts))
                    if by_user:
                        st["posted_by"] = "user"  # 人の親は書き換えられない
                    elif not made:
                        target.update(ts, build_parent(shown, facts))
                    counts["posted" if made else "joined"] = counts.get("posted" if made else "joined", 0) + 1
                elif k == "post":
                    ts = target.post(build_parent(shown, facts))
                    counts["posted"] += 1
                elif k == "update":
                    target.update(str(ts), build_parent(shown, facts))
                    counts["updated"] += 1
                elif k == "reply":
                    target.post({"text": a["text"]}, thread_ts=str(ts))
                elif k == "checklist":
                    target.post({"text": build_checklist(deal)}, thread_ts=str(ts))
                    counts["checklist"] += 1
                elif k == "dormant":
                    if a.get("user_owned"):
                        target.post({"text": "💤 休眠にしました（2回お聞きして返事がなく30日動きなし）。動きがあれば戻ります。"}, thread_ts=str(ts))
                    else:
                        target.update(str(ts), build_parent_dormant(shown))
                    counts["dormant"] = counts.get("dormant", 0) + 1
            new = next_state(st, acts, ts=None if ts == "dry-run" else ts, today=today, channel=ch)
            if any(a["kind"] in ("post", "update") for a in acts):
                new.pop("facts_key", None)  # 星取表を読めずに書いた親は、読めた日に書き直す
                if fkey:
                    new["facts_key"] = fkey
            if apply:
                save_state(sb, deal, new)
            else:
                print(f"# dry-run save {did}: {json.dumps(new, ensure_ascii=False)}")
            counts["saved"] += 1
        except Exception as e:  # 1件の失敗で全体を止めない
            if "message_not_found" in str(e):
                # Slack で手で消された。KURASHIFT は変えず、聞くだけ（#consult は実装④で）
                counts["missing"] = counts.get("missing", 0) + 1
                if apply:
                    save_state(sb, deal, {**st, "state": "missing", "missing_at": today.isoformat()})
                print(f"⚠️ {did}: 親メッセージが消されています（KURASHIFT も見送りにするかは松野さん判断）")
                continue
            if type(e).__name__ == "Busy":  # ほかの係が同じ物件の親を立てている途中。次回に回す
                counts["deferred"] += 1
                continue
            counts["error"] += 1
            print(f"❌ {did}: {type(e).__name__} {e}", file=sys.stderr)
    return counts


def fetch_closed(sb: Any) -> list[dict[str, Any]]:
    cols = "id, title, status, area, price_man, yield_pct, updated_at, summary_json"
    return (
        sb.table("kurashift_re_deals")
        .select(cols)
        .filter("summary_json->slack_deal_active->>state", "eq", "closed")
        .execute()
        .data
        or []
    )


def run_closed(sb: Any, slack: "Slack", *, today: dt.date, apply: bool) -> dict[str, int]:
    counts = {"closed_shown": 0, "deleted": 0, "error": 0}
    live: set[tuple[str, str]] | None = None
    for deal in fetch_closed(sb):
        st = dict(sj_of(deal).get(SJ_KEY) or {})
        ch = channel_of(deal, slack)
        kept = not is_legacy(ch, slack)
        acts = plan_closed(deal, today, keep=kept)
        if not acts:
            continue
        ts = str(st["ts"])
        target = slack.at(ch) if kept else slack
        shown = for_purchase(deal) if kept else deal
        if kept:
            if live is None:
                live = {(channel_of(d, slack), str(sj_of(d)[SJ_KEY]["ts"])) for d in fetch_candidates(sb) if is_mirrored(d)}
            if (ch, ts) in live:
                continue  # 同じ物件の別の行が、このスレッドで進んでいる
        try:
            for k in acts:
                if k == "show_closed":
                    if st.get("posted_by") == "user":
                        target.post({"text": build_parent_closed(shown, st, keep=kept)["text"]}, thread_ts=ts)
                    else:
                        target.update(ts, build_parent_closed(shown, st, keep=kept))
                    st["closed_shown"] = True
                    counts["closed_shown"] += 1
                elif k == "delete":
                    for r in target.replies(ts):
                        if r.get("bot_id"):
                            try:
                                target.delete(str(r["ts"]))
                            except Exception:
                                pass  # 人の返信は Bot では消せない（残る）
                    target.delete(ts)
                    st["deleted_at"] = today.isoformat()
                    counts["deleted"] += 1
            if apply:
                save_state(sb, deal, st)
            else:
                print(f"# dry-run closed-save {deal['id']}: {json.dumps(st, ensure_ascii=False)}")
        except Exception as e:
            counts["error"] += 1
            print(f"❌ closed {deal['id']}: {e}", file=sys.stderr)
    return counts


# ------------------------------------------------------------------ 手で立てたスレッドの紐付け

# 実値（物件の手掛かり・ts）は公開リポに置かない。非公開リポ project-GE-private の同じ相対パスが正本（2026-12-21）。
# 探す順: DEAL_ACTIVE_MANUAL_PATH → この checkout の同じ相対パス（Mac では private_data_sync.py が戻した ignore 済み）
# → 非公開リポの clone（PRIVATE_DATA_REPO_DIR または既定の場所）。どれも無ければ空（threads: []）で続ける。
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANUAL_LINKS_REL = os.path.join("config", "deal_active_113_manual.yaml")
MANUAL_LINKS_EXAMPLE = os.path.join(REPO_ROOT, "config", "deal_active_113_manual.example.yaml")


def manual_links_path() -> str | None:
    """手作業スレッドの設定の場所。変数で指したのに無いときは止める（読めないのを「空」と扱わない）。"""
    env = (os.environ.get("DEAL_ACTIVE_MANUAL_PATH") or "").strip()
    if env:
        path = os.path.expanduser(env)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"DEAL_ACTIVE_MANUAL_PATH のファイルがありません: {path}")
        return path
    bases = [REPO_ROOT]
    try:
        from private_data_sync import private_dir  # noqa: PLC0415

        bases.append(str(private_dir()))
    except Exception:  # noqa: BLE001 — 非公開リポの場所が分からなくても空で続ける
        pass
    for base in bases:
        path = os.path.join(base, MANUAL_LINKS_REL)
        if os.path.isfile(path):
            return path
    return None


def match_manual(entry: dict[str, Any], deals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = [str(k) for k in (entry.get("match") or []) if str(k).strip()]
    if not keys:
        return []
    price = entry.get("price_man")
    out = []
    for d in deals:
        blob = f"{d.get('title') or ''} {d.get('area') or ''}"
        if not all(k in blob for k in keys):
            continue
        if price is not None:
            try:
                if abs(float(d.get("price_man") or -1) - float(price)) > 1:
                    continue
            except (TypeError, ValueError):
                continue
        out.append(d)
    return out


_CHANNEL_ID = re.compile(r"[CG][A-Z0-9]{8,}")


def run_link_manual(
    sb: Any, *, today: dt.date, apply: bool, path: str | None = None, relink: bool = False
) -> dict[str, int]:
    """config の手作業スレッドを KURASHIFT の案件に結びつける。1件に決まったものだけ。

    channel の無い行は #deal-active。relink=True の時は channel を書いた行だけを見て、既にある記録も
    その channel＋ts へ付け替える（段階・聞いた回数などは残す。閉じた案件は触らない。Slack には出さない）。
    """
    import yaml  # noqa: PLC0415

    counts = {"linked": 0, "already": 0, "unmatched": 0, "ambiguous": 0}
    if relink:
        counts |= {"relinked": 0, "closed": 0, "no_channel": 0, "bad": 0}
    if path is None:
        path = manual_links_path()
    if path is None:
        print("113 link-manual: 手作業スレッドの設定がありません（DEAL_ACTIVE_MANUAL_PATH 未設定・非公開リポも無し）。空で続けます")
        return counts
    with open(path, encoding="utf-8") as f:
        entries = (yaml.safe_load(f) or {}).get("threads") or []
    if not entries:
        return counts
    deals = fetch_candidates(sb)
    for e in entries:
        if e.get("skip"):
            continue
        channel = str(e.get("channel") or "").strip()
        if relink and not channel:
            counts["no_channel"] += 1
            continue
        if (channel and not _CHANNEL_ID.fullmatch(channel)) or (relink and not re.fullmatch(r"\d{10}\.\d{6}", str(e.get("ts") or ""))):
            counts["bad"] = counts.get("bad", 0) + 1
            print(f"⚠️ {e.get('label')}: channel か ts の形が違います")
            continue
        hits = [d for d in deals if d.get("id") == e["deal_id"]] if e.get("deal_id") else match_manual(e, deals)
        if relink and len(hits) > 1:
            # 後から同じ物件の行が増えていても、今スレッドの記録がある行を優先する
            hits = [d for d in hits if is_mirrored(d)] or hits
        if len(hits) > 1 and e.get("pick") == "newest":
            # 同じ物件の重複登録。作成日時が一番新しい案件に結ぶ（2026-11-09 松野さん）
            hits = [max(hits, key=lambda d: str(d.get("created_at") or ""))]
        if len(hits) != 1:
            key = "unmatched" if not hits else "ambiguous"
            counts[key] += 1
            print(f"⚠️ {e.get('label')}: {key}（候補 {len(hits)} 件）")
            for h in hits[:10]:
                print(f"    - {h.get('id')} {h.get('status')} {h.get('price_man')}万 {str(h.get('title') or '')[:60]}")
            continue
        d = hits[0]
        st = sj_of(d).get(SJ_KEY) or {}
        same = str(st.get("ts")) == str(e["ts"]) and (st.get("channel") or DEAL_ACTIVE_CHANNEL) == channel
        if st.get("ts") and (not relink or same):
            counts["already"] += 1
            continue
        if relink and st.get("state") == "closed":
            counts["closed"] += 1
            continue
        if st.get("ts"):
            new = {k: v for k, v in st.items() if k not in ("facts_key", "ask_card_ts", "missing_at")}
            new |= {
                "channel": channel,
                "ts": str(e["ts"]),
                "posted_by": "user",
                "relinked_from": {"channel": st.get("channel") or DEAL_ACTIVE_CHANNEL, "ts": st["ts"],
                                  "posted_by": st.get("posted_by")},
                "relinked_at": today.isoformat(),
            }
            if new.get("state") == "missing":
                new["state"] = "active"
            if apply:
                save_state(sb, d, new)
            else:
                print(f"# dry-run relink {d['id']}")
            counts["relinked"] += 1
            continue
        new = {
            "channel": channel or DEAL_ACTIVE_CHANNEL,
            "ts": str(e["ts"]),
            "posted_by": "user",
            "state": "active",
            "stage_key": stage_key(d),
            "last_moved_at": str(e.get("posted_at") or today.isoformat()),
            "next_check_at": today.isoformat(),  # 次の「どうしますか？」に載せる
            "asked_count": 0,
            "closed_at": None,
            "linked_at": today.isoformat(),
        }
        if apply:
            save_state(sb, d, new)
        else:
            print(f"# dry-run link {e.get('label')} -> {d['id']}: {json.dumps(new, ensure_ascii=False)}")
        counts["linked"] += 1
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="Slack に投稿し summary_json に保存する")
    ap.add_argument("--deal-id", help="1案件だけ処理する（試し用）")
    ap.add_argument("--max-posts", type=int, default=10, help="1回で新しく立てるスレッドの上限")
    ap.add_argument(
        "--ask",
        choices=("auto", "always", "never"),
        default="auto",
        help="「どうしますか？」カード: auto=月曜のみ / always / never",
    )
    ap.add_argument("--link-manual", action="store_true", help="手作業スレッドの設定（DEAL_ACTIVE_MANUAL_PATH・非公開リポ）を案件に結びつけてから同期する")
    ap.add_argument("--relink", action="store_true", help="設定に channel を書いた行だけ、案件の記録をそのスレッドへ付け替えて終わる（同期・投稿はしない。Mac で1回）")
    ap.add_argument("--today", help="基準日 YYYY-MM-DD（試し用）")
    args = ap.parse_args(argv)

    if args.relink:
        day = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(JST).date()
        rc = run_link_manual(sb_client(), today=day, apply=args.apply, relink=True)
        print(f"113 relink {'apply' if args.apply else 'dry-run'}: " + " ".join(f"{k}={v}" for k, v in rc.items()))
        return 1 if rc["unmatched"] or rc["ambiguous"] or rc["bad"] else 0

    token = (os.environ.get("SLACK_BOT_TOKEN") or "").strip()
    if args.apply and not token:
        print("❌ --apply には SLACK_BOT_TOKEN が必要です", file=sys.stderr)
        return 2
    channel = (os.environ.get("DEAL_ACTIVE_CHANNEL") or DEAL_ACTIVE_CHANNEL).strip()
    today = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(JST).date()

    if args.link_manual:
        lc = run_link_manual(sb_client(), today=today, apply=args.apply)
        print("113 link-manual: " + " ".join(f"{k}={v}" for k, v in lc.items()))

    counts = run(
        sb_client(),
        Slack(token, channel, dry_run=not args.apply),
        today=today,
        apply=args.apply,
        only=args.deal_id,
        max_posts=args.max_posts,
    )
    mode = "apply" if args.apply else "dry-run"
    print(f"113 deal-active {mode} {today}: " + " ".join(f"{k}={v}" for k, v in counts.items()))
    err = counts["error"]
    cc = run_closed(sb_client(), Slack(token, channel, dry_run=not args.apply), today=today, apply=args.apply)
    print("113 closed: " + " ".join(f"{k}={v}" for k, v in cc.items()))
    err += cc["error"]
    if args.ask == "always" or (args.ask == "auto" and today.weekday() == 0):
        secret = action_secret() or ("dry-run-secret" if not args.apply else "")
        if not secret:
            print("❌ カードのボタン署名に DEAL_ACTIVE_113_ACTION_TOKEN か PROPERTY_GATE_ACTION_TOKEN が必要です", file=sys.stderr)
            return 2
        # 見回り（停滞の1行要約・記録）。失敗してもカードは出す。失敗は終了コード 1 → GHA が #ops へ
        import jarvis_deal_stall_113 as stall  # noqa: E402 — 循環 import を避けてここで読む

        sb = sb_client()
        stall_line, stall_failed = stall.monday_head(sb, today, apply=args.apply)
        if stall_failed:
            print("❌ 113 見回りが失敗（読めない・記録が書けない）", file=sys.stderr)
            err += 1
        ac = run_ask(
            sb, Slack(token, channel, dry_run=not args.apply), today=today, apply=args.apply, secret=secret,
            stall_line=stall_line,
        )
        print(f"113 ask {mode}: asked={ac['asked']} error={ac['error']}")
        err += ac["error"]
    return 1 if err else 0


if __name__ == "__main__":
    raise SystemExit(main())
