#!/usr/bin/env python3
"""Zaim 連携の KPI（アイテム366）。監視の名簿と Zaim 連携設定ページの全口座を突き合わせる。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_zaim_link_kpi.py            # 要約を表示（書き込まない）
  python3 scripts/jarvis_zaim_link_kpi.py --json     # 全部を JSON で表示
  python3 scripts/jarvis_zaim_link_kpi.py --push     # Supabase へ写す（毎日 12:00 の CSV 取込みの後）

読む物（どれも Mac の非公開 state。公開リポに中身は書かない）:
  - .jarvis_state/zaim_bank_sync.json       … jarvis_zaim_bank_sync_check.py の最新の判定（監視の名簿）
  - .jarvis_state/zaim_online_accounts.json … 連携設定ページのスナップショット（週2回）
  - config/zaim_bank_sync_watch.yaml ＋ 非公開の online_match … 名簿と画面の口座の結び付け

KPI（2026-12-08 改め。オーナーの感覚「止まっている物がある」に合わせ、画面の全口座で見る）:
  分母 = 連携設定ページの全口座（＋名簿にあるが画面で個別に見えない口座）
         − 既知の連携不可 − オーナーが「解除」と決めた口座
  正常 = 動いている口座 ＋ オーナーが「手動で続ける」と決めた口座
  止まり・止まってからの日数、手動のみ・長期停止はオーナーが決めるまで分母に入れたまま「要判断」
  名簿（config/zaim_bank_sync_watch.yaml）に無い口座は自動で「名簿外」と数える
  オーナーの決めた区分は .jarvis_state/zaim_link_decisions.private.json（見本は同じ場所の *.example.json）

写す先:
  - sync_meta `kpi_zaim_link` … 口座ごとの詳細（ログイン後の画面だけで見る）
  - metrics (metric=kpi_zaim_link_ok_ratio, entity=zaim, recorded_at=その日) … 毎日の推移。同じ日は上書き
再連携・更新ボタンは押さない（読むだけ）。秘密の値は扱わない。

2026-12-31 アイテム825（アイテム822 の段1）— 「成功した口座と、何をして成功したか／残り」が見える形に:
  足す記録: Supabase zaim_link_daily（口座×日。口座の名前は入れない）。ボットの行動の記録は
            jarvis_zaim_link_log.py（.jarvis_state/zaim_link_actions.jsonl）。
  足す項目: 口座の行に key・method・how・consent・blocked_by・stopped_since・turn、
            kpi に hands_free_ratio・hands_free_n・observed_days・consent_due・consent_due_human・
            consent_unknown・mttr_days・self_fixable_stopped。metrics に kpi_zaim_hands_free_ratio。
  今の「正常な口座の割合」は定義も分母も目標も変えない。
  過去分（zaim_link_daily の90日）を読めない時、新しい物差しは「測れない」（0 や 100 にしない）。
  連携設定ページの写しが当日の物でない日は、その日の口座の行を unverified にする（正常とも止まりとも数えない）。
  同意の期限（consent_*）は同意の台帳（jarvis_zaim_consent_ledger.py・段3）から入れる。台帳が読めない時は None（0件と書かない）。
  python3 scripts/jarvis_zaim_link_kpi.py --snapshot-today   # 写しが今日の物なら終了コード 0（runner が使う）
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_zaim_link_log as linklog  # noqa: E402
import jarvis_zaim_online_accounts as zonline  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
# 画面に出す呼び名は環境変数 OWNER_NAME から（config/personal.example.env）。未設定なら「オーナー」
_OWNER = (os.environ.get("OWNER_NAME") or "").strip()
OWNER_LABEL = f"{_OWNER}さん" if _OWNER else "オーナー"
REPO = Path(__file__).resolve().parents[1]
STATE_DIR = REPO / ".jarvis_state"
BANK_SYNC_PATH = STATE_DIR / "zaim_bank_sync.json"
SYNC_KEY = "kpi_zaim_link"
METRIC = "kpi_zaim_link_ok_ratio"
METRIC_HANDS_FREE = "kpi_zaim_hands_free_ratio"
DAILY_TABLE = "zaim_link_daily"
# これより長く更新が無い名簿外の口座は「長期停止（解除の候補）」に分ける
LONG_DEAD_DAYS = 180

# 原因の型 → 直し方・オーナーの操作が要るか
CAUSES: dict[str, dict[str, Any]] = {
    "再認証": {
        "fix": "Zaim の連携設定でログインし直す（ログインの期限切れ）。OTP が出たら受け取って入れる",
        "owner": False,
        "owner_note": "保存済みのログイン情報で直る見込み。ボットが了承を得て jarvis_zaim_reconnect.py で試せる",
    },
    "パスワード変更": {
        "fix": "銀行・サービス側でパスワードが変わった可能性。新しいログイン情報を Zaim の連携設定に入れ直す",
        "owner": True,
        "owner_note": f"新しいパスワードは{OWNER_LABEL}しか分からない",
    },
    "銀行側の仕様": {
        "fix": "公式サイトにログインして、お知らせ・同意・ログインできるかを確かめてから Zaim で更新",
        "owner": True,
        "owner_note": "公式サイトでの確認・同意は本人の操作",
    },
    "OTP": {
        "fix": "追加認証（OTP）が必要。更新を押した後に届くコードを入れる",
        "owner": False,
        "owner_note": "ログインの OTP はボットが扱ってよい（銀行 IB・送金は扱わない）",
    },
    "一時エラー": {
        "fix": "Zaim か金融機関側の一時的な不具合。時間を空けた自動の再試行を待つ。3日続けば再連携",
        "owner": False,
        "owner_note": "",
    },
    "自動更新非対応": {
        "fix": "Zaim が自動更新に対応していない連携。アプリで手動更新するか、要らなければ解除",
        "owner": True,
        "owner_note": f"手動更新を続けるか解除するかは{OWNER_LABEL}の判断",
    },
    "長期停止": {
        "fix": "長く更新が無い。使っていない口座なら Zaim の連携を解除、使うなら再連携",
        "owner": True,
        "owner_note": f"解除するか残すかは{OWNER_LABEL}の判断",
    },
    "不明": {
        "fix": "Zaim の連携設定画面で表示を確かめる",
        "owner": False,
        "owner_note": "",
    },
    # 決めた区分 external（銀行側の停止・期限つき）の口座。こちらでは直せないので待つ
    "銀行側の停止": {
        "fix": "待つ。連携は解除しない（銀行側の停止が終われば更新できる）",
        "owner": False,
        "owner_note": "銀行側の対応待ち",
    },
}
# 誰の番か: ボット／松野さん（owner）／銀行／未定。owner が False の型のうち、ボットが試せる物だけ bot
BOT_TURN_CAUSES = ("再認証", "OTP", "一時エラー")

OTP_WORDS = ("ワンタイム", "認証コード", "OTP", "追加認証", "確認コード")


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def parse_iso(s: Any) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = datetime.strptime(str(s), "%Y-%m-%dT%H:%M:%S%z")
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=JST)


def cause_of(row: dict[str, Any], age_days: float | None) -> str:
    """Zaim の表示（注意文・グループ・フラグ）から原因の型を1つ決める。"""
    notice = str(row.get("notice") or "")
    if any(w in notice for w in OTP_WORDS):
        return "OTP"
    if "有効期限" in notice:
        return "再認証"
    if "ログイン情報に誤り" in notice or "パスワード" in notice:
        return "パスワード変更"
    if "お知らせの確認" in notice or "公式サイト" in notice:
        return "銀行側の仕様"
    if "しばらく時間" in notice or row.get("group") == "メンテナンス中":
        return "一時エラー"
    if row.get("auto_unsupported"):
        return "自動更新非対応"
    if age_days is not None and age_days >= LONG_DEAD_DAYS:
        return "長期停止"
    if zonline.is_reauth_notice(notice) or row.get("group") == "更新再開の操作待ち":
        return "再認証"
    return "不明"


def online_name(row: dict[str, Any]) -> str:
    acc = str(row.get("account") or "").strip()
    site = str(row.get("website") or "").strip()
    if acc and site and site not in acc:
        return f"{acc}（{site}）"
    return acc or site or "（名前なし）"


def watch_needles(acc: dict[str, Any]) -> list[str]:
    n = acc.get("online_match") or acc.get("match") or []
    return [n] if isinstance(n, str) else [x for x in n if x]

def covered_by(row: dict[str, Any], watch: list[dict[str, Any]]) -> str | None:
    """名簿のどの口座がこの画面の口座を覆っているか（id）。無ければ None。"""
    for acc in watch:
        if zonline.match_online_account(watch_needles(acc), [row]) is not None:
            return str(acc.get("id") or "")
    return None


# ---------- オーナーの決めた区分（非公開） ----------
# {"decisions": {"画面上の口座名の一部": "unlink" | "manual" | "watch" | "hidden" | "external"}}
#   unlink … Zaim から解除する／した → 分母から外す
#   manual … 手動で続ける → 要判断から外し、正常に数える
#   watch  … 名簿に入れる（監視を続ける）→ 状態は画面どおり。名簿外の印だけ消す
#   hidden … Zaim で非表示にしている（画面の写しから読めない間の手当て）→ 分母から外す
#   external … 銀行側の停止（2026-12-31）。分母にも正常にも触らない（止まりのまま）。「銀行側の停止」と別に数え、
#             自分たちで直せる止まりから外す。**期限つき**の書き方だけ読む（期限を過ぎたら自動で外れる）:
#             {"口座名の一部": {"kind": "external", "until": "2027-01-31", "note": "銀行側の API 停止"}}
#             期限の無い external は読まない（外し忘れて止まりを隠さないため）。文字列だけの書き方は他の区分で今までどおり。
DECISIONS_PATH = STATE_DIR / "zaim_link_decisions.private.json"
DECISION_KINDS = ("unlink", "manual", "watch", "hidden", "external")

# オーナー決定（2026-12-08）: Zaim で「非表示」にしている口座は KPI の分母から外し、件数だけ別に出す。
# 非表示は jarvis_zaim_online_accounts.py が口座設定ページ（/accounts）から読み、写しの行に hidden を付ける
# （snap["hidden_check"].status == "ok"）。読めなかった時は「非表示は読めない」と出す（非表示0件とは扱わない）。
# その間の予備は、非公開の区分ファイルに hidden と書くこと。
HIDDEN_UNREADABLE_REASON = "口座設定ページの写しがまだ無い（次の連携設定ページの取得で読む）"


def _decision_kind(value: Any, today: date) -> tuple[str | None, str | None]:
    """区分の値 → (区分, 読めなかった理由)。external は until が要り、過ぎていれば外れる（None・理由なし）。"""
    if isinstance(value, dict):
        kind, until = str(value.get("kind") or ""), value.get("until")
    else:
        kind, until = str(value), None
    if kind not in DECISION_KINDS:
        return None, None
    if kind != "external":
        return kind, None
    try:
        end = date.fromisoformat(str(until))
    except (TypeError, ValueError):
        return None, "external は until（YYYY-MM-DD）が要る"
    return (kind, None) if today <= end else (None, None)


def load_decisions(path: Path = DECISIONS_PATH, *, today: date | None = None) -> tuple[dict[str, str], str | None]:
    """読めない時は ({}, 理由)。理由があれば画面に「決めた区分を読めなかった」と出す（基準なしと扱わない）。"""
    if not path.is_file():
        return {}, None
    day = today or datetime.now(JST).date()
    try:
        raw = dict(json.loads(path.read_text(encoding="utf-8")).get("decisions") or {})
    except (OSError, ValueError, TypeError, AttributeError) as e:
        return {}, f"{path.name} を読めない: {type(e).__name__}"
    out: dict[str, str] = {}
    problems: list[str] = []
    for k, v in raw.items():
        if not str(k).strip():
            continue
        kind, why = _decision_kind(v, day)
        if kind:
            out[str(k)] = kind
        elif why:
            problems.append(why)
    return out, ("、".join(sorted(set(problems))) if problems else None)


def decision_for(row: dict[str, Any], decisions: dict[str, str]) -> str | None:
    for key, kind in decisions.items():
        if zonline.match_online_account([key], [row]) is not None:
            return kind
    return None


def stale_days_of(row: dict[str, Any], cfg: dict[str, Any]) -> int:
    base = int(cfg.get("default_stale_days") or 12)
    return max(base, 35) if row.get("periodic_only") or row.get("group") == "30日以上" else base


def classify_screen(row: dict[str, Any], age: float | None, cfg: dict[str, Any]) -> str:
    """名簿外の画面の口座の状態: ok / stopped / manual_only / long_dead。"""
    if age is not None and age >= LONG_DEAD_DAYS:
        return "long_dead"
    if zonline.has_zaim_error(row) and not row.get("auto_unsupported"):
        return "stopped"
    if row.get("auto_unsupported"):
        return "manual_only"
    if age is None or age >= stale_days_of(row, cfg):
        return "stopped"
    return "ok"


STATUS_LABEL = {
    "ok": "正常",
    "manual_kept": "手動で続ける",
    "stopped": "止まり",
    "manual_only": "手動のみ（要判断）",
    "long_dead": "長期停止（要判断）",
    "excluded": "分母外",
}
_RANK = {"stopped": 0, "long_dead": 1, "manual_only": 2, "ok": 3, "manual_kept": 3, "excluded": 9}


METHODS = ("api", "idpw", "apikey", "none", "unknown")
# 止まり系の状態（人の手なしの数え方で「止まりの日」に入れる）
STOPPED_LIKE = ("stopped", "manual_only", "long_dead")
RECOVERED = ("ok", "manual_kept")
WINDOW_DAYS = 30        # 人の手なしの窓
MTTR_DAYS = 90          # 止まり→直りの中央値の窓
UNVERIFIED_LIMIT = 6    # 30日のうち写しの無い日がこれ以上なら「判定できない」
TURN_LABEL = {"bot": "ボット", "owner": "松野さん", "bank": "銀行", "undecided": "未定"}


def method_of(acc: dict[str, Any] | None, srow: dict[str, Any] | None) -> str:
    """連携の方式。名簿の link_method（api／idpw／apikey／none）を優先。無ければ、画面が自動取得非対応なら none、それ以外は unknown。"""
    m = str((acc or {}).get("link_method") or "").strip().lower()
    if m in METHODS:
        return m
    if srow and srow.get("auto_unsupported"):
        return "none"
    return "unknown"


def unique_keys(rows: list[dict[str, Any]]) -> None:
    """日々の表の主キー（day＋key）が重ならないよう、同じ key の2つ目以降は名前のハッシュ（それも重なれば ~2）にする。"""
    seen: set[str] = set()
    for r in rows:
        k = str(r.get("key") or linklog.name_hash(str(r.get("name") or "")))
        if k in seen:
            k = linklog.name_hash(str(r.get("name") or ""))
        n = 2
        base = k
        while k in seen:
            k = f"{base}~{n}"
            n += 1
        seen.add(k)
        r["key"] = k


def build(bank: dict[str, Any], snap: dict[str, Any], cfg: dict[str, Any], now: datetime,
          decisions: dict[str, str] | None = None, decisions_error: str | None = None,
          *, actions: list[dict[str, Any]] | None = None, history: list[dict[str, Any]] | None = None,
          consent: dict[str, Any] | None = None) -> dict[str, Any]:
    """分母＝画面の全口座（＋名簿にあるが画面で個別に見えない口座）−既知の連携不可−オーナーが解除と決めた口座。

    actions … ボットの行動の記録（jarvis_zaim_link_log.load。None＝読めない）
    history … zaim_link_daily の過去90日の行（None＝読めない。[]＝まだ無い）
    この2つは「新しい物差し」にだけ使う。今の正常な口座の割合・分母・原因の型は、これらに関わらず同じ。
    """
    decisions = decisions or {}
    status_of: dict[str, dict[str, Any]] = {}
    for key, st in (("ok", "ok"), ("stale", "stopped"), ("missing", "stopped")):
        for r in bank.get(key) or []:
            status_of[str(r.get("id") or "")] = {**r, "_status": st}
    all_cfg = list(cfg.get("accounts") or [])
    unlinkable_ids = {str(a.get("id") or "") for a in all_cfg if a.get("unlinkable")}
    watch = [a for a in all_cfg if not a.get("unlinkable")]
    unlink_watch = [a for a in all_cfg if a.get("unlinkable")]

    by_id = {str(a.get("id") or ""): a for a in all_cfg if a.get("id")}
    snap_accounts = list(snap.get("accounts") or [])
    fetched = parse_iso(snap.get("fetched_at")) or now
    rows: list[dict[str, Any]] = []
    matched_ids: set[str] = set()

    for srow in snap_accounts:
        updated = parse_iso(srow.get("last_updated"))
        age = round((fetched - updated).total_seconds() / 86400, 1) if updated else None
        wid = covered_by(srow, watch)
        uid = None if wid else covered_by(srow, unlink_watch)
        decision = decision_for(srow, decisions)
        item: dict[str, Any] = {"name": online_name(srow), "group": srow.get("group"), "last_updated": srow.get("last_updated"),
                                "age_days": age, "notice": srow.get("notice"), "on_list": bool(wid), "decision": decision,
                                "key": linklog.account_key(srow, cfg),
                                "method": method_of(by_id.get(wid or ""), srow)}
        if srow.get("hidden_partial"):
            item["hidden_partial"] = True  # 先頭の口座は非表示だが、まとまりの他は表示中かもしれない → 分母に残す
        if srow.get("hidden") is True or decision == "hidden":
            item["status"] = "excluded"
            item["excluded_why"] = "非表示"
            item["hidden"] = True
        elif uid or decision == "unlink":
            item["status"] = "excluded"
            item["excluded_why"] = "既知の連携不可" if uid else "解除と決めた"
        elif wid:
            matched_ids.add(wid)
            b = status_of.get(wid) or {}
            item["status"] = b.get("_status") or classify_screen(srow, age, cfg)
            if item["status"] == "stopped" and b.get("zaim_update_age_days") is not None:
                item["age_days"] = b.get("zaim_update_age_days")
        else:
            item["status"] = classify_screen(srow, age, cfg)
            if decision == "manual" and item["status"] in ("manual_only", "long_dead"):
                item["status"] = "manual_kept"
            if decision == "watch":
                item["on_list"] = True
        if item["status"] in ("stopped", "manual_only", "long_dead"):
            cause = "長期停止" if item["status"] == "long_dead" else cause_of(srow, age)
            item.update({"cause": cause, "fix": CAUSES[cause]["fix"], "owner": bool(CAUSES[cause]["owner"]),
                         "owner_note": CAUSES[cause]["owner_note"]})
        rows.append(item)

    # 名簿にあるが画面で個別に見えない口座（束ね表示の中など）も分母に入れる
    for acc in watch:
        aid = str(acc.get("id") or "")
        if aid in matched_ids or aid in unlinkable_ids:
            continue
        b = status_of.get(aid)
        if not b:
            continue
        st = b["_status"]
        days = b.get("zaim_update_age_days") if b.get("zaim_update_age_days") is not None else b.get("lag_days")
        item = {"name": str(acc.get("label") or aid), "group": None, "last_updated": None, "age_days": days,
                "notice": b.get("zaim_notice"), "on_list": True, "decision": None, "status": st,
                "not_on_screen": True, "key": aid or linklog.name_hash(str(acc.get("label") or "")),
                "method": method_of(acc, None)}
        if st == "stopped":
            cause = cause_of({"notice": b.get("zaim_notice"), "group": b.get("zaim_group")}, days)
            item.update({"cause": cause, "fix": CAUSES[cause]["fix"], "owner": bool(CAUSES[cause]["owner"]),
                         "owner_note": CAUSES[cause]["owner_note"]})
        rows.append(item)

    rows.sort(key=lambda x: (_RANK.get(x["status"], 9), -(x.get("age_days") or 0)))
    unique_keys(rows)
    for r in rows:  # 銀行側の停止（決めた区分 external）は、止まりのまま「銀行側の停止」と別に数える
        if r["status"] == "stopped" and r.get("decision") == "external":
            r["blocked_by"] = "bank"
            r.update({"cause": "銀行側の停止", "fix": CAUSES["銀行側の停止"]["fix"], "owner": False,
                      "owner_note": CAUSES["銀行側の停止"]["owner_note"]})
        else:
            r["blocked_by"] = None
    hidden_n = sum(1 for r in rows if r.get("hidden"))
    hcheck = snap.get("hidden_check") or {}
    hidden_readable = hcheck.get("status") == "ok" or (not hcheck and any("hidden" in a for a in snap_accounts))
    hidden_reason = None if hidden_readable else (hcheck.get("reason") or HIDDEN_UNREADABLE_REASON)
    c = {k: sum(1 for r in rows if r["status"] == k) for k in STATUS_LABEL}
    denom = len(rows) - c["excluded"]
    healthy = c["ok"] + c["manual_kept"]
    stopped = [r for r in rows if r["status"] == "stopped"]
    max_days = max((r["age_days"] for r in stopped if isinstance(r.get("age_days"), (int, float))), default=None)
    off_list = [r for r in rows if not r["on_list"] and r["status"] != "excluded"]
    owner_actions = [
        {"name": r["name"], "cause": r["cause"], "fix": r["fix"], "note": r.get("owner_note") or "",
         "where": "名簿" if r["on_list"] else "名簿外"}
        for r in rows if r.get("owner") and r["status"] in ("stopped", "manual_only", "long_dead")
    ]
    rep = {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "bank_sync_at": bank.get("updated_at"),
        "snapshot_at": snap.get("fetched_at"),
        "snapshot_status": snap.get("status") or ("ok" if snap_accounts else "none"),
        "decisions_n": len(decisions),
        "decisions_error": decisions_error,
        "hidden_reason": hidden_reason,
        "kpi": {
            "ok_ratio": round(100.0 * healthy / denom, 1) if denom else None,
            "ok": healthy,
            "linkable": denom,
            "stopped": c["stopped"],
            "manual_only": c["manual_only"],
            "long_dead": c["long_dead"],
            "needs_decision": c["manual_only"] + c["long_dead"],
            "manual_kept": c["manual_kept"],
            "excluded": c["excluded"],
            "hidden": hidden_n,
            "hidden_status": "ok" if hidden_readable else "unreadable",
            "max_stopped_days": max_days,
            "screen_total": len(snap_accounts),
            "watch_total": len(watch),
            "off_list": len(off_list),
            "off_list_stopped": sum(1 for r in off_list if r["status"] == "stopped"),
            "owner_actions": len(owner_actions),
            # 名簿の口座だけで見た従来の割合（参考）
            "watch_ok": sum(1 for r in rows if r["on_list"] and r["status"] == "ok"),
            "watch_linkable": sum(1 for r in rows if r["on_list"] and r["status"] != "excluded"),
        },
        "top_stopped": [{"name": r["name"], "days": r.get("age_days"), "cause": r.get("cause"), "on_list": r["on_list"]}
                        for r in stopped[:5]],
        "accounts": rows,
        "owner_actions": owner_actions,
        "unlinkable": [{"label": u.get("label") or u.get("note")} for u in bank.get("unlinkable") or []],
        "status_label": STATUS_LABEL,
    }
    enrich(rep, cfg, snap, now, actions, history, consent)
    return rep


# ---------- 新しい物差し（アイテム825・段1）: 日々の行・人の手なし・止まり→直り ----------

def _day(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def _iso(v: Any) -> str | None:
    t = parse_iso(v)
    return t.isoformat() if t else None


def snapshot_is_today(snap: dict[str, Any], now: datetime) -> bool:
    """連携設定ページの写しが、今日（JST）に取れた正常な物か。"""
    if (snap or {}).get("status") != "ok":
        return False
    t = parse_iso(snap.get("fetched_at"))
    return bool(t) and t.astimezone(JST).date() == now.astimezone(JST).date()


def _as_list(v: Any) -> list[Any]:
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return []
    return v if isinstance(v, list) else []


def _norm_history(history: list[dict[str, Any]] | None, today: date) -> dict[str, list[dict[str, Any]]]:
    """過去の行 → key ごとの、日付の古い順の一覧（今日の分は入れない。毎回計算し直すため）。"""
    out: dict[str, list[dict[str, Any]]] = {}
    for h in history or []:
        if not isinstance(h, dict):
            continue
        d, k = _day(h.get("day")), str(h.get("account_key") or "")
        if d is None or not k or d >= today:
            continue
        out.setdefault(k, []).append({**h, "_day": d, "status": str(h.get("status") or ""),
                                       "human_actions": _as_list(h.get("human_actions"))})
    for lst in out.values():
        lst.sort(key=lambda x: x["_day"])
    return out


def _fixed(prev: dict[str, Any] | None, status: str, acts: list[dict[str, Any]] | None, today: date
           ) -> tuple[str | None, str | None]:
    """止まり→正常に戻った日だけ、誰が直したか（fixed_by, fixed_basis）。推定には inferred を付ける（理由を作らない）。"""
    if not prev or prev.get("status") != "stopped" or status not in RECOVERED:
        return None, None
    if acts is None:  # 行動の記録を読めない: 決めつけない
        return "unknown", "inferred"
    recent = {today, today - timedelta(days=1)}
    if any(linklog.is_success(e) and _day(e.get("at")) in recent for e in acts):
        return "bot", "observed"
    cause = str(prev.get("cause") or "")
    if prev.get("blocked_by") == "bank" or cause not in CAUSES:
        return "unknown", "inferred"
    return ("human" if CAUSES[cause]["owner"] else "zaim_auto"), "inferred"


def _how(today_row: dict[str, Any], past: list[dict[str, Any]], acts: list[dict[str, Any]] | None,
         today: date, *, history_ok: bool = True) -> dict[str, Any]:
    """「何をして成功か」: 直近30日の行動から1つ。人の行動 → ボットの成功 → Zaim の自動更新。"""
    since = today - timedelta(days=WINDOW_DAYS - 1)
    win = [r for r in past + [today_row] if (r.get("_day") or today) >= since]
    humans = [r for r in win if r.get("fixed_by") == "human" or r.get("human_actions")]
    if humans:
        last = humans[-1]
        fixes = [r for r in humans if r.get("fixed_by") == "human"]
        return {"by": "human", "action": "fix", "at": (last.get("_day") or today).isoformat(), "n30": len(humans),
                "basis": (fixes[-1].get("fixed_basis") if fixes else None) or "inferred"}
    unknown = {"by": "unknown", "action": None, "at": None, "n30": 0, "basis": None}
    if acts is None:
        return unknown
    wins = [e for e in acts if linklog.is_success(e) and (_day(e.get("at")) or today) >= since]
    if wins:
        wins.sort(key=lambda e: str(e.get("at")))
        last = wins[-1]
        n = sum(1 for e in wins if e.get("action") == last.get("action"))
        return {"by": "bot", "action": last.get("action"), "at": last.get("at"), "n30": n, "basis": "observed"}
    if not history_ok:  # 過去の行を読めない: 人が直した日があったか分からないので「Zaim の自動更新」と決めつけない
        return unknown
    return {"by": "zaim_auto", "action": None, "at": None, "n30": 0, "basis": "inferred"}


def stop_episodes(days: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """1口座の日付順の行 → (終わった止まり, 続いている止まり)。写しの無い日・分母外の日は飛ばす。

    止まりは status=stopped から始まり、次に正常な日が来たら終わる（日数＝その2日の差）。
    手動のみ・長期停止に移ったら、直ったとは数えず打ち切る。
    """
    done: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for r in days:
        st = r.get("status")
        if st in ("unverified", "excluded", "", None):
            continue
        if st == "stopped":
            if cur is None:
                cur = {"start": r["_day"], "bank": False}
            cur["bank"] = cur["bank"] or r.get("blocked_by") == "bank"
        elif st in RECOVERED:
            if cur is not None:
                done.append({**cur, "end": r["_day"], "days": (r["_day"] - cur["start"]).days})
                cur = None
        else:
            cur = None
    return done, cur


def consent_view(consent: dict[str, Any] | None, key: str, now: datetime) -> dict[str, Any] | None:
    """口座の行の consent。台帳（load_ledger の結果）が無い・その口座の期限が分からない時は None。"""
    if not consent:
        return None
    e = (consent.get("accounts") or {}).get(key)
    if not isinstance(e, dict):
        return None
    import jarvis_zaim_consent_ledger as cl

    return cl.view(e, now)


def consent_counts(consent: dict[str, Any] | None, cfg: dict[str, Any], now: datetime,
                   api_rows: list[dict[str, Any]], has_method_cfg: bool) -> dict[str, Any]:
    if consent is None:
        return {"consent_due": None, "consent_due_human": None,
                "consent_unknown": (sum(1 for r in api_rows if not r.get("consent")) if has_method_cfg else None)}
    import jarvis_zaim_consent_ledger as cl

    n = cl.kpi_numbers(consent, cfg, now)
    return {"consent_due": n["consent_due"], "consent_due_human": n["consent_due_human"],
            "consent_unknown": n["consent_unknown"]}


def load_consent() -> dict[str, Any] | None:
    """同意の台帳を読む。読めない時は None（作り直さない・0件と書かない）。"""
    import jarvis_zaim_consent_ledger as cl

    try:
        led = cl.load_ledger()
    except cl.LedgerError:
        return None
    return led if led.get("accounts") else None  # まだ何も入っていない台帳は「測っていない」


def enrich(rep: dict[str, Any], cfg: dict[str, Any], snap: dict[str, Any], now: datetime,
           acts: list[dict[str, Any]] | None, history: list[dict[str, Any]] | None,
           consent: dict[str, Any] | None = None) -> None:
    """口座の行と kpi に新しい項目を足し、日々の行（rep["daily"]）を作る。今の KPI の数は動かさない。"""
    today = now.astimezone(JST).date()
    rows = rep["accounts"]
    snap_today = snapshot_is_today(snap, now)
    past = _norm_history(history, today)
    by_key: dict[str, list[dict[str, Any]]] = {}
    for e in acts or []:
        by_key.setdefault(str(e.get("key") or ""), []).append(e)
    base = parse_iso(snap.get("fetched_at")) or now
    daily: list[dict[str, Any]] = []
    today_rows: dict[str, dict[str, Any]] = {}
    for r in rows:
        key, status = r["key"], r["status"] if snap_today else "unverified"
        key_acts = None if acts is None else by_key.get(key, [])
        prev = next((h for h in reversed(past.get(key, [])) if h["status"] not in ("unverified", "")), None)
        fixed_by, fixed_basis = _fixed(prev, status, key_acts, today)
        human = [{"action": "fix", "basis": fixed_basis, "at": now.isoformat()}] if fixed_by == "human" else []
        bot = [{"action": e.get("action"), "result": e.get("result"), "trigger": e.get("trigger"),
                "run_id": e.get("run_id") or "", "at": e.get("at")}
               for e in (key_acts or []) if _day(e.get("at")) == today]
        stopped_like = status in STOPPED_LIKE
        d = {"day": today.isoformat(), "account_key": key, "status": status,
             "cause": r.get("cause") if stopped_like else None,
             "blocked_by": r.get("blocked_by") if status == "stopped" else None,
             "method": r.get("method") or "unknown", "last_updated": _iso(r.get("last_updated")),
             "snapshot_at": _iso(snap.get("fetched_at")) if snap_today else None,
             "bot_actions": bot, "human_actions": human, "fixed_by": fixed_by, "fixed_basis": fixed_basis}
        daily.append(d)
        today_rows[key] = {**d, "_day": today}
        # 画面用の項目
        r["consent"] = consent_view(consent, key, now)  # 台帳が読めない・期限が分からない時は None（測っていない）
        r["stopped_since"] = None
        if r["status"] in STOPPED_LIKE and r.get("age_days") is not None:
            r["stopped_since"] = (base - timedelta(days=float(r["age_days"]))).astimezone(JST).date().isoformat()
        r["how"] = None
        if r["status"] == "manual_kept":
            r["how"] = {"by": "manual", "action": None, "at": None, "n30": 0, "basis": "observed"}
        elif r["status"] == "ok":
            r["how"] = _how(today_rows[key], past.get(key, []), key_acts, today, history_ok=history is not None)
        r["turn"] = None
        if r["status"] in STOPPED_LIKE:
            cause = str(r.get("cause") or "")
            r["turn"] = ("bank" if r.get("blocked_by") == "bank" else "owner" if r.get("owner")
                         else "bot" if cause in BOT_TURN_CAUSES else "undecided")

    # 人の手なし（今の分母のうち、今日 ok で、直近30日に止まりの日も人の行動も無い）
    since = today - timedelta(days=WINDOW_DAYS - 1)
    linkable = [r for r in rows if r["status"] != "excluded"]
    n_free = n_unknown = 0
    for r in linkable:
        key = r["key"]
        win = [h for h in past.get(key, []) if h["_day"] >= since] + [today_rows[key]]
        r["hands_free"] = None
        if history is None:
            continue
        if sum(1 for h in win if h["status"] == "unverified") >= UNVERIFIED_LIMIT:
            r["hands_free"], n_unknown = "unknown", n_unknown + 1
            continue
        stopped_days = any(h["status"] in STOPPED_LIKE and h.get("blocked_by") != "bank" for h in win)
        human_acts = any(h.get("fixed_by") == "human" or h.get("human_actions") for h in win)
        free = today_rows[key]["status"] == "ok" and not stopped_days and not human_acts
        r["hands_free"] = "yes" if free else "no"
        n_free += 1 if free else 0
    verified_days = {h["_day"] for lst in past.values() for h in lst if h["_day"] >= since and h["status"] not in ("unverified", "")}
    if snap_today:
        verified_days.add(today)
    observed = len(verified_days)

    # 止まってから直るまで（直近90日に終わった止まり。銀行側の停止は別）
    mttr_since = today - timedelta(days=MTTR_DAYS)
    durations: list[int] = []
    bank_done = 0
    for key in {r["key"] for r in rows}:
        seq = past.get(key, []) + [today_rows[key]]
        done, _cur = stop_episodes(seq)
        for ep in done:
            if ep["end"] < mttr_since:
                continue
            if ep["bank"]:
                bank_done += 1
            else:
                durations.append(ep["days"])
    mttr = None
    if history is not None and durations:
        mttr = float(statistics.median(durations))

    stopped_rows = [r for r in rows if r["status"] == "stopped"]
    api_rows = [r for r in linkable if r.get("method") == "api"]
    has_method_cfg = any(isinstance(a, dict) and a.get("link_method") for a in (cfg.get("accounts") or []))
    k = rep["kpi"]
    k.update({
        "hands_free_n": n_free if history is not None else None,
        "hands_free_ratio": round(100.0 * n_free / len(linkable), 1) if history is not None and linkable else None,
        "hands_free_unknown": n_unknown if history is not None else None,
        "hands_free_measuring": observed < WINDOW_DAYS,
        "observed_days": observed,
        # 同意の期限は同意の台帳から。台帳が読めない時は測っていない（0件と書かない）
        **consent_counts(consent, cfg, now, api_rows, has_method_cfg),
        "mttr_days": mttr,
        "mttr_n": len(durations) if history is not None else None,
        "bank_stopped": sum(1 for r in stopped_rows if r.get("blocked_by") == "bank"),
        "self_fixable_stopped": sum(1 for r in stopped_rows if r.get("blocked_by") != "bank"),
        "history_status": "unreadable" if history is None else ("ok" if past else "none"),
        "actions_status": "unreadable" if acts is None else "ok",
        "snapshot_today": snap_today,
    })
    rep["daily"] = daily


def off_list_summary(rep: dict[str, Any]) -> dict[str, int]:
    """jarvis_zaim_bank_sync_check が判定に添える「名簿外」の件数（口座名は入れない）。"""
    k = rep["kpi"]
    return {"off_list": k["off_list"], "off_list_stopped": k["off_list_stopped"],
            "needs_decision": k["needs_decision"], "screen_total": k["screen_total"]}


METRIC_KEYS = ("ok", "linkable", "stopped", "manual_only", "long_dead", "needs_decision", "manual_kept",
               "excluded", "hidden", "hidden_status", "max_stopped_days", "off_list", "off_list_stopped", "owner_actions")


def metric_row(rep: dict[str, Any]) -> dict[str, Any] | None:
    k = rep["kpi"]
    if k.get("ok_ratio") is None:
        return None
    payload: dict[str, Any] = {key: k[key] for key in METRIC_KEYS}  # 件数だけ（口座名は sync_meta 側にだけ置く）
    payload["observed_at"] = rep["generated_at"]
    payload["snapshot_at"] = rep.get("snapshot_at")  # 写しが古いまま判定した日を、画面の推移から外すため
    payload["basis"] = "screen_all_v2"
    return {"metric": METRIC, "entity": "zaim", "value": float(k["ok_ratio"]), "unit": "pct",
            "recorded_at": rep["generated_at"][:10], "payload": payload}


HANDS_FREE_KEYS = ("hands_free_n", "hands_free_unknown", "observed_days", "mttr_days", "mttr_n", "bank_stopped",
                   "self_fixable_stopped", "linkable")


def hands_free_metric_row(rep: dict[str, Any]) -> dict[str, Any] | None:
    """人の手なしで回った割合。記録が30日に満たない間・過去分を読めない間は出さない（途中の値を推移に混ぜない）。"""
    k = rep["kpi"]
    if k.get("hands_free_ratio") is None or k.get("hands_free_measuring"):
        return None
    payload = {key: k.get(key) for key in HANDS_FREE_KEYS}
    payload["observed_at"] = rep["generated_at"]
    payload["basis"] = "hands_free_v1"
    return {"metric": METRIC_HANDS_FREE, "entity": "zaim", "value": float(k["hands_free_ratio"]), "unit": "pct",
            "recorded_at": rep["generated_at"][:10], "payload": payload}


def _client():
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("# supabase skip: JARVIS_SUPABASE_* 未設定", file=sys.stderr)
        return None
    from supabase import create_client

    return create_client(url, key)


def load_history(today: date, sb=None, days: int = MTTR_DAYS) -> list[dict[str, Any]] | None:
    """zaim_link_daily の過去 days 日分を読む（読むだけ）。読めない・表がまだ無い時は None（0件とは別）。"""
    try:
        sb = sb or _client()
        if sb is None:
            return None
        since = (today - timedelta(days=days)).isoformat()
        out: list[dict[str, Any]] = []
        start = 0
        while True:  # 1回に取れる件数に上限があるので、ページに分けて読む
            res = (sb.table(DAILY_TABLE)
                   .select("day,account_key,status,cause,blocked_by,human_actions,fixed_by,fixed_basis")
                   .gte("day", since).order("day").order("account_key").range(start, start + 999).execute())
            rows = list(res.data or [])
            out += rows
            if len(rows) < 1000:
                return out
            start += 1000
    except Exception as e:  # 本線は止めない
        print(f"# history unreadable: {type(e).__name__}"[:120], file=sys.stderr)
        return None


def push(rep: dict[str, Any]) -> bool:
    daily = rep.get("daily") or []
    body = {k: v for k, v in rep.items() if k != "daily"}  # 日々の行は別の表へ（sync_meta には入れない）
    try:
        sb = _client()
        if sb is None:
            return False
        sb.table("sync_meta").upsert(
            {"key": SYNC_KEY, "value": json.dumps(body, ensure_ascii=False), "updated_at": rep["generated_at"]},
            on_conflict="key",
        ).execute()
        for row in (metric_row(rep), hands_free_metric_row(rep)):
            if row:
                sb.table("metrics").upsert(row, on_conflict="metric,entity,recorded_at").execute()
    except Exception as e:  # 本線（CSV 取込み）は止めない
        print(f"# supabase skip: {type(e).__name__}: {e}"[:200], file=sys.stderr)
        return False
    # 日々の行は別に書く。過去分を読めなかった日は、誰が直したかを決められないので書かない
    if daily and rep["kpi"].get("history_status") != "unreadable":
        try:
            sb.table(DAILY_TABLE).upsert(daily, on_conflict="day,account_key").execute()
        except Exception as e:
            print(f"# daily skip: {type(e).__name__}: {e}"[:200], file=sys.stderr)
    elif daily:
        print("# daily skip: 過去分を読めない（zaim_link_daily が無い／読めない）", file=sys.stderr)
    return True


def load_inputs() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    import jarvis_zaim_bank_sync_check as bsc

    cfg = bsc.load_cfg()
    bank = json.loads(BANK_SYNC_PATH.read_text(encoding="utf-8")) if BANK_SYNC_PATH.is_file() else {}
    snap = zonline.ensure_visibility(zonline.load_snapshot())
    return bank, snap, cfg


def render(rep: dict[str, Any]) -> str:
    k = rep["kpi"]
    return "\n".join([
        f"Zaim 連携 KPI（{rep['generated_at']}）",
        f"- 正常 {k['ok']}/{k['linkable']}（{k['ok_ratio']}%）・止まり {k['stopped']}・手動のみ {k['manual_only']}"
        f"・長期停止 {k['long_dead']}（要判断 {k['needs_decision']}）・分母外 {k['excluded']}"
        + (f"（うち非表示 {k['hidden']}）" if k["hidden_status"] == "ok" or k["hidden"] else "")
        + ("・非表示は読めない" if k["hidden_status"] != "ok" else ""),
        f"- 画面の口座 {k['screen_total']}・名簿外 {k['off_list']}（止まり {k['off_list_stopped']}）",
        f"- {OWNER_LABEL}の操作が要る物 {k['owner_actions']}件"
        + (f"・決めた区分を読めない: {rep['decisions_error']}" if rep.get("decisions_error") else ""),
        _render_new(k),
    ])


def _render_new(k: dict[str, Any]) -> str:
    """新しい物差しの1行。過去分を読めない時は「測れない」（0 や 100 とは書かない）。"""
    if k.get("history_status") == "unreadable":
        return f"- 人の手なし・止まり→直り: 測れない（過去分を読めない）・自分たちで直せる止まり {k['self_fixable_stopped']}"
    free = "—" if k.get("hands_free_ratio") is None else f"{k['hands_free_n']}/{k['linkable']}（{k['hands_free_ratio']}%）"
    meas = f"・計測中（{k['observed_days']}日分）" if k.get("hands_free_measuring") else ""
    mttr = "—" if k.get("mttr_days") is None else f"{k['mttr_days']:g}日"
    return (f"- 人の手なし {free}{meas}・止まり→直り {mttr}・自分たちで直せる止まり {k['self_fixable_stopped']}"
            f"（銀行側 {k['bank_stopped']}）")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--history", action="store_true", help="--push なしでも過去90日（zaim_link_daily）を読んで物差しを出す（読むだけ）")
    ap.add_argument("--snapshot-today", action="store_true",
                    help="連携設定ページの写しが今日の物なら終了コード 0、そうでなければ 1（runner が取り直す要否に使う）")
    args = ap.parse_args(argv)
    now = datetime.now(JST)
    if args.snapshot_today:
        return 0 if snapshot_is_today(zonline.load_snapshot(), now) else 1
    bank, snap, cfg = load_inputs()
    if not bank:
        print("# zaim_bank_sync.json が無い。先に jarvis_zaim_bank_sync_check.py を実行", file=sys.stderr)
        return 1
    decisions, derr = load_decisions(today=now.date())
    history = load_history(now.date()) if (args.push or args.history) else None
    rep = build(bank, snap, cfg, now, decisions, derr, actions=linklog.load(days=WINDOW_DAYS, now=now), history=history,
                consent=load_consent())
    print(json.dumps(rep, ensure_ascii=False, indent=1) if args.json else render(rep))
    if args.push:
        ok = push(rep)
        print(f"# push: {'ok' if ok else '失敗'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
