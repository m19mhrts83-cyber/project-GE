#!/usr/bin/env python3
"""流動性・週次家計サマリーを Zaim から取り、Supabase に積む。

何をする物か
------------
Zaim（家計簿）の画面を開いて口座の残高とその週の収支を読み、2つの表に入れる。Zaim 側は書き換えない。
  - liquidity_snapshots: 銀行／現金／電子マネーの残高（口座×日付で1行。同じ日の再実行は上書き）
  - cashflow_week_summaries: その週（月曜はじまり）の収入・支出・クレジット支出（週で1行。再実行は上書き）
どの口座を拾うかは Supabase の liquidity_accounts（id・name・kind・zaim_match）で決める。

使い方（playwright と Chrome か Chromium・pyyaml・supabase の入った Python で。例 ~/selenium_env/venv/bin/python）
------
  python scripts/jarvis_liquidity_weekly.py --check-config   # 設定だけ見る（ネット・ブラウザなし）
  python scripts/jarvis_liquidity_weekly.py --dry-run        # Zaim は読むが DB には触らない（残高が画面に出る）
  python scripts/jarvis_liquidity_weekly.py --json           # 本番。結果を JSON 1行で出す
  python scripts/jarvis_liquidity_weekly.py --dry-run --accounts-file a.yaml --screen-json s.json
                                                             # 手元の偽物だけで試す（Zaim も DB も開かない）
  # a.yaml の書き方: config/jarvis_liquidity_accounts.example.yaml
  # s.json: {"pages": ["口座A\n¥5,000"], "cashflow": "収入 ¥10,000\n支出 ¥4,000"}
ふだんは jarvis_portfolio_weekly.py（launchd の週次）が --json で呼ぶ。

出力
- 標準出力に結果（残高と口座名が入るので、公開の場所へ貼らない）。--json の時は JSON 1行だけ
- 途中の表示と「照合が曖昧で未確定」の警告は標準エラーへ
- 終了コード: 0=読めた（--dry-run・--check-config は成功）／1=設定の誤り・ログインや読取の失敗・保存の失敗／2=引数の誤り

必要な設定（値は画面にもログにも出さない）
- JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY   保存先（--dry-run では要らない）
- ZAIM_LOGIN_EMAIL・ZAIM_PASSWORD   Zaim のログイン（保存済みのセッションが生きている間は使わない）
任意（見本は config/jarvis_liquidity_weekly.example.env）
- LIQUIDITY_ACCOUNTS_FILE   --dry-run で照合に使う口座の YAML。本番は常に liquidity_accounts を使う
- LIQUIDITY_PAGE_TIMEOUT_MS・_ACCOUNTS_WAIT_MS・_LIST_WAIT_MS   開く時の上限・口座の頁の待ち・一覧の頁の待ち
環境変数 → JARVIS_ENV_FILE のファイル → リポ直下の .env.jarvis_private → ~/git-repos/.env.jarvis_private の順に探す
（jarvis_personal_config）。先に source しなくても動く。
セッションの置き場とブラウザの種類は、ログインを借りている zaim_budget_apply.py の決めに従う。

画面（headless）について
- 使うのは Playwright（Selenium ではない。venv の名前が selenium_env なだけ）。
- 既定は画面なし。画面が消えている間やロック中でも動く作りで、ロック解除や画面の操作には頼らない。
- --headed は、ログインの様子を目で見たい時だけ。画像認証が出たら画面なしでは通れないので、
  zaim_budget_apply.py --login で人が1回ログインし、セッションを保存し直す。

テスト: python -m unittest scripts/tests/test_jarvis_liquidity_weekly.py（ブラウザ・ネット・DB なし）
"""
from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from dataclasses import asdict, dataclass, fields
from datetime import date, timedelta
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "215_kamiooya" / "C1_cursor" / "finance" / "zaim_budget_sync"))
sys.path.insert(0, str(REPO / "scripts"))
from jarvis_personal_config import personal_value  # noqa: E402
from jarvis_trade_common import today_jst  # noqa: E402

SECRET_KEYS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
LOGIN_KEYS = ("ZAIM_LOGIN_EMAIL", "ZAIM_PASSWORD")
BALANCE_KINDS = ("bank", "cash", "emoney")
ACCOUNT_PAGES = ("https://zaim.net/home", "https://zaim.net/accounts")


class ConfigError(ValueError):
    """設定の誤り。文には設定名だけを入れ、値は入れない。"""


@dataclass(frozen=True)
class Settings:
    """既定値。それぞれ LIQUIDITY_<大文字の名前> で変えられる。"""

    accounts_file: str = ""
    page_timeout_ms: int = 60_000
    accounts_wait_ms: int = 2000
    list_wait_ms: int = 2500


def setting(key: str) -> str:
    try:
        return personal_value(key).strip()
    except ValueError:
        raise ConfigError(f"{key} を読めません（引用符の閉じ忘れなど）") from None


