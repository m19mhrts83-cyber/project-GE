#!/usr/bin/env python3
"""Vpass（三井住友カード会員サイト）から、次回のお支払い金額と引落日を読む。

何をする物か:
  専用の Chrome で Vpass にログインし、Myページ（無ければお支払金額の画面）の文から金額と引落日を取る。
  「お支払い金額のお知らせ」メールは既定で金額が出ないので、金額はこちらを本線にしている。
  読むだけで、支払い方法や登録の変更はしない。AI は呼ばない。
  jarvis_card_debit_watch.py（--fetch-vpass など）からも fetch_olive_payment() として呼ばれる。

入力（引数）:
  --dry-run     設定の読み取り結果だけを出して終わる（Chrome もサイトも開かない）
  --json        結果を JSON で出す（途中経過は stderr へ回す）
  --headless    画面なしで動かす
  --headed      画面ありで動かす（既定。VPASS_PAYMENT_HEADLESS=1 を今回だけ打ち消す時に使う）
  --wait-sec N  読み終えたあと Chrome を閉じるまで待つ秒数（既定 0。画面なしの時は待たない）

出力:
  stdout に金額・引落日。--json の主な項目は ok・amount_jpy・due_date・amount_confirmed（確定か）・error。
  金額を読めなかった時の --json には、画面の文の先頭 800 字（text_sample）も入る。
  <置き場>/vpass_payment_fetch/ に画面の画像（全画面）。
  どれにもカードや会員の情報が入りうる。人に渡さず、公開リポにも入れない（置き場は .gitignore 済み）。
  終了コード: 0 取れた（--dry-run も 0）／1 取れない・設定なし／2 引数の誤り

設定（環境変数 → .env.jarvis_private の順。見本は config/personal.example.env）:
  VPASS_ID・VPASS_PASSWORD    ログイン（必須。リポ直下の .env.jarvis_private から読む。値は出さない）
  VPASS_PAYMENT_CARD_HINTS    カードを選ぶ画面で選ぶカードの名前に含まれる語
                              （カンマ区切り。既定は下の DEFAULT_CARD_HINTS）
  VPASS_PAYMENT_PROFILE_DIR   専用 Chrome のプロファイル（既定 ~/.jarvis_state/chrome_vpass_payment）
  VPASS_PAYMENT_HEADLESS      1/true/yes で --headless と同じ（他のスクリプトから呼ばれた時にも効く）
  JARVIS_STATE_DIR            画像の置き場の親（環境変数だけ。既定はリポ直下の .jarvis_state）
  結果の card_id は、引落ウォッチの記録の名前に合わせて olive_infinite のまま（設定では変わらない）。

画面（ブラウザ）:
  Selenium ではなく Playwright。画面のロック解除や画面操作の道具は使わない。
  既定は画面あり。画面なしは実サイトで未確認なので、既定にはしていない。
  ワンタイムパスワード等の追加認証が出た時は、画面の有無によらず自動では通れず、error に出して終わる。
  すでに専用 Chrome が開いている時は、--headless でもその Chrome を使う。

起動例:
  cd ~/git-repos
  ~/selenium_env/venv/bin/python scripts/jarvis_vpass_payment_fetch.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_vpass_payment_fetch.py
  ~/selenium_env/venv/bin/python scripts/jarvis_vpass_payment_fetch.py --json --headless

テスト: scripts/tests/test_jarvis_vpass_payment_fetch.py（実サイトへつながない。画面は偽物）
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

SCRIPT_DIR = Path(__file__).resolve().parent
REPO = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

from car_loan.chrome_cdp import start_cdp_chrome, stop_cdp_chrome  # noqa: E402
from car_loan.env_state import ENV_FILE, load_env  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

if TYPE_CHECKING:  # playwright は実行時だけ要る（--dry-run・テストは無しで動く）
    from playwright.sync_api import Page

JST = ZoneInfo("Asia/Tokyo")
CDP_PORT = 9233
LOGIN_URL = "https://www.smbc-card.com/memx/force_login/index.html"
MYPAGE_URL = "https://www.smbc-card.com/memx/mypage/index.html"
# お支払い金額まわり（ログイン後にリンク探索もする）
PAYMENT_HINTS = (
    "お支払金額の確認・変更",
    "お支払い金額の確認・変更",
    "お支払金額の確認",
    "お支払い金額の確認",
    "お支払い金額照会",
    "お支払金額照会",
)
PAYMENT_URL_CANDIDATES = (
    "https://www.smbc-card.com/memx/mypage/index.html",  # Myページに確定額が出る
    "https://www.smbc-card.com/memx/seikyu/index.html",  # お支払金額の確認・変更
)
DEFAULT_CARD_HINTS = ("Ｏｌｉｖｅ　ＩＮＦ", "Ｏｌｉｖｅ ＩＮＦ", "Olive　INF", "ＩＮＦ", "INF", "インフィニット")
_TRUE = ("1", "true", "yes")


def _card_hints() -> tuple[str, ...]:
    words = tuple(w for w in (x.strip() for x in personal_value("VPASS_PAYMENT_CARD_HINTS").split(",")) if w)
    return words or DEFAULT_CARD_HINTS


def _profile_dir() -> Path:
    v = personal_value("VPASS_PAYMENT_PROFILE_DIR").strip()
    return Path(v).expanduser() if v else Path.home() / ".jarvis_state" / "chrome_vpass_payment"


def _shot_dir() -> Path:
    v = (os.environ.get("JARVIS_STATE_DIR") or "").strip()
    return (Path(v).expanduser() if v else REPO / ".jarvis_state") / "vpass_payment_fetch"


def _headless_setting() -> bool:
    return personal_value("VPASS_PAYMENT_HEADLESS").strip().lower() in _TRUE


def _shot(page: Page, name: str) -> Path:
    shot_dir = _shot_dir()
    shot_dir.mkdir(parents=True, exist_ok=True)
    path = shot_dir / f"{datetime.now(JST):%Y%m%d_%H%M%S}_{name}.png"
    try:
        page.screenshot(path=str(path), full_page=True)
        print(f"# shot {path.name}", file=sys.stderr)
    except Exception as e:
        print(f"# shot skip: {e}", file=sys.stderr)
    return path


def _body(page: Page, n: int = 8000) -> str:
    try:
        return page.inner_text("body")[:n]
    except Exception:
        return ""


def _needs_otp(body: str) -> bool:
    return "ワンタイム" in body or "認証コード" in body


def _login(page: Page, vpass_id: str, vpass_pw: str) -> None:
    page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=90000)
    time.sleep(1.2)
    body0 = _body(page, 1200)
    if "アクセス集中" in body0 or "つながりにくい" in body0:
        raise RuntimeError("Vpass アクセス集中（しばらく待って再試行）")
    has_login_fields = page.locator("input[name='userid']").count() > 0
    if (not has_login_fields) and ("ログアウト" in body0 or "Myページ" in body0):
        print("# already logged in", file=sys.stderr)
        return
    if not has_login_fields:
        if page.locator("input[type='password']").count() == 0:
            print(f"# no login fields url={page.url}", file=sys.stderr)
            return
    print("# login form…", file=sys.stderr)
    id_box = page.locator("input[name='userid']")
    if id_box.count() == 0:
        id_box = page.locator("input[type='text'], input:not([type])")
    id_box.first.fill(vpass_id)
    page.locator("input[name='password'], input[type='password']").first.fill(vpass_pw)
    clicked = page.evaluate(
        """() => {
          const nodes = [...document.querySelectorAll('input[type=submit],button')];
          const btn = nodes.find(b => {
            const label = (b.value || b.innerText || '').trim();
            if (label !== 'ログイン') return false;
            if (b.disabled) return false;
            const r = b.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
          });
          if (!btn) return false;
          btn.click();
          return true;
        }"""
    )
    if not clicked:
        page.locator("input[type='password']").first.press("Enter")
    page.wait_for_load_state("domcontentloaded", timeout=90000)
    time.sleep(2.5)
    body1 = _body(page, 1200)
    if "アクセス集中" in body1 or "つながりにくい" in body1:
        raise RuntimeError("Vpass アクセス集中（ログイン後）")


def _goto_mypage(page: Page) -> None:
    page.goto(MYPAGE_URL, wait_until="domcontentloaded", timeout=90000)
    time.sleep(1.5)
    body = _body(page, 1500)
    if "アクセス集中" in body or "つながりにくい" in body:
        raise RuntimeError("Vpass アクセス集中（Myページ）")
    if (
        "ログイン" in body
        and "ログアウト" not in body
        and page.locator("input[type='password']").count()
    ):
        raise RuntimeError("Myページ未ログイン（再ログインが必要）")


def _select_olive_inf_if_needed(page: Page) -> None:
    body = _body(page, 3000)
    if "ログインするカードを選択" not in body and "次へ進む" not in body:
        return
    hints = _card_hints()
    for hint in hints:
        loc = page.locator("label,a,button,div,span,option").filter(
            has_text=re.compile(re.escape(hint))
        )
        if loc.count() == 0:
            continue
        try:
            # select option
            if page.locator("select").count():
                sel = page.locator("select").first
                opts = sel.locator("option").all_inner_texts()
                target = next((o for o in opts if any(h in o for h in hints)), None)
                if target:
                    sel.select_option(label=target)
                    print(f"# select option ~/{hint}/", file=sys.stderr)
                    break
            loc.first.click(timeout=3000)
            print(f"# card click ~/{hint}/", file=sys.stderr)
            break
        except Exception:
            continue
    for pat in (r"次へ進む", r"次へ", r"決定"):
        loc = page.locator("a,button,input[type='submit']").filter(has_text=re.compile(pat))
        for i in range(min(loc.count(), 4)):
            el = loc.nth(i)
            try:
                if el.is_visible():
                    el.click(timeout=4000)
                    page.wait_for_load_state("domcontentloaded", timeout=60000)
                    time.sleep(1.5)
                    print(f"# next ~/{pat}/", file=sys.stderr)
                    return
            except Exception:
                continue


def _open_payment_page(page: Page) -> bool:
    for url in PAYMENT_URL_CANDIDATES:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            time.sleep(1.2)
            body = _body(page, 2000)
            if "アクセス集中" in body:
                continue
            if any(h in body for h in ("お支払い金額", "お支払金額", "今回のお支払い", "引落")):
                print(f"# opened payment url {url}", file=sys.stderr)
                return True
        except Exception:
            continue

    body = _body(page, 4000)
    for hint in PAYMENT_HINTS:
        loc = page.locator("a,button").filter(has_text=re.compile(re.escape(hint)))
        for i in range(min(loc.count(), 5)):
            el = loc.nth(i)
            try:
                if not el.is_visible():
                    continue
                el.click(timeout=5000)
                page.wait_for_load_state("domcontentloaded", timeout=60000)
                time.sleep(1.5)
                print(f"# opened payment via ~/{hint}/", file=sys.stderr)
                return True
            except Exception:
                continue
    for menu in ("明細・支払い", "お支払い", "ご利用明細"):
        loc = page.locator("a,button").filter(has_text=re.compile(re.escape(menu)))
        if loc.count() == 0:
            continue
        try:
            loc.first.click(timeout=4000)
            page.wait_for_load_state("domcontentloaded", timeout=60000)
            time.sleep(1.2)
        except Exception:
            continue
        for hint in PAYMENT_HINTS:
            loc2 = page.locator("a,button").filter(has_text=re.compile(re.escape(hint)))
            if loc2.count() == 0:
                continue
            try:
                loc2.first.click(timeout=4000)
                page.wait_for_load_state("domcontentloaded", timeout=60000)
                time.sleep(1.5)
                print(f"# opened via menu/{menu}→{hint}", file=sys.stderr)
                return True
            except Exception:
                continue
    return False


def _parse_yen(text: str) -> list[int]:
    out: list[int] = []
    for m in re.finditer(r"([0-9]{1,3}(?:,[0-9]{3})+|\d{5,})\s*円", text):
        try:
            out.append(int(m.group(1).replace(",", "")))
        except ValueError:
            pass
    return out


def _next_month_day(mo: int, d: int, today: date) -> str | None:
    """年の無い「○月○日」に年を付ける。7日より前に過ぎた日付は翌年とみなす。"""
    try:
        due = date(today.year, mo, d)
        if due < today - timedelta(days=7):
            due = date(today.year + 1, mo, d)
        return due.isoformat()
    except ValueError:
        return None


def _parse_due(text: str, today: date | None = None) -> str | None:
    today = today or datetime.now(JST).date()
    # 2026年8月26日 / 2026/08/26 / 8月26日（金）
    m = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            pass
    m = re.search(r"(20\d{2})[/\-.](\d{1,2})[/\-.](\d{1,2})", text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            pass
    m = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日", text)
    if m:
        return _next_month_day(int(m.group(1)), int(m.group(2)), today)
    return None


def parse_payment_from_text(text: str, today: date | None = None) -> dict[str, Any]:
    """画面テキストから次回支払額・引落日を推定（Myページ見出しを最優先）。"""
    today = today or datetime.now(JST).date()
    t = text.replace("\xa0", " ").replace("&nbsp;", " ")
    amount: int | None = None
    due: str | None = None

    # Myページ: 「8月26日お支払い金額 （確定）」「123,456円」
    # 確定前は「11月26日お支払い金額（未確定）」と出る。これを拾えないと
    # 引落日が画面上部の「2026年11月9日現在」に化ける。
    amount_confirmed: bool | None = None
    m = re.search(
        r"(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*お支払い金額\s*[（(]?\s*(未?確定)\s*[）)]?\s*"
        r"([0-9]{1,3}(?:,[0-9]{3})+)\s*円",
        t,
        re.S,
    )
    if m:
        amount_confirmed = m.group(3) == "確定"
        due = _next_month_day(int(m.group(1)), int(m.group(2)), today)
        amount = int(m.group(4).replace(",", ""))

    if amount is None:
        for pat in (
            r"お支払い金額[^0-9]{0,40}?([0-9]{1,3}(?:,[0-9]{3})+)\s*円",
            r"今回のお支払い[^0-9]{0,40}?([0-9]{1,3}(?:,[0-9]{3})+)\s*円",
            r"お支払金額[^0-9]{0,40}?([0-9]{1,3}(?:,[0-9]{3})+)\s*円",
            r"請求金額[^0-9]{0,40}?([0-9]{1,3}(?:,[0-9]{3})+)\s*円",
            r"合計[^0-9]{0,20}?([0-9]{1,3}(?:,[0-9]{3})+)\s*円",
        ):
            mm = re.search(pat, t)
            if mm:
                amount = int(mm.group(1).replace(",", ""))
                break
    if amount is None:
        cands = [a for a in _parse_yen(t) if 10_000 <= a <= 5_000_000]
        if cands:
            amount = max(cands)

    if due is None:
        due_block = t
        for label in ("お支払い日", "引落日", "お引落日", "支払日"):
            idx = t.find(label)
            if idx >= 0:
                due_block = t[idx : idx + 120]
                break
        due = _parse_due(due_block, today) or _parse_due(t, today)

    has_inf = any(h in t for h in ("ＩＮＦ", "INF", "インフィニット", "Olive"))
    return {
        "amount_jpy": amount,
        "due_date": due,
        "amount_confirmed": amount_confirmed,
        "has_olive_inf_marker": has_inf,
        "source": "vpass_web",
    }


def fetch_olive_payment(
    *, headed: bool = False, wait_sec: int = 0, headless: bool = False
) -> dict[str, Any]:
    """支払額を取る。どちらも指定が無ければ VPASS_PAYMENT_HEADLESS に従う（既定は画面あり）。"""
    headless = not headed and (headless or _headless_setting())
    env = load_env(ENV_FILE)
    vpass_id = env.get("VPASS_ID", "")
    vpass_pw = env.get("VPASS_PASSWORD", "")
    if not vpass_id or not vpass_pw:
        return {"ok": False, "error": "VPASS_ID/VPASS_PASSWORD 未設定"}

    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    if headless:
        wait_sec = 0  # 画面が無いので、開いたまま待つ意味がない
    profile = _profile_dir()
    start_cdp_chrome(CDP_PORT, profile, LOGIN_URL, headless=headless)
    result: dict[str, Any] = {"ok": False}
    otp = False

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}")
            ctx = browser.contexts[0] if browser.contexts else browser.new_context(locale="ja-JP")
            page = ctx.new_page()
            try:
                _login(page, vpass_id, vpass_pw)
                # お知らせ文にも出うる語なので、ここでは止めず、取れなかった時の理由にだけ使う
                otp = _needs_otp(_body(page))
                _select_olive_inf_if_needed(page)
                _goto_mypage(page)
                _select_olive_inf_if_needed(page)
                # カード切替後に確定額が載るので Myページを再読込
                page.goto(MYPAGE_URL, wait_until="domcontentloaded", timeout=90000)
                time.sleep(1.5)
                text = _body(page, 12000)
                _shot(page, "after_login")
                parsed = parse_payment_from_text(text)
                opened = parsed.get("amount_jpy") is not None
                if not opened:
                    opened = _open_payment_page(page)
                    _select_olive_inf_if_needed(page)
                    text = _body(page, 12000)
                    if "アクセス集中" in text or "つながりにくい" in text:
                        raise RuntimeError("Vpass アクセス集中（支払画面）")
                    _shot(page, "payment_page")
                    parsed = parse_payment_from_text(text)
                result = {
                    "ok": parsed.get("amount_jpy") is not None,
                    "card_id": "olive_infinite",
                    "url": page.url,
                    "opened_payment_nav": opened,
                    **parsed,
                    "fetched_at": datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z"),
                }
                if not result["ok"]:
                    result["error"] = "金額を画面から抽出できず"
                    result["text_sample"] = text[:800]
            except Exception as e:
                result = {"ok": False, "error": str(e)}
                try:
                    _shot(page, "error")
                except Exception:
                    pass
            if otp and not result["ok"]:
                result["error"] = f"追加認証（ワンタイムパスワード等）の画面の可能性: {result.get('error')}"
            if wait_sec > 0:
                time.sleep(wait_sec)
    finally:
        stop_cdp_chrome(profile, CDP_PORT, force=True)
    return result


def _dry_run(headless: bool) -> int:
    """設定の読み取り結果だけを出す。Chrome もサイトも開かない。"""
    env = load_env(ENV_FILE)
    print("📎 dry-run（Chrome もサイトも開きません）")
    for key in ("VPASS_ID", "VPASS_PASSWORD"):
        print(f"  {key}: {'設定あり' if env.get(key) else '未設定'}")
    print(f"  選ぶカードの語: {'・'.join(_card_hints())}")
    print(f"  プロファイル: {_profile_dir()}")
    print(f"  画像の置き場: {_shot_dir()}")
    print(f"  ポート: {CDP_PORT}／画面: {'なし' if headless else 'あり'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--dry-run", action="store_true", help="設定の読み取り結果だけを出す（Chrome を開かない）")
    ap.add_argument("--json", action="store_true", help="結果を JSON で出す")
    screen = ap.add_mutually_exclusive_group()
    screen.add_argument("--headless", action="store_true", help="画面なし（VPASS_PAYMENT_HEADLESS=1 でも同じ）")
    screen.add_argument("--headed", action="store_true", help="画面あり（既定。設定より優先）")
    ap.add_argument("--wait-sec", type=int, default=0, help="閉じるまで待つ秒数")
    args = ap.parse_args(argv)
    if args.dry_run:
        return _dry_run(not args.headed and (args.headless or _headless_setting()))
    # Chrome 起動の案内は stdout に出るので、--json の時は stderr へ回して JSON だけにする
    with contextlib.redirect_stdout(sys.stderr) if args.json else contextlib.nullcontext():
        out = fetch_olive_payment(headed=args.headed, wait_sec=args.wait_sec, headless=args.headless)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print("📎 Vpass支払額取得")
        if out.get("ok"):
            amt = out.get("amount_jpy")
            print(f"- Olive Infinite: {amt:,}円" if isinstance(amt, int) else f"- 金額: {amt}")
            print(f"- 引落日: {out.get('due_date') or '—'}")
            print(f"- source: {out.get('source')}")
        else:
            print(f"- 失敗: {out.get('error')}")
            if out.get("url"):
                print(f"- url: {out.get('url')}")
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
