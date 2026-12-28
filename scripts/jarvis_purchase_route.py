#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""購入の返信（516 業者の返信・511 催促・116 に入った案件のメール）を #物件購入 のスレッドへ出す（アイテム740 PR3・2026-12-29）。

出し先を決めるのも投稿するのもここ。動かすのは Mac の係（jarvis_mail_action_dio.py の worker・5分ごと）だけで、
#consult へ出す側（516・116）は、destination() が「purchase」と答えた物を自分では出さない。

出し先（迷う物・出せない物は #consult へ1回だけ）:
  - SLACK_CHANNEL_PURCHASE が空 → 全部 今までどおり（止める手段）
  - 物件が1つに決まる → その物件のスレッド / 決まらない → 「業者：○○」のスレッド（候補のボタン付き）
  - 1通に物件が2つ以上 → 原文は業者のスレッドに1回、各物件にはその分の抜き書きと原文へのリンク
  - 途中で止まった・Slack が断った・席が空かない・スレッドが2本ある → #consult

物件の見分け・席取り・伏せは scripts/jarvis_purchase_thread.py（アイテム740 PR2）。
変数がある時だけ読み込み、無い・読めない時は #consult のまま。

1通1状態 triage_items.payload.slack_purchase_route.status（slack_ で始まる印は、返信の再取込でも消えない）:
  posting / waiting（ほかの係が親を立てている途中）/ posted / excluded（同じメールの写し）
  requested（移すボタン）/ returned（戻すボタン）/ fallback（出せず #consult へ）

  python scripts/jarvis_purchase_route.py preview --days 30     # 出し先の件数だけ。書かない
  python scripts/jarvis_purchase_route.py reconcile [--notify]  # 受信＝物件購入＋管理会社＋consult＋対象外 か

標準出力には物件名・会社名・差出人・件名・本文を出さない（件数と id だけ）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

import jarvis_mail_action_mgmt as mgmt  # noqa: E402
from jarvis_mail_full_text import body_sections, plain_section, redact_slack_payload  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent
CHANNEL_ENV = "SLACK_CHANNEL_PURCHASE"
ROUTE_KEY = "slack_purchase_route"
HEARTBEAT_KEY = "purchase_worker_at"
CHOICE_PREFIX = "purchase_choice:"  # 人が［この物件］で選んだ、メールのスレッド → 案件
TO_CONSULT = ("fallback", "returned")
OURS = ("posting", "waiting", "posted", "excluded")
FRESH = timedelta(hours=24)
WORKER_ALIVE = timedelta(hours=12)
MAX_ATTEMPTS = 3
MAX_PER_RUN = 3
MAX_BODY_PARTS = 30
ROW_COLS = (
    "id,status,subject,draft_text,original_body,from_email,partner,account,lane,kind,summary,payload,"
    "received_at,priority,folder,gmail_thread_id,created_at,gmail_message_id"
)


class Refused(RuntimeError):
    """Slack が断った（届いていないと分かっている）。"""


class Unknown(RuntimeError):
    """届いたか分からない。"""


class Busy(RuntimeError):
    """ほかの係が同じ物件の親を立てている途中。"""


class GiveUp(RuntimeError):
    """#consult へ倒す（理由つき）。"""


def channel() -> str:
    return (os.environ.get(CHANNEL_ENV) or "").strip()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return now_utc().isoformat(timespec="seconds")


def payload_of(row: dict[str, Any]) -> dict[str, Any]:
    return mgmt.as_dict(row.get("payload"))


def route_of(row: dict[str, Any]) -> dict[str, Any]:
    return mgmt.as_dict(payload_of(row).get(ROUTE_KEY))


def is_vendor_row(row: dict[str, Any]) -> bool:
    return str(row.get("id") or "").lower().startswith("re-vendor-") or bool(payload_of(row).get("re_vendor_reply"))


def reminder_deal(row: dict[str, Any]) -> str:
    """511 の催促なら、その案件の id。"""
    return str(mgmt.as_dict(payload_of(row).get("inquiry_reminder")).get("deal_id") or "")


def posted_mark(row: dict[str, Any]) -> str:
    """#consult のカードと同じ「出した印」のキー。"""
    return "slack_vr_posted_at" if is_vendor_row(row) else "slack_ma_posted_at"


# ---------- 出し先 ----------

@dataclass
class Context:
    channel: str
    linked: set[str] = field(default_factory=set)  # 案件のメールのスレッド
    heartbeat: datetime | None = None

    def worker_alive(self, now: datetime) -> bool:
        return bool(self.heartbeat and now - self.heartbeat < WORKER_ALIVE)


