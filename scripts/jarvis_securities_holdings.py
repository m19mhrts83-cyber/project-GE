#!/usr/bin/env python3
"""証券口座の保有内訳（ファンド・ETF ごとの評価額）を読み、控えと Supabase に残す。

何をする物か
------------
次の2つの画面の表を読む。どちらも読むだけで、証券会社のサイトには直接入らない。
- sbi_index: Zaim（財務）の「SBI 証券」の詳細画面
- bloomo:    マネーフォワード ME の「ブルーモ証券」の口座画面
片方が失敗しても、もう片方は続ける。

使い方
------
  cd <リポ> && set -a && source .env.jarvis_private && set +a
  PY=~/selenium_env/venv/bin/python   # playwright と supabase の入った Python なら何でもよい
  $PY scripts/jarvis_securities_holdings.py --skip-web      # 前回の控えを表示するだけ（ブラウザも DB も使わない）
  $PY scripts/jarvis_securities_holdings.py --no-push-db    # 画面を読んで控えを更新（DB へは書かない）
  $PY scripts/jarvis_securities_holdings.py                 # 画面を読んで控えを更新し、Supabase へも書く
  $PY scripts/jarvis_securities_holdings.py --skip-web --push-db   # 前回の控えを Supabase へ書き直す

引数:
- --sbi-only / --bloomo-only   片方だけ読む（もう片方は前回の控えのまま）
- --headless / --headed        2つの画面とも、画面なし／画面ありで動かす（下の設定より優先）
- --json                       標準出力の最後の行に控えを JSON で出す（付けない時は一覧の文）

呼び出し元: scripts/jarvis_portfolio_weekly.py（--push-db）。

前提:
- Google Chrome と playwright
- Zaim のログイン: 215_kamiooya/C1_cursor/finance/zaim_budget_sync の設定（ZAIM_LOGIN_EMAIL・ZAIM_PASSWORD）と
  保存済みのログイン状態をそのまま使う
- マネーフォワードのログイン: 専用プロファイル。初回・期限切れ時は人が
  jarvis_mf_bloomo_balance.py --save-session で入る（このスクリプトはログイン操作をしない）

出力:
- 控え {"accounts": {"sbi_index": …, "bloomo": …}, "updated_at": …}。画面を読んだ時だけ上書きする
- Supabase の securities_holdings 表（account_id と as_of が同じ行は上書き）。sbi_index の payload には
  breakdown（投資信託 fund_jpy／個別株 stock_jpy／見分けられない unknown_jpy）も入る
- 読めた件数・合計と失敗は標準エラー。残高が入るので、出力も控えも公開の場所へ貼らない
- 終了コード: 画面の読取や DB の失敗でも 0（週次を止めないため。失敗は標準エラーの FAIL と控えの error で見る）。
  DB へ書く時に JARVIS_SUPABASE_* が無いと 1（控えの更新は済んでいる）、引数の誤りは 2
- 注意: 画面は開けたが表が無い時（未ログインなど）は、失敗にならず 0 件・0 円で残る

設定（すべて任意。見本は config/jarvis_securities_holdings.example.env）
-----------------------------------------------------------------------
環境変数、無ければ .env.jarvis_private から同じ名前を読む。MONEYFORWARD_* は jarvis_mf_bloomo_balance.py と共用。
- JARVIS_SECURITIES_HOLDINGS_SNAP  控えの置き場（既定 リポ直下 .jarvis_state/securities_holdings_snap.json）
- ZAIM_SBI_LINK_TEXT               Zaim のホームで押す口座の文字（既定 SBI 証券）
- ZAIM_SBI_HEADLESS                1 で Zaim を画面なし（既定は画面あり）
- MONEYFORWARD_BLOOMO_SHOW_URL     口座の詳細画面の URL。無ければ口座一覧から下の文字で開く
- MONEYFORWARD_BLOOMO_LINK_TEXT    口座一覧で押すリンクの文字（既定 ブルーモ証券）
- MONEYFORWARD_BROWSER_PROFILE     専用プロファイルの置き場（既定 リポ直下 .jarvis_state/mf_me_browser_profile）
- MONEYFORWARD_BROWSER_CHANNEL     使うブラウザ（既定 chrome。chromium で Playwright 付属の物）
- MONEYFORWARD_HEADLESS            1 でマネーフォワードを画面なし（既定は画面あり）
環境変数だけから読む物（source が要る。値は秘密）: ZAIM_LOGIN_EMAIL・ZAIM_PASSWORD、
JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY（DB へ書く時だけ）

画面（headless）:
- Selenium ではなく Playwright。既定は2つとも画面あり。
- 2026-12-28 に、手元の偽のページ（架空の値）と空のプロファイルで、2つとも画面なしの Chrome で表を読めると確認した。
  本物の画面では試していない。Zaim は同じログイン処理を使う jarvis_zaim_sbi_balance.py が既定で画面なし。
  マネーフォワードは以前、画面なしを拒否（403）したことがある。

テスト: python -m unittest scripts/tests/test_jarvis_securities_holdings.py（ネット・画面・ログインなし）
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_asset_618_values import class_totals, zaim_asset_class  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
DEFAULT_SNAP = REPO / ".jarvis_state" / "securities_holdings_snap.json"
DEFAULT_MF_PROFILE = REPO / ".jarvis_state" / "mf_me_browser_profile"
DEFAULT_ZAIM_LINK_TEXT = "SBI 証券"
DEFAULT_MF_LINK_TEXT = "ブルーモ証券"
ZAIM_HOME_URL = "https://zaim.net/home"
MF_ACCOUNTS_URL = "https://moneyforward.com/accounts"
FINANCE = REPO / "215_kamiooya" / "C1_cursor" / "finance" / "zaim_budget_sync"

# name \t units \t cost \t nav \t value \t pnl
ZAIM_FUND_RE = re.compile(
    r"^(.+?)\t([\d,]+)\t¥([\d,]+)\t¥([\d,]+)\t¥([\d,]+)\t([+\-−]?¥[\d,]+)$"
)
# MF Bloomo: code \t name \t qty \t ... \t value円 \t ...
MF_ETF_RE = re.compile(
    r"^([A-Z0-9]+)\t(.+?)\t([\d,]+)\t.*?\t([\d,]+)円\t"
)


def setting(key: str, default: str = "") -> str:
    """環境変数 → .env.jarvis_private → 既定。空白だけの値は未設定とみなす。"""
    return personal_value(key).strip() or default


def _path_setting(key: str, default: Path) -> Path:
    raw = setting(key)
    return Path(raw).expanduser() if raw else default


def snap_path() -> Path:
    return _path_setting("JARVIS_SECURITIES_HOLDINGS_SNAP", DEFAULT_SNAP)


def mf_profile_path() -> Path:
    return _path_setting("MONEYFORWARD_BROWSER_PROFILE", DEFAULT_MF_PROFILE)


def resolve_headless(override: bool | None, key: str) -> bool:
    """引数 → 設定 → 画面あり。"""
    if override is not None:
        return override
    return setting(key).lower() in ("1", "true", "yes", "on")


def load_snap() -> dict[str, Any]:
    path = snap_path()
    if not path.is_file():
        return {"accounts": {}, "updated_at": None}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"accounts": {}, "updated_at": None}


def save_snap(data: dict[str, Any]) -> None:
    path = snap_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = date.today().isoformat()
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def push_supabase(snap: dict[str, Any]) -> int:
    """securities_holdings へ account_id×as_of で upsert。"""
    from jarvis_trade_common import sb_client

    sb = sb_client()
    n = 0
    for aid, rec in (snap.get("accounts") or {}).items():
        if rec.get("error") and not rec.get("funds"):
            continue
        as_of = rec.get("as_of") or date.today().isoformat()
        funds = rec.get("funds") or []
        payload: dict[str, Any] = {"funds": funds, "url": rec.get("url")}
        if aid == "sbi_index":
            # 投資信託と個別株を分けた小計（前の版の控えで asset_class が無い行は unknown）
            payload["breakdown"] = class_totals(funds)
        sb.table("securities_holdings").upsert(
            {
                "account_id": aid,
                "as_of": as_of,
                "value_jpy": rec.get("value_jpy"),
                "source": rec.get("source"),
                "payload": payload,
            },
            on_conflict="account_id,as_of",
        ).execute()
        n += 1
    return n


def _yen(s: str) -> int:
    return int(re.sub(r"[^\d]", "", s or "0") or "0")


def parse_zaim_funds(text: str) -> list[dict[str, Any]]:
    funds: list[dict[str, Any]] = []
    for ln in (text or "").splitlines():
        ln = ln.strip()
        m = ZAIM_FUND_RE.match(ln)
        if not m:
            continue
        name = m.group(1).strip()
        if name in ("銘柄", "ファンド名") or name.startswith("銘柄"):
            continue
        units, nav, value = _yen(m.group(2)), _yen(m.group(4)), _yen(m.group(5))
        if value <= 0 and name == "SBI証券口座分":
            continue
        funds.append(
            {
                "name": name,
                "units": units,
                "cost_unit": _yen(m.group(3)),
                "nav": nav,
                "asset_class": zaim_asset_class(units, nav, value),
                "value_jpy": value,
                "pnl_jpy": int(
                    re.sub(r"[^\d\-]", "", m.group(6).replace("−", "-").replace("+", ""))
                    or "0"
                ),
            }
        )
    # merge same name (複数口座・NISA分割)
    merged: dict[str, dict[str, Any]] = {}
    for f in funds:
        prev = merged.get(f["name"])
        if not prev:
            merged[f["name"]] = dict(f)
            continue
        prev["units"] += f["units"]
        prev["value_jpy"] += f["value_jpy"]
        prev["pnl_jpy"] += f["pnl_jpy"]
        if prev["asset_class"] != f["asset_class"]:
            prev["asset_class"] = "unknown"
    return sorted(merged.values(), key=lambda x: -x["value_jpy"])


def parse_mf_etfs(text: str) -> list[dict[str, Any]]:
    funds: list[dict[str, Any]] = []
    for ln in (text or "").splitlines():
        ln = ln.strip()
        m = MF_ETF_RE.match(ln)
        if not m:
            continue
        funds.append(
            {
                "code": m.group(1),
                "name": m.group(2).strip(),
                "units": _yen(m.group(3)),
                "value_jpy": _yen(m.group(4)),
            }
        )
    return sorted(funds, key=lambda x: -x["value_jpy"])


def fetch_zaim_sbi(headless: bool | None = None) -> dict[str, Any]:
    sys.path.insert(0, str(FINANCE))
    import zaim_budget_apply as zaim  # noqa: WPS433
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser, ctx, _ = zaim.open_browser_context(
            pw,
            headless=resolve_headless(headless, "ZAIM_SBI_HEADLESS"),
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
        page.goto(ZAIM_HOME_URL, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(1500)
        link = setting("ZAIM_SBI_LINK_TEXT", DEFAULT_ZAIM_LINK_TEXT)
        page.locator(f"text={link}").first.click(timeout=10_000)
        page.wait_for_timeout(2000)
        body = page.inner_text("body") or ""
        url = page.url
        zaim.save_storage_state(ctx)
        if browser:
            browser.close()
    funds = parse_zaim_funds(body)
    total = sum(f["value_jpy"] for f in funds)
    return {
        "as_of": date.today().isoformat(),
        "source": "zaim",
        "url": url,
        "value_jpy": total,
        "funds": funds,
    }


def fetch_mf_bloomo(headless: bool | None = None) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    show = setting("MONEYFORWARD_BLOOMO_SHOW_URL")
    ch = setting("MONEYFORWARD_BROWSER_CHANNEL", "chrome").lower()
    launch: dict[str, Any] = {
        "user_data_dir": str(mf_profile_path()),
        "headless": resolve_headless(headless, "MONEYFORWARD_HEADLESS"),
        "viewport": {"width": 1280, "height": 900},
        "locale": "ja-JP",
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    if ch not in ("chromium", "none", "0"):
        launch["channel"] = ch
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(**launch)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        if show:
            page.goto(show, wait_until="domcontentloaded", timeout=60_000)
        else:
            page.goto(
                MF_ACCOUNTS_URL,
                wait_until="domcontentloaded",
                timeout=60_000,
            )
            page.wait_for_timeout(1500)
            link = setting("MONEYFORWARD_BLOOMO_LINK_TEXT", DEFAULT_MF_LINK_TEXT)
            page.locator("a").filter(has_text=link).first.click(timeout=15_000)
        page.wait_for_timeout(1500)
        body = page.inner_text("body") or ""
        url = page.url
        ctx.close()
    funds = parse_mf_etfs(body)
    m = re.search(r"証券口座\s*([\d,]+)\s*円", body) or re.search(
        r"資産総額[：:]\s*([\d,]+)\s*円", body
    )
    total = int(m.group(1).replace(",", "")) if m else sum(f["value_jpy"] for f in funds)
    return {
        "as_of": date.today().isoformat(),
        "source": "moneyforward",
        "url": url,
        "value_jpy": total,
        "funds": funds,
    }


def fund_summary(funds: list[dict[str, Any]] | None, limit: int = 6) -> str:
    if not funds:
        return "—"
    parts = []
    for f in funds[:limit]:
        label = f.get("code") or f.get("name") or "?"
        if f.get("code") and f.get("name"):
            label = f"{f['code']} {f['name']}"
        parts.append(f"{label} {f.get('value_jpy', 0):,}円")
    extra = len(funds) - limit
    if extra > 0:
        parts.append(f"他{extra}件")
    return " / ".join(parts)


def print_view(snap: dict[str, Any]) -> None:
    print("📎 証券内訳（保険配分と同系統）")
    for aid, rec in (snap.get("accounts") or {}).items():
        v = rec.get("value_jpy")
        vtxt = f"{int(v):,}円" if v is not None else "—"
        print(f"- {aid}: {vtxt} ({rec.get('source') or '—'} / {rec.get('as_of') or '—'})")
        print(f"  {fund_summary(rec.get('funds'))}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="証券保有内訳スナップ",
        epilog="設定は config/jarvis_securities_holdings.example.env とファイル先頭の説明を参照",
    )
    ap.add_argument("--json", action="store_true", help="控えを JSON 1行で出す")
    ap.add_argument("--skip-web", action="store_true", help="前回 snap のみ表示")
    ap.add_argument("--sbi-only", action="store_true", help="Zaim の SBI 証券だけ読む")
    ap.add_argument("--bloomo-only", action="store_true", help="マネーフォワードのブルーモ証券だけ読む")
    ap.add_argument(
        "--push-db",
        action="store_true",
        help="Supabase securities_holdings へ upsert",
    )
    ap.add_argument(
        "--no-push-db",
        action="store_true",
        help="DB upsert をしない（ローカル snap のみ）",
    )
    display = ap.add_mutually_exclusive_group()
    display.add_argument(
        "--headless",
        dest="headless",
        action="store_true",
        default=None,
        help="ブラウザを画面なしで動かす（既定は画面あり）",
    )
    display.add_argument(
        "--headed",
        dest="headless",
        action="store_false",
        default=None,
        help="ブラウザの画面を出す（設定で画面なしにした時の打ち消し）",
    )
    args = ap.parse_args(argv)

    snap = load_snap()
    accounts = dict(snap.get("accounts") or {})

    if not args.skip_web:
        do_sbi = not args.bloomo_only
        do_bloomo = not args.sbi_only
        if do_sbi:
            try:
                accounts["sbi_index"] = fetch_zaim_sbi(args.headless)
                print(
                    f"# sbi_index holdings: {len(accounts['sbi_index'].get('funds') or [])} "
                    f"total={accounts['sbi_index'].get('value_jpy'):,}",
                    file=sys.stderr,
                )
            except Exception as exc:
                print(f"# sbi_index holdings FAIL: {exc}", file=sys.stderr)
                accounts.setdefault("sbi_index", {})["error"] = str(exc)[:300]
        if do_bloomo:
            try:
                accounts["bloomo"] = fetch_mf_bloomo(args.headless)
                print(
                    f"# bloomo holdings: {len(accounts['bloomo'].get('funds') or [])} "
                    f"total={accounts['bloomo'].get('value_jpy'):,}",
                    file=sys.stderr,
                )
            except Exception as exc:
                print(f"# bloomo holdings FAIL: {exc}", file=sys.stderr)
                accounts.setdefault("bloomo", {})["error"] = str(exc)[:300]
        snap = {"accounts": accounts}
        save_snap(snap)

    do_push = args.push_db or (not args.no_push_db and not args.skip_web)
    if do_push and not args.no_push_db:
        try:
            n = push_supabase(snap)
            print(f"# securities_holdings supabase upsert={n}", file=sys.stderr)
        except Exception as exc:
            print(f"# securities_holdings supabase FAIL: {exc}", file=sys.stderr)

    if args.json:
        print(json.dumps(snap, ensure_ascii=False))
    else:
        print_view(snap)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
