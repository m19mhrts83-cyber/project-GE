#!/usr/bin/env python3
"""流動性・週次家計サマリーを Zaim から取り、Supabase に積む。

  - liquidity_snapshots: 銀行／現金／電子マネー残高
  - cashflow_week_summaries: その週の収入・支出・クレジット支出（要約）

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_liquidity_weekly.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_liquidity_weekly.py --json
"""
from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from jarvis_trade_common import REPO, sb_client, today_jst

FINANCE = REPO / "215_kamiooya" / "C1_cursor" / "finance" / "zaim_budget_sync"
sys.path.insert(0, str(FINANCE))
sys.path.insert(0, str(REPO / "scripts"))


YEN_INLINE = re.compile(
    r"(?:[¥￥]\s*(-?[0-9]{1,3}(?:,[0-9]{3})+|-?[0-9]+)|(-?[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)円)"
)


def week_start(d: date | None = None) -> date:
    d = d or today_jst()
    return d - timedelta(days=d.weekday())


def week_end(d: date | None = None) -> date:
    return week_start(d) + timedelta(days=6)


def _parse_yen_near(label: str, text: str) -> int | None:
    """ラベル直後〜同一行／次行の円額を拾う。"""
    for ln in (text or "").splitlines():
        if label not in ln:
            continue
        m = YEN_INLINE.search(ln)
        if m:
            raw = m.group(1) or m.group(2)
            return int(raw.replace(",", ""))
    # 次行パターン
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for i, ln in enumerate(lines):
        if label in ln and i + 1 < len(lines):
            m = YEN_INLINE.search(lines[i + 1])
            if m:
                raw = m.group(1) or m.group(2)
                return int(raw.replace(",", ""))
    return None


def _plain_account_name(name: str) -> str:
    """先頭の印（★など）と空白を除いた口座名。完全一致の判定に使う。"""
    return re.sub(r"^[★☆\s]+", "", name or "").strip()