def load_context(sb: Any, *, assume_channel: str = "") -> Context | None:
    """止めている時は None。PR2 の部品が無い・読めない時は例外（呼ぶ側が #consult に倒す）。"""
    ch = channel() or assume_channel
    if not ch:
        return None
    from jarvis_purchase_thread import _pages

    linked = {
        str(r.get("thread_id") or "")
        for r in _pages(lambda: sb.table("kurashift_re_deal_messages").select("id,thread_id"))
    } | {
        str(r.get("inquiry_thread_id") or "")
        for r in _pages(lambda: sb.table("kurashift_re_deals").select("id,inquiry_thread_id")
                        .not_.is_("inquiry_thread_id", "null"))
    }
    return Context(ch, linked - {""}, mgmt.parse_time(mgmt.read_meta(sb, HEARTBEAT_KEY)))


def is_purchase(row: dict[str, Any], ctx: Context) -> bool:
    if is_vendor_row(row) or reminder_deal(row):
        return True
    return str(row.get("kind") or "").lower() == "mail" and str(row.get("gmail_thread_id") or "") in ctx.linked


def destination(row: dict[str, Any], ctx: Context | None, *, worker_alive: bool, now: datetime | None = None) -> str:
    """'purchase' か 'consult'（＝今までの決まりに任せる）。係と #consult へ出す側が、同じこの関数で決める。"""
    # 後回しの再掲は、後回しにした場所（#consult・#管理会社）で続ける
    if ctx is None or not worker_alive or row.get("_reply_wait"):
        return "consult"
    now = now or now_utc()
    rt = route_of(row)
    status = str(rt.get("status") or "")
    if status in TO_CONSULT:
        return "consult"
    if status in OURS:
        return "purchase"
    if status == "requested":
        at = mgmt.parse_time(rt.get("at"))
        return "purchase" if at and now - at < FRESH else "consult"
    if mgmt.route_of(row).get("status") in ("requested", "posting", "posted"):
        return "consult"  # 人が #管理会社 へ移した・もう出ている
    if payload_of(row).get("slack_ma_pending") or not is_purchase(row, ctx):
        return "consult"  # 原文待ちの札が #consult に出ている物は、同じ札で続ける
    if not is_vendor_row(row) and not reminder_deal(row) and not mgmt.ready(row):
        return "consult"
    at = mgmt.parse_time(row.get("created_at"))
    return "purchase" if at and now - at < FRESH else "consult"


def router(sb: Any, *, route: str = "consult") -> Callable[[dict[str, Any]], str] | None:
    """row → 'purchase'／'consult'。止めている・読めない時は None（route=purchase＝係の時は例外）。"""
    if not channel():
        return None
    try:
        ctx = load_context(sb)
    except Exception as e:  # noqa: BLE001 — 見分けられない時は今までどおり #consult
        if route == "purchase":
            raise
        print(f"# purchase route soft-fail: {type(e).__name__}", file=sys.stderr)
        return None
    if ctx is None:
        return None
    now = now_utc()
    alive = route == "purchase" or ctx.worker_alive(now)
    return lambda row: destination(row, ctx, worker_alive=alive, now=now)


# ---------- 書く ----------

def patch(sb: Any, tid: str, route: dict[str, Any], **changes: Any) -> None:
    from jarvis_mail_action_dio import patch_route

    patch_route(sb, tid, route, route_key=ROUTE_KEY, **changes)