def load_settings() -> Settings:
    got: dict[str, Any] = {"accounts_file": setting("LIQUIDITY_ACCOUNTS_FILE")}
    for name in (f.name for f in fields(Settings) if f.name.endswith("_ms")):
        key = f"LIQUIDITY_{name.upper()}"
        raw = setting(key)
        if not raw:
            continue
        # Playwright の timeout=0 は「無制限」なので、上限には 0 を許さない
        minimum = 1 if name.endswith("_timeout_ms") else 0
        if not re.fullmatch(r"[0-9]+", raw) or int(raw) < minimum:
            raise ConfigError(f"{key} は {minimum} 以上の整数（ミリ秒）で指定してください")
        got[name] = int(raw)
    return Settings(**got)


def config_report(settings: Settings) -> dict[str, Any]:
    """--check-config の出力。秘密・ログイン・置き場は有無だけ。"""
    return {
        **{k: "設定あり" if setting(k) else "未設定" for k in SECRET_KEYS + LOGIN_KEYS},
        "settings": {**asdict(settings), "accounts_file": "設定あり" if settings.accounts_file else "未設定"},
    }


def sb_client() -> Any:
    url, key = (setting(k) for k in SECRET_KEYS)
    if not url or not key:
        raise ConfigError("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    return create_client(url, key)


def load_accounts_file(path: str) -> list[dict[str, Any]]:
    """--dry-run 用の口座の YAML（accounts: の下に liquidity_accounts と同じ列）。"""
    import yaml

    try:
        data = yaml.safe_load(Path(path).expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        raise ConfigError("口座の YAML を読めません（--accounts-file / LIQUIDITY_ACCOUNTS_FILE）") from None
    rows = data.get("accounts") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows or not all(
        isinstance(r, dict) and all(isinstance(r.get(k), str) and r[k].strip() for k in ("id", "name", "kind"))
        for r in rows
    ):
        raise ConfigError("口座の YAML は accounts: の下に id・name・kind を持つ行を並べてください")
    return rows


def load_accounts_db(sb: Any) -> list[dict[str, Any]]:
    return (
        sb.table("liquidity_accounts")
        .select("id, name, kind, zaim_match, active, sort_order")
        .eq("active", True)
        .order("sort_order")
        .execute()
        .data
        or []
    )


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


def load_screen_json(path: str) -> dict[str, Any]:
    """--screen-json: Zaim を開く代わりに使う、画面の文字の写し。"""
    try:
        data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ConfigError("--screen-json のファイルを読めません") from None
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("pages"), list)
        or not all(isinstance(t, str) for t in data["pages"])
        or not isinstance(data.get("cashflow", ""), str)
    ):
        raise ConfigError('--screen-json は {"pages": [文字, …], "cashflow": 文字} の形にしてください')
    return {"pages": data["pages"], "cashflow": data.get("cashflow", "")}


def fetch_screens(settings: Settings, day: date, *, headless: bool) -> dict[str, Any]:
    """Zaim を1セッションで開き、口座の頁と週の一覧の文字を持ち帰る。押す操作はログインだけ。"""
    import zaim_budget_apply as zaim
    from playwright.sync_api import sync_playwright

    ws = week_start(day)
    we = min(week_end(day), day)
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
            email=setting("ZAIM_LOGIN_EMAIL") or setting("ZAIM_GOOGLE_EMAIL") or zaim.DEFAULT_LOGIN_EMAIL,
            password=setting("ZAIM_PASSWORD") or zaim.DEFAULT_LOGIN_PASSWORD,
            login_method="email",
            manual=False,
        )
        texts: list[str] = []
        for url in ACCOUNT_PAGES:
            page.goto(url, wait_until="domcontentloaded", timeout=settings.page_timeout_ms)
            page.wait_for_timeout(settings.accounts_wait_ms)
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
                page.goto(url, wait_until="domcontentloaded", timeout=settings.page_timeout_ms)
                page.wait_for_timeout(settings.list_wait_ms)
                cashflow_text = page.inner_text("body") or ""
                if any(k in cashflow_text for k in ("収入", "支出", "支払", "入金")):
                    break
            except Exception:
                continue

        zaim.save_storage_state(ctx)
        if browser:
            browser.close()
    return {"pages": texts, "cashflow": cashflow_text}


def parse_accounts(pages: list[str]) -> list[dict[str, Any]]:
    import jarvis_zaim_mhi_balance as zaim_acc

    merged: dict[str, dict[str, Any]] = {}
    for t in pages:
        # 残高の記録なので、マイナスや少額の口座も落とさない（落とすと「未取得」になる）
        for acc in zaim_acc.parse_accounts_from_text(t, all_balances=True):
            prev = merged.get(acc["name"])
            if not prev or acc["value_jpy"] > prev["value_jpy"]:
                merged[acc["name"]] = acc
    return list(merged.values())


