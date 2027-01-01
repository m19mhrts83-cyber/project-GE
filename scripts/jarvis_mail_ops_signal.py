#!/usr/bin/env python3
"""メール系 #ops の色を「中身」で決める共通部品（2026-11-13 松野さん）。

それまでは件数（pending 50 以上・5 以上）だけで投稿し、色は件名の【ops】から
自動で 🔴 になっていた。中身はほぼ流し読み（WeStudy・ダイヤモンド等）と通知メールで、
本当に要対応なのはパートナーと人が書いたメールの数件だけだった。

色の決め方:
  🔴 パートナー／人が書いたメールが、平日 STALE_WEEKDAYS 日以上たまっている
  🟡 パートナー／人が書いたメールはあるがまだ新しい、または流し読み・通知が多いだけ
  🟢 上のどれでもない
通知するのは 🔴 と、赤が 0 件に戻った時の 🟢 1回（KPI /kpi/red の続きを閉じる）。
🟡 は日曜の週次まとめ（今週見る 3〜5 件）に載せる。

データは Supabase の triage_items（ダッシュ・判断デスクで閉じた状態が正）。
読めないときは Mac の queue.json で代わりに数える。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import re
from typing import Any, Iterable

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from jarvis_chat_ack import is_ack_only, is_file_only, is_mail_ack_only, is_office_answer_only  # noqa: E402
from jarvis_mail_human import is_navi_approval_notice, looks_human_mail  # noqa: E402

JST = timezone(timedelta(hours=9))
STALE_WEEKDAYS = int(os.environ.get("JARVIS_MAIL_OPS_STALE_WEEKDAYS") or "3")
SKIM_EXPIRE_DAYS = int(os.environ.get("JARVIS_TRIAGE_SKIM_EXPIRE_DAYS") or "7")
BACKLOG_YELLOW = 50
WEEKLY_PICK_MIN = 3
WEEKLY_PICK_MAX = 5
# payload は業者返信・511 の催促下書き・判断待ちの見分けに使う（2026-12-23 まで取っておらず、payload での見分けが効いていなかった）
_FIELDS = "id,lane,kind,status,partner,folder,subject,received_at,from_email,created_at,original_body,payload"
# 松野さんの判断待ちが OWNER_WAIT_DAYS 日を超えた物は赤から黄へ（共通ルール8・116 続く赤の決まり⑤）
OWNER_WAIT_DAYS = int(os.environ.get("JARVIS_MAIL_OPS_OWNER_WAIT_DAYS") or "3")


# ---- 取得 -------------------------------------------------------------------
def _sb() -> tuple[str, str] | None:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip().rstrip("/")
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    return (url, key) if url and key else None


def _headers(key: str) -> dict[str, str]:
    return {"apikey": key, "Authorization": f"Bearer {key}", "Accept": "application/json"}


def fetch_pending_remote() -> list[dict[str, Any]] | None:
    creds = _sb()
    if not creds:
        return None
    url, key = creds
    q = f"{url}/rest/v1/triage_items?status=eq.pending&select={_FIELDS}&limit=2000"
    try:
        with urllib.request.urlopen(urllib.request.Request(q, headers=_headers(key)), timeout=30) as r:
            rows = json.loads(r.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        print(f"# mail_ops_signal: supabase 読み込み失敗 {e}", file=sys.stderr)
        return None
    return rows if isinstance(rows, list) else None


def fetch_pending_local() -> list[dict[str, Any]]:
    try:
        from jarvis_night_triage import load_queue

        q = load_queue()
    except Exception as e:  # noqa: BLE001
        print(f"# mail_ops_signal: queue.json 読み込み失敗 {e}", file=sys.stderr)
        return []
    return [i for i in (q.get("items") or []) if i.get("status") == "pending"]


def fetch_pending() -> tuple[list[dict[str, Any]], str]:
    rows = fetch_pending_remote()
    if rows is not None:
        return rows, "supabase"
    return fetch_pending_local(), "queue.json"


def expire_old_skim(*, days: int = SKIM_EXPIRE_DAYS, dry_run: bool = False) -> int:
    """流し読み（kind=skim）で days 日を過ぎた pending を skipped にする（Supabase）。"""
    creds = _sb()
    if not creds or days <= 0:
        return 0
    url, key = creds
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    flt = (
        "status=eq.pending&kind=eq.skim&created_at=lt."
        + urllib.parse.quote(cutoff, safe="")
    )
    hdr = _headers(key)
    if dry_run:
        req = urllib.request.Request(
            f"{url}/rest/v1/triage_items?{flt}&select=id",
            headers={**hdr, "Prefer": "count=exact", "Range": "0-0"},
            method="HEAD",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                tail = (r.headers.get("content-range") or "").split("/")[-1]
                return int(tail) if tail.isdigit() else 0
        except Exception:  # noqa: BLE001
            return 0
    body = json.dumps(
        {"status": "skipped", "updated_at": datetime.now(timezone.utc).isoformat()}
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/rest/v1/triage_items?{flt}",
        data=body,
        method="PATCH",
        headers={**hdr, "Content-Type": "application/json", "Prefer": "return=representation"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            rows = json.loads(r.read().decode("utf-8") or "[]")
        return len(rows) if isinstance(rows, list) else 0
    except Exception as e:  # noqa: BLE001
        print(f"# mail_ops_signal: skim 片付け失敗 {e}", file=sys.stderr)
        return 0


# ---- 判定 -------------------------------------------------------------------
def received_date(it: dict[str, Any]) -> date | None:
    raw = str(it.get("received_at") or "").strip()
    if len(raw) >= 10:
        try:
            return date.fromisoformat(raw[:10].replace("/", "-"))
        except ValueError:
            pass
    raw = str(it.get("created_at") or "").strip()
    if raw:
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=JST)
            return dt.astimezone(JST).date()
        except ValueError:
            pass
    return None


def weekdays_between(start: date, end: date) -> int:
    """start の翌日から end までの平日の数（土日は数えない）。"""
    if end <= start:
        return 0
    n = 0
    d = start + timedelta(days=1)
    while d <= end:
        if d.weekday() < 5:
            n += 1
        d += timedelta(days=1)
    return n


# 自動返信（問い合わせフォームの受付メールなど）。返事は要らないので要対応の色に入れない（2026-11-26）
_AUTO_REPLY_SUBJECT = re.compile(
    r"自動返信|自動送信メール|お問い合わせ(いただき)?(、)?(誠に)?ありがとうござい|受け付けました|受付けました|受付完了|auto[- ]?reply",
    re.IGNORECASE,
)
_AUTO_SUBMITTED_OK = ("auto-replied", "auto-generated")


def looks_auto_reply(it: dict[str, Any]) -> bool:
    """自動返信と言い切れるときだけ True。迷ったら False（従来どおり数える）。

    - auto-submitted ヘッダが保存されていれば（no 以外）それを使う。現状は保存されないので件名の語だけ。
    - パートナー（lane=partner）は件名に語があっても自動返信とは見なさない。
    """
    if (it.get("lane") or "partner") == "partner":
        return False
    payload = it.get("payload") if isinstance(it.get("payload"), dict) else {}
    hdr = str(payload.get("auto_submitted") or "").strip().lower()
    if hdr.startswith(_AUTO_SUBMITTED_OK):
        return True
    return bool(_AUTO_REPLY_SUBJECT.search(str(it.get("subject") or "")))


# 業者台帳の見分けで、会社のドメインとして使わないフリーメール（アドレスの一致だけで見る）
_FREE_MAIL = frozenset({
    "gmail.com", "googlemail.com", "yahoo.co.jp", "yahoo.ne.jp", "ymail.ne.jp", "outlook.com",
    "outlook.jp", "hotmail.com", "hotmail.co.jp", "live.jp", "icloud.com", "me.com", "mac.com",
    "docomo.ne.jp", "ezweb.ne.jp", "au.com", "softbank.ne.jp", "i.softbank.jp", "nifty.com",
})
VENDOR_LEDGER_KINDS = ("re", "mgmt")  # 516 の S2（仲介）・S9（管理会社）


VENDOR_REPLY_WINDOW_DAYS = int(os.environ.get("JARVIS_MAIL_OPS_VENDOR_REPLY_DAYS") or "60")


def _vendor_contacted(v: dict[str, Any]) -> date | None:
    """台帳の「最後に声をかけた日」（contacted_at・precheck_sent_at の新しい方）。"""
    best = None
    for key in ("contacted_at", "precheck_sent_at"):
        raw = str(v.get(key) or "").strip()[:10]
        try:
            d = date.fromisoformat(raw)
        except ValueError:
            continue
        best = d if best is None or d > best else best
    return best


class VendorSenders:
    """業者台帳（516）の連絡先と、最後に声をかけた日。アドレスと、フリーメールでない会社ドメインで引く。

    声をかけた日から VENDOR_REPLY_WINDOW_DAYS 日の内に届いたメールだけ業者返信と見る
    （昔声をかけた会社と、今は別の用件〔持ち物件の募集など〕でやり取りしている時は 116 に残す）。
    """

    def __init__(self, addresses: dict[str, date] | None = None, domains: dict[str, date] | None = None):
        self.addresses = dict(addresses or {})
        self.domains = dict(domains or {})

    @classmethod
    def from_vendors(cls, vendors: Iterable[dict[str, Any]]) -> "VendorSenders":
        addrs: dict[str, date] = {}
        doms: dict[str, date] = {}
        for v in vendors:
            when = _vendor_contacted(v)
            if when is None:
                continue
            for key in ("contact_email", "email"):
                a = str(v.get(key) or "").strip().lower()
                if "@" not in a:
                    continue
                addrs[a] = max(when, addrs.get(a, when))
                dom = a.rsplit("@", 1)[1]
                if dom not in _FREE_MAIL:
                    doms[dom] = max(when, doms.get(dom, when))
        return cls(addrs, doms)

    def __len__(self) -> int:
        return len(self.addresses)

    def contacted_on(self, sender: str) -> date | None:
        m = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", str(sender or ""))
        if not m:
            return None
        addr = m.group(0).lower()
        return self.addresses.get(addr) or self.domains.get(addr.rsplit("@", 1)[1])

    def match(self, sender: str, received: date | None = None) -> bool:
        when = self.contacted_on(sender)
        if when is None:
            return False
        if received is None:
            return True
        return when <= received <= when + timedelta(days=VENDOR_REPLY_WINDOW_DAYS)


def load_vendor_senders() -> VendorSenders:
    """業者台帳（Supabase 正本）を読む。読めない時は空（従来どおり id・payload だけで見分ける）。"""
    try:
        from jarvis_vendor_ledger_store import db_enabled, load
    except Exception as e:  # noqa: BLE001
        print(f"# mail_ops_signal: 業者台帳を読めない {type(e).__name__}", file=sys.stderr)
        return VendorSenders()
    if not db_enabled():
        return VendorSenders()
    vendors: list[dict[str, Any]] = []
    for kind in VENDOR_LEDGER_KINDS:
        try:
            vendors += list((load(kind) or {}).get("vendors") or [])
        except Exception as e:  # noqa: BLE001
            print(f"# mail_ops_signal: 業者台帳 {kind} 読み込み失敗 {type(e).__name__}", file=sys.stderr)
    return VendorSenders.from_vendors(vendors)


def is_vendor_reply(it: dict[str, Any], vendors: VendorSenders | None = None) -> bool:
    """業者返信（516 の持ち物）。id か payload、または差出人が業者台帳のアドレス・会社ドメイン。

    台帳での見分けは、差出人が名前でなくアドレスだけの返信（516 の取込を通らず一般メールで入った物）
    のため（2026-12-24）。パートナー（lane=partner）と流し読みは台帳に載っていても業者返信にしない。
    """
    if str(it.get("id") or "").startswith("re-vendor-"):
        return True
    payload = it.get("payload") if isinstance(it.get("payload"), dict) else {}
    if payload.get("re_vendor_reply"):
        return True
    # 流し読み（一斉配信の新着物件など）は業者返信に数えない。kind=mail だけ台帳で見る
    if vendors and it.get("kind") == "mail" and (it.get("lane") or "partner") != "partner":
        rd = received_date(it)
        return rd is not None and vendors.match(str(it.get("from_email") or ""), rd)
    return False


# エージェント間の受け渡し（Grok の調査報告を自分宛てに送った物など）。人の発言ではない（2026-12-25）
_AGENT_HANDOFF_SUBJECT = re.compile(r"^\s*\[Grok調査\]")


def is_agent_handoff(it: dict[str, Any]) -> bool:
    return bool(_AGENT_HANDOFF_SUBJECT.match(str(it.get("subject") or "")))


def _self_re() -> re.Pattern[str] | None:
    """本人の発言の見分け（設定から）。読めなければ None＝本文の全部を見る（赤を隠さない側）。"""
    try:
        from jarvis_night_triage import _self_speaker_re

        return _self_speaker_re()
    except Exception:  # noqa: BLE001
        return None


def is_chat_no_reply(it: dict[str, Any]) -> bool:
    """チャットで、お礼・了承だけ／ファイルだけの発言。赤に入れず通知（参考の件数）に数える（2026-12-31）。"""
    if it.get("kind") != "chat" and not re.match(r"\[(?:LINE|Chatwork|iMessage)\]", str(it.get("subject") or "")):
        return False
    body = str(it.get("original_body") or "")
    self_re = _self_re()
    return is_file_only(body, self_re) or is_ack_only(body, self_re)


def is_mail_no_reply(it: dict[str, Any]) -> bool:
    """メールで、お礼・了承だけの返信か、運営事務局の回答（読むだけ）。赤に入れず通知（参考の件数）に数える。"""
    if it.get("kind") != "mail":
        return False
    body = str(it.get("original_body") or "")
    if is_mail_ack_only(body):
        return True
    payload = it.get("payload") if isinstance(it.get("payload"), dict) else {}
    # 途中で切れた本文は、後ろに質問があるかもしれないので回答だけとは見なさない
    return not payload.get("original_body_truncated") and is_office_answer_only(body)


def is_inquiry_reminder(it: dict[str, Any]) -> bool:
    """511 の問合せ催促の下書き（こちらから出す1通の了承待ち）。届いたメールではないので 116 の赤に入れない。"""
    if str(it.get("id") or "").startswith("inquiry-reminder-"):
        return True
    payload = it.get("payload") if isinstance(it.get("payload"), dict) else {}
    return bool(payload.get("inquiry_reminder"))


def _parse_dt(raw: Any) -> datetime | None:
    raw = str(raw or "").strip()
    if not raw:
        return None
    raw = raw.replace("Z", "+00:00")
    if re.search(r"[+-]\d{4}$", raw):  # 2026-12-19T15:27:13+0900
        raw = raw[:-2] + ":" + raw[-2:]
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=JST)


def owner_wait_since(it: dict[str, Any]) -> date | None:
    """松野さんに初めて出した（カード）か、松野さんが「待つ」にした日。どれも無ければ None。

    slack_ma_posted_at はカードを出し直すたびに上書きされるので、初めて出した日
    slack_ma_first_posted_at（2026-12-25〜 jarvis_mail_action_slack_post.py が残す）も見て古い方を使う。
    """
    payload = it.get("payload") if isinstance(it.get("payload"), dict) else {}
    days = []
    for key in ("slack_ma_first_posted_at", "slack_ma_posted_at", "loopware_hesitated_at"):
        dt = _parse_dt(payload.get(key))
        if dt:
            days.append(dt.astimezone(JST).date())
    return min(days) if days else None


def is_owner_waiting_long(it: dict[str, Any], today: date) -> bool:
    """判断待ちが OWNER_WAIT_DAYS 日を超えた（カードで聞いた・「待つ」にした後に日が過ぎた）。"""
    since = owner_wait_since(it)
    return since is not None and (today - since).days > OWNER_WAIT_DAYS


def is_human_item(it: dict[str, Any], vendors: VendorSenders | None = None) -> bool:
    """要対応として数えるもの: パートナー、または人が書いた一般メール。"""
    if it.get("kind") == "activity":
        return False
    # 業者返信は 116 の赤に入れない（続く赤の決まり②・2026-12-19）。数は vendor_stale で別に出す
    if is_vendor_reply(it, vendors):
        return False
    # 511 の催促下書きは 116 の赤に入れない（続く赤の決まり②・2026-12-23）
    if is_inquiry_reminder(it):
        return False
    # [Grok調査] などエージェント間の受け渡しは、パートナーのフォルダに入っていても人のメールではない
    if is_agent_handoff(it):
        return False
    # AIナビの承認依頼の自動通知は 002 の持ち物。お礼・了承だけ（チャット・メール）／ファイルだけのチャットは返信が要らない
    if is_navi_approval_notice(str(it.get("subject") or "")) or is_chat_no_reply(it) or is_mail_no_reply(it):
        return False
    lane = it.get("lane") or "partner"
    if lane == "openchat":
        return False
    if lane == "partner":
        return True
    if looks_auto_reply(it):
        return False
    if it.get("kind") != "mail":
        return False
    return looks_human_mail(
        it.get("from_email") or "",
        it.get("subject") or "",
        it.get("original_body") or it.get("summary") or "",
    )


def who(it: dict[str, Any]) -> str:
    return str(it.get("partner") or it.get("folder") or it.get("from_email") or "").strip() or "不明"


def classify(
    items: Iterable[dict[str, Any]],
    today: date | None = None,
    vendors: VendorSenders | None = None,
) -> dict[str, Any]:
    today = today or datetime.now(JST).date()
    items = [i for i in items if i.get("status", "pending") == "pending" and i.get("kind") != "activity"]
    human: list[dict[str, Any]] = []
    vendor_stale = 0
    reminder = 0
    for it in items:
        if is_inquiry_reminder(it):
            reminder += 1
            continue
        if is_vendor_reply(it, vendors):
            rd = received_date(it)
            if rd and weekdays_between(rd, today) >= STALE_WEEKDAYS:
                vendor_stale += 1
            continue
        if not is_human_item(it, vendors):
            continue
        rd = received_date(it)
        age = weekdays_between(rd, today) if rd else 0
        human.append({**it, "_age": age, "_date": rd.isoformat() if rd else ""})
    human.sort(key=lambda x: (x["_date"] or "9999", x.get("id") or ""))
    over = [h for h in human if h["_age"] >= STALE_WEEKDAYS]
    # 判断待ちが長い物は黄（共通ルール8）。毎日の赤の再掲はせず、週次まとめに残る
    owner_wait = [h for h in over if is_owner_waiting_long(h, today)]
    wait_ids = {h.get("id") for h in owner_wait}
    stale = [h for h in over if h.get("id") not in wait_ids]
    skim = sum(1 for i in items if i.get("kind") == "skim" and not is_vendor_reply(i, vendors))
    vendor = sum(1 for i in items if is_vendor_reply(i, vendors))
    other = len(items) - len(human) - skim - vendor - reminder
    if stale:
        level = "red"
    elif human or len(items) >= BACKLOG_YELLOW:
        level = "yellow"
    else:
        level = "green"
    return {
        "level": level,
        "total": len(items),
        "human": human,
        "stale": stale,
        "skim": skim,
        "other": other,
        "vendor": vendor,
        "vendor_stale": vendor_stale,
        "reminder": reminder,
        "owner_wait": owner_wait,
        "partner": sum(1 for h in human if (h.get("lane") or "partner") == "partner"),
    }


def _item_line(h: dict[str, Any]) -> str:
    subj = str(h.get("subject") or "").strip()
    if not subj or subj == "(件名なし)":
        subj = "チャット"
    return f"・{who(h)}｜{subj[:40]}（{h['_date'][5:].replace('-', '/') or '?'}・{h['_age']}営業日）"


def _extra_lines(s: dict[str, Any]) -> list[str]:
    out = []
    if s.get("owner_wait"):
        out.append(
            f"参考: 松野さんの判断待ちが{OWNER_WAIT_DAYS}日を超えた {len(s['owner_wait'])}件は黄（カードで聞き済み・毎日は赤にしない）"
        )
    if s.get("reminder"):
        out.append(f"参考: 511 の問合せ催促の下書き {s['reminder']}件は 511 の持ち物なので色に入れていません")
    return out


def daily_text(s: dict[str, Any], *, desk_url: str) -> str:
    """🔴 のときだけ出す毎朝の1本。"""
    stale = s["stale"]
    lines = [
        "【ops】メール要対応（パートナー・人のメール）",
        f"判定: 🔴 要対応 — {len(stale)}件が平日{STALE_WEEKDAYS}日以上止まっています",
    ]
    lines += [_item_line(h) for h in stale[:3]]
    if len(stale) > 3:
        lines.append(f"・ほか {len(stale) - 3}件")
    lines += [
        "",
        f"参考: 未処理 全{s['total']}件のうち 流し読み{s['skim']}・通知{s['other']}は色に入れていません（週次で片付け）",
    ]
    if s.get("vendor"):
        lines.append(
            f"参考: 業者返信 {s['vendor']}件（うち平日{STALE_WEEKDAYS}日以上 {s.get('vendor_stale', 0)}件）は 516 の持ち物なので色に入れていません"
        )
    lines += _extra_lines(s)
    lines += [
        f"次: 判断デスクで 返信／返信不要／Todoistへ を決める <{desk_url}|判断デスクを開く>",
    ]
    return "\n".join(lines)


RED_SIGNAL_KEY = "116 メール要対応"  # jarvis_red_streaks.ALIASES の鍵


def red_streak_open() -> bool:
    """KPI の「続いている赤」に 116 が開いたまま残っているか。読めない時は False（🟢 を出さない）。

    手元の状態ファイルは Mac と GHA で別なので、収集済みの表（red_signals）で見る。
    """
    creds = _sb()
    if not creds:
        return False
    url, key = creds
    q = f"{url}/rest/v1/red_signals?signal_key=eq.{urllib.parse.quote(RED_SIGNAL_KEY)}&select=is_open"
    try:
        with urllib.request.urlopen(urllib.request.Request(q, headers=_headers(key)), timeout=30) as r:
            rows = json.loads(r.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        print(f"# mail_ops_signal: red_signals 読み込み失敗 {type(e).__name__}", file=sys.stderr)
        return False
    return bool(isinstance(rows, list) and rows and rows[0].get("is_open"))


def is_recovered(s: dict[str, Any]) -> bool:
    """平日3日以上の物が1件も無い。判断待ちで黄に下げた物が残る間は、戻ったとは言わない。"""
    return not s["stale"] and not s["owner_wait"]


def recovered_text(s: dict[str, Any]) -> str:
    """赤が 0 件に戻った時に1回だけ出す 🟢。見出しは赤と同じ（同じ信号として閉じるため）。"""
    return "\n".join([
        "【ops】メール要対応（パートナー・人のメール）",
        f"判定: 🟢 回っています — 平日{STALE_WEEKDAYS}日以上の止まりが0件に戻りました",
        f"新しい要対応 {len(s['human'])}件（まだ平日{STALE_WEEKDAYS}日未満）",
    ])


def status_text(s: dict[str, Any]) -> str:
    """立ち上げ後1週間だけ出す 🟡🟢 の短い1本（共通ルール18）。"""
    icon = {"yellow": "🟡 様子見", "green": "🟢 回っています"}.get(s["level"], "🟢 回っています")
    return "\n".join([
        "【ops】メール要対応（パートナー・人のメール）",
        f"判定: {icon}",
        f"止まっている要対応 0件／新しい要対応 {len(s['human'])}件"
        f"（未処理 全{s['total']}件: 流し読み{s['skim']}・通知{s['other']}は色に入れない）",
        "※色の決め方を 11/13 に変更。1週間は 🟢🟡 も出し、その後は 🔴 と日曜の週次まとめだけにします",
    ])


def weekly_pick(s: dict[str, Any], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """今週見る 3〜5 件。止まっている順 → 新しい要対応 → 足りなければ通知メールの古い順。"""
    picks = list(s["human"][:WEEKLY_PICK_MAX])
    if len(picks) < WEEKLY_PICK_MIN:
        today = datetime.now(JST).date()
        ids = {p.get("id") for p in picks}
        rest = [
            i for i in items
            if i.get("kind") == "mail" and i.get("id") not in ids and i.get("kind") != "activity"
        ]
        rest.sort(key=lambda i: (received_date(i) or today).isoformat())
        for it in rest[: WEEKLY_PICK_MIN - len(picks)]:
            rd = received_date(it)
            picks.append({**it, "_age": weekdays_between(rd, today) if rd else 0,
                          "_date": rd.isoformat() if rd else ""})
    return picks


def weekly_text(s: dict[str, Any], picks: list[dict[str, Any]], *, desk_url: str, expired: int) -> str:
    level = "red" if s["stale"] else ("yellow" if s["total"] else "green")
    icon = {"red": "🔴", "yellow": "🟡", "green": "🟢"}[level]
    label = {"red": "要対応あり", "yellow": "今週の片付け", "green": "たまっていません"}[level]
    lines = [
        "【ops】メール 今週の片付け（週次）",
        f"判定: {icon} {label}",
        f"未処理 {s['total']}件: パートナー・人のメール {len(s['human'])}"
        f"（うち止まり {len(s['stale'])}）／通知 {s['other']}／流し読み {s['skim']}",
    ]
    if s.get("vendor"):
        lines.append(
            f"業者返信 {s['vendor']}件（うち平日{STALE_WEEKDAYS}日以上 {s.get('vendor_stale', 0)}件）は 516 の持ち物なので色に入れていません"
        )
    lines += _extra_lines(s)
    if expired:
        lines.append(f"流し読み {expired}件は{SKIM_EXPIRE_DAYS}日たったので自動で「見た」にしました")
    if picks:
        lines += ["", f"*今週見る {len(picks)}件*（古い順）"]
        lines += [_item_line(p) for p in picks]
    lines += [
        "",
        "見きれなかった分は来週の先頭に回ります。通知・流し読みは「その他メール」で「確認したよ」でまとめて片付け。",
        f"<{desk_url}|判断デスクを開く>",
    ]
    return "\n".join(lines)


def desk_url() -> str:
    try:
        from jarvis_nody_link import nody_link

        return nody_link("/desk")
    except Exception:  # noqa: BLE001
        return "https://jarvis-dashboard-amber.vercel.app/go/loopware?to=/desk"