def slack_post(ch: str, thread_ts: str, text: str, blocks: list[dict[str, Any]], *, agent: str = "516") -> str:
    """1通出して ts を返す。断られた（Refused）と、届いたか分からない（Unknown）を分ける。"""
    import jarvis_slack_captain as captain

    token = (os.environ.get("SLACK_BOT_TOKEN") or "").strip()
    if not token:
        raise Refused("no_token")
    body = redact_slack_payload({"channel": ch, "text": text, "blocks": blocks, "unfurl_links": False})
    if thread_ts:
        body["thread_ts"] = thread_ts
    body.update(captain.face_fields(agent, token))
    req = urllib.request.Request(
        "https://slack.com/api/chat.postMessage", data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            res = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        raise (Refused if e.code == 429 else Unknown)(f"http_{e.code}") from None
    except (OSError, ValueError) as e:
        raise Unknown(type(e).__name__) from None
    if not res.get("ok"):
        raise Refused(str(res.get("error") or "error"))
    if not res.get("ts"):
        raise Unknown("no_ts")
    return str(res["ts"])


def link_to(ch: str, ts: str, thread_ts: str) -> str:
    return f"https://slack.com/archives/{ch}/p{ts.replace('.', '')}?thread_ts={thread_ts}&cid={ch}"


# ---------- 物件の台帳 ----------

@dataclass
class Book:
    props: Any
    threads: dict[str, set[str]]
    outbound: dict[str, set[str]]


def load_props(sb: Any) -> Any:
    """案件を全部読んで、物件ごとにまとめる（重い）。"""
    import jarvis_purchase_thread as pt

    return pt.group_deals(pt._pages(lambda: sb.table("kurashift_re_deals").select(pt.DEAL_COLS)))


def load_book(sb: Any) -> Book:
    """案件を全部読む（重い）。出す物がある時だけ呼ぶ。"""
    import jarvis_purchase_thread as pt
    from jarvis_kurashift_re_sibling_deals import deal_threads, outbound_hosts_by_deal, threads_by_deal

    props = load_props(sb)
    messages = pt._pages(
        lambda: sb.table("kurashift_re_deal_messages").select("id,deal_id,direction,to_email,thread_id"))
    recorded = threads_by_deal(messages)
    threads = {i: deal_threads(d, recorded) for i, d in props.deals.items()}
    for r in sb.table("sync_meta").select("key,value").like("key", f"{CHOICE_PREFIX}%").execute().data or []:
        if str(r.get("value")) in threads:
            threads[str(r["value"])].add(str(r["key"])[len(CHOICE_PREFIX):])
    return Book(props, threads, outbound_hosts_by_deal(messages))


def plan(row: dict[str, Any], book: Book) -> Any:
    """1通の行き先（書かない）。人の選択 → 511 の案件 → メールの中身 の順。"""
    import jarvis_purchase_thread as pt

    chosen = str(route_of(row).get("deal_id") or "") or reminder_deal(row)
    if chosen:
        if chosen not in book.props.root:
            raise GiveUp("deal_not_found")
        return pt.Route("property", "chosen", (book.props.root[chosen],))
    return pt.route_mail(mail_of(row), book.props, book.threads, book.outbound)


def mail_of(row: dict[str, Any]) -> Any:
    """HTML は文字だけにし、引用と署名を外してから見る（前のメールの引用にある物件で決めないため）。"""
    import jarvis_purchase_thread as pt
    from jarvis_vendor_mail_text import clean_mail_body

    return pt.mail_from_triage({**row, "original_body": clean_mail_body(str(row.get("original_body") or "")).text})


def deal_label(deal: dict[str, Any]) -> str:
    import jarvis_purchase_thread as pt

    price = deal.get("price_man")
    where = pt.deal_location(deal) or str(deal.get("area") or "")
    bits = [str(deal.get("title") or "（題名なし）")[:80], where[:60], f"{price:g}万円" if isinstance(price, (int, float)) else ""]
    return pt.safe_text(" ／ ".join(b for b in bits if b)).text


def open_thread(sb: Any, ctx: Context, key: str, aliases: list[str], label: str, deals: list[dict[str, Any]],
                post: Callable[[], str] | None = None) -> tuple[str, str]:
    """(席の鍵, 親の ts)。無ければ席を取ってから親を立てる。post は親の立て方（113 が自分の文で立てる時に渡す）。"""
    import jarvis_purchase_thread as pt

    claim = pt.claim_thread(sb, key, aliases)
    if claim.status == "existing":
        if claim.seat.value.get("channel") != ctx.channel:
            raise GiveUp("thread_in_another_channel")
        return claim.seat.thread_key, str(claim.seat.value["ts"])
    if claim.status == "busy":
        raise Busy()
    if claim.status != "mine":
        raise GiveUp("two_threads")
    # 113 がもう同じチャンネルに立てた親があれば、それを使う（閉じた案件の親も。新しく立てると1物件2本になる）
    for d in deals:
        old = mgmt.as_dict(mgmt.as_dict(d.get("summary_json")).get(pt.DEAL_ACTIVE_KEY))
        if old.get("ts") and old.get("channel") == ctx.channel and old.get("state") != "missing" and not old.get("deleted_at"):
            pt.mark_posted(sb, claim.seat, channel_id=ctx.channel, ts=str(old["ts"]))
            return claim.seat.thread_key, str(old["ts"])
    try:
        ts = post() if post else slack_post(ctx.channel, "", label.splitlines()[0], [plain_section(label)])
    except Refused:
        # 立っていないと分かっているので席を返す（返さないと、次からずっと順番待ちになる）
        sb.table("sync_meta").delete().eq("key", claim.seat.key).execute()
        raise
    pt.mark_posted(sb, claim.seat, channel_id=ctx.channel, ts=ts)
    return claim.seat.thread_key, ts


def property_thread(sb: Any, ctx: Context, props: Any, root: str, post: Callable[[], str] | None = None) -> tuple[str, str]:
    rep = props.representative(root)
    ids = [rep, *[i for i in props.members[root] if i != rep]]
    label = f"【物件】{deal_label(props.deals[rep])}\nこの物件の連絡・返信案・判断は、このスレッドで進めます"
    return open_thread(sb, ctx, rep, ids[1:], label, [props.deals[i] for i in ids], post)


def vendor_thread(sb: Any, ctx: Context, row: dict[str, Any]) -> tuple[str, str]:
    import jarvis_purchase_thread as pt

    key = pt.vendor_key(pt.mail_from_triage(row))
    if not key:
        raise GiveUp("no_sender")
    name = pt.safe_text(str(row.get("partner") or row.get("from_email") or "差出人不明")[:80]).text
    return open_thread(sb, ctx, key, [], f"【業者：{name}】\n物件が決まる前の連絡は、このスレッドで受けます", [])


# ---------- カード ----------

def button(label: str, action_id: str, value: str, **extra: Any) -> dict[str, Any]:
    return {**mgmt._button(label, action_id, value), **extra}


def move_buttons(row: dict[str, Any]) -> list[dict[str, Any]]:
    """#consult のカードに足す［#物件購入 へ移す］（使っていない時・チャット・後回しの再掲には出さない）。"""
    if not channel() or row.get("_reply_wait"):
        return []
    if not is_vendor_row(row) and str(row.get("kind") or "").lower() != "mail":
        return []
    return [button("#物件購入 へ移す", "purchase_move", f"pr:move:{row.get('id')}")]


@dataclass
class Texts:
    subject: str
    body: str
    draft: str
    safe_draft: bool  # 案をそのまま見せられたか。伏せた時は、見ないまま送れないように［この草案で送信］を出さない


def texts_of(row: dict[str, Any]) -> Texts:
    import jarvis_purchase_thread as pt
    from jarvis_vendor_mail_text import clean_mail_body

    subject = re.sub(r"\s+", " ", str(row.get("subject") or "(件名なし)")).strip()[:500]
    cleaned = clean_mail_body(str(row.get("original_body") or ""))
    # 件名に「鍵」、本文に番号ということがあるので、つなげて伏せる
    safe = pt.safe_text(f"{subject}\n{cleaned.text}")
    if safe.hidden:
        subject, body = pt.HIDDEN_TEXT, pt.HIDDEN_TEXT
    else:
        subject, _, body = safe.text.partition("\n")
    if cleaned.folded_note():
        body += f"\n（{cleaned.folded_note()}）"
    raw = str(row.get("draft_text") or "").strip()
    draft = pt.safe_text(raw)
    shown = draft.text == raw and not safe.hidden and not safe.masked and len(raw) <= 2800
    return Texts(subject, body, draft.text if shown else "", shown and bool(raw))


def action_buttons(row: dict[str, Any], t: Texts) -> list[dict[str, Any]]:
    """案を作り直す・ディオに頼むボタンは出さない（伏せる前の文が、このチャンネルに載る恐れがあるため）。"""
    tid = str(row.get("id") or "")
    if is_vendor_row(row):
        import jarvis_vendor_reply_slack_post as vr

        out = vr._button_elements(tid, url_mode=False)
        return out if t.safe_draft else [b for b in out if b["action_id"] != vr.VR_ACTION_IDS["send"]]
    import jarvis_mail_action_slack_post as ma

    if reminder_deal(row):
        return [button("催促文を確認して送る", ma.MA_ACTION_IDS["reply"], f"ma:reply:{tid}")]
    keep = {ma.MA_ACTION_IDS[k] for k in ("full", "reply", "done")}
    return [b for b in ma._button_elements(tid, url_mode=False) if b.get("action_id") in keep]


def candidate_blocks(row: dict[str, Any], candidates: tuple[str, ...], props: Any) -> list[dict[str, Any]]:
    """物件が決まらない時に、人が選ぶ札。block_id の頭 purchase_pick をダッシュボードが見て、選んだ後に外す。"""
    if not candidates:
        return []
    tid = str(row.get("id") or "")
    out = [{**plain_section("どの物件の話ですか？"), "block_id": "purchase_pick_head"}]
    for n, root in enumerate(candidates, 1):
        rep = props.representative(root)
        out.append({**plain_section(f"{n} {deal_label(props.deals[rep])}"), "block_id": f"purchase_pick_{n}",
                    "accessory": button("この物件", f"purchase_this_{n}", f"pr:this:{rep}:{tid}")})
    out.append({"type": "actions", "block_id": "purchase_pick_none",
                "elements": [button("どれでもない", "purchase_none", f"pr:none:{tid}")]})
    return out


def card_parts(row: dict[str, Any], candidates: tuple[str, ...] = (), props: Any = None) -> list[tuple[str, list[dict[str, Any]]]]:
    """投稿の並び。原文は切らずに分け、ボタンは最後の別の投稿（押した後に差し替えても原文が残る）。"""
    t = texts_of(row)
    reminder = bool(reminder_deal(row))
    kind = "511 問合せの催促" if reminder else "516 業者の返信" if is_vendor_row(row) else "116 案件のメール"
    who = str(row.get("partner") or row.get("from_email") or "不明")[:200]
    parts: list[tuple[str, list[dict[str, Any]]]] = []
    head = plain_section(f"📩 {kind}\n相手: {who}\n日時: {str(row.get('received_at') or '不明')[:80]}\n件名: {t.subject}")
    if reminder:
        parts.append((kind, [head]))
    else:
        sections = body_sections(t.body or "（本文なし）")
        if len(sections) > MAX_BODY_PARTS:
            raise GiveUp("too_long")
        parts.append((kind, [head, sections[0]]))
        parts += [("原文（続き）", [s]) for s in sections[1:]]
    owner = (os.environ.get("SLACK_OWNER_USER_ID") or "").strip()
    ask = "催促文を確認して、送るか決める" if reminder else "返信するか決める"
    decision: list[dict[str, Any]] = [{"type": "section", "text": {"type": "mrkdwn", "text":
        f"{f'<@{owner}> ' if owner else ''}*【松野さんへ・判断】*\n{ask}"}}]
    if t.draft:
        decision += [plain_section("返信案" if not reminder else "催促文（こちらから送る文）"), plain_section(t.draft)]
    elif str(row.get("draft_text") or "").strip():
        decision.append(plain_section("返信案は、鍵の番号などを含む恐れか長さのため、ここには出していません。ボタンの画面で確認できます"))
    decision += candidate_blocks(row, candidates, props)
    tid = str(row.get("id") or "")
    decision.append({"type": "actions", "block_id": f"pr_actions_{tid[:24]}", "elements": [
        *action_buttons(row, t), button("#consult へ戻す", "purchase_back", f"pr:back:{tid}")]})
    parts.append((f"{kind}・判断", decision))
    return parts


def excerpt(row: dict[str, Any], root: str, props: Any) -> str:
    """その物件の掲載 URL か番地が書かれた段落だけ。無ければ空。"""
    import jarvis_purchase_thread as pt

    mail = mail_of(row)
    price = pt.price_key(mail.price_man)
    keep = []
    for para in re.split(r"\n\s*\n", mail.body):
        urls = {props.by_url.get(pt.url_key(u)) for u in pt._URL.findall(para)}
        places = {props.at_address(a, price) for a in pt.address_keys_in(para)}
        if root in urls | places:
            keep.append(para.strip())
    # 全体で伏せる判定をしてから抜き書きを出す（番号の近くの「鍵」が別の段落にあることがある）
    whole = pt.safe_text(f"{mail.subject}\n{mail.body}")
    return "" if whole.hidden or whole.masked else pt.safe_text("\n\n".join(keep)).text[:2800]


# ---------- 出す ----------

def message_id(row: dict[str, Any]) -> str:
    rt = route_of(row)
    base = str(payload_of(row).get("message_id_header") or "") or f"triage:{row.get('id')}"
    # 人が移すと決めた物は、前に出した記録があっても出す
    return f"{base}|moved:{rt['moved_at']}" if rt.get("moved_at") else base


def deliver(sb: Any, ctx: Context, row: dict[str, Any], book: Book) -> dict[str, Any]:
    """1通を出して、記録する状態を返す。"""
    import jarvis_purchase_thread as pt

    r = plan(row, book)
    if r.kind == "property":
        key, thread_ts = property_thread(sb, ctx, book.props, r.roots[0])
    else:
        key, thread_ts = vendor_thread(sb, ctx, row)
    parts = card_parts(row, r.candidates, book.props)
    if not pt.claim_message(sb, message_id(row), key):
        return {"status": "excluded", "why": "same_mail", "thread": key}
    first = ts = ""
    for i, (text, blocks) in enumerate(parts):
        if i:
            time.sleep(1.1)  # Slack は同じチャンネルへ1秒に1通まで
        ts = slack_post(ctx.channel, thread_ts, text, blocks, agent="516" if is_vendor_row(row) else "116")
        first = first or ts
    out = {"status": "posted", "kind": r.kind, "how": r.how, "thread": key, "channel": ctx.channel,
           "thread_ts": thread_ts, "ts": ts}
    if r.kind == "split":
        out["split"] = len(r.roots)
        out["split_failed"] = sum(not note_split(sb, ctx, row, book.props, x, link_to(ctx.channel, first, thread_ts))
                                  for x in r.roots)
    return out


def note_split(sb: Any, ctx: Context, row: dict[str, Any], props: Any, root: str, link: str) -> bool:
    """各物件のスレッドへ、その分だけ。原文とボタンは業者のスレッドに出ているので、ここの失敗では倒さない（件数を残す）。"""
    import jarvis_purchase_thread as pt

    try:
        key, thread_ts = property_thread(sb, ctx, props, root)
        if not pt.claim_message(sb, message_id(row), key):
            return True
        time.sleep(1.1)
        body = excerpt(row, root, props)
        blocks = [plain_section("📎 複数の物件が書かれたメールの、この物件の分")]
        if body:
            blocks.append(plain_section(body))
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"<{link}|原文と返信のボタンはこちら>"}})
        slack_post(ctx.channel, thread_ts, "複数の物件が書かれたメール", blocks)
        return True
    except Exception as e:  # noqa: BLE001
        print(f"# purchase split failed id={row.get('id')}: {type(e).__name__}", file=sys.stderr)
        return False


