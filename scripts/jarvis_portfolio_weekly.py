#!/usr/bin/env python3
"""資産全体の週次収集（ソニー／アクサ／SBI／三菱重工／あかつき／立花）。

Mac（Playwright）が本線。GitHub Actions からは --cloud-only。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_portfolio_weekly.py
  ~/selenium_env/venv/bin/python scripts/jarvis_portfolio_weekly.py --cloud-only
  ~/selenium_env/venv/bin/python scripts/jarvis_portfolio_weekly.py --dry-run
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from jarvis_asset_618_runtime import (Run, Busy, Blocked, CURRENT, current_metadata,
                                      target_allowed, restricted, retry_targets)
from jarvis_asset_618_report import PORTFOLIO_IDS, OPERATIONS
from jarvis_asset_618_readback import verify_snapshot
from jarvis_asset_618_retry import is_hours_skip, weekly_retry_targets
from jarvis_asset_618_values import (LEGACY_MANUAL_SOURCES, MANUAL_PREFIX, MANUAL_SOURCE,
                                     axa_value_kind, manual_value, value_note)
from jarvis_supabase_errors import abort_on_quota
from jarvis_trade_common import JST, REPO, sb_client, today_jst

STATE_PATH = REPO / ".jarvis_state" / "portfolio_weekly.json"
FINANCE = REPO / "215_kamiooya" / "C1_cursor" / "finance"
PY = Path.home() / "selenium_env" / "venv" / "bin" / "python"
ENV_PRIVATE = REPO / ".env.jarvis_private"


def load_private_env() -> None:
    """launchd の source 失敗でも動くよう、Python 側で .env.jarvis_private を読む。"""
    if not ENV_PRIVATE.is_file():
        return
    try:
        text = ENV_PRIVATE.read_text(encoding="utf-8")
    except OSError:
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, _, val = line.partition("=")
        key = key.strip()
        if not key or not key.replace("_", "").isalnum():
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        # 既にシェルで入っている値は上書きしない（手動実行の上書きを尊重）
        if key not in os.environ or os.environ.get(key, "") == "":
            os.environ[key] = val


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def sony_web_hours_ok(now: datetime | None = None) -> tuple[bool, str]:
    """契約内容照会の目安は平日 8:00–24:00（深夜帯は時間外になりやすい）。"""
    n = now or datetime.now(JST)
    if n.weekday() >= 5:
        return False, "ソニーお客さまWEBの契約照会は平日のみ（今回は土日）"
    hm = n.hour * 60 + n.minute
    if hm < 8 * 60 or hm >= 24 * 60:
        return False, "ソニーお客さまWEBは目安 平日 8:00–24:00（今回は時間外）"
    return True, ""


def axa_web_hours_ok(now: datetime | None = None) -> tuple[bool, str]:
    """MyAXA 積立金ページは営業日 5:00–8:00 がメンテナンス。"""
    n = now or datetime.now(JST)
    hm = n.hour * 60 + n.minute
    if 5 * 60 <= hm < 8 * 60:
        return False, "MyAXA 積立金は 5:00–8:00 メンテナンス（8:00以降に再実行）"
    return True, ""


def akatsuki_early_morning_skip(
    msg: str, now: datetime | None = None
) -> tuple[bool, str]:
    """あかつき証券は 5:00–5:30 にログイン画面（#branchNo）が出ない。

    2026-08〜11 のログで 5:01–5:17 の実行は全て `waiting for locator("#branchNo")` で落ち、
    日中は同じコードで通る。この時間帯のこの落ち方だけ「時間外」として後で取り直す。
    それ以外の時間・それ以外の落ち方は従来どおり error（画面変更を隠さない）。
    """
    n = now or datetime.now(JST)
    hm = n.hour * 60 + n.minute
    if 5 * 60 <= hm < 5 * 60 + 30 and "#branchNo" in (msg or ""):
        return True, "あかつき証券は早朝 5:00–5:30 はログイン画面が出ない（時間外・日中に再実行）"
    return False, ""


def rec_from_exc(exc: BaseException) -> dict[str, Any]:
    msg = str(exc)[:300]
    hours = (
        "サービス時間外",
        "時間外／メンテナンス",
        "時間外/メンテナンス",
        "メンテナンス中",  # マネーフォワード早朝メンテ（Bloomo 評価）
        "サービス停止中",  # ソニー生命 お客さまWEB の全面停止（2026-11・サイト側）
        "5:00–8:00",
        "9:00–17:30",
        "8:00–24:00",
        "平日のみ",
    )
    if any(x in msg for x in hours):
        return {"status": "skipped", "reason": msg}
    return {"status": "error", "reason": msg}


def iso_week(d=None) -> str:
    d = d or today_jst()
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def week_start(d=None):
    d = d or today_jst()
    return d - timedelta(days=d.weekday())


def py_exe() -> str:
    return str(PY) if PY.is_file() else sys.executable


def load_state() -> dict[str, Any]:
    if not STATE_PATH.is_file():
        return {}
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(data: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def upsert_snapshot(
    sb,
    account_id: str,
    value_jpy: float,
    *,
    source: str,
    note: str | None = None,
    as_of: str | None = None,
    cost_jpy: float | None = None,
) -> None:
    row: dict[str, Any] = {
        "account_id": account_id,
        "as_of": as_of or today_jst().isoformat(),
        "value_jpy": value_jpy,
        "source": source,
        "note": note,
    }
    if cost_jpy is not None:
        row["cost_jpy"] = cost_jpy
    run = CURRENT.get()
    if run:
        run.record({account_id: {"status": "unverified"}})
        run.data.setdefault("numeric_readbacks", {}).setdefault("portfolio_snapshots", {})[account_id] = {"status": "pending"}
    sb.table("portfolio_snapshots").upsert(
        row,
        on_conflict="account_id,as_of",
    ).execute()
    verified = verify_snapshot(sb, "portfolio_snapshots", row, source_as_of=as_of)
    if run:
        run.data["numeric_readbacks"]["portfolio_snapshots"][account_id] = verified
        run.record({account_id: {"status": "ok", "note": str(note or '') + ' ' + source}})



def save_source(
    sb, sources: dict[str, Any], account_id: str, *, source: str, cost_jpy: float | None = None
) -> bool:
    """sources の1件を保存する。1件の保存・読み戻しの失敗で、ほかの口座の収集を止めない。"""
    rec = sources[account_id]
    try:
        upsert_snapshot(
            sb,
            account_id,
            float(rec["value_jpy"]),
            source=source,
            note=rec.get("note"),
            as_of=rec.get("value_as_of"),
            cost_jpy=cost_jpy,
        )
        return True
    except Exception as exc:
        abort_on_quota(exc)
        sources[account_id] = {"status": "error", "reason": f"save_failed: {type(exc).__name__}"}
        print(f"# {account_id}: save_failed {type(exc).__name__}", file=sys.stderr)
        return False


def collect_manual(sb, account_id: str, *, dry_run: bool = False) -> dict[str, Any]:
    """手入力の値を、値の基準日の行として保存する（週次の日付では保存しない）。"""
    rec = manual_value(account_id, os.environ, today_jst())
    if rec.get("status") != "ok" or dry_run:
        return rec
    try:
        rows = (
            sb.table("portfolio_snapshots").select("source")
            .eq("account_id", account_id).eq("as_of", rec["value_as_of"]).limit(1).execute().data or []
        )
    except Exception as exc:
        abort_on_quota(exc)
        return {"status": "error", "reason": f"save_failed: {type(exc).__name__}"}
    if rows and rows[0].get("source") not in (MANUAL_SOURCE, *LEGACY_MANUAL_SOURCES):
        return {"status": "skipped", "reason": "同じ基準日に自動取得の値がある（手入力で上書きしない）"}
    box = {account_id: rec}
    save_source(sb, box, account_id, source=MANUAL_SOURCE)
    return box[account_id]


def upsert_akatsuki_holding(sb, rec: dict[str, Any], *, as_of: str | None = None) -> None:
    value = int(rec["value_jpy"])
    fund: dict[str, Any] = {
        "name": rec.get("category") or "外国債券",
        "value_jpy": value,
    }
    pl = rec.get("pl_jpy")
    if pl is not None:
        fund["pnl_jpy"] = int(pl)
    cost = rec.get("cost_jpy")
    if cost is not None:
        fund["cost_jpy"] = int(cost)
    elif pl is not None:
        fund["cost_jpy"] = value - int(pl)
    if rec.get("coupon_pct") is not None:
        fund["coupon_pct"] = float(rec["coupon_pct"])
    if rec.get("face_usd") is not None:
        fund["face_usd"] = int(rec["face_usd"])
    fund["asset_class"] = "bond"
    # 預り金は債券の評価額（value_jpy）に足さず、別に残す。取れなかった時は 0 ではなく None
    deposit = rec.get("deposit_jpy")
    payload = {
        "funds": [fund],
        "breakdown": {"bond_jpy": value, "deposit_jpy": int(deposit) if deposit is not None else None},
        "deposits": rec.get("deposits") or [],
    }
    sb.table("securities_holdings").upsert(
        {
            "account_id": "akatsuki_bond",
            "as_of": as_of or today_jst().isoformat(),
            "value_jpy": value,
            "source": "weekly_web",
            "payload": payload,
        },
        on_conflict="account_id,as_of",
    ).execute()


def run_json_script(
    args: list[str], timeout: int = 180, *, cwd: Path | None = None
) -> dict[str, Any]:
    env = os.environ.copy()
    r = subprocess.run(
        args,
        cwd=str(cwd or REPO),
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )
    if r.returncode != 0:
        # 失敗時は stdout の JSON（status/reason）を優先して理由を残す。
        # stderr の最終行は「# note: ...」等のノートのことがあり、真因を隠す。
        for raw in reversed((r.stdout or "").strip().splitlines()):
            raw = raw.strip()
            if raw.startswith("{") and raw.endswith("}"):
                try:
                    obj = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                msg = obj.get("reason") or obj.get("status")
                if msg:
                    raise RuntimeError(str(msg))
        err = (r.stderr or r.stdout or "").strip().splitlines()
        raise RuntimeError(err[-1] if err else f"exit {r.returncode}")
    line = (r.stdout or "").strip().splitlines()
    if not line:
        raise RuntimeError("empty stdout")
    # JSON 行を末尾から探す（ログが混ざる場合に備える）
    for raw in reversed(line):
        raw = raw.strip()
        if raw.startswith("{") and raw.endswith("}"):
            return json.loads(raw)
    return json.loads(line[-1])


def fetch_sony() -> dict[str, Any]:
    """後方互換: 合計のみ。名義別は fetch_sony_by_account() を使う。"""
    multi = fetch_sony_by_account()
    if multi.get("status") != "ok":
        return multi
    return {
        "status": "ok",
        "value_jpy": int(multi["total_jpy"]),
        "note": multi.get("note") or "",
        "accounts": multi.get("accounts") or {},
    }


def map_sony_item_to_account(it: dict[str, Any]) -> str:
    """スクレイプ1契約 → portfolio account_id。"""
    idx = int(it.get("account_index") or 0)
    product = str(it.get("product_name") or "")
    pu = product.upper()
    kids_markers = ("珠己", "円香", "紗和", "こども", "子ども", "子供")
    is_sovani = (
        "SOVANI" in pu
        or "ソバニ" in product
        or "変額個人年金" in product
        or "変額無告" in product
        or ("確年" in product and "一時払" not in product)
    )
    if any(k in product for k in kids_markers):
        return "sony_life_sovani_kids"
    if idx >= 2:
        if is_sovani:
            return "sony_life_sovani"  # 千景ログインにSOVANIがある稀ケース
        return "sony_life_chikage"
    if is_sovani:
        return "sony_life_sovani"
    if "一時払" in product:
        return "sony_life"
    # 商品名が取れない旧HTMLは先頭行＝一時払想定
    row = int(it.get("contract_row_index") or 0)
    if row == 0:
        return "sony_life"
    return "sony_life_sovani"


def estimate_sony_costs_from_zaim(sb) -> dict[str, dict[str, Any]]:
    """Zaim投影からソニー各口座の払込累計（推計）を返す。

    - 真治SOVANI: 2023-07以降の 32,725 のうち月4,000分
    - 千景: 28,725 全期間 ＋ 32,725 のうち 28,725分
    - 子どもSOVANI: 楽天名義の月4,000（珠己・円香・紗和）
    - 一時払: Zaimに一括が見当たらないため env SONYLIFE_LUMP_COST_JPY のみ
    """
    out: dict[str, dict[str, Any]] = {}
    lump = (os.environ.get("SONYLIFE_LUMP_COST_JPY") or "").strip().replace(",", "")
    if lump:
        try:
            out["sony_life"] = {
                "cost_jpy": int(float(lump)),
                "note": "SONYLIFE_LUMP_COST_JPY",
            }
        except ValueError:
            pass

    try:
        rows = (
            sb.table("kurashift_finance_transactions")
            .select("txn_date,expense_jpy,from_account,subcategory")
            .ilike("subcategory", "%ソニー%")
            .execute()
            .data
            or []
        )
    except Exception as exc:
        return {**out, "_error": {"note": str(exc)[:200]}}

    chikage = 0
    shinji_sovani = 0
    kids = 0
    n_chikage = n_sovani = n_kids = 0
    for r in rows:
        try:
            amt = int(float(r.get("expense_jpy") or 0))
        except (TypeError, ValueError):
            continue
        if amt <= 0:
            continue
        from_acc = str(r.get("from_account") or "")
        if amt == 28_725:
            chikage += amt
            n_chikage += 1
        elif amt == 32_725:
            chikage += 28_725
            shinji_sovani += 4_000
            n_chikage += 1
            n_sovani += 1
        elif amt == 4_000 and any(k in from_acc for k in ("珠己", "円香", "紗和")):
            kids += amt
            n_kids += 1
        elif amt == 12_000:
            # 子ども3人まとめ払いの1回
            kids += amt
            n_kids += 3

    if n_chikage:
        out["sony_life_chikage"] = {
            "cost_jpy": chikage,
            "note": f"Zaim月額累計 n={n_chikage}",
        }
    if n_sovani:
        out["sony_life_sovani"] = {
            "cost_jpy": shinji_sovani,
            "note": f"Zaim推計（32,725内4,000）n={n_sovani}",
        }
    if n_kids:
        out["sony_life_sovani_kids"] = {
            "cost_jpy": kids,
            "note": f"Zaim楽天名義4,000累計 n={n_kids}",
        }
    return out


def fetch_sony_by_account() -> dict[str, Any]:
    """契約ごとに sony_life / sony_life_sovani / sony_life_chikage 等へ分割。"""
    if not (
        os.environ.get("SONYLIFE_USERNAME")
        or os.environ.get("SONYLIFE_USERNAME_1")
    ):
        return {"status": "skipped", "reason": "SONYLIFE_USERNAME 未設定"}
    script = FINANCE / "sony_life_surrender_value.py"
    if not script.is_file():
        return {"status": "skipped", "reason": "sony script missing"}
    ok, reason = sony_web_hours_ok()
    if not ok:
        return {"status": "skipped", "reason": reason}
    data = run_json_script(
        [py_exe(), str(script), "--headless", "--json", "--save-debug"],
        timeout=600,
        cwd=FINANCE,
    )
    items = data.get("items") or []
    accounts: dict[str, dict[str, Any]] = {}
    loans: dict[str, dict[str, Any]] = {}
    for it in items:
        aid = map_sony_item_to_account(it)
        idx = int(it.get("account_index") or 0)
        product = str(it.get("product_name") or "")
        prev = accounts.get(aid)
        val = int(it.get("value_jpy") or 0)
        note = (
            f"account{idx} row{it.get('contract_row_index', 0)} "
            f"{product or it.get('username') or ''}"
        ).strip()
        if prev and prev.get("status") == "ok":
            # 同口座に複数契約が載った場合は合算
            accounts[aid] = {
                "status": "ok",
                "value_jpy": int(prev["value_jpy"]) + val,
                "note": f"{prev.get('note')}; {note}",
                "product_name": product,
            }
            if it.get("paid_in_jpy") is not None or prev.get("cost_jpy") is not None:
                accounts[aid]["cost_jpy"] = int(prev.get("cost_jpy") or 0) + int(
                    it.get("paid_in_jpy") or 0
                )
        else:
            accounts[aid] = {
                "status": "ok",
                "value_jpy": val,
                "note": note,
                "product_name": product,
            }
            if it.get("paid_in_jpy") is not None:
                accounts[aid]["cost_jpy"] = int(it["paid_in_jpy"])
                accounts[aid]["note"] = f"{note}; paid_in公式"
        loan_aid = (
            "sony_life_chikage_policy_loan"
            if aid == "sony_life_chikage"
            else "sony_life_policy_loan"
        )
        policy = int(it.get("policy_loan_jpy") or 0)
        auto = int(it.get("auto_premium_loan_jpy") or 0)
        prev_loan = loans.get(loan_aid)
        if prev_loan and prev_loan.get("status") == "ok":
            policy += int(prev_loan.get("policy_loan_jpy") or 0)
            auto += int(prev_loan.get("auto_premium_loan_jpy") or 0)
        loans[loan_aid] = {
            "status": "ok",
            "value_jpy": policy + auto,
            "note": f"契約者貸付{policy:,}+自動振替{auto:,}",
            "policy_loan_jpy": policy,
            "auto_premium_loan_jpy": auto,
        }
    if not accounts and data.get("value_jpy") is not None:
        accounts["sony_life"] = {
            "status": "ok",
            "value_jpy": int(data["value_jpy"]),
            "note": data.get("parser_mode") or "",
        }
        total_loan = int(data.get("total_loan_jpy") or 0)
        if total_loan or data.get("policy_loan_jpy") is not None:
            loans["sony_life_policy_loan"] = {
                "status": "ok",
                "value_jpy": total_loan
                or int(data.get("policy_loan_jpy") or 0)
                + int(data.get("auto_premium_loan_jpy") or 0),
                "note": "from aggregate",
            }
    return {
        "status": "ok",
        "total_jpy": int(
            data.get("value_jpy")
            or sum(a["value_jpy"] for a in accounts.values())
        ),
        "note": data.get("parser_mode") or "",
        "accounts": accounts,
        "loans": loans,
        "raw_items": items,
    }


def _mf_bloomo_ready() -> bool:
    mf = REPO / "scripts" / "jarvis_mf_bloomo_balance.py"
    if not mf.is_file():
        return False
    mf_state = (os.environ.get("MONEYFORWARD_STORAGE_STATE") or "").strip()
    state = Path(mf_state).expanduser() if mf_state else (
        REPO / ".jarvis_state" / "mf_me_storage_state.json"
    )
    if state.is_file():
        return True
    prof_raw = (os.environ.get("MONEYFORWARD_BROWSER_PROFILE") or "").strip()
    profile = Path(prof_raw).expanduser() if prof_raw else (
        REPO / ".jarvis_state" / "mf_me_browser_profile"
    )
    if profile.is_dir() and any(profile.iterdir()):
        return True
    return bool(
        (os.environ.get("MONEYFORWARD_EMAIL") or "").strip()
        and (os.environ.get("MONEYFORWARD_PASSWORD") or "").strip()
    )


def fetch_bloomo() -> dict[str, Any]:
    """優先: マネーフォワード ME。失敗時のみ直スクレイプ（BLOOMO_*）。"""
    mf_err = ""
    if _mf_bloomo_ready():
        mf = REPO / "scripts" / "jarvis_mf_bloomo_balance.py"
        data = run_json_script(
            [py_exe(), str(mf), "--headless", "--json"],
            timeout=240,
        )
        if data.get("status") == "ok":
            return {
                "status": "ok",
                "value_jpy": int(data["value_jpy"]),
                "note": data.get("note") or "moneyforward",
                "source": "moneyforward",
            }
        if data.get("status") != "skipped":
            mf_err = str(data.get("reason") or data.get("status") or "mf_error")

    if not (
        os.environ.get("BLOOMO_EMAIL")
        or os.environ.get("BLOOMO_USERNAME")
        or os.environ.get("BLOOMO_LOGIN_ID")
    ):
        if mf_err:
            return {"status": "error", "reason": f"MF取得失敗: {mf_err}"}
        return {
            "status": "skipped",
            "reason": "MFセッション未設定かつ BLOOMO_EMAIL 未設定",
        }
    script = REPO / "scripts" / "jarvis_bloomo_balance.py"
    if not script.is_file():
        return {"status": "skipped", "reason": "jarvis_bloomo_balance.py missing"}
    data = run_json_script(
        [py_exe(), str(script), "--headless", "--json"],
        timeout=240,
    )
    if data.get("status") and data.get("status") != "ok":
        return data
    note = data.get("note") or data.get("parser_mode") or ""
    if mf_err:
        note = f"{note}; mf_fallback={mf_err}"
    return {
        "status": "ok",
        "value_jpy": int(data["value_jpy"]),
        "note": note,
        "source": "bloomo_direct",
    }


def _prudential_web_fetch_disabled() -> bool:
    return os.environ.get("PRUDENTIAL_WEB_FETCH_DISABLE", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def fetch_prudential_manual(account_id: str) -> dict[str, Any]:
    """手登録フォールバック（Web 未設定・失敗時）。値の基準日が無い値は保存対象にしない。"""
    return manual_value(account_id, os.environ, today_jst())


def fetch_prudential_by_account() -> dict[str, Any]:
    """Myページ Web 取得（真治／千景）。未設定ならスキップ。"""
    if _prudential_web_fetch_disabled():
        return {
            "status": "skipped",
            "reason": "PRUDENTIAL_WEB_FETCH_DISABLE=1（手登録のみ）",
        }
    if not (
        os.environ.get("PRUDENTIAL_LOGIN_URL")
        and (
            os.environ.get("PRUDENTIAL_USERNAME_1")
            or os.environ.get("PRUDENTIAL_USERNAME")
        )
    ):
        return {
            "status": "skipped",
            "reason": "PRUDENTIAL_LOGIN_URL / USERNAME 未設定（手登録へフォールバック可）",
        }
    script = FINANCE / "prudential_life_surrender_value.py"
    if not script.is_file():
        return {"status": "skipped", "reason": "prudential script missing"}
    data = run_json_script(
        [py_exe(), str(script), "--headless", "--json", "--save-debug"],
        timeout=600,
        cwd=FINANCE,
    )
    items = data.get("items") or []
    accounts: dict[str, dict[str, Any]] = {}
    loans: dict[str, dict[str, Any]] = {}
    for it in items:
        idx = int(it.get("account_index") or 0)
        aid = "prudential_life" if idx <= 1 else "prudential_life_chikage"
        loan_aid = (
            "prudential_life_policy_loan"
            if idx <= 1
            else "prudential_life_chikage_policy_loan"
        )
        accounts[aid] = {
            "status": "ok",
            "value_jpy": int(it.get("value_jpy") or 0),
            "note": f"web account{idx}",
        }
        loan_v = int(
            it.get("policy_loan_jpy")
            or it.get("loan_jpy")
            or it.get("total_loan_jpy")
            or 0
        )
        if loan_v or "policy_loan_jpy" in it or "loan_jpy" in it:
            loans[loan_aid] = {
                "status": "ok",
                "value_jpy": loan_v,
                "note": "web policy loan",
            }
    if not accounts and data.get("value_jpy") is not None:
        accounts["prudential_life"] = {
            "status": "ok",
            "value_jpy": int(data["value_jpy"]),
            "note": data.get("parser_mode") or "web",
        }
    if not accounts:
        return {
            "status": data.get("status") or "error",
            "reason": data.get("reason")
            or data.get("error")
            or "prudential web 取得0件",
            "raw_note": data.get("note") or "",
        }
    return {
        "status": "ok",
        "total_jpy": int(
            data.get("value_jpy")
            or sum(a["value_jpy"] for a in accounts.values())
        ),
        "accounts": accounts,
        "loans": loans,
        "note": data.get("parser_mode") or "web",
    }


def fetch_prudential(account_id: str) -> dict[str, Any]:
    """互換: 単口座は手登録。Web 一括は fetch_prudential_by_account。"""
    return fetch_prudential_manual(account_id)

def fetch_akatsuki() -> dict[str, Any]:
    env_file = FINANCE / ".env.akatsuki"
    if not (
        os.environ.get("AKATSUKI_BRANCH_CODE")
        and os.environ.get("AKATSUKI_ACCOUNT_NUMBER")
        and os.environ.get("AKATSUKI_LOGIN_PASSWORD")
    ) and not env_file.is_file():
        return {"status": "skipped", "reason": "AKATSUKI_* 未設定"}
    script = FINANCE / "akatsuki_bond_balance.py"
    cmd = [py_exe(), str(script), "--headless", "--json"]
    if env_file.is_file():
        cmd += ["--env-file", str(env_file)]
    try:
        data = run_json_script(cmd, timeout=180)
    except Exception as exc:
        skip, reason = akatsuki_early_morning_skip(str(exc))
        if skip:
            return {"status": "skipped", "reason": reason}
        raise
    cost = data.get("cost_jpy")
    pl = data.get("pl_jpy")
    if cost is None and pl is not None:
        cost = int(data["total_jpy"]) - int(pl)
    return {
        "status": "ok",
        "value_jpy": int(data["total_jpy"]),
        "note": data.get("parser_mode") or "",
        "pl_jpy": int(pl) if pl is not None else None,
        "cost_jpy": int(cost) if cost is not None else None,
        "coupon_pct": float(data["coupon_pct"]) if data.get("coupon_pct") is not None else None,
        "face_usd": int(data["face_usd"]) if data.get("face_usd") is not None else None,
        "fx_jpy_per_usd": (
            float(data["fx_jpy_per_usd"]) if data.get("fx_jpy_per_usd") is not None else None
        ),
        "category": data.get("category") or "外国債券",
        "deposit_jpy": data.get("deposit_jpy"),
        "deposits": data.get("deposits") or [],
    }


def _axa_vault_readable() -> bool:
    """dry-run 用: 1Password から MyAXA の認証を読めるか（値は使わず捨てる。ブラウザは起動しない）。"""
    from jarvis_axa_credentials import VaultReadFailed, read_axa_credentials

    try:
        read_axa_credentials()
    except VaultReadFailed:
        return False
    return True


def fetch_axa() -> dict[str, Any]:
    # ID・パスワードは取得器が 1Password から読む（読めない回は vault_read_failed で失敗。.env へは戻さない）
    ok, reason = axa_web_hours_ok()
    if not ok:
        return {"status": "skipped", "reason": reason}
    script = REPO / "scripts" / "jarvis_axa_balance.py"
    data = run_json_script(
        [py_exe(), str(script), "--headless", "--json", "--save-debug"],
        timeout=300,
    )
    # 特別勘定 snap も更新（失敗しても評価は返す）
    try:
        import importlib.util

        alloc_path = REPO / "scripts" / "jarvis_insurance_allocations.py"
        spec = importlib.util.spec_from_file_location(
            "jarvis_insurance_allocations", alloc_path
        )
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            snap = mod.load_snap()
            snap.setdefault("accounts", {})
            prev = dict(snap["accounts"].get("axa_life") or {})
            funds = data.get("funds") or []
            if funds:
                prev["funds"] = funds
                prev["as_of"] = data.get("funds_as_of") or prev.get("as_of")
                prev["source"] = data.get("funds_source") or "web"
            else:
                prev["source"] = prev.get("source") or "manual_snapshot"
            prev["value_jpy"] = int(data["value_jpy"])
            snap["accounts"]["axa_life"] = prev
            mod.save_snap(snap)
    except Exception as exc:
        print(f"# axa allocation snap: {exc}", file=sys.stderr)
    mode = data.get("parser_mode") or ""
    kind = axa_value_kind(mode)
    return {
        "status": "ok",
        "value_jpy": int(data["value_jpy"]),
        "value_kind": kind,
        "note": value_note(kind, "unknown", "web", mode),
    }


def fetch_sbi() -> dict[str, Any]:
    """インデックス枠は Zaim「SBI 証券」を正本（サイト直ログインはフォールバックしない）。"""
    script = REPO / "scripts" / "jarvis_zaim_sbi_balance.py"
    data = run_json_script([py_exe(), str(script), "--json"], timeout=180)
    if data.get("status") != "ok":
        return {
            "status": "error",
            "reason": data.get("reason") or "Zaim SBI証券が取れません",
        }
    return {
        "status": "ok",
        "value_jpy": int(data["value_jpy"]),
        "note": data.get("note") or "",
        "source": "zaim",
    }


def fetch_mhi_zaim() -> dict[str, Any]:
    """持株は毎月買い足すので、Zaim 連携口座の評価額を正とする。"""
    script = REPO / "scripts" / "jarvis_zaim_mhi_balance.py"
    data = run_json_script([py_exe(), str(script), "--json"], timeout=180)
    if data.get("status") != "ok":
        return {
            "status": "error",
            "reason": data.get("reason") or "Zaim 持株が取れません",
        }
    return {
        "status": "ok",
        "value_jpy": int(data["value_jpy"]),
        "note": data.get("note") or "",
    }


def fetch_tachibana(sb) -> dict[str, Any]:
    """立花証券の実残高だけを返す。紙(trade_risk_state)では埋めない。

    実残高APIの鍵が未取得の間は status=skipped（portfolio_snapshots に行を積まない）。
    """
    return {"status": "skipped", "reason": "立花API鍵未取得（実残高なし）"}


def fetch_paper(sb) -> dict[str, Any]:
    """紙の売買の評価額。資産合計・portfolio_snapshots には入れない参考値(status=reference)。"""
    row = (
        sb.table("trade_risk_state")
        .select("current_equity,tranche,kill_switch")
        .eq("id", "paper")
        .limit(1)
        .execute()
    )
    data = (row.data or [None])[0]
    if not data:
        return {"status": "skipped", "reason": "trade_risk_state paper なし"}
    return {
        "status": "reference",
        "value_jpy": float(data["current_equity"]),
        "note": f"paper tranche={data.get('tranche')} kill={data.get('kill_switch')}",
    }


def collect_tachibana_and_paper(sb, sources: dict[str, Any]) -> None:
    """tachibana_trade は実残高のみ upsert。paper_trade は sources に参考として残すだけ。"""
    try:
        rec = fetch_tachibana(sb)
    except Exception as exc:
        rec = {"status": "error", "reason": str(exc)[:300]}
    sources["tachibana_trade"] = rec
    print(f"# tachibana_trade: {rec.get('status')} {rec.get('note') or rec.get('reason') or ''}")
    if rec.get("status") == "ok":
        save_source(sb, sources, "tachibana_trade", source="tachibana_api")
    try:
        sources["paper_trade"] = fetch_paper(sb)
    except Exception as exc:
        sources["paper_trade"] = {"status": "error", "reason": str(exc)[:300]}


def write_review(sb, sources: dict[str, Any]) -> None:
    lines = []
    total = 0.0
    for acc, rec in sources.items():
        if rec.get("status") == "ok" and rec.get("value_jpy") is not None:
            v = float(rec["value_jpy"])
            total += v
            basis = ""
            if rec.get("value_as_of"):
                basis = f"（{rec['value_as_of']} 時点{'・古い' if rec.get('stale') else ''}）"
            lines.append(f"- {acc}: {v:,.0f}円{basis}")
        else:
            lines.append(f"- {acc}: {rec.get('status')} {rec.get('reason') or rec.get('note') or ''}")
    summary = f"週次資産レビュー {iso_week()}\n" + "\n".join(lines)
    if total:
        summary += f"\n合計（取れた口座）: {total:,.0f}円"
    sb.table("trade_reviews").insert(
        {
            "week_start": week_start().isoformat(),
            "summary": summary[:8000],
            "jarvis_proposal": "ブラウザ取得が skipped/OTP の口座は、次回 Mac 起動後に再試行されます。",
            "status": "open",
            "payload": {"iso_week": iso_week(), "sources": sources, "total_ok_jpy": total},
        }
    ).execute()


def upsert_sync_meta(sb, payload: dict[str, Any]) -> None:
    """ホーム鮮度カード用。ソース別 status を必ず含める（Vercel は Mac JSON を読めない）。"""
    ts = now_iso()
    sources_raw = payload.get("sources") or {}
    sources_brief: dict[str, Any] = {}
    for aid, rec in sources_raw.items():
        if not isinstance(rec, dict):
            continue
        sources_brief[str(aid)] = {
            "status": rec.get("status") or ("ok" if rec.get("ok") else "unknown"),
            "reason": str(rec.get("reason") or rec.get("error") or "")[:120],
            **{k: rec[k] for k in ("value_as_of", "value_kind", "loan_basis", "stale") if k in rec},
        }
    meta = {
        "iso_week": payload.get("iso_week"),
        "ok": payload.get("ok"),
        "error": payload.get("error"),
        "skipped": payload.get("skipped"),
        "cloud_only": payload.get("cloud_only"),
        "last_full_ok": payload.get("last_full_ok"),
        "last_full_at": payload.get("last_full_at"),
        "last_full_iso_week": payload.get("last_full_iso_week"),
        "finished_at": payload.get("finished_at"),
        "sources": sources_brief,
        "asset_618": payload.get("asset_618", {}),
        "partial_scope": payload.get("partial_scope", False),
    }
    raw = json.dumps(meta, ensure_ascii=False)
    # sync_meta.value は長文可。sources を落とさないよう余裕を持たせる
    if len(raw) > 12000:
        raw = json.dumps({**meta, "sources": {k: {"status": v.get("status")} for k, v in sources_brief.items()}}, ensure_ascii=False)[:12000]
    sb.table("sync_meta").upsert(
        [
            {"key": "portfolio_weekly_at", "value": ts, "updated_at": ts},
            {
                "key": "portfolio_weekly_summary",
                "value": raw,
                "updated_at": ts,
            },
        ],
        on_conflict="key",
    ).execute()


def ingest_sony(sb, sources: dict[str, Any], *, dry_run: bool) -> None:
    """ソニーはバッチ後半（朝の混雑を避ける）。複数契約＋Zaim払込推計。"""
    try:
        sony_multi = fetch_sony_by_account()
    except Exception as exc:
        sony_multi = rec_from_exc(exc)
    costs = estimate_sony_costs_from_zaim(sb) if not dry_run else {}
    if costs.get("_error"):
        print(f"# sony cost estimate warn: {costs['_error'].get('note')}")
    if sony_multi.get("status") == "ok":
        for aid, rec in (sony_multi.get("accounts") or {}).items():
            if not target_allowed(aid):
                continue
            cost_rec = costs.get(aid) or {}
            # 公式 paid_in を優先。無ければ Zaim 推計
            if rec.get("cost_jpy") is None and cost_rec.get("cost_jpy") is not None:
                rec = {**rec, "cost_jpy": cost_rec["cost_jpy"]}
                note_extra = cost_rec.get("note")
                if note_extra:
                    rec["note"] = f"{rec.get('note') or ''}; cost:{note_extra}".strip("; ")
            sources[aid] = rec
            print(
                f"# {aid}: {rec.get('status')} "
                f"value={rec.get('value_jpy')} cost={rec.get('cost_jpy')} "
                f"{rec.get('reason') or rec.get('note') or ''}"
            )
            if not dry_run and rec.get("status") == "ok":
                save_source(
                    sb,
                    sources,
                    aid,
                    source="weekly_web",
                    cost_jpy=(
                        float(rec["cost_jpy"])
                        if rec.get("cost_jpy") is not None
                        else None
                    ),
                )
        for aid, rec in (sony_multi.get("loans") or {}).items():
            if not target_allowed(aid):
                continue
            sources[aid] = rec
            print(
                f"# {aid}: {rec.get('status')} {rec.get('reason') or rec.get('note') or ''}"
            )
            if not dry_run and rec.get("status") == "ok":
                save_source(sb, sources, aid, source="weekly_web_loan")
        # 評価が取れなくても原価だけ入れたい口座（子どもSOVANI等）
        # value=0 で上書きしない。既存評価があるときだけ cost を更新。
        fetched = set((sony_multi.get("accounts") or {}).keys())
        for aid, cost_rec in costs.items():
            if not target_allowed(aid) or aid.startswith("_") or aid in fetched:
                continue
            if cost_rec.get("cost_jpy") is None:
                continue
            try:
                prev = (
                    sb.table("portfolio_snapshots")
                    .select("value_jpy,as_of,source,note")
                    .eq("account_id", aid)
                    .order("as_of", desc=True)
                    .limit(1)
                    .execute()
                    .data
                    or []
                )
            except Exception:
                prev = []
            if not prev or prev[0].get("value_jpy") is None:
                sources[aid] = {
                    "status": "skipped",
                    "reason": (
                        f"評価未取得のため原価のみ保留 "
                        f"(推計{int(cost_rec['cost_jpy']):,}円 / {cost_rec.get('note')})"
                    ),
                    "cost_jpy": cost_rec["cost_jpy"],
                }
                print(
                    f"# {aid}: skipped cost-only保留 "
                    f"{cost_rec['cost_jpy']} ({cost_rec.get('note')})"
                )
                continue
            val = float(prev[0]["value_jpy"])
            sources[aid] = {
                "status": "ok",
                "value_jpy": val,
                "cost_jpy": cost_rec["cost_jpy"],
                "value_as_of": prev[0]["as_of"],
                "note": f"cost-update {cost_rec.get('note')}",
            }
            print(
                f"# {aid}: cost-update value={val} cost={cost_rec['cost_jpy']} "
                f"({cost_rec.get('note')})"
            )
            if not dry_run:
                # 評価は取り直していないので、元の行（元の日付・元の取得元）の原価だけを直す
                box = {aid: {**sources[aid], "note": prev[0].get("note")}}
                if not save_source(
                    sb,
                    box,
                    aid,
                    source=prev[0].get("source") or "zaim_cost_estimate",
                    cost_jpy=float(cost_rec["cost_jpy"]),
                ):
                    sources[aid] = box[aid]
        if target_allowed("sony_life_chikage") and "sony_life_chikage" not in (sony_multi.get("accounts") or {}):
            sources["sony_life_chikage"] = {
                "status": "skipped",
                "reason": "SONYLIFE_USERNAME_2 未設定または取得0件",
            }
            print("# sony_life_chikage: skipped SONYLIFE_USERNAME_2 未設定または取得0件")
        if target_allowed("sony_life_sovani") and "sony_life_sovani" not in (sony_multi.get("accounts") or {}):
            sources.setdefault(
                "sony_life_sovani",
                {
                    "status": "skipped",
                    "reason": "真治ログイン内にSOVANI契約が見つからない",
                },
            )
            print("# sony_life_sovani: skipped 契約未検出")
        return
    for aid in ("sony_life", "sony_life_chikage", "sony_life_sovani", "sony_life_policy_loan", "sony_life_chikage_policy_loan"):
        if target_allowed(aid):
            sources[aid] = dict(sony_multi)
    # サイトから取れない間だけ、手入力の値（ハガキ等）を基準日つきで残す。
    # 自動取得の結果（skipped／error）はそのまま残し、取れたことにはしない。
    for aid in (x for x in MANUAL_PREFIX if x.startswith("sony_") and target_allowed(x)):
        if not (os.environ.get(f"{MANUAL_PREFIX[aid]}_JPY") or "").strip():
            continue
        rec = collect_manual(sb, aid, dry_run=dry_run)
        saved = rec.get("status") == "ok"
        base = sources.get(aid) or {k: sony_multi.get(k) for k in ("status", "reason")}
        sources[aid] = {
            **base,
            "manual": {"saved": saved, **({} if saved else {"reason": rec.get("reason")})},
            **{k: rec[k] for k in ("value_as_of", "value_kind", "loan_basis", "stale") if k in rec},
        }
        print(f"# {aid}: manual {rec.get('status')} {rec.get('value_as_of') or rec.get('reason') or ''}")
    return


def collected_week(state: dict[str, Any]) -> str | None:
    """全体の回を済ませた ISO 週。手動の部分取り直しでは動かない。"""
    if state.get("collected_iso_week"):
        return str(state["collected_iso_week"])
    if state.get("partial_scope") or state.get("cloud_only") or int(state.get("ok") or 0) <= 0:
        return None
    return state.get("iso_week")


def week_plan(state: dict[str, Any]) -> tuple[str, list[str]]:
    """今週の進め方: full＝全部／retry＝失敗した物だけ／skip＝何もしない。"""
    if collected_week(state) != iso_week():
        return "full", []
    picked = weekly_retry_targets(state, ALL_TARGETS, today_jst().isoformat())
    return ("retry", picked) if picked else ("skip", [])


def mark_retry_attempt(state: dict[str, Any], targets: list[str]) -> None:
    for aid in targets:
        rec = (state.get("sources") or {}).get(aid)
        if not isinstance(rec, dict):
            continue
        if rec.get("status") == "error" or aid in (state.get("holdings_failed") or []):
            rec["auto_retries"] = int(rec.get("auto_retries") or 0) + 1
        rec["attempted_on"] = today_jst().isoformat()


def merge_week_context(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """自動の取り直し後も、保存確認欄が今週の全対象を照合できるよう、読み戻しの記録を引き継ぐ。"""
    checks = {t: dict(v) for t, v in (previous.get("numeric_readbacks") or {}).items()}
    for table, rows in (current.get("numeric_readbacks") or {}).items():
        checks.setdefault(table, {}).update(rows)
    return {
        **current,
        "target_ids": sorted({*(previous.get("target_ids") or []), *current.get("target_ids", [])}),
        "numeric_readbacks": checks,
    }


def holdings_failures(accounts: list[str]) -> list[str]:
    """証券内訳を今日の分として残せなかった口座。"""
    from jarvis_securities_holdings import load_snap

    saved = load_snap().get("accounts") or {}
    today = today_jst().isoformat()
    bad = []
    for aid in accounts:
        rec = saved.get(aid) or {}
        if rec.get("error") or not rec.get("funds") or rec.get("as_of") != today:
            bad.append(aid)
    return bad


def parse_args():
    ap = argparse.ArgumentParser(description="資産全体 週次収集")
    ap.add_argument("--cloud-only", action="store_true", help="Yahoo / 既存DBのみ（GHA向け）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument(
        "--sony-only",
        action="store_true",
        help="ソニー生命のみ取得（解約返戻＋Zaim払込推計）",
    )
    ap.add_argument("--only", help="Explicit comma-separated source IDs")
    ap.add_argument("--run-id", help="Reserved UUID for an explicit once-only decision")
    ap.add_argument("--retry-run", help="Retry unfinished targets from a local run ID")
    return ap.parse_args()


def _collect_main(args, run) -> int:
    if os.environ.get("JARVIS_PORTFOLIO_WEEKLY_DISABLE") == "1":
        print("# skip: JARVIS_PORTFOLIO_WEEKLY_DISABLE=1")
        return 0

    if args.sony_only:
        print(f"# portfolio_weekly sony-only {now_iso()}")
        sb = run.client
        sources: dict[str, Any] = {}
        ingest_sony(sb, sources, dry_run=args.dry_run)
        run.record(sources)
        print(json.dumps({"sony_only": True, "sources": sources}, ensure_ascii=False, default=str))
        return 0

    prev = load_state()
    auto_retry = bool(run.data.get("auto_retry"))
    # 同一 ISO 週の再実行ガード（2026-09-30）: 今週の回が済んでいれば、全部は取り直さない。
    # 失敗した物・時間外だった物だけを、次の回で取り直す（2027-01-02。認証の失敗は自動で取り直さない）。
    explicit_scope = bool(run.data.get("explicit_scope", restricted()))
    if not args.force and not args.cloud_only and not explicit_scope:
        plan, planned = week_plan(prev)
        if plan == "skip" or (auto_retry and not set(run.data["target_ids"]) <= set(planned)):
            print(
                f"# skip: already collected this ISO week {iso_week()} "
                f"(ok={prev.get('ok')} err={prev.get('error')}・再実行は --force)"
            )
            return 0
    if auto_retry:
        print(f"# auto retry: {', '.join(run.allowed)}")
        mark_retry_attempt(prev, run.allowed)
        # 途中で落ちても、同じ日に同じログインを繰り返さないよう先に残す
        save_state(prev)

    print(f"# portfolio_weekly start {now_iso()} cloud_only={args.cloud_only}")
    if args.dry_run and not args.cloud_only:
        # ブラウザを起動せず、資格情報の有無だけ報告する
        checks = {
            "sony_life": bool(
                os.environ.get("SONYLIFE_USERNAME")
                or os.environ.get("SONYLIFE_USERNAME_1")
            ),
            "sony_life_chikage": bool(os.environ.get("SONYLIFE_USERNAME_2")),
            "bloomo": bool(
                _mf_bloomo_ready()
                or os.environ.get("BLOOMO_EMAIL")
                or os.environ.get("BLOOMO_USERNAME")
                or os.environ.get("BLOOMO_LOGIN_ID")
            ),
            "prudential_life": bool(
                os.environ.get("PRUDENTIAL_VALUE_JPY")
                or (
                    not _prudential_web_fetch_disabled()
                    and os.environ.get("PRUDENTIAL_LOGIN_URL")
                    and (
                        os.environ.get("PRUDENTIAL_USERNAME_1")
                        or os.environ.get("PRUDENTIAL_USERNAME")
                    )
                )
            ),
            "prudential_life_chikage": bool(
                os.environ.get("PRUDENTIAL_CHIKAGE_VALUE_JPY")
                or (
                    not _prudential_web_fetch_disabled()
                    and os.environ.get("PRUDENTIAL_USERNAME_2")
                )
            ),
            "axa_life": _axa_vault_readable(),
            "sbi_index": True,  # Zaim「SBI 証券」正本（サイト直ログイン不要）
            "akatsuki_bond": bool(
                (
                    os.environ.get("AKATSUKI_BRANCH_CODE")
                    and os.environ.get("AKATSUKI_ACCOUNT_NUMBER")
                    and os.environ.get("AKATSUKI_LOGIN_PASSWORD")
                )
                or (FINANCE / ".env.akatsuki").is_file()
            ),
            "mhi_stock": True,
        }
        for k, ok in checks.items():
            print(f"# dry-run {k}: {'creds_ok' if ok else 'missing_creds'}")
        print(
            f"📎 資産週次 dry-run: week={iso_week()} "
            f"creds_ok={sum(1 for v in checks.values() if v)}/{len(checks)} "
            "(ブラウザ未起動)"
        )
        return 0

    sb = run.client
    sources: dict[str, Any] = {}

    jobs: list[tuple[str, Any]] = []
    if not args.cloud_only:
        jobs = [
            ("axa_life", fetch_axa),
            ("sbi_index", fetch_sbi),
            ("mhi_stock", fetch_mhi_zaim),
            ("akatsuki_bond", fetch_akatsuki),
            ("bloomo", fetch_bloomo),
        ]

    jobs = [(aid, fn) for aid, fn in jobs if target_allowed(aid)]

    # プルデンシャルも Web 一括 → 失敗時のみ手登録
    if not args.cloud_only and any(target_allowed(x) for x in PORTFOLIO_IDS if x.startswith("prudential_")):
        try:
            pru_multi = fetch_prudential_by_account()
        except Exception as exc:
            pru_multi = {"status": "error", "reason": str(exc)[:300]}
        pru_ids = (
            "prudential_life",
            "prudential_life_chikage",
            "prudential_life_policy_loan",
            "prudential_life_chikage_policy_loan",
        )
        if pru_multi.get("status") == "ok":
            for aid, rec in (pru_multi.get("accounts") or {}).items():
                if not target_allowed(aid):
                    continue
                sources[aid] = rec
                print(
                    f"# {aid}: {rec.get('status')} {rec.get('reason') or rec.get('note') or ''}"
                )
                if not args.dry_run and rec.get("status") == "ok":
                    save_source(sb, sources, aid, source="weekly_web")
            for aid, rec in (pru_multi.get("loans") or {}).items():
                if not target_allowed(aid):
                    continue
                sources[aid] = rec
                print(
                    f"# {aid}: {rec.get('status')} {rec.get('reason') or rec.get('note') or ''}"
                )
                if not args.dry_run and rec.get("status") == "ok":
                    save_source(sb, sources, aid, source="weekly_web_loan")
        else:
            print(
                f"# prudential_web: {pru_multi.get('status')} "
                f"{pru_multi.get('reason') or ''}"
            )
            for aid in pru_ids:
                if not target_allowed(aid):
                    continue
                rec = collect_manual(sb, aid, dry_run=args.dry_run)
                sources[aid] = rec
                print(
                    f"# {aid}: {rec.get('status')} {rec.get('reason') or rec.get('note') or ''}"
                    + (f" 基準日={rec['value_as_of']}{' 古い' if rec.get('stale') else ''}"
                       if rec.get("value_as_of") else "")
                )

    for account_id, fn in jobs:
        # 同週で一度成功済みの口座は再取得しない（あかつき OTP 連打・Bloomo 競合防止）
        # bloomo が落ち続けて catchup が繰り返されても、成功済み akatsuki を壊さない
        if (
            not args.force
            and not restricted()
            and prev.get("iso_week") == iso_week()
            and account_id in ("akatsuki_bond",)
        ):
            prior = (prev.get("sources") or {}).get(account_id) or {}
            if prior.get("status") == "ok" and prior.get("value_jpy") is not None:
                sources[account_id] = {
                    **prior,
                    "note": f"{prior.get('note') or ''} · reused same-week ok".strip(" ·"),
                }
                print(
                    f"# {account_id}: reuse same-week ok "
                    f"{int(prior['value_jpy']):,}円",
                    flush=True,
                )
                # 取れた日の行が DB にある。前の値を今日の日付で書き直さない
                continue
        try:
            rec = fn()
        except Exception as exc:
            rec = rec_from_exc(exc)
        sources[account_id] = rec
        print(f"# {account_id}: {rec.get('status')} {rec.get('reason') or rec.get('note') or ''}")

        if args.dry_run or rec.get("status") != "ok":
            continue
        saved = save_source(
            sb,
            sources,
            account_id,
            source=(
                "zaim"
                if account_id in ("mhi_stock", "sbi_index")
                or rec.get("source") == "zaim"
                else "weekly_web"
            ),
            cost_jpy=(
                float(rec["cost_jpy"])
                if account_id == "akatsuki_bond" and rec.get("cost_jpy") is not None
                else None
            ),
        )
        if saved and account_id == "akatsuki_bond":
            try:
                upsert_akatsuki_holding(sb, rec)
            except Exception as exc:
                print(f"# akatsuki holdings: {exc}", file=sys.stderr)

    # ソニーは他サイトのあと（9:00 開店直後の混雑回避）
    if not args.cloud_only and any(target_allowed(x) for x in ALL_TARGETS if x.startswith("sony_")):
        ingest_sony(sb, sources, dry_run=args.dry_run)

    # 保険配分ビュー（スクレイプは fetch_axa 内で実施済み。ここでは表示用 merge）
    if not args.cloud_only and not restricted():
        try:
            alloc_script = REPO / "scripts" / "jarvis_insurance_allocations.py"
            out = subprocess.run(
                [py_exe(), str(alloc_script), "--skip-web"],
                capture_output=True,
                text=True,
                timeout=60,
                cwd=str(REPO),
            )
            if out.stdout.strip():
                print(out.stdout.rstrip())
            if out.stderr.strip():
                print(out.stderr.rstrip(), file=sys.stderr)
        except Exception as exc:
            print(f"# insurance_allocations: {exc}", file=sys.stderr)

    # 証券内訳（SBI=Zaim／Bloomo=MF。失敗しても週次本体は継続）
    hold_ids = [a for a in ("sbi_index", "bloomo") if not restricted() or (auto_retry and a in run.allowed)]
    holdings_failed = [a for a in (prev.get("holdings_failed") or []) if auto_retry and a not in hold_ids]
    if not args.cloud_only and not args.dry_run and hold_ids:
        only = {("sbi_index",): ["--sbi-only"], ("bloomo",): ["--bloomo-only"]}.get(tuple(hold_ids), [])
        try:
            hold_script = REPO / "scripts" / "jarvis_securities_holdings.py"
            out = subprocess.run(
                [py_exe(), str(hold_script), "--push-db", *only],
                capture_output=True,
                text=True,
                timeout=300,
                cwd=str(REPO),
            )
            if out.stdout.strip():
                print(out.stdout.rstrip())
            if out.stderr.strip():
                print(out.stderr.rstrip(), file=sys.stderr)
            holdings_failed += holdings_failures(hold_ids)
            if "supabase FAIL" in (out.stderr or ""):
                holdings_failed = sorted({*holdings_failed, *hold_ids})
        except Exception as exc:
            print(f"# securities_holdings: {exc}", file=sys.stderr)
            holdings_failed = sorted({*holdings_failed, *hold_ids})

    # 流動性・週次家計（銀行残高＋収支要約）
    if not args.cloud_only and not args.dry_run and target_allowed("liquidity_weekly"):
        try:
            liq_script = REPO / "scripts" / "jarvis_liquidity_weekly.py"
            out = subprocess.run(
                [py_exe(), str(liq_script), "--json"],
                capture_output=True,
                text=True,
                timeout=240,
                cwd=str(REPO),
            )
            if out.stdout.strip():
                print(out.stdout.rstrip())
            if out.stderr.strip():
                print(out.stderr.rstrip(), file=sys.stderr)
            sources["liquidity_weekly"] = {
                "status": "ok" if out.returncode == 0 else "error",
                "reason": f"exit={out.returncode}",
            }
            if out.returncode == 0:
                try:
                    child = json.loads(out.stdout)
                    checks = child['numeric_readbacks']
                    if not isinstance(checks, dict) or not checks or any(not isinstance(v, dict) or v.get('status') not in ('verified','not_collected') for v in checks.values()):
                        raise ValueError()
                    run.data.setdefault('numeric_readbacks', {})['liquidity_snapshots'] = checks
                    run.persist()
                    if any(v.get('status') != 'verified' for v in checks.values()):
                        sources['liquidity_weekly'] = {'status':'error','reason':'liquidity_partially_uncollected'}
                except (ValueError, KeyError, TypeError):
                    sources['liquidity_weekly'] = {'status': 'error', 'reason': 'liquidity_readback_unverified'}
        except Exception as exc:
            sources["liquidity_weekly"] = {"status": "error", "reason": str(exc)[:300]}
            print(f"# liquidity_weekly: {exc}", file=sys.stderr)

    if not args.dry_run and target_allowed("tachibana_trade"):
        collect_tachibana_and_paper(sb, sources)

    if restricted() and prev.get('iso_week') == iso_week():
        for operation, origin in (('akatsuki_zaim', 'akatsuki_bond'), ('bloomo_zaim', 'bloomo')):
            old = (prev.get('sources') or {}).get(origin) or {}
            note = str(old.get('note') or '').lower()
            if target_allowed(operation) and not target_allowed(origin) and old.get('status') == 'ok' and old.get('value_jpy') is not None and not any(x in note for x in ('manual', 'preserved', 'reused', 'cost-update')):
                sources[origin] = {**old, 'status': 'ok', 'note': 'reused same-week observation for propagation only'}

    if (
        not args.cloud_only
        and not args.dry_run
        and target_allowed("akatsuki_zaim")
        and sources.get("akatsuki_bond", {}).get("status") == "ok"
    ):
        zaim_script = REPO / "scripts" / "jarvis_zaim_akatsuki_weekly.py"
        try:
            zrc = subprocess.run(
                [
                    py_exe(),
                    str(zaim_script),
                    "--skip-fetch",
                    "--value",
                    str(int(sources["akatsuki_bond"]["value_jpy"])),
                    "--apply",
                    "--yes",
                    "--headless",
                ],
                cwd=str(REPO),
                timeout=480,  # 登録前後の一覧読み込みと集計除外の確認を含む
                check=False,
                capture_output=True,
                text=True,
            )
            if zrc.stdout:
                print(zrc.stdout.rstrip())
            reason = f"exit={zrc.returncode}"
            if zrc.returncode != 0:
                err = (zrc.stderr or zrc.stdout or "").strip().splitlines()
                if err:
                    reason = err[-1][:300]
                if zrc.stderr:
                    print(zrc.stderr.rstrip(), file=sys.stderr)
            sources["akatsuki_zaim"] = {
                "status": "ok" if zrc.returncode == 0 else "error",
                "reason": reason,
            }
        except Exception as exc:
            sources["akatsuki_zaim"] = {"status": "error", "reason": str(exc)[:300]}
        print(
            f"# akatsuki_zaim: {sources['akatsuki_zaim'].get('status')} "
            f"{sources['akatsuki_zaim'].get('reason')}"
        )

    if (
        not args.cloud_only
        and not args.dry_run
        and target_allowed("bloomo_zaim")
        and sources.get("bloomo", {}).get("status") == "ok"
    ):
        zaim_script = REPO / "scripts" / "jarvis_zaim_bloomo_weekly.py"
        try:
            zrc = subprocess.run(
                [
                    py_exe(),
                    str(zaim_script),
                    "--skip-fetch",
                    "--value",
                    str(int(sources["bloomo"]["value_jpy"])),
                    "--apply",
                    "--yes",
                    "--headless",
                ],
                cwd=str(REPO),
                timeout=480,  # 登録前後の一覧読み込みと集計除外の確認を含む
                check=False,
                capture_output=True,
                text=True,
            )
            if zrc.stdout:
                print(zrc.stdout.rstrip())
            reason = f"exit={zrc.returncode}"
            if zrc.returncode != 0:
                err = (zrc.stderr or zrc.stdout or "").strip().splitlines()
                if err:
                    reason = err[-1][:300]
                if zrc.stderr:
                    print(zrc.stderr.rstrip(), file=sys.stderr)
            sources["bloomo_zaim"] = {
                "status": "ok" if zrc.returncode == 0 else "error",
                "reason": reason,
            }
        except Exception as exc:
            sources["bloomo_zaim"] = {"status": "error", "reason": str(exc)[:300]}
        print(
            f"# bloomo_zaim: {sources['bloomo_zaim'].get('status')} "
            f"{sources['bloomo_zaim'].get('reason')}"
        )

    # 同週の並行再実行で、一度成功した口座を error で上書きしない
    # （あかつき OTP 競合など。--force 時は上書きする）
    if not args.force and (auto_retry or not restricted()) and prev.get("iso_week") == iso_week():
        for aid, old in (prev.get("sources") or {}).items():
            if not isinstance(old, dict):
                continue
            new = sources.get(aid)
            if (
                old.get("status") == "ok"
                and isinstance(new, dict)
                and new.get("status") == "error"
            ):
                sources[aid] = {
                    **old,
                    "note": (
                        f"{old.get('note') or ''} · preserved "
                        f"(later error: {str(new.get('reason') or '')[:80]})"
                    ).strip(" ·"),
                }
                print(
                    f"# {aid}: keep prior ok (same week; later run failed)",
                    flush=True,
                )

    for aid in run.allowed:
        sources.setdefault(aid, {"status": "skipped", "reason": "not_collected_or_dependency_missing"})
    run.record(sources)
    for aid, rec in list(sources.items()):
        if aid not in run.allowed and aid not in run.data["decision_context"]["held_targets"] and aid not in run.data["decision_context"]["excluded_targets"]:
            sources[aid] = {**rec, "status": "reference", "reason": "not_requested_this_run"}
    for aid in run.data['decision_context']['held_targets']:
        sources[aid] = {"status": "skipped", "reason": "owner_judgment_required"}
    for aid in run.data['decision_context']['excluded_targets']:
        sources[aid] = {"status": "skipped", "reason": "owner_decision_excluded"}
    if restricted():
        for aid, old in (prev.get('sources') or {}).items():
            if aid in run.data["target_ids"] or not isinstance(old, dict):
                continue
            same_week = prev.get("iso_week") == iso_week()
            # 今週の失敗は、別の物だけを取り直しても失敗のまま残す（参考値に化けさせない）
            if same_week and (auto_retry or old.get("status") in ("error", "skipped")):
                sources[aid] = old
            elif aid not in sources:
                sources[aid] = {**old, "status": "reference", "reason": "not_requested_this_run"}
    if not args.dry_run:
        today = today_jst().isoformat()
        for aid in run.allowed:
            before = (prev.get("sources") or {}).get(aid) if auto_retry else None
            sources[aid] = {**sources[aid], "attempted_on": today}
            if isinstance(before, dict) and before.get("auto_retries"):
                sources[aid]["auto_retries"] = before["auto_retries"]
    ok_n = sum(1 for r in sources.values() if r.get("status") == "ok")
    err_n = sum(1 for r in sources.values() if r.get("status") == "error")
    skip_n = sum(1 for r in sources.values() if r.get("status") == "skipped")
    hours_skip = any(is_hours_skip(r) for r in sources.values())
    last_ok = err_n == 0 and ok_n > 0
    full_ok = (not args.cloud_only) and not restricted() and bool(run.data["results"]) and all(v == "ok" for v in run.data["results"].values())

    payload = {
        **prev,
        "iso_week": iso_week(),
        "partial_scope": bool(prev.get("partial_scope")) if auto_retry else restricted(),
        "collected_iso_week": (
            iso_week() if ok_n > 0 and not args.cloud_only
            and not explicit_scope else collected_week(prev)
        ),
        "holdings_failed": holdings_failed if auto_retry or not restricted() else prev.get("holdings_failed", []),
        "asset_618": (
            merge_week_context(prev.get("asset_618") or {}, current_metadata())
            if auto_retry else current_metadata()
        ),
        "cloud_only": args.cloud_only,
        "ok": ok_n,
        "error": err_n,
        "skipped": skip_n,
        "hours_skip": hours_skip if not args.cloud_only else prev.get("hours_skip"),
        "sources": sources,
        "last_success_at": now_iso() if last_ok else prev.get("last_success_at"),
        "last_ok": last_ok,
        "last_iso_week": iso_week() if last_ok else prev.get("last_iso_week"),
        "last_full_ok": full_ok if not args.cloud_only else prev.get("last_full_ok"),
        "last_full_iso_week": iso_week() if full_ok else prev.get("last_full_iso_week"),
        "last_full_at": now_iso() if full_ok else prev.get("last_full_at"),
        "finished_at": now_iso(),
    }

    if not args.dry_run:
        try:
            write_review(sb, sources)
            upsert_sync_meta(sb, payload)
        except Exception as exc:
            abort_on_quota(exc)
            raise
        save_state(payload)

    print(
        f"📎 資産週次: week={iso_week()} ok={ok_n} skipped={skip_n} error={err_n} "
        f"last_ok={last_ok} last_full_ok={full_ok}"
    )
    # 部分の取り直しは、頼まれた物の成否で返す（前からの失敗は state と件数に残る）
    failed = sum(1 for aid in run.allowed if sources[aid].get("status") == "error") if restricted() else err_n
    return 0 if failed == 0 else 1


ALL_TARGETS = tuple(dict.fromkeys((*PORTFOLIO_IDS, *OPERATIONS,
    'sony_life_policy_loan', 'sony_life_chikage_policy_loan')))


def main() -> int:
    args = parse_args()
    try:
        if sum(bool(x) for x in (args.only, args.retry_run, args.sony_only)) > 1:
            raise Blocked('choose_one_scope')
        if args.retry_run and args.force:
            raise Blocked('retry_does_not_accept_force')
        targets = (retry_targets(args.retry_run, 'weekly') if args.retry_run else
                   args.only.split(',') if args.only else
                   [x for x in ALL_TARGETS if x.startswith('sony_')] if args.sony_only else
                   ['tachibana_trade'] if args.cloud_only else list(ALL_TARGETS))
        if not targets or any(x not in ALL_TARGETS for x in targets):
            raise Blocked('unknown_or_empty_target_scope')
        if args.cloud_only and any(x != 'tachibana_trade' for x in targets):
            raise Blocked('target_unavailable_in_cloud_mode')
        load_private_env()
        if os.environ.get('JARVIS_PORTFOLIO_WEEKLY_DISABLE') == '1':
            print('# disabled'); return 0
        auto_retry = False
        if not (args.only or args.retry_run or args.sony_only or args.cloud_only or args.force or args.dry_run):
            plan, picked = week_plan(load_state())
            if plan == 'retry':
                targets, auto_retry = picked, True
        client = None if args.dry_run else sb_client()
        with Run('weekly', targets, client, preview=args.dry_run, retry_of=args.retry_run, run_id=args.run_id) as run:
            run.data['explicit_scope'] = bool(args.only or args.retry_run or args.sony_only)
            run.data['auto_retry'] = auto_retry
            run.data['restricted'] = bool(run.data['explicit_scope'] or auto_retry or
                run.data['decision_context']['held_targets'] or run.data['decision_context']['excluded_targets'])
            if args.dry_run:
                print(json.dumps({'preview': True, 'target_ids': run.allowed, **current_metadata()}))
                return 0
            if not run.allowed:
                print('# no executable targets; owner judgment or exclusion')
                return 2 if run.data['decision_context']['held_targets'] else 0
            rc = _collect_main(args, run)
            print(json.dumps({'asset_618': current_metadata(), 'run_status_pending': True}))
            return rc if rc else (2 if run.data['decision_context']['held_targets'] else 0)
    except (Busy, Blocked) as exc:
        print('# asset618: ' + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        abort_on_quota(exc)
        raise
