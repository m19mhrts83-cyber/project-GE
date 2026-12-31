#!/usr/bin/env python3
"""Zaim（財務）の口座残高から、持株会の評価額を1件読む。

何をする物か
------------
毎月の買い足しがあると「口数 × 終値」では追えないので、Zaim に連携した口座の評価額を正とする。
Zaim のホームと口座の画面を開き、「口座名 → 残高」を拾って、口座名の一致する1件を返す（複数なら残高の大きい方）。
Zaim の記録・口座は書き換えない。--match で他の口座にも使える。

使い方
------
  cd <リポ> && set -a && source .env.jarvis_private && set +a
  PY=~/selenium_env/venv/bin/python   # playwright の入った Python
  $PY scripts/jarvis_zaim_mhi_balance.py --json            # 評価額を JSON 1行で（付けなくても同じ）
  $PY scripts/jarvis_zaim_mhi_balance.py --list            # 読めた口座名と残高を並べる（口座名の突合用）
  $PY scripts/jarvis_zaim_mhi_balance.py --match "口座X"   # 口座名をその場で変える
  $PY scripts/jarvis_zaim_mhi_balance.py --dry-run         # ログインせず、効いている設定だけ表示

呼び出し元: scripts/jarvis_portfolio_weekly.py（--json）、scripts/jarvis_zaim_sbi_balance.py（--match・--label）、
scripts/jarvis_liquidity_weekly.py（parse_accounts_from_text だけを使う）。

出力:
- 標準出力に {"status": "ok", "value_jpy": …, "account": …, "note": …, "source": "zaim"}。途中経過は標準エラー。
  残高が入るので、公開の場所へ貼らない。
- 終了コード: 0=読めた・--dry-run／1=ログインや画面の読取に失敗（理由は標準エラー）／2=口座が見つからない・引数の誤り

設定（環境変数。見本は config/jarvis_zaim_mhi_balance.example.env）
-------------------------------------------------------------------
- ZAIM_MHI_ACCOUNT_MATCH  Zaim の口座名に含まれる語（任意・カンマ区切り。既定は DEFAULT_MATCH）。--match が優先
- ZAIM_MHI_LABEL          見つからない時の文に出す呼び名（任意。既定 持株）。--label が優先
- ログインは zaim_budget_sync（zaim_budget_apply.py）と共用: ZAIM_LOGIN_EMAIL・ZAIM_PASSWORD。
  ブラウザの種類は ZAIM_BROWSER_CHANNEL。ログイン済み状態は同フォルダの .zaim_storage_state.json を読み、更新する。
  秘密の値は表示しない。

画面（headless）:
- 既定で画面なし（Playwright の headless。Selenium もキーチェーンも使わない。selenium_env は共用の Python 環境の名前）。
  --headed は、ログインの様子を目で見たい時だけ。
- Zaim が追加の本人確認を求めた時は、画面なしでは越えられず終了コード1になる。

テスト: python -m unittest scripts/tests/test_jarvis_zaim_mhi_balance.py（ネット・画面・ログインなし）
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

FINANCE = Path(__file__).resolve().parents[1] / "215_kamiooya" / "C1_cursor" / "finance" / "zaim_budget_sync"
sys.path.insert(0, str(FINANCE))

DEFAULT_MATCH = "持株,マイ・ターゲット,マイターゲット"
DEFAULT_LABEL = "持株"
ACCOUNT_URLS = (
    "https://zaim.net/home",
    "https://zaim.net/accounts",
)
YEN_LINE_RE = re.compile(r"^[¥￥]\s*(-?[0-9]{1,3}(?:,[0-9]{3})+|-?[0-9]+)$")
YEN_INLINE_RE = re.compile(
    r"(?:[¥￥]\s*(-?[0-9]{1,3}(?:,[0-9]{3})+|-?[0-9]+)|(-?[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)円)"
)
SKIP_NAMES = {
    "現在 の残高",
    "現在の残高",
    "合計：",
    "使った総額",
    "予算の残り",
    "記録数",
    "記録日数",
    "連続記録",
    "内訳",
    "現金",
    "電子マネー",
    "未分類",
    "証券",
    "ポイント",
}


def match_needles(override: str | None = None) -> list[str]:
    """引数 → 環境変数 → 既定。空白だけの値は未設定とみなす。"""
    raw = (override or "").strip() or (os.environ.get("ZAIM_MHI_ACCOUNT_MATCH") or "").strip() or DEFAULT_MATCH
    return [x.strip() for x in raw.split(",") if x.strip()]


def resolve_label(label: str = "", match: str = "") -> str:
    """--label → --match の最初の語 → 環境変数 → 既定。"""
    return (
        label.strip()
        or match.split(",")[0].strip()
        or (os.environ.get("ZAIM_MHI_LABEL") or "").strip()
        or DEFAULT_LABEL
    )


def _is_account_name(name: str) -> bool:
    if not name or len(name) >= 80:
        return False
    if name.startswith("●") or name.startswith("■"):
        return False
    if name.endswith("円") or name.startswith("¥") or name.startswith("￥"):
        return False
    if name in SKIP_NAMES or name.startswith("合計"):
        return False
    return True


def parse_accounts_from_text(
    text: str, *, all_balances: bool = False, mark_duplicates: bool = False
) -> list[dict[str, Any]]:
    """画面テキストから「口座名 → 残高」を拾う。

    既定は 1,000 円以上だけ（評価額の取得で雑音を避ける）。
    all_balances=True は、口座名の次の行が金額だけの行なら、マイナス・0・少額も残高として拾う。
    mark_duplicates=True は、同じ名前の行が2件以上ある口座に row_count（行の件数）を付ける（既定は付けない＝従来の形）。
    """
    rows: list[dict[str, Any]] = []
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    i = 0
    while i < len(lines):
        name = lines[i]
        yen: int | None = None
        balance_line = False
        if i + 1 < len(lines):
            m = YEN_LINE_RE.match(lines[i + 1])
            if m:
                yen = int(m.group(1).replace(",", ""))
                balance_line = True
        if yen is None:
            m2 = YEN_INLINE_RE.search(name)
            if not m2 and i + 1 < len(lines):
                m2 = YEN_INLINE_RE.search(lines[i + 1])
            if m2:
                raw = m2.group(1) or m2.group(2)
                yen = int(raw.replace(",", ""))
        if yen is not None and (yen >= 1000 or (all_balances and balance_line)) and _is_account_name(name):
            rows.append({"name": name, "value_jpy": yen})
        i += 1
    best: dict[str, dict[str, Any]] = {}
    seen: dict[str, int] = {}
    for r in rows:
        seen[r["name"]] = seen.get(r["name"], 0) + 1
        prev = best.get(r["name"])
        if not prev or r["value_jpy"] > prev["value_jpy"]:
            best[r["name"]] = r
    # mark_duplicates の時だけ、同じ名前の行が同じ画面に2件以上ある口座に row_count を付ける（切り詰められた名前が重なった口座の見分け用。
    # 残高は従来どおり大きい方を残す。使う側が「どちらか分からない」と扱えるように件数だけ渡す）
    if mark_duplicates:
        for name, n in seen.items():
            if n > 1:
                best[name]["row_count"] = n
    return list(best.values())


def pick_mhi(accounts: list[dict[str, Any]], needles: list[str]) -> dict[str, Any] | None:
    hits = []
    for acc in accounts:
        name = acc["name"]
        if any(n in name for n in needles):
            hits.append(acc)
    if not hits:
        return None
    hits.sort(key=lambda x: x["value_jpy"], reverse=True)
    return hits[0]


def scrape(headless: bool) -> tuple[list[dict[str, Any]], str]:
    # 読み取りだけ使う呼び出し元・--help・--dry-run が playwright なしでも動くよう、ここで読み込む
    import zaim_budget_apply as zaim
    from playwright.sync_api import sync_playwright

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
        for url in ACCOUNT_URLS:
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(2500)
            texts.append(page.inner_text("body") or "")
        zaim.save_storage_state(ctx)
        if browser:
            browser.close()
    merged: dict[str, dict[str, Any]] = {}
    for t in texts:
        for acc in parse_accounts_from_text(t):
            prev = merged.get(acc["name"])
            if not prev or acc["value_jpy"] > prev["value_jpy"]:
                merged[acc["name"]] = acc
    return list(merged.values()), texts[0][:2000]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Zaim の口座の評価額を読む（読むだけ。既定は持株会、--match で他の口座も可）"
    )
    ap.add_argument("--json", action="store_true", help="JSON 1行で出す（既定。--list と併せると一覧は出ない）")
    ap.add_argument("--list", action="store_true", help="口座名と残高を列挙（突合用）")
    ap.add_argument("--headed", action="store_true", help="ブラウザの画面を出す（既定は画面なし）")
    ap.add_argument(
        "--match",
        default="",
        help="口座名に含まれる語（カンマ区切り。ZAIM_MHI_ACCOUNT_MATCH より優先）",
    )
    ap.add_argument(
        "--label",
        default="",
        help="見つからない時の文に出す呼び名（ZAIM_MHI_LABEL より優先）",
    )
    ap.add_argument("--dry-run", action="store_true", help="ログインせず、効いている設定だけ表示")
    args = ap.parse_args(argv)

    needles = match_needles(args.match or None)
    label = resolve_label(args.label, args.match)
    if args.dry_run:
        plan = {"status": "dry-run", "match": needles, "label": label, "headless": not args.headed, "urls": ACCOUNT_URLS}
        print(json.dumps(plan, ensure_ascii=False))
        return 0
    try:
        # ログイン処理の途中経過（print）を標準エラーへ回し、標準出力を結果だけにする
        with contextlib.redirect_stdout(sys.stderr):
            accounts, _ = scrape(headless=not args.headed)
    except Exception as exc:
        err = {"status": "error", "reason": str(exc)[:300]}
        print(json.dumps(err, ensure_ascii=False) if args.json else f"# FAIL {err['reason']}", file=sys.stderr)
        return 1

    if args.list and not args.json:
        print("📎 Zaim 口座（円が読めたもの）")
        for acc in sorted(accounts, key=lambda x: -x["value_jpy"])[:40]:
            print(f"- {acc['name']}: {acc['value_jpy']:,}円")
        print(f"# match needles: {needles}")

    hit = pick_mhi(accounts, needles)
    if not hit:
        payload = {
            "status": "error",
            "reason": f"Zaim口座に{label}が見つかりません needles={needles}",
            "accounts": [a["name"] for a in accounts[:30]],
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 2

    out = {
        "status": "ok",
        "value_jpy": hit["value_jpy"],
        "account": hit["name"],
        "note": f"Zaim {hit['name']} {hit['value_jpy']:,}円",
        "source": "zaim",
    }
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