def handle(sb: Any, ctx: Context, row: dict[str, Any], book: Book) -> str:
    """1通を最後まで。返り値は posted / excluded / waiting / fallback。印が書けない時は例外（出さない）。"""
    tid = str(row.get("id") or "")
    old = route_of(row)
    if old.get("status") == "posting":
        return "fallback"  # 前の回が途中で止まった。どこまで出たか分からないので、続きは出さない
    keep = {k: old[k] for k in ("deal_id", "moved_at") if old.get(k)}
    if old.get("status") == "requested":
        keep["moved_at"] = old.get("at")
    attempts = int(old.get("attempts") or 0) + 1
    row = {**row, "payload": {**payload_of(row), ROUTE_KEY: keep}}
    patch(sb, tid, {**keep, "status": "posting", "at": now_iso(), "attempts": attempts})
    try:
        done = deliver(sb, ctx, row, book)
    except Busy:
        if attempts >= MAX_ATTEMPTS:
            return "fallback"
        patch(sb, tid, {**keep, "status": "waiting", "at": now_iso(), "attempts": attempts})
        return "waiting"
    except Exception as e:  # noqa: BLE001 — 出せない物は #consult へ
        why = str(e) if isinstance(e, (GiveUp, Refused, Unknown)) else ""
        print(f"# purchase post failed id={tid}: {type(e).__name__} {why}", file=sys.stderr)
        return "fallback"
    at = now_iso()
    marks: dict[str, Any] = {posted_mark(row): at}
    if not is_vendor_row(row):
        marks.update({"slack_ma_channel": done.get("channel"), "slack_ma_ts": done.get("ts")})
    # mark は、後から #consult の係が印を書き直した（＝二重に出した）時に気づくための控え
    patch(sb, tid, {**keep, **done, "at": at, "mark": at}, **marks)
    if keep.get("deal_id") and row.get("gmail_thread_id"):
        mgmt.write_meta(sb, f"{CHOICE_PREFIX}{row['gmail_thread_id']}", str(keep["deal_id"]))
    if not is_vendor_row(row) and not reminder_deal(row):
        import jarvis_mail_action_slack_post as ma

        if done["status"] == "posted":  # 同じメールの双子の行にも「出した印」を付ける（#consult のカードと同じ）
            ma.mark_posted(sb, tid, slack_channel=done["channel"], slack_ts=done["ts"],
                           gmail_message_id=str(row.get("gmail_message_id") or "") or None)
        ma.mark_gmail_read_after_slack(sb, [row], dry_run=False)
    return str(done["status"])