def match_balances(
    zaim_accounts: list[dict[str, Any]],
    liquidity_rows: list[dict[str, Any]],
    unresolved: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """liquidity_accounts の照合語（zaim_match）で Zaim の口座を1つに決める。

    決め方（残高の大小では決めない）:
      1. 照合語と口座名が完全一致（先頭の ★ と空白は無視）→ その口座。
      2. 照合語を含む口座がちょうど1つ → その口座。
      3. 照合語を含む口座が複数 → 選ばず「未確定」。unresolved に理由を積む。
      4. すでに別の行が使った口座に当たる行 → 同じく未確定（同じ口座を二重に数えない）。
    未確定の行は残高を書かない。照合語を一意な語に直すまで「未取得」のまま見える。
    unresolved には口座IDと件数だけを積む（口座名は出力に残さない）。
    """
    hits: list[dict[str, Any]] = []
    used_zaim: dict[str, str] = {}
    for liq in liquidity_rows:
        if not liq.get("active", True):
            continue
        needle = (liq.get("zaim_match") or liq.get("name") or "").strip()
        if not needle:
            continue
        found = [za for za in zaim_accounts if needle in za["name"]]
        exact = [za for za in found if _plain_account_name(za["name"]) == _plain_account_name(needle)]
        if exact:
            found = exact[:1]
        if not found:
            continue
        if len(found) > 1:
            if unresolved is not None:
                unresolved.append(
                    {
                        "account_id": liq["id"],
                        "reason": "multiple_candidates",
                        "candidate_count": len(found),
                    }
                )
            continue
        best = found[0]
        owner = used_zaim.get(best["name"])
        if owner is not None:
            if unresolved is not None:
                unresolved.append(
                    {
                        "account_id": liq["id"],
                        "reason": "already_used",
                        "candidate_count": 1,
                        "used_by": owner,
                    }
                )
            continue
        used_zaim[best["name"]] = liq["id"]
        hits.append(
            {
                "account_id": liq["id"],
                "name": liq["name"],
                "zaim_name": best["name"],
                "balance_jpy": int(best["value_jpy"]),
                "kind": liq["kind"],
            }
        )
    return hits


def scrape_zaim(*, headless: bool) -> tuple[list[dict[str, Any]], dict[str, Any], str]:
    """口座一覧 + 週次収支テキストを1セッションで取得。"""
    import jarvis_zaim_mhi_balance as zaim_acc
    import zaim_budget_apply as zaim
    from playwright.sync_api import sync_playwright

    ws = week_start()
    we = min(week_end(), today_jst())
    with sync_playwright() as pw:
        browser, ctx, _ = zaim.open_browser_context(
            pw,
            headless=headless,
            connect_cdp=None,
            storage_state=zaim.STORAGE_STATE,
        )
        page = zaim.get_work_page(ctx)
        zaim.ensure_logged_in(
            page,
            email=zaim.DEFAULT_LOGIN_EMAIL,
            password=zaim.DEFAULT_LOGIN_PASSWORD,
            google_email=zaim.DEFAULT_GOOGLE_EMAIL,
            login_method="email",
            manual=False,
        )
        texts: list[str] = []
        for url in ("https://zaim.net/home", "https://zaim.net/accounts"):
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(2000)
            texts.append(page.inner_text("body") or "")

        # 期間一覧（週）
        list_urls = [
            f"https://zaim.net/list?start_date={ws.isoformat()}&end_date={we.isoformat()}",
            f"https://zaim.net/money?start_date={ws.isoformat()}&end_date={we.isoformat()}",
            "https://zaim.net/list",
        ]
        cashflow_text = ""
        for url in list_urls:
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(2500)
                cashflow_text = page.inner_text("body") or ""
                if any(k in cashflow_text for k in ("収入", "支出", "支払", "入金")):
                    break
            except Exception:
                continue

        zaim.save_storage_state(ctx)
        if browser:
            browser.close()

    merged: dict[str, dict[str, Any]] = {}
    for t in texts:
        # 残高の記録なので、マイナスや少額の口座も落とさない（落とすと「未取得」になる）
        for acc in zaim_acc.parse_accounts_from_text(t, all_balances=True):
            prev = merged.get(acc["name"])
            if not prev or acc["value_jpy"] > prev["value_jpy"]:
                merged[acc["name"]] = acc

    income = _parse_yen_near("収入", cashflow_text)
    expense = _parse_yen_near("支出", cashflow_text)
    if expense is None:
        expense = _parse_yen_near("支払総額", cashflow_text) or _parse_yen_near(
            "使った総額", cashflow_text
        )
    # クレジット: 「カード」ラベル付近、または支出の内クレジット言及
    credit = _parse_yen_near("クレジットカード", cashflow_text)
    if credit is None:
        credit = _parse_yen_near("カード", cashflow_text)

    note_parts = [f"week {ws.isoformat()}〜{we.isoformat()}"]
    if income is None and expense is None:
        note_parts.append("収支ラベル未検出（残高のみ）")
    if credit is None:
        note_parts.append("クレジット支出は未検出")

    cashflow = {
        "week_start": ws.isoformat(),
        "income_jpy": income,
        "expense_jpy": expense,
        "credit_spend_jpy": credit,
        "note": "; ".join(note_parts),
        "source": "zaim",
    }
    return list(merged.values()), cashflow, texts[0][:500]


def upsert_liquidity(sb: Any, hits: list[dict[str, Any]], as_of: str, *, readbacks: dict | None = None) -> int:
    n = 0
    from jarvis_asset_618_readback import verify_snapshot
    for h in hits:
        row = {"account_id": h["account_id"], "as_of": as_of,
               "balance_jpy": h["balance_jpy"], "source": "zaim",
               "note": f"Zaim {h['zaim_name']}"}
        sb.table("liquidity_snapshots").upsert(row, on_conflict="account_id,as_of").execute()
        check = verify_snapshot(sb, "liquidity_snapshots", row)
        if readbacks is not None:
            readbacks[h['account_id']] = check
        n += 1
    return n


def upsert_cashflow(sb: Any, cashflow: dict[str, Any]) -> None:
    sb.table("cashflow_week_summaries").upsert(
        {
            "week_start": cashflow["week_start"],
            "income_jpy": cashflow.get("income_jpy"),
            "expense_jpy": cashflow.get("expense_jpy"),
            "credit_spend_jpy": cashflow.get("credit_spend_jpy"),
            "note": cashflow.get("note"),
            "source": cashflow.get("source") or "zaim",
            "updated_at": today_jst().isoformat() + "T00:00:00+09:00",
        },
        on_conflict="week_start",
    ).execute()


def main() -> int:
    ap = argparse.ArgumentParser(description="流動性・週次家計 → Supabase")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()

    sb = None if args.dry_run else sb_client()
    as_of = today_jst().isoformat()

    liq_rows: list[dict[str, Any]] = []
    if sb is not None:
        liq_rows = (
            sb.table("liquidity_accounts")
            .select("id, name, kind, zaim_match, active, sort_order")
            .eq("active", True)
            .order("sort_order")
            .execute()
            .data
            or []
        )
    else:
        # dry-run 用の最小シード
        liq_rows = [
            {
                "id": "smbc_kariya",
                "name": "三井住友銀行 刈谷",
                "kind": "bank",
                "zaim_match": "三井住友銀行 刈谷",
                "active": True,
            },
            {
                "id": "wallet",
                "name": "お財布",
                "kind": "cash",
                "zaim_match": "お財布",
                "active": True,
            },
        ]

    try:
        # Zaim 側のログイン等の表示は stderr へ。stdout は --json の1件だけにする
        # （混ざると週次の親が読めず、保存確認が毎回エラーになる）
        with contextlib.redirect_stdout(sys.stderr):
            zaim_accounts, cashflow, _ = scrape_zaim(headless=not args.headed)
    except Exception as exc:
        err = {"status": "error", "reason": str(exc)[:400]}
        print(json.dumps(err, ensure_ascii=False) if args.json else f"# FAIL {err['reason']}")
        return 1

    unresolved: list[dict[str, Any]] = []
    hits = match_balances(zaim_accounts, liq_rows, unresolved)
    for u in unresolved:
        print(
            f"# WARN liquidity: 照合が曖昧で未確定 id={u['account_id']} ({u['reason']}) "
            f"候補{u['candidate_count']}件 — liquidity_accounts.zaim_match を一意な語に直す",
            file=sys.stderr,
        )
    # カードは残高0でもヒットしなければスキップ（支出は cashflow 側）
    bank_hits = [h for h in hits if h["kind"] in ("bank", "cash", "emoney")]

    out = {
        "status": "ok",
        "as_of": as_of,
        "matched": len(bank_hits),
        "balances": bank_hits,
        "unresolved": unresolved,
        "cashflow": cashflow,
        "dry_run": args.dry_run,
    }

    if not args.dry_run and sb is not None:
        readbacks: dict = {r["id"]: {"status": "not_collected"} for r in liq_rows if r.get("kind") in ("bank","cash","emoney")}
        n = upsert_liquidity(sb, bank_hits, as_of, readbacks=readbacks)
        out["numeric_readbacks"] = readbacks
        upsert_cashflow(sb, cashflow)
        out["upserted_balances"] = n
        print(
            f"# liquidity: upserted={n} cashflow "
            f"in={cashflow.get('income_jpy')} out={cashflow.get('expense_jpy')} "
            f"credit={cashflow.get('credit_spend_jpy')}",
            file=sys.stderr,
        )

    if args.json:
        print(json.dumps(out, ensure_ascii=False))
    else:
        print("📎 流動性週次")
        for h in bank_hits[:15]:
            print(f"- {h['name']}: {h['balance_jpy']:,}円 ← {h['zaim_name']}")
        cf = cashflow
        print(
            f"- 週次収支 ({cf['week_start']}): "
            f"収入 {cf.get('income_jpy') if cf.get('income_jpy') is not None else '—'} / "
            f"支出 {cf.get('expense_jpy') if cf.get('expense_jpy') is not None else '—'} / "
            f"クレカ {cf.get('credit_spend_jpy') if cf.get('credit_spend_jpy') is not None else '—'}"
        )
        if cf.get("note"):
            print(f"  note: {cf['note']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
