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

KPI:
  正常口座の割合 = 名簿の正常 ÷ 名簿の連携すべき口座（既知の連携不可は分母から外す）
  止まり件数・止まってからの日数（名簿の分）
  名簿の外にある口座（画面にあるが監視していない）を、止まり・手動のみ・長期停止・動いている に分ける。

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
REPO = Path(__file__).resolve().parents[1]
STATE_DIR = REPO / ".jarvis_state"
BANK_SYNC_PATH = STATE_DIR / "zaim_bank_sync.json"
SYNC_KEY = "kpi_zaim_link"
METRIC = "kpi_zaim_link_ok_ratio"
# これより長く更新が無い名簿外の口座は「長期停止（解除の候補）」に分ける
LONG_DEAD_DAYS = 180

# 原因の型 → 直し方・松野さんの操作が要るか
CAUSES: dict[str, dict[str, Any]] = {
    "再認証": {
        "fix": "Zaim の連携設定でログインし直す（ログインの期限切れ）。OTP が出たら受け取って入れる",
        "owner": False,
        "owner_note": "保存済みのログイン情報で直る見込み。ボットが了承を得て jarvis_zaim_reconnect.py で試せる",
    },
    "パスワード変更": {
        "fix": "銀行・サービス側でパスワードが変わった可能性。新しいログイン情報を Zaim の連携設定に入れ直す",
        "owner": True,
        "owner_note": "新しいパスワードは松野さんしか分からない",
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
        "owner_note": "手動更新を続けるか解除するかは松野さんの判断",
    },
    "長期停止": {
        "fix": "長く更新が無い。使っていない口座なら Zaim の連携を解除、使うなら再連携",
        "owner": True,
        "owner_note": "解除するか残すかは松野さんの判断",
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


def build(bank: dict[str, Any], snap: dict[str, Any], cfg: dict[str, Any], now: datetime) -> dict[str, Any]:
    stale = list(bank.get("stale") or [])
    missing = list(bank.get("missing") or [])
    ok = list(bank.get("ok") or [])
    unlinkable = list(bank.get("unlinkable") or [])
    linkable = len(ok) + len(stale) + len(missing)

    def stopped_row(r: dict[str, Any], kind: str) -> dict[str, Any]:
        age = r.get("zaim_update_age_days")
        if age is None:
            age = r.get("lag_days")
        fake = {"notice": r.get("zaim_notice"), "group": r.get("zaim_group")}
        cause = cause_of(fake, age) if kind == "stale" else "不明"
        if kind == "missing":
            fix = "CSV にも Zaim 画面にも見当たらない。名簿の名前（match）が変わったか、連携が外れている"
        else:
            fix = CAUSES[cause]["fix"]
        return {
            "id": r.get("id"),
            "label": r.get("label"),
            "kind": kind,
            "days": age,
            "cause": cause,
            "fix": fix,
            "owner": bool(CAUSES[cause]["owner"]) if kind == "stale" else True,
            "owner_note": CAUSES[cause]["owner_note"] if kind == "stale" else "名簿を直すか再連携するかは松野さんの判断",
            "zaim_notice": r.get("zaim_notice"),
        }

    stopped = [stopped_row(r, "stale") for r in stale] + [stopped_row(r, "missing") for r in missing]

    # 名簿と画面の突き合わせ
    snap_accounts = list(snap.get("accounts") or [])
    fetched = parse_iso(snap.get("fetched_at"))
    watch = [a for a in (cfg.get("accounts") or []) if not a.get("unlinkable")]
    covered_ids: set[str] = set()
    off_list: list[dict[str, Any]] = []
    for row in snap_accounts:
        updated = parse_iso(row.get("last_updated"))
        base = fetched or now
        age = round((base - updated).total_seconds() / 86400, 1) if updated else None
        cid = covered_by(row, watch)
        if cid:
            covered_ids.add(cid)
            continue
        err = zonline.has_zaim_error(row)
        cause = cause_of(row, age)
        if age is not None and age >= LONG_DEAD_DAYS:
            klass = "long_dead"
        elif err:
            klass = "error"
        elif row.get("auto_unsupported"):
            klass = "manual_only"
        else:
            klass = "alive"
        item = {
            "name": online_name(row),
            "group": row.get("group"),
            "last_updated": row.get("last_updated"),
            "age_days": age,
            "class": klass,
            "notice": row.get("notice"),
        }
        if klass == "long_dead":
            cause = "長期停止"  # 何年も前の注意文より「解除するか残すか」が先
        if klass != "alive":
            item.update({"cause": cause, "fix": CAUSES[cause]["fix"], "owner": bool(CAUSES[cause]["owner"]),
                         "owner_note": CAUSES[cause]["owner_note"]})
        off_list.append(item)
    order = {"error": 0, "manual_only": 1, "alive": 2, "long_dead": 3}
    off_list.sort(key=lambda x: (order.get(x["class"], 9), -(x["age_days"] or 0)))
    not_on_screen = [
        {"id": a.get("id"), "label": a.get("label")}
        for a in watch
        if str(a.get("id") or "") not in covered_ids
    ] if snap_accounts else []

    counts = {k: sum(1 for x in off_list if x["class"] == k) for k in order}
    ratio = round(100.0 * len(ok) / linkable, 1) if linkable else None
    max_days = max((s["days"] for s in stopped if isinstance(s.get("days"), (int, float))), default=None)
    owner_actions = [
        {"name": s["label"], "cause": s["cause"], "fix": s["fix"], "note": s["owner_note"], "where": "名簿"}
        for s in stopped if s["owner"]
    ] + [
        {"name": x["name"], "cause": x["cause"], "fix": x["fix"], "note": x["owner_note"], "where": "名簿外"}
        for x in off_list if x["class"] in ("error", "manual_only", "long_dead") and x.get("owner")
    ]
    return {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "bank_sync_at": bank.get("updated_at"),
        "snapshot_at": snap.get("fetched_at"),
        "snapshot_status": snap.get("status") or ("ok" if snap_accounts else "none"),
        "online_check": (bank.get("online_check") or {}).get("status"),
        "kpi": {
            "ok_ratio": ratio,
            "ok": len(ok),
            "linkable": linkable,
            "stopped": len(stopped),
            "max_stopped_days": max_days,
            "unlinkable": len(unlinkable),
            "watch_total": linkable + len(unlinkable),
            "screen_total": len(snap_accounts),
            "off_list": len(off_list),
            "off_list_error": counts["error"],
            "off_list_manual_only": counts["manual_only"],
            "off_list_long_dead": counts["long_dead"],
            "off_list_alive": counts["alive"],
            "not_on_screen": len(not_on_screen),
            "owner_actions": len(owner_actions),
        },
        "stopped": stopped,
        "unlinkable": [{"label": u.get("label") or u.get("note")} for u in unlinkable],
        "off_list": off_list,
        "not_on_screen": not_on_screen,
        "owner_actions": owner_actions,
        "causes": {k: {"fix": v["fix"], "owner": v["owner"]} for k, v in CAUSES.items()},
    }


def metric_row(rep: dict[str, Any]) -> dict[str, Any] | None:
    k = rep["kpi"]
    if k.get("ok_ratio") is None:
        return None
    day = rep["generated_at"][:10]
    # payload は件数だけ（口座名は sync_meta 側にだけ置く）
    payload = {key: k[key] for key in ("ok", "linkable", "stopped", "max_stopped_days", "unlinkable",
                                       "off_list", "off_list_error", "owner_actions")}
    payload["observed_at"] = rep["generated_at"]
    return {"metric": METRIC, "entity": "zaim", "value": float(k["ok_ratio"]), "unit": "pct",
            "recorded_at": day, "payload": payload}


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
    snap = zonline.load_snapshot()
    return bank, snap, cfg


def render(rep: dict[str, Any]) -> str:
    k = rep["kpi"]
    lines = [
        f"Zaim 連携 KPI（{rep['generated_at']}）",
        f"- 正常 {k['ok']}/{k['linkable']}（{k['ok_ratio']}%）・止まり {k['stopped']}・既知の連携不可 {k['unlinkable']}",
        f"- 画面の口座 {k['screen_total']}・名簿外 {k['off_list']}"
        f"（止まり {k['off_list_error']}・手動のみ {k['off_list_manual_only']}・長期停止 {k['off_list_long_dead']}"
        f"・動いている {k['off_list_alive']}）・名簿にあるが画面に無い {k['not_on_screen']}",
        f"- 松野さんの操作が要る物 {k['owner_actions']}件",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    bank, snap, cfg = load_inputs()
    if not bank:
        print("# zaim_bank_sync.json が無い。先に jarvis_zaim_bank_sync_check.py を実行", file=sys.stderr)
        return 1
    rep = build(bank, snap, cfg, datetime.now(JST))
    print(json.dumps(rep, ensure_ascii=False, indent=1) if args.json else render(rep))
    if args.push:
        ok = push(rep)
        print(f"# push: {'ok' if ok else '失敗'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
