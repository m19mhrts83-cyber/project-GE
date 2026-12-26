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
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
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
}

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
# {"decisions": {"画面上の口座名の一部": "unlink" | "manual" | "watch"}}
#   unlink … Zaim から解除する／した → 分母から外す
#   manual … 手動で続ける → 要判断から外し、正常に数える
#   watch  … 名簿に入れる（監視を続ける）→ 状態は画面どおり。名簿外の印だけ消す
#   hidden … Zaim で非表示にしている（画面の写しから読めない間の手当て）→ 分母から外す
DECISIONS_PATH = STATE_DIR / "zaim_link_decisions.private.json"
DECISION_KINDS = ("unlink", "manual", "watch", "hidden")

# オーナー決定（2026-12-08）: Zaim で「非表示」にしている口座は KPI の分母から外し、件数だけ別に出す。
# 非表示は jarvis_zaim_online_accounts.py が口座設定ページ（/accounts）から読み、写しの行に hidden を付ける
# （snap["hidden_check"].status == "ok"）。読めなかった時は「非表示は読めない」と出す（非表示0件とは扱わない）。
# その間の予備は、非公開の区分ファイルに hidden と書くこと。
HIDDEN_UNREADABLE_REASON = "口座設定ページの写しがまだ無い（次の連携設定ページの取得で読む）"


def load_decisions(path: Path = DECISIONS_PATH) -> tuple[dict[str, str], str | None]:
    """読めない時は ({}, 理由)。理由があれば画面に「決めた区分を読めなかった」と出す（基準なしと扱わない）。"""
    if not path.is_file():
        return {}, None
    try:
        raw = json.loads(path.read_text(encoding="utf-8")).get("decisions") or {}
        return {str(k): str(v) for k, v in dict(raw).items() if str(v) in DECISION_KINDS and str(k).strip()}, None
    except (OSError, ValueError, TypeError, AttributeError) as e:
        return {}, f"{path.name} を読めない: {type(e).__name__}"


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


def build(bank: dict[str, Any], snap: dict[str, Any], cfg: dict[str, Any], now: datetime,
          decisions: dict[str, str] | None = None, decisions_error: str | None = None) -> dict[str, Any]:
    """分母＝画面の全口座（＋名簿にあるが画面で個別に見えない口座）−既知の連携不可−オーナーが解除と決めた口座。"""
    decisions = decisions or {}
    status_of: dict[str, dict[str, Any]] = {}
    for key, st in (("ok", "ok"), ("stale", "stopped"), ("missing", "stopped")):
        for r in bank.get(key) or []:
            status_of[str(r.get("id") or "")] = {**r, "_status": st}
    all_cfg = list(cfg.get("accounts") or [])
    unlinkable_ids = {str(a.get("id") or "") for a in all_cfg if a.get("unlinkable")}
    watch = [a for a in all_cfg if not a.get("unlinkable")]
    unlink_watch = [a for a in all_cfg if a.get("unlinkable")]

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
                                "age_days": age, "notice": srow.get("notice"), "on_list": bool(wid), "decision": decision}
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
                "not_on_screen": True}
        if st == "stopped":
            cause = cause_of({"notice": b.get("zaim_notice"), "group": b.get("zaim_group")}, days)
            item.update({"cause": cause, "fix": CAUSES[cause]["fix"], "owner": bool(CAUSES[cause]["owner"]),
                         "owner_note": CAUSES[cause]["owner_note"]})
        rows.append(item)

    rows.sort(key=lambda x: (_RANK.get(x["status"], 9), -(x.get("age_days") or 0)))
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
    return {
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


def push(rep: dict[str, Any]) -> bool:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("# supabase skip: JARVIS_SUPABASE_* 未設定", file=sys.stderr)
        return False
    try:
        from supabase import create_client

        sb = create_client(url, key)
        sb.table("sync_meta").upsert(
            {"key": SYNC_KEY, "value": json.dumps(rep, ensure_ascii=False), "updated_at": rep["generated_at"]},
            on_conflict="key",
        ).execute()
        row = metric_row(rep)
        if row:
            sb.table("metrics").upsert(row, on_conflict="metric,entity,recorded_at").execute()
        return True
    except Exception as e:  # 本線（CSV 取込み）は止めない
        print(f"# supabase skip: {type(e).__name__}: {e}"[:200], file=sys.stderr)
        return False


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
    ])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    bank, snap, cfg = load_inputs()
    if not bank:
        print("# zaim_bank_sync.json が無い。先に jarvis_zaim_bank_sync_check.py を実行", file=sys.stderr)
        return 1
    decisions, derr = load_decisions()
    rep = build(bank, snap, cfg, datetime.now(JST), decisions, derr)
    print(json.dumps(rep, ensure_ascii=False, indent=1) if args.json else render(rep))
    if args.push:
        ok = push(rep)
        print(f"# push: {'ok' if ok else '失敗'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
