#!/usr/bin/env python3
"""カード引落ウォッチ: 次のカード引落の金額・引落日と、引落口座の不足を記録して知らせる。

何をする物か:
  カード会社のお知らせメール（Gmail）と Vpass の画面から金額と引落日を取り、引落口座の残高と比べて
  アラートを作る。メール・カード・銀行側は変えない。振込もしない。AI は呼ばない。
  本線のカードは Olive Infinite。記録の名前 olive_infinite はダッシュボードと KURASHIFT も使うので、設定では変わらない。

金額の取り方（優先順）:
  1) メール「お支払い金額のお知らせ」に金額がある時（Vpass 側でメールの金額表示が ON の時だけ）
  2) Vpass の画面（--fetch-vpass／日次は --fetch-vpass-if-pending）← 本線
  3) 手入力（--set）。手入力の値は 1)・2) で上書きしない
  「お支払い日のご案内」は引落日の補強にだけ使う。

入力（引数。どれも省略可）:
  --dry-run                  記録（state・Supabase）を書かずに結果だけ表示する。Gmail と残高は読みに行く
                             （--fetch-vpass を付ければ Vpass も開く）。ネットの読取を減らすなら --no-gmail も付ける
  --no-gmail                 Gmail を読まず、今の記録から計算し直す
  --newer-days N             Gmail を何日前まで見るか（既定 60）
  --set ID --amount N --due YYYY-MM-DD  手入力（Gmail は読まない）
  --dismiss-due YYYY-MM-DD   その引落日を支払い済みとしてアラートを消す（Gmail は読まない）
  --fetch-vpass              Vpass の画面から金額・引落日を取る
  --fetch-vpass-if-pending   本線カードの金額か引落日が未確定の時だけ、同じことをする
  --headless                 Vpass を画面なしで開く（無ければ VPASS_PAYMENT_HEADLESS に従う）

出力:
  stdout に金額・引落日・不足・アラート、stderr に経過。残高や請求額が出るので、公開の場所へ貼らない。
  .jarvis_state/card_debit_watch.json（公開リポに入れない。見本 card_debit_watch.example.json）
  Supabase の sync_meta（card_debit_watch_summary・card_debit_lifecycle）
  終了コード: 0 終了／2 引数の誤り。Gmail・Vpass・Supabase の失敗は stderr に出し、残りを続けて 0 で終わる
  （日次の処理を止めないため）。

設定（環境変数 → .env.jarvis_private の順。見本は config/jarvis_card_debit_watch.example.env）:
  CARD_DEBIT_ACCOUNT_ID       引落口座の ID（Supabase の liquidity_snapshots.account_id）。
                              無ければ前回の記録の smbc_account_id。どちらも無ければ残高と不足は「—」
  CARD_DEBIT_ACCOUNT_LABEL    表示する口座の呼び名（既定 引落口座）
  CARD_DEBIT_GMAIL_TOKEN_PATH Gmail の token の場所（無ければマニュアルフォルダの既定の名前を順に探す）
  CARD_DEBIT_OLIVE_WARN_YEN・CARD_DEBIT_OTHER_WARN_YEN  警告にする金額（既定 500000・300000）
  CARD_DEBIT_DEFAULT_DUE_DAY  メールに引落日が無い時の日（既定 26）
  CARD_DEBIT_LEAD_DAYS        引落の何日前から知らせるか（既定 14）
  JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY  残高の読取と記録（秘密。無ければその分を飛ばす。値は出さない）
  Vpass のログインと専用 Chrome の設定は jarvis_vpass_payment_fetch.py の説明にある。

記録の中の引落日:
  settled_due … 支払い済み（money_ops の done か --dismiss-due。その引落日のアラートを消す）
  plan_ready_due … 寄せの計画あり（warn を attention に下げる）
  dashboard_ack_due … ダッシュボードで「確認」済み（ホームのピンだけ消える）

画面（ブラウザ）:
  Vpass を取る時だけ使う（Selenium ではなく Playwright。selenium_env は共用の Python 環境の名前）。
  それ以外は画面なしで動く。Vpass の画面なしは実サイトで未確認なので、既定にはしていない。
  追加の本人確認が出た時は、画面の有無によらず自動では通れない。

起動例:
  cd ~/git-repos
  ~/selenium_env/venv/bin/python scripts/jarvis_card_debit_watch.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_card_debit_watch.py --fetch-vpass
  ~/selenium_env/venv/bin/python scripts/jarvis_card_debit_watch.py --set olive_infinite --amount 10000 --due 2030-01-26
  ~/selenium_env/venv/bin/python scripts/jarvis_card_debit_watch.py --dismiss-due 2030-01-26

呼び出し元: launchd/dashboard_push_runner.sh（日次。--fetch-vpass-if-pending）
テスト: scripts/tests/test_jarvis_card_debit_watch.py・test_card_debit_due_date.py（ネット・画面・ログインなし）
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import sys
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
STATE_PATH = REPO / ".jarvis_state" / "card_debit_watch.json"
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
DEFAULT_ACCOUNT_LABEL = "引落口座"
# 設定が無い時に MANUAL から探す token（上から順）
TOKEN_NAMES = ("token_m19m.json", "token_livingsupport.json", "token.json")

sys.path.insert(0, str(MANUAL))
sys.path.insert(0, str(REPO / "scripts"))

from jarvis_personal_config import personal_value  # noqa: E402

# カード製品 → id（本文マッチ）
CARD_PATTERNS: list[tuple[str, str, str, bool]] = [
    # id, label, regex, is_primary (Infinite)
    (
        "olive_infinite",
        "Olive Infinite（クレジット）",
        r"Ｏｌｉｖｅ\s*ＩＮＦ|Olive\s*INF|オリーブ.?INF",
        True,
    ),
    (
        "amazon_master",
        "Amazonマスター",
        r"Ａｍａｚｏｎマスター|Amazon.?マスター|Amazon.?Master",
        False,
    ),
    (
        "smcc_pp",
        "プラチナプリファード",
        r"プラチナプリファード",
        False,
    ),
    (
        "amex",
        "American Express",
        r"アメリカン.?エキスプレス|American\s*Express|ＡＭＥＸ|AMEX",
        False,
    ),
    (
        "paypay_card",
        "PayPayカード",
        r"PayPayカード|ＰａｙＰａｙカード",
        False,
    ),
]


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def today_jst() -> date:
    return datetime.now(JST).date()


def env_int(name: str, default: int) -> int:
    raw = personal_value(name).strip()
    if not raw:
        return default
    try:
        return int(raw.replace(",", ""))
    except ValueError:
        return default


def account_id(state: dict[str, Any]) -> str:
    """引落口座の ID。設定 → 前回の記録 → 空（残高を読まない）。"""
    return personal_value("CARD_DEBIT_ACCOUNT_ID").strip() or str(state.get("smbc_account_id") or "").strip()


def account_label() -> str:
    return personal_value("CARD_DEBIT_ACCOUNT_LABEL").strip() or DEFAULT_ACCOUNT_LABEL


def gmail_token_path() -> Path:
    """設定があればそれだけを見る（別のアカウントを黙って読まない）。無ければ既定の名前を順に探す。"""
    custom = personal_value("CARD_DEBIT_GMAIL_TOKEN_PATH").strip()
    paths = [Path(custom).expanduser()] if custom else [MANUAL / name for name in TOKEN_NAMES]
    for path in paths:
        if path.is_file():
            return path
    raise FileNotFoundError(f"Gmail token が見つかりません（{paths[0].name}）")


def load_state() -> dict[str, Any]:
    if not STATE_PATH.is_file():
        return {
            "updated_at": None,
            "disabled": False,
            "cards": {},
            "alerts": [],
        }
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"disabled": False, "cards": {}, "alerts": []}


def save_state(data: dict[str, Any]) -> None:
    data["updated_at"] = now_iso()
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def gmail_service():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from gmail_api_scopes import GMAIL_SCOPES_215 as SCOPES

    path = gmail_token_path()
    creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return build("gmail", "v1", credentials=creds, cache_discovery=False), path.name


def message_body_text(msg: dict[str, Any]) -> str:
    payload = msg.get("payload") or {}
    parts = [payload]
    chunks: list[str] = []
    while parts:
        p = parts.pop()
        if p.get("parts"):
            parts.extend(p["parts"])
            continue
        data = (p.get("body") or {}).get("data")
        if not data:
            continue
        raw = base64.urlsafe_b64decode(data.encode()).decode("utf-8", errors="replace")
        mime = p.get("mimeType") or ""
        if mime.startswith("text/html"):
            raw = re.sub(r"(?is)<script.*?>.*?</script>", " ", raw)
            raw = re.sub(r"(?is)<style.*?>.*?</style>", " ", raw)
            raw = re.sub(r"<br\s*/?>", "\n", raw, flags=re.I)
            raw = re.sub(r"</p>", "\n", raw, flags=re.I)
            raw = re.sub(r"<[^>]+>", " ", raw)
            raw = (
                raw.replace("&nbsp;", " ")
                .replace("&amp;", "&")
                .replace("&lt;", "<")
                .replace("&gt;", ">")
            )
        chunks.append(raw)
    return "\n".join(chunks)


def headers_map(msg: dict[str, Any]) -> dict[str, str]:
    return {
        h["name"]: h["value"]
        for h in (msg.get("payload") or {}).get("headers") or []
        if "name" in h and "value" in h
    }


def match_card(text: str) -> tuple[str, str, bool] | None:
    for cid, label, pat, primary in CARD_PATTERNS:
        if re.search(pat, text, re.I):
            return cid, label, primary
    return None


def parse_yen_amounts(text: str) -> list[int]:
    # HTML 残骸を軽く正規化
    t = (
        text.replace("\xa0", " ")
        .replace("&nbsp;", " ")
        .replace("，", ",")
    )
    out: list[int] = []
    for m in re.finditer(
        r"(?:お支払い(?:合計|金額)|お支払金額|ご請求金額|請求金額|合計)\s*[:：]?\s*"
        r"([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\s*円",
        t,
    ):
        out.append(int(m.group(1).replace(",", "")))
    # メール表示設定ON時の別表記
    for m in re.finditer(
        r"([0-9]{1,3}(?:,[0-9]{3})+)\s*円\s*(?:（税込）)?\s*(?:が|を)?\s*お支払い",
        t,
    ):
        out.append(int(m.group(1).replace(",", "")))
    return out


def parse_due_from_text(text: str, notice_date: date) -> date | None:
    t = text.replace("\xa0", " ").replace("&nbsp;", " ")
    # 明示: 引落日 2026年8月26日 / お支払い日 8月26日（金）
    m = re.search(
        r"(?:引落|振替|お支払(?:い)?日)[^\d]{0,20}"
        r"(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*日",
        t,
    )
    if m:
        y = int(m.group(1)) if m.group(1) else notice_date.year
        mo, d = int(m.group(2)), int(m.group(3))
        try:
            due = date(y, mo, d)
            if not m.group(1) and due < notice_date - timedelta(days=7):
                due = date(y + 1, mo, d)
            return due
        except ValueError:
            pass
    return None


def default_due(notice_date: date) -> date:
    day = env_int("CARD_DEBIT_DEFAULT_DUE_DAY", 26)
    day = max(1, min(28, day))
    if notice_date.day <= day:
        return date(notice_date.year, notice_date.month, day)
    # 翌月
    if notice_date.month == 12:
        return date(notice_date.year + 1, 1, day)
    return date(notice_date.year, notice_date.month + 1, day)


def fetch_smbc_balance(acct: str) -> int | None:
    """引落口座の最新残高。口座 ID か Supabase の設定が無ければ None。"""
    if not acct:
        print("# 残高 skip: CARD_DEBIT_ACCOUNT_ID が未設定", file=sys.stderr)
        return None
    try:
        sb = _sb()
        if not sb:
            return None
        rows = (
            sb.table("liquidity_snapshots")
            .select("account_id, balance_jpy, as_of")
            .eq("account_id", acct)
            .order("as_of", desc=True)
            .limit(1)
            .execute()
            .data
            or []
        )
        if not rows:
            return None
        return int(float(rows[0]["balance_jpy"]))
    except Exception as e:
        print(f"# smbc balance skip: {e}", file=sys.stderr)
        return None


def fetch_smbc_freshness(acct: str) -> str | None:
    """引落口座の残高の古さ（liquidity_latest view）。view が無い・読めない時は None（従来どおり）。

    stale / unknown の時だけ文字列を返す（「残高が古いので参考」と出す用）。"""
    if not acct:
        return None
    try:
        sb = _sb()
        if not sb:
            return None
        rows = (
            sb.table("liquidity_latest")
            .select("account_id, freshness")
            .eq("account_id", acct)
            .limit(1)
            .execute()
            .data
            or []
        )
        if not rows:
            return None
        f = str(rows[0].get("freshness") or "")
        if f == "stale":
            return "古い"
        if f == "unknown":
            return "取れた時刻不明"
        return None
    except Exception:
        # view 未適用（従来の動き）
        return None


def _ymd(s: Any) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def _sb():
    url = personal_value("JARVIS_SUPABASE_URL").strip()
    key = personal_value("JARVIS_SUPABASE_SERVICE_ROLE_KEY").strip()
    if not url or not key:
        return None
    from supabase import create_client

    return create_client(url, key)


def push_sync_meta(summary: dict[str, Any], lifecycle: dict[str, Any] | None = None) -> None:
    sb = _sb()
    if not sb:
        return
    try:
        sb.table("sync_meta").upsert(
            {
                "key": "card_debit_watch_summary",
                "value": json.dumps(summary, ensure_ascii=False),
                "updated_at": now_iso(),
            },
            on_conflict="key",
        ).execute()
        if lifecycle is not None:
            sb.table("sync_meta").upsert(
                {
                    "key": "card_debit_lifecycle",
                    "value": json.dumps(lifecycle, ensure_ascii=False),
                    "updated_at": now_iso(),
                },
                on_conflict="key",
            ).execute()
    except Exception as e:
        print(f"# sync_meta skip: {e}", file=sys.stderr)


def _due_str(v: Any) -> str | None:
    d = _ymd(v)
    return d.isoformat() if d else None


def merge_lifecycle_from_remote(state: dict[str, Any]) -> dict[str, Any]:
    """money_ops / sync_meta から settled・plan_ready を合流。"""
    settled = _due_str(state.get("settled_due"))
    plan_ready = _due_str(state.get("plan_ready_due"))
    ack = _due_str(state.get("dashboard_ack_due"))

    sb = _sb()
    if sb:
        try:
            rows = (
                sb.table("sync_meta")
                .select("value")
                .eq("key", "card_debit_lifecycle")
                .limit(1)
                .execute()
                .data
                or []
            )
            if rows:
                raw = rows[0].get("value")
                lc = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(lc, dict):
                    settled = _due_str(lc.get("settled_due")) or settled
                    plan_ready = _due_str(lc.get("plan_ready_due")) or plan_ready
                    ack = _due_str(lc.get("dashboard_ack_due")) or ack
        except Exception as e:
            print(f"# lifecycle sync_meta skip: {e}", file=sys.stderr)

        try:
            rows = (
                sb.table("kurashift_money_ops")
                .select("id, status, assist_payload, updated_at")
                .eq("kind", "card_settlement_buffer")
                .in_("status", ["consulting", "approved", "executing", "done"])
                .order("updated_at", desc=True)
                .limit(20)
                .execute()
                .data
                or []
            )
            for op in rows:
                ap = (
                    op.get("assist_payload")
                    if isinstance(op.get("assist_payload"), dict)
                    else {}
                )
                due = _due_str(ap.get("due_date"))
                if not due:
                    continue
                st = str(op.get("status") or "")
                if st == "done" and not settled:
                    settled = due
                elif (
                    st in ("consulting", "approved", "executing")
                    and not plan_ready
                    and due != settled
                ):
                    plan_ready = due
                if settled and plan_ready:
                    break
        except Exception as e:
            print(f"# lifecycle money_ops skip: {e}", file=sys.stderr)

    if settled:
        state["settled_due"] = settled
        # settled と同一 due の plan_ready は「実行待ち」表示の原因になるので落とす
        if plan_ready and plan_ready == settled:
            plan_ready = None
            state.pop("plan_ready_due", None)
    if plan_ready:
        state["plan_ready_due"] = plan_ready
    if ack:
        state["dashboard_ack_due"] = ack
    return state


def lifecycle_payload(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "settled_due": state.get("settled_due"),
        "plan_ready_due": state.get("plan_ready_due"),
        "dashboard_ack_due": state.get("dashboard_ack_due"),
        "updated_at": state.get("updated_at") or now_iso(),
    }


def shortfall(need: int | None, smbc: int | None, reserve: int = 0) -> int | None:
    if need is None or smbc is None:
        return None
    usable = max(0, smbc - reserve)
    return need - usable


def build_alerts(
    cards: dict[str, Any],
    smbc: int | None,
    *,
    settled_due: str | None = None,
    plan_ready_due: str | None = None,
) -> list[dict[str, Any]]:
    olive_warn = env_int("CARD_DEBIT_OLIVE_WARN_YEN", 500_000)
    other_warn = env_int("CARD_DEBIT_OTHER_WARN_YEN", 300_000)
    lead = env_int("CARD_DEBIT_LEAD_DAYS", 14)
    today = today_jst()
    settled = _due_str(settled_due)
    plan_ready = _due_str(plan_ready_due)
    alerts: list[dict[str, Any]] = []

    for cid, c in cards.items():
        if not isinstance(c, dict):
            continue
        if c.get("dismissed"):
            continue
        amount = c.get("amount_jpy")
        due_s = _due_str(c.get("due_date"))
        due = _ymd(due_s)
        # 引落日経過、または settled 済み → アラートなし
        if due is not None and due < today:
            c["smbc_shortfall"] = shortfall(
                int(amount) if isinstance(amount, int) else None,
                smbc,
                int(c.get("reserve_jpy") or 0),
            )
            continue
        if due_s and settled and due_s == settled:
            c["smbc_shortfall"] = shortfall(
                int(amount) if isinstance(amount, int) else None,
                smbc,
                int(c.get("reserve_jpy") or 0),
            )
            continue
        days = (due - today).days if due else None
        sf = shortfall(
            int(amount) if isinstance(amount, int) else None,
            smbc,
            int(c.get("reserve_jpy") or 0),
        )
        c["smbc_shortfall"] = sf
        primary = bool(c.get("primary"))
        level = None
        reason = None

        if primary:
            if isinstance(amount, int) and amount >= olive_warn:
                level = "warn"
                reason = f"請求額 {amount:,}円（≥{olive_warn:,}）"
            elif (
                days is not None
                and 0 <= days <= lead
                and sf is not None
                and sf > 0
            ):
                level = "warn"
                reason = f"引落まで{days}日・SMBC不足 {sf:,}円"
            elif amount is None and c.get("notice_at"):
                if days is not None and 0 <= days <= lead:
                    level = "warn"
                    reason = "お支払い金額のお知らせあり（金額未確定・Vpassで確認）"
                else:
                    level = "attention"
                    reason = "お支払い金額のお知らせあり（金額未確定）"
            elif days is not None and 0 <= days <= lead:
                level = "attention"
                reason = f"引落まで{days}日"
        else:
            if isinstance(amount, int) and amount >= other_warn:
                level = "warn" if amount >= olive_warn else "attention"
                reason = f"請求額 {amount:,}円（≥{other_warn:,}）"

        if level and due_s and plan_ready and due_s == plan_ready and level == "warn":
            level = "attention"
            reason = f"寄せ計画作成済み・実行待ち — {reason}"

        if level:
            alerts.append(
                {
                    "card_id": cid,
                    "label": c.get("label") or cid,
                    "level": level,
                    "reason": reason,
                    "amount_jpy": amount,
                    "due_date": due_s,
                    "smbc_shortfall": sf,
                    "href": (
                        f"/money-ops?due={due_s or ''}"
                        f"&need={amount or ''}"
                        f"&card={cid}"
                    ),
                }
            )
    rank = {"warn": 0, "attention": 1, "info": 2}
    alerts.sort(key=lambda a: (rank.get(a["level"], 9), a.get("card_id") or ""))
    return alerts


def scan_gmail(svc, newer_days: int = 60) -> list[dict[str, Any]]:
    queries = [
        # 金額が入るのはメール表示設定ON時のみ。OFFでもカード特定・通知日は取れる
        f'from:statement@vpass.ne.jp subject:お支払い金額のお知らせ newer_than:{newer_days}d',  # public-ok カード会社の公式の送信元（個人のアドレスではない）
        # 引落日の再通知（金額は通常なし。due 補強用）
        f'subject:お支払い日のご案内 newer_than:{newer_days}d',
        # AMEX 請求系
        (
            f'(from:americanexpress.com OR from:welcome.americanexpress.com) '
            f'(お支払い OR ご請求 OR statement OR Statement) newer_than:{newer_days}d'
        ),
    ]
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for query in queries:
        r = (
            svc.users()
            .messages()
            .list(userId="me", q=query, maxResults=25)
            .execute()
        )
        for m in r.get("messages") or []:
            mid = m["id"]
            if mid in seen:
                continue
            seen.add(mid)
            full = (
                svc.users()
                .messages()
                .get(userId="me", id=mid, format="full")
                .execute()
            )
            hdrs = headers_map(full)
            subj = hdrs.get("Subject") or ""
            if "ご利用のお知らせ" in subj or "すぐチャン" in subj:
                continue
            text = message_body_text(full)
            card = match_card(text + "\n" + subj)
            is_due_notice = "お支払い日のご案内" in subj
            is_pay_notice = "お支払い金額のお知らせ" in subj
            if not card and is_pay_notice:
                continue
            if not card and is_due_notice:
                # カード名が無い案内は Infinite 本線の due 補強として採用
                cid, label, primary = (
                    "olive_infinite",
                    "Olive Infinite（クレジット）",
                    True,
                )
            elif not card:
                continue
            else:
                cid, label, primary = card
            notice_date = today_jst()
            try:
                if hdrs.get("Date"):
                    notice_date = parsedate_to_datetime(hdrs["Date"]).astimezone(JST).date()
            except Exception:
                pass
            amounts = parse_yen_amounts(text)
            amount = max(amounts) if amounts else None
            if not primary and amount is None and not is_pay_notice:
                continue
            if not primary and amount is None:
                continue
            due = parse_due_from_text(text, notice_date) or default_due(notice_date)
            found.append(
                {
                    "card_id": cid,
                    "label": label,
                    "primary": primary,
                    "amount_jpy": amount,
                    "due_date": due.isoformat(),
                    "notice_date": notice_date.isoformat(),
                    "source_message_id": mid,
                    "subject": subj,
                    "amount_pending": amount is None,
                    "mail_kind": (
                        "due_guide"
                        if is_due_notice
                        else "payment_notice"
                        if is_pay_notice
                        else "other"
                    ),
                }
            )
    return found


def merge_vpass_fetch(state: dict[str, Any], fetched: dict[str, Any]) -> dict[str, Any]:
    """Vpass Web 取得結果を olive_infinite に反映（手動上書きは尊重）。"""
    if not fetched.get("ok"):
        state["last_vpass_fetch_error"] = fetched.get("error")
        state["last_vpass_fetch_at"] = fetched.get("fetched_at") or now_iso()
        return state
    cards = dict(state.get("cards") or {})
    row = dict(cards.get("olive_infinite") or {})
    row["id"] = "olive_infinite"
    row["label"] = row.get("label") or "Olive Infinite（クレジット）"
    row["primary"] = True
    if not row.get("amount_jpy_manual") and isinstance(fetched.get("amount_jpy"), int):
        row["amount_jpy"] = fetched["amount_jpy"]
        row["amount_pending"] = False
        row["amount_source"] = "vpass_web"
    if not row.get("due_date_manual") and fetched.get("due_date"):
        row["due_date"] = fetched["due_date"]
        row["due_source"] = "vpass_web"
    if isinstance(fetched.get("amount_confirmed"), bool):
        row["amount_confirmed"] = fetched["amount_confirmed"]
    row["vpass_fetched_at"] = fetched.get("fetched_at") or now_iso()
    row["updated_at"] = now_iso()
    row["source"] = "vpass_web"
    cards["olive_infinite"] = row
    state["cards"] = cards
    state["last_vpass_fetch_at"] = row["vpass_fetched_at"]
    state.pop("last_vpass_fetch_error", None)
    return state


def fetch_vpass_payment(headless: bool = False) -> dict[str, Any]:
    try:
        from jarvis_vpass_payment_fetch import fetch_olive_payment

        return fetch_olive_payment(headless=headless)
    except Exception as e:
        return {"ok": False, "error": str(e)}


def merge_scan(state: dict[str, Any], scanned: list[dict[str, Any]]) -> dict[str, Any]:
    cards = dict(state.get("cards") or {})
    # 新しい通知だけを採用（古いメールで上書きしない）
    best: dict[str, dict[str, Any]] = {}
    for hit in scanned:
        cid = hit["card_id"]
        nd = _ymd(hit.get("notice_date"))
        prev_hit = best.get(cid)
        if prev_hit is None:
            best[cid] = hit
            continue
        pd = _ymd(prev_hit.get("notice_date"))
        if nd and (pd is None or nd > pd):
            best[cid] = hit

    for cid, hit in best.items():
        prev = cards.get(cid) if isinstance(cards.get(cid), dict) else {}
        prev_notice = _ymd(prev.get("notice_date"))
        hit_notice = _ymd(hit.get("notice_date"))
        if prev_notice and hit_notice and hit_notice < prev_notice:
            continue  # state の方が新しい

        # 手動上書きを優先
        amount = prev.get("amount_jpy_manual")
        if amount is None:
            amount = hit.get("amount_jpy")
            if amount is None:
                amount = prev.get("amount_jpy")
        due = prev.get("due_date_manual") or hit.get("due_date") or prev.get("due_date")
        row = {
            **prev,
            "id": cid,
            "label": hit.get("label") or prev.get("label") or cid,
            "primary": bool(hit.get("primary") or prev.get("primary")),
            "amount_jpy": amount,
            "due_date": due,
            "notice_date": hit.get("notice_date") or prev.get("notice_date"),
            "notice_at": now_iso(),
            "source_message_id": hit.get("source_message_id"),
            "subject": hit.get("subject"),
            "amount_pending": amount is None,
            "source": "gmail_payment_notice",
        }
        # 手動 due が無いときだけ、新しい通知の推定 due で更新
        # ただし同じ（新しくない）通知を読み直しただけなら、state にある
        # より先の引落日（Vpass 取得分など）を古い日付で巻き戻さない。
        if not prev.get("due_date_manual"):
            hit_due = _ymd(hit.get("due_date"))
            prev_due = _ymd(prev.get("due_date"))
            notice_is_newer = bool(
                hit_notice and (prev_notice is None or hit_notice > prev_notice)
            )
            if prev_due and hit_due and prev_due > hit_due and not notice_is_newer:
                row["due_date"] = prev.get("due_date")
            else:
                row["due_date"] = hit.get("due_date") or due
        cards[cid] = row
    state["cards"] = cards
    return state


def apply_manual(
    state: dict[str, Any],
    card_id: str,
    amount: int | None,
    due: str | None,
) -> dict[str, Any]:
    cards = dict(state.get("cards") or {})
    row = dict(cards.get(card_id) or {})
    row["id"] = card_id
    if not row.get("label"):
        for cid, label, _pat, primary in CARD_PATTERNS:
            if cid == card_id:
                row["label"] = label
                row["primary"] = primary
                break
        else:
            row["label"] = card_id
            row["primary"] = card_id == "olive_infinite"
    if amount is not None:
        row["amount_jpy"] = amount
        row["amount_jpy_manual"] = amount
        row["amount_pending"] = False
    if due:
        row["due_date"] = due
        row["due_date_manual"] = due
    row["updated_at"] = now_iso()
    row["source"] = row.get("source") or "manual"
    cards[card_id] = row
    state["cards"] = cards
    return state


def summary_for_meta(state: dict[str, Any], smbc: int | None) -> dict[str, Any]:
    alerts = state.get("alerts") or []
    olive = (state.get("cards") or {}).get("olive_infinite") or {}
    top = alerts[0] if alerts else None
    return {
        "updated_at": state.get("updated_at"),
        "smbc_balance_jpy": smbc,
        "settled_due": state.get("settled_due"),
        "plan_ready_due": state.get("plan_ready_due"),
        "dashboard_ack_due": state.get("dashboard_ack_due"),
        "olive_infinite": {
            "amount_jpy": olive.get("amount_jpy"),
            "due_date": olive.get("due_date"),
            "amount_pending": olive.get("amount_pending"),
            "smbc_shortfall": olive.get("smbc_shortfall"),
            "notice_date": olive.get("notice_date"),
        },
        "alerts": alerts,
        "top_alert": top,
        "money_ops_href": (top or {}).get("href")
        or "/money-ops?card=olive_infinite",
    }


def print_block(state: dict[str, Any], smbc: int | None) -> None:
    print("📎 カード引落ウォッチ")
    old_note = state.get("smbc_balance_old")
    print(
        f"- {account_label()}: "
        + (f"{smbc:,}円" if smbc is not None else "—")
        + (f"（残高が{old_note}ので参考）" if old_note == "古い" else "")
        + (f"（残高は{old_note}・参考）" if old_note and old_note != "古い" else "")
    )
    cards = state.get("cards") or {}
    for cid in ("olive_infinite", "amazon_master", "smcc_pp", "paypay_card", "amex"):
        c = cards.get(cid)
        if not isinstance(c, dict):
            continue
        amt = c.get("amount_jpy")
        amt_s = f"{amt:,}円" if isinstance(amt, int) else "未確定"
        print(
            f"- {c.get('label') or cid}: {amt_s} / 引落 {c.get('due_date') or '—'} "
            f"/ 不足 {c.get('smbc_shortfall') if c.get('smbc_shortfall') is not None else '—'}"
        )
    alerts = state.get("alerts") or []
    if not alerts:
        print("- アラート: なし")
    else:
        for a in alerts:
            print(f"- [{a.get('level')}] {a.get('label')}: {a.get('reason')}")
            print(f"  → {a.get('href')}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="カード引落ウォッチ")
    ap.add_argument("--dry-run", action="store_true", help="state / sync_meta を書かずに結果だけ表示（読取はする）")
    ap.add_argument("--no-gmail", action="store_true", help="Gmail を読まず state だけ再計算")
    ap.add_argument("--set", dest="set_card", help="手動更新するカード id")
    ap.add_argument("--amount", type=int, help="手動の請求額（円）")
    ap.add_argument("--due", help="手動の引落日 YYYY-MM-DD")
    ap.add_argument(
        "--dismiss-due",
        help="当該引落日を settled としてアラート解除（YYYY-MM-DD）",
    )
    ap.add_argument(
        "--fetch-vpass",
        action="store_true",
        help="Vpass Web から Olive INF の支払額・引落日を取得（金額把握本線）",
    )
    ap.add_argument(
        "--fetch-vpass-if-pending",
        action="store_true",
        help="olive_infinite が amount_pending のときだけ Vpass 取得",
    )
    ap.add_argument("--headless", action="store_true", help="Vpass を画面なしで開く（実サイトでは未確認）")
    ap.add_argument("--newer-days", type=int, default=60, help="Gmail を何日前まで見るか（既定 60）")
    args = ap.parse_args(argv)

    state = load_state()
    if state.get("disabled"):
        print("📎 カード引落ウォッチ: disabled")
        return 0

    if args.dismiss_due:
        due = _due_str(args.dismiss_due)
        if not due:
            print("# --dismiss-due は YYYY-MM-DD", file=sys.stderr)
            return 2
        state["settled_due"] = due
        print(f"# settled_due={due}", file=sys.stderr)

    token_name = "—"
    skip_gmail = bool(args.no_gmail or args.set_card or args.dismiss_due)
    if not skip_gmail:
        try:
            svc, token_name = gmail_service()
            scanned = scan_gmail(svc, newer_days=args.newer_days)
            state = merge_scan(state, scanned)
            state["gmail_account"] = Path(token_name).stem.removeprefix("token_")
            state["gmail_token"] = token_name
            print(f"# gmail scanned={len(scanned)} token={token_name}", file=sys.stderr)
        except Exception as e:
            print(f"# gmail error: {e}", file=sys.stderr)
            state["last_gmail_error"] = str(e)

    if args.set_card:
        state = apply_manual(state, args.set_card, args.amount, args.due)

    olive = (state.get("cards") or {}).get("olive_infinite") or {}
    need_vpass = bool(args.fetch_vpass) or (
        args.fetch_vpass_if_pending
        and (
            olive.get("amount_pending")
            or olive.get("amount_jpy") is None
            or not olive.get("due_date")
        )
    )
    if need_vpass:
        print("# vpass fetch…", file=sys.stderr)
        fetched = fetch_vpass_payment(headless=args.headless)
        state = merge_vpass_fetch(state, fetched)
        if fetched.get("ok"):
            print(
                f"# vpass ok amount={fetched.get('amount_jpy')} due={fetched.get('due_date')}",
                file=sys.stderr,
            )
        else:
            print(f"# vpass fail: {fetched.get('error')}", file=sys.stderr)

    state = merge_lifecycle_from_remote(state)

    acct = account_id(state)
    smbc = fetch_smbc_balance(acct)
    state["smbc_balance_jpy"] = smbc
    state["smbc_balance_old"] = fetch_smbc_freshness(acct) if smbc is not None else None
    if acct:
        state["smbc_account_id"] = acct  # 設定が無い時、次回はこれを使う
    state["alerts"] = build_alerts(
        state.get("cards") or {},
        smbc,
        settled_due=state.get("settled_due"),
        plan_ready_due=state.get("plan_ready_due"),
    )
    state["thresholds"] = {
        "olive_warn_yen": env_int("CARD_DEBIT_OLIVE_WARN_YEN", 500_000),
        "other_warn_yen": env_int("CARD_DEBIT_OTHER_WARN_YEN", 300_000),
        "lead_days": env_int("CARD_DEBIT_LEAD_DAYS", 14),
        "default_due_day": env_int("CARD_DEBIT_DEFAULT_DUE_DAY", 26),
    }

    summary = summary_for_meta(state, smbc)
    print_block(state, smbc)
    if state.get("settled_due") or state.get("plan_ready_due"):
        print(
            f"- lifecycle: settled={state.get('settled_due') or '—'} "
            f"plan_ready={state.get('plan_ready_due') or '—'} "
            f"ack={state.get('dashboard_ack_due') or '—'}"
        )
    olive2 = (state.get("cards") or {}).get("olive_infinite") or {}
    if olive2.get("amount_pending") or olive2.get("amount_jpy") is None:
        print(
            "- 金額把握: 未確定 → Vpass Web（--fetch-vpass）か "
            "メール金額表示設定ON、または --set が必要"
        )

    if args.dry_run:
        print("# dry-run: state / sync_meta は書きません", file=sys.stderr)
        return 0

    save_state(state)
    push_sync_meta(summary, lifecycle_payload(state))
    print(f"# wrote {STATE_PATH}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