def parse_cashflow(cashflow_text: str, day: date) -> dict[str, Any]:
    ws = week_start(day)
    we = min(week_end(day), day)
    income = _parse_yen_near("収入", cashflow_text)
    expense = _parse_yen_near("支出", cashflow_text)
    if expense is None:
        expense = _parse_yen_near("支払総額", cashflow_text)
    if expense is None:
        expense = _parse_yen_near("使った総額", cashflow_text)
    # クレジット: 「カード」ラベル付近、または支出の内クレジット言及
    credit = _parse_yen_near("クレジットカード", cashflow_text)
    if credit is None:
        credit = _parse_yen_near("カード", cashflow_text)

    note_parts = [f"week {ws.isoformat()}〜{we.isoformat()}"]
    if income is None and expense is None:
        note_parts.append("収支ラベル未検出（残高のみ）")
    if credit is None:
        note_parts.append("クレジット支出は未検出")

    return {
        "week_start": ws.isoformat(),
        "income_jpy": income,
        "expense_jpy": expense,
        "credit_spend_jpy": credit,
        "note": "; ".join(note_parts),
        "source": "zaim",
    }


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


def fail(reason: str, *, as_json: bool) -> int:
    err = {"status": "error", "reason": reason[:400]}
    print(json.dumps(err, ensure_ascii=False) if as_json else f"# FAIL {err['reason']}")
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="流動性・週次家計 → Supabase")
    ap.add_argument("--json", action="store_true", help="結果を JSON 1行で出す")
    ap.add_argument("--dry-run", action="store_true", help="Zaim は読むが DB には触らない")
    ap.add_argument("--headed", action="store_true", help="ブラウザの画面を出す（既定は画面なし）")
    ap.add_argument("--check-config", action="store_true", help="設定の有無だけ見る（ネット・ブラウザなし）")
    ap.add_argument("--accounts-file", default="", help="--dry-run で照合に使う口座の YAML（LIQUIDITY_ACCOUNTS_FILE より優先）")
    ap.add_argument("--screen-json", default="", help="Zaim を開かず、画面の文字の写しで試す（--dry-run の時だけ）")
    args = ap.parse_args(argv)
    if (args.screen_json or args.accounts_file) and not args.dry_run:
        ap.error("--screen-json と --accounts-file は --dry-run と一緒に使ってください（試しの値を DB に入れないため）")

    # 日付は最初に1回だけ決める（読んでいる間に日をまたいでも、読んだ週と記録する週をずらさない）
    day = today_jst()
    as_of = day.isoformat()
    try:
        settings = load_settings()
        if args.check_config:
            print(json.dumps(config_report(settings), ensure_ascii=False, indent=2))
            return 0
        screens = load_screen_json(args.screen_json) if args.screen_json else None
        sb = None if args.dry_run else sb_client()
        if sb is not None:
            liq_rows = load_accounts_db(sb)
        else:
            accounts_file = args.accounts_file or settings.accounts_file
            liq_rows = load_accounts_file(accounts_file) if accounts_file else []
            if not liq_rows:
                print("# dry-run: 口座の YAML が無いので照合はしない（--accounts-file）", file=sys.stderr)
    except ConfigError as exc:
        return fail(str(exc), as_json=args.json)

    try:
        # Zaim 側のログイン等の表示は stderr へ。stdout は --json の1件だけにする
        # （混ざると週次の親が読めず、保存確認が毎回エラーになる）
        with contextlib.redirect_stdout(sys.stderr):
            if screens is None:
                screens = fetch_screens(settings, day, headless=not args.headed)
            zaim_accounts = parse_accounts(screens["pages"])
            cashflow = parse_cashflow(screens["cashflow"], day)
    except Exception as exc:
        return fail(str(exc), as_json=args.json)

    unresolved: list[dict[str, Any]] = []
    hits = match_balances(zaim_accounts, liq_rows, unresolved)
    for u in unresolved:
        print(
            f"# WARN liquidity: 照合が曖昧で未確定 id={u['account_id']} ({u['reason']}) "
            f"候補{u['candidate_count']}件 — liquidity_accounts.zaim_match を一意な語に直す",
            file=sys.stderr,
        )
    # カードは残高0でもヒットしなければスキップ（支出は cashflow 側）
    bank_hits = [h for h in hits if h["kind"] in BALANCE_KINDS]

    out = {
        "status": "ok",
        "as_of": as_of,
        "zaim_accounts": len(zaim_accounts),
        "matched": len(bank_hits),
        "balances": bank_hits,
        "unresolved": unresolved,
        "cashflow": cashflow,
        "dry_run": args.dry_run,
    }

    if not args.dry_run and sb is not None:
        readbacks: dict = {r["id"]: {"status": "not_collected"} for r in liq_rows if r.get("kind") in BALANCE_KINDS}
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
        print(f"📎 流動性週次（Zaim で読めた口座 {len(zaim_accounts)}件・照合 {len(bank_hits)}件）")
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