def to_consult(sb: Any, row: dict[str, Any], status: str) -> None:
    """#consult へ戻す。印を外してから出すので、ここで出せなくても次の定時の #consult に載る。"""
    tid = str(row.get("id") or "")
    patch(sb, tid, {"status": status, "at": now_iso()}, **{posted_mark(row): None}, slack_ma_pending=None)
    script = "jarvis_vendor_reply_slack_post.py" if is_vendor_row(row) else "jarvis_mail_action_slack_post.py"
    r = subprocess.run([sys.executable, str(SCRIPTS / script), "--id", tid], capture_output=True, text=True, timeout=300)
    print(f"# purchase → consult id={tid} status={status} exit={r.returncode}")


def waiting_rows(sb: Any) -> list[dict[str, Any]]:
    """まだどこにも出していない物と、係が途中まで持っている物。"""
    def q() -> Any:
        return sb.table("triage_items").select(ROW_COLS).eq("status", "pending")

    vendor = (q().like("id", "re-vendor-%").is_("payload->>slack_vr_posted_at", "null")
              .order("created_at", desc=True).limit(100).execute().data or [])
    mail = (q().eq("kind", "mail").not_.like("id", "re-vendor-%").is_("payload->>slack_ma_posted_at", "null")
            .order("created_at", desc=True).limit(100).execute().data or [])
    return [*vendor, *mail]


def intake(sb: Any, cfg: dict[str, Any] | None = None, *, dry_run: bool) -> dict[str, int]:
    """Mac の係の1回分。"""
    import jarvis_mail_action_slack_post as ma

    counts: Counter[str] = Counter()
    if not channel():
        return dict(counts)
    ctx = load_context(sb)
    if ctx is None:
        return dict(counts)
    now = now_utc()
    returned = (sb.table("triage_items").select(ROW_COLS).in_(f"payload->{ROUTE_KEY}->>status", ["returned"])
                .eq("status", "pending").is_("payload->>slack_vr_posted_at", "null")
                .is_("payload->>slack_ma_posted_at", "null").limit(20).execute().data or [])
    back = [(r, "returned") for r in returned]
    waiting = [r for r in waiting_rows(sb) if destination(r, ctx, worker_alive=True, now=now) == "purchase"]
    if dry_run:
        print(f"# purchase intake dry-run: 出す候補={len(waiting)} #consult へ戻す={len(back)}")
        return dict(counts)
    if waiting:
        off = {k: (os.environ.get(v) or "").strip() in ("1", "true", "yes") for k, v in
               (("vendor", "JARVIS_VENDOR_REPLY_SLACK_DISABLE"), ("mail", "JARVIS_MAIL_ACTION_SLACK_DISABLE"))}
        with ma.post_lock() as held:
            if not held:
                return dict(counts)
            rows = [] if off["vendor"] else [r for r in waiting if is_vendor_row(r)]
            mails = [] if off["mail"] else [r for r in waiting if not is_vendor_row(r)]
            if mails:  # 116 と同じ仕分け（ミュート・ルール帳・双子）を通す
                rows += ma.load_pending_from_supabase(limit=MAX_PER_RUN, route="purchase", extra_rows=mails)[0]
            rows = rows[:MAX_PER_RUN]
            book = load_book(sb) if rows else None
            for row in rows:
                try:
                    res = handle(sb, ctx, row, book)
                except Exception as e:  # noqa: BLE001 — 1通の失敗でほかを止めない
                    counts["failed"] += 1
                    print(f"# purchase failed id={row.get('id')}: {type(e).__name__}", file=sys.stderr)
                    continue
                counts[res] += 1
                if res == "fallback":
                    back.append((row, "fallback"))
    # #consult へ出す側も同じロックを取るので、放してから戻す
    for row, status in back:
        try:
            to_consult(sb, row, status)
            counts["consult"] += 1
        except Exception as e:  # noqa: BLE001
            print(f"# purchase → consult failed id={row.get('id')}: {type(e).__name__}", file=sys.stderr)
    mgmt.write_meta(sb, HEARTBEAT_KEY, now_iso())
    if counts:
        print(f"# purchase intake: {dict(counts)}")
    return dict(counts)


def post_note(sb: Any, deal_id: str, text: str, note_id: str) -> str:
    """Mac の中継から、物件のスレッドへ経過を1つ。出したら ts、もう出ていれば ""。出せない時は例外。"""
    import jarvis_purchase_thread as pt

    ctx = Context(channel())
    if not ctx.channel:
        raise GiveUp("channel_empty")
    book = load_book(sb)
    if deal_id not in book.props.root:
        raise GiveUp("deal_not_found")
    key, thread_ts = property_thread(sb, ctx, book.props, book.props.root[deal_id])
    if not pt.claim_message(sb, f"note:{note_id}", key):
        return ""
    ts = ""
    for sec in body_sections(pt.safe_text(text).text):
        ts = slack_post(ctx.channel, thread_ts, "経過の連絡", [sec], agent="hawk")
        time.sleep(1.1)
    return ts


# ---------- 毎日の突き合わせ ----------

def where_is(row: dict[str, Any], ctx: Context) -> str:
    """1通が今どこにあるか。purchase / mgmt / consult / excluded / double / missing"""
    pl, rt = payload_of(row), route_of(row)
    in_purchase = rt.get("status") == "posted"
    in_mgmt = mgmt.route_of(row).get("status") == "posted"
    mark = pl.get(posted_mark(row))
    if in_purchase:
        moved = mark and mark != rt.get("mark") and (is_vendor_row(row) or pl.get("slack_ma_channel") != ctx.channel)
        return "double" if in_mgmt or moved else "purchase"
    if in_mgmt:
        return "mgmt"
    if rt.get("status") == "excluded" or pl.get("slack_ma_dedupe_sibling_of"):
        return "excluded"
    if mark or pl.get("slack_ma_pending"):
        return "consult"
    # カードを出す前に、ほかの場所で返信・見送りを済ませた物
    return "missing" if str(row.get("status") or "") == "pending" else "excluded"


def reconcile(sb: Any, *, days: int = 7, now: datetime | None = None) -> dict[str, Any] | None:
    """丸1日たった物だけを数える。使っていない時は None。"""
    ctx = load_context(sb)
    if ctx is None:
        return None
    import jarvis_purchase_thread as pt

    now = now or now_utc()
    rows = pt._pages(lambda: sb.table("triage_items").select("id,status,kind,gmail_thread_id,payload,created_at")
                     .gte("created_at", (now - timedelta(days=days)).isoformat())
                     .lt("created_at", (now - timedelta(days=1)).isoformat()))
    rows = [r for r in rows if is_purchase(r, ctx) or route_of(r)]
    c = Counter(where_is(r, ctx) for r in rows)
    return {
        "received": len(rows), **{k: c[k] for k in ("purchase", "mgmt", "consult", "excluded", "missing", "double")},
        "split_failed": sum(int(route_of(r).get("split_failed") or 0) for r in rows),
        "stuck_seats": len(pt.stuck_seats(pt.load_seats(sb), now)),
        "worker_alive": ctx.worker_alive(now),
    }


def reconcile_text(r: dict[str, Any]) -> str:
    """#ops に出す文。問題が無ければ空。"""
    bad = [
        (r["missing"], f"漏れ {r['missing']}件（どこにも出ていない）"),
        (r["double"], f"重複 {r['double']}件（2か所に出た）"),
        (r["split_failed"], f"物件ごとの抜き書き {r['split_failed']}件が出せていない"),
        (r["stuck_seats"], f"親の投稿が途中で止まったスレッド {r['stuck_seats']}本"),
        (not r["worker_alive"], "Mac の係が12時間動いていない（今は #consult に出ます）"),
    ]
    lines = [f"{i} {t}" for i, t in enumerate((t for on, t in bad if on), 1)]
    if not lines:
        return ""
    total = f"受信 {r['received']}＝物件購入 {r['purchase']}＋管理会社 {r['mgmt']}＋consult {r['consult']}＋対象外 {r['excluded']}"
    return "\n\n".join(["【購入の返信の突き合わせ】合わない所があります", *lines, f"直近7日: {total}"])


def run_reconcile(args: argparse.Namespace) -> int:
    if not channel():
        print(f"# {CHANNEL_ENV} が空なので、突き合わせはしません")
        return 0
    r = reconcile(_client())
    print(json.dumps(r, ensure_ascii=False))
    text = reconcile_text(r)
    if text and args.notify:
        res = subprocess.run([sys.executable, str(SCRIPTS / "jarvis_slack_webhook_post.py"), "--channel", "ops",
                              "--agent", "516", "--text", text], capture_output=True, text=True, timeout=60)
        print(f"# ops exit={res.returncode}")
        return res.returncode
    return 0


def run_preview(args: argparse.Namespace) -> int:
    """今届いたと仮定した出し先の件数。何も書かない・投稿しない。"""
    import jarvis_purchase_thread as pt

    sb = _client()
    ctx = load_context(sb, assume_channel="(preview)")
    since = (now_utc() - timedelta(days=args.days)).isoformat()
    rows = pt._pages(lambda: sb.table("triage_items").select(ROW_COLS)
                     .or_("kind.eq.mail,id.like.re-vendor-*").gte("created_at", since), size=500)
    book = load_book(sb)
    out: Counter[str] = Counter()
    for r in rows:
        pl = {k: v for k, v in payload_of(r).items() if k not in (ROUTE_KEY, "mgmt_route", "slack_ma_pending")}
        fresh = {**r, "created_at": now_iso(), "payload": pl}
        name = "516" if is_vendor_row(r) else "511" if reminder_deal(r) else "116"
        if destination(fresh, ctx, worker_alive=True) != "purchase":
            if is_purchase(fresh, ctx):
                out[f"{name}: 原文未確認で #consult"] += 1
            continue
        try:
            p = plan(fresh, book)
            card_parts(fresh, p.candidates, book.props)
            hidden = texts_of(fresh).body.startswith(pt.HIDDEN_TEXT)
            out[f"{name}: {p.kind}"] += 1
            out["鍵の案内で本文を出さない"] += hidden
        except GiveUp as e:
            out[f"{name}: #consult へ（{e}）"] += 1
    print(json.dumps({"days": args.days, "writes": False, "mail_rows": len(rows), **out}, ensure_ascii=False, indent=2))
    return 0


def _client() -> Any:
    from jarvis_mail_action_dio import client

    return client()


def main() -> int:
    ap = argparse.ArgumentParser(description="購入の返信を #物件購入 のスレッドへ（投稿は Mac の係だけ）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preview", help="過去の分に当て、出し先の件数だけを出す（書かない）")
    p.add_argument("--days", type=int, default=30)
    p.set_defaults(func=run_preview)
    p = sub.add_parser("reconcile", help="受信と出し先の件数が合うか（読むだけ）")
    p.add_argument("--notify", action="store_true", help="合わない時だけ #ops に知らせる")
    p.set_defaults(func=run_reconcile)
    args = ap.parse_args()
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
