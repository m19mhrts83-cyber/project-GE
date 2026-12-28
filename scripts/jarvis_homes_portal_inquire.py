#!/usr/bin/env python3
"""LIFULL HOME'S投資（toushi.homes）の資料請求（ログインが要る画面を Playwright で進める）。

何をする物か
------------
会員ログイン → 物件の詳細 → 問合せフォームに入力 → （--apply の時だけ）確認ページ → 送信。
--ids の順に1件ずつ進める。「まとめて資料請求」のチェックは外し、指定した物件だけに送る。
--apply は取り消せない（掲載会社へ資料請求が届く）。付けなければフォームの入力で止まる。

使い方（playwright の入った Python で動かす。例 ~/selenium_env/venv/bin/python）
------
  python scripts/jarvis_homes_portal_inquire.py --check-config            # 設定だけ見る（ネット・ログインなし）
  python scripts/jarvis_homes_portal_inquire.py --ids 1234567 --dry-run   # ログインしてフォーム入力まで（送信しない）
  python scripts/jarvis_homes_portal_inquire.py --ids 1234567,2345678 --apply   # 送信まで
  # --apply と --dry-run を両方付けたら送信しない。結果をファイルにも残す: --json-out PATH

出力:
- 標準出力に1件ごとの RESULT 行と、まとめの JSON
- status: dry_run_ready＝フォームまで到達／portal_sent＝完了画面を確認／listing_ended＝掲載終了／
  submitted_unconfirmed＝送信ボタンは押したが完了を確認できない（再送の前に、届いていないか確かめる）／
  inquire_not_found・confirm_button_missing・failed＝送れていない／
  error＝途中で例外（送信ボタンは押していない）。例外が出たら残りの物件へは進まない
- 終了コード: 0=成功（--dry-run は例外が無ければ 0）／1=設定の誤り・送れない物件がある・例外／2=ログイン失敗

秘密（値は画面にもログにも出さない）
- HOMES_LOGIN_EMAIL・HOMES_PASSWORD。空なら PORTAL_LOGIN_EMAIL・PORTAL_LOGIN_PASSWORD

設定（すべて任意。見本は config/jarvis_homes_portal_inquire.example.env）
- JARVIS_HOMES_HEADLESS            0 で画面あり（既定は画面なし）。引数 --headless／--headed が優先
- JARVIS_HOMES_INQUIRE_TEXT        フォームの自由記入欄に入れる文
- JARVIS_HOMES_BASE_URL            サイトの根。パスワードを他へ送らないよう、本番と手元の http://127.0.0.1 だけ通す
- JARVIS_HOMES_LOGIN_TIMEOUT_MS・JARVIS_HOMES_PAGE_TIMEOUT_MS   ページを開く時の上限
- JARVIS_HOMES_LOGIN_WAIT_MS・_DETAIL_WAIT_MS・_FORM_WAIT_MS・_CONFIRM_WAIT_MS・_SUBMIT_WAIT_MS   各操作の後の待ち

秘密も設定も、環境変数 → JARVIS_ENV_FILE のファイル → リポ直下の .env.jarvis_private →
~/git-repos/.env.jarvis_private の順に探す（jarvis_personal_config）。先に source しなくても動く。

画面（headless）:
- 既定は画面なし。毎回まっさらな Chromium でログインするので、画面のロック解除や専用プロファイルは要らない。
- 画像認証（CAPTCHA）や追加認証が出た時は自動では越えない（人の確認を求める仕組みのため）。
  ログイン失敗（終了コード 2）で止まるので、--headed で画面を見て人が対応する。

手順正本: docs/HOME'S投資_ログイン壁_対応_20260930.md
テスト: python -m unittest scripts/tests/test_jarvis_homes_portal_inquire.py（本番のサイトには触れない）
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_personal_config import personal_value  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
SECRET_KEYS = ("HOMES_LOGIN_EMAIL", "HOMES_PASSWORD", "PORTAL_LOGIN_EMAIL", "PORTAL_LOGIN_PASSWORD")
BASE_URL_RE = re.compile(r"https://toushi\.homes\.co\.jp|http://127\.0\.0\.1(:\d+)?")


class ConfigError(ValueError):
    """設定の誤り。文には設定名だけを入れ、値は入れない。"""


@dataclass(frozen=True)
class Settings:
    """既定値。*_ms は JARVIS_HOMES_<大文字の名前> で変えられる。"""

    base_url: str = "https://toushi.homes.co.jp"
    inquire_text: str = "資料請求します。概要・賃料根拠・公図／固評があればご共有ください（買付前提ではありません）。"
    headless: bool = True
    login_timeout_ms: int = 60000
    page_timeout_ms: int = 45000
    login_wait_ms: int = 3000
    detail_wait_ms: int = 800
    form_wait_ms: int = 1200
    confirm_wait_ms: int = 2500
    submit_wait_ms: int = 3000

    @property
    def login_url(self) -> str:
        return f"{self.base_url}/login/"

    def detail_url(self, homes_id: str) -> str:
        return f"{self.base_url}/bukkendetail/index/{homes_id}/"

    def inquire_url(self, homes_id: str) -> str:
        return f"{self.base_url}/inquire/input/?property_id={homes_id}"


def setting(key: str) -> str:
    try:
        return personal_value(key).strip()
    except ValueError:
        raise ConfigError(f"{key} を読めません（引用符の閉じ忘れなど）") from None


def load_settings(headless: bool | None = None) -> Settings:
    """設定をまとめて読む。headless は引数で指定された時（None 以外）だけ設定より優先する。"""
    got: dict = {}
    base = setting("JARVIS_HOMES_BASE_URL").rstrip("/")
    if base:
        if not BASE_URL_RE.fullmatch(base):
            raise ConfigError("JARVIS_HOMES_BASE_URL は https の toushi.homes.co.jp か http://127.0.0.1 だけ指定できます")
        got["base_url"] = base
    text = setting("JARVIS_HOMES_INQUIRE_TEXT")
    if text:
        got["inquire_text"] = text
    for name in (f.name for f in fields(Settings) if f.name.endswith("_ms")):
        key = f"JARVIS_HOMES_{name.upper()}"
        raw = setting(key)
        if not raw:
            continue
        # Playwright の timeout=0 は「無制限」なので、上限には 0 を許さない
        minimum = 1 if name.endswith("_timeout_ms") else 0
        if not re.fullmatch(r"[0-9]+", raw) or int(raw) < minimum:
            raise ConfigError(f"{key} は {minimum} 以上の整数（ミリ秒）で指定してください")
        got[name] = int(raw)
    raw = setting("JARVIS_HOMES_HEADLESS").lower()
    if raw in ("0", "false", "no", "off"):
        got["headless"] = False
    elif raw not in ("", "1", "true", "yes", "on"):
        raise ConfigError("JARVIS_HOMES_HEADLESS は 1 か 0 で指定してください")
    if headless is not None:
        got["headless"] = headless
    return Settings(**got)


def creds() -> tuple[str, str]:
    email = setting("HOMES_LOGIN_EMAIL") or setting("PORTAL_LOGIN_EMAIL")
    password = setting("HOMES_PASSWORD") or setting("PORTAL_LOGIN_PASSWORD")
    if not email or not password:
        raise ConfigError("missing HOMES_/PORTAL_LOGIN credentials in env")
    return email, password


def parse_ids(raw: str) -> list[str]:
    return [x.strip() for x in raw.split(",") if x.strip()]


def config_report(settings: Settings) -> dict:
    """--check-config の出力。秘密は有無だけ。"""
    return {
        **{k: "設定あり" if setting(k) else "未設定" for k in SECRET_KEYS},
        "settings": asdict(settings),
    }


def uncheck_bulk(page, keep_id: str) -> int:
    n = 0
    page.evaluate(
        """(keepId) => {
          for (const cb of document.querySelectorAll('input[type=checkbox]')) {
            const v = cb.value || '';
            const name = cb.name || '';
            if (v === '物件の詳細が知りたい') continue;
            if (name.includes('demand_teikei') && v.includes('詳細')) continue;
            if (/^\\d+$/.test(v) && v !== keepId && cb.checked) {
              cb.checked = false;
            }
            if (/property_id|bukken_id|recommend|matome|relate/i.test(name) && cb.checked) {
              cb.checked = false;
            }
          }
        }""",
        keep_id,
    )
    boxes = page.locator('input[type="checkbox"]')
    for i in range(boxes.count()):
        b = boxes.nth(i)
        try:
            val = b.get_attribute("value") or ""
            if val.isdigit() and val != keep_id and b.is_checked():
                b.uncheck(force=True)
                n += 1
        except Exception:
            pass
    return n


def process_one(page, homes_id: str, *, apply: bool, settings: Settings) -> dict:
    """1件進める。例外は投げず status に残す（送信ボタンを押した後なら submitted_unconfirmed）。"""
    item: dict = {
        "id": homes_id,
        "status": "pending",
        "detail_url": settings.detail_url(homes_id),
        "inquire_url": settings.inquire_url(homes_id),
        "ask_ids": None,
        "note": "",
        "ts": datetime.now(JST).isoformat(),
    }
    progress = {"submit_clicked": False}
    try:
        _run_steps(page, homes_id, item, progress, apply=apply, settings=settings)
    except Exception as e:
        item["status"] = "submitted_unconfirmed" if progress["submit_clicked"] else "error"
        item["note"] += f"|exception={type(e).__name__}"
        item["stopped"] = True
    return item


def _run_steps(page, homes_id: str, item: dict, progress: dict, *, apply: bool, settings: Settings) -> None:
    resp = page.goto(item["detail_url"], wait_until="domcontentloaded", timeout=settings.page_timeout_ms)
    page.wait_for_timeout(settings.detail_wait_ms)
    title = page.title()
    if (resp and resp.status == 404) or "掲載終了" in title or "NotFound" in title:
        body = page.inner_text("body")[:500]
        if "掲載終了" in title or "掲載終了" in body:
            item["status"] = "listing_ended"
            item["note"] = title[:80]
            return
        item["note"] = f"detail_status={resp.status if resp else None};{title[:60]}"

    page.goto(item["inquire_url"], wait_until="domcontentloaded", timeout=settings.page_timeout_ms)
    page.wait_for_timeout(settings.form_wait_ms)
    if "NotFound" in page.title() and "お問合せ" not in page.title():
        item["status"] = "inquire_not_found"
        item["note"] += f"|title={page.title()[:60]}"
        return

    try:
        page.locator('input[value="物件の詳細が知りたい"]').first.check(force=True)
    except Exception as e:
        item["note"] += f"|check_fail={type(e).__name__}"

    if page.locator("#prg-demand-text").count():
        page.fill("#prg-demand-text", settings.inquire_text)

    unchecked = uncheck_bulk(page, homes_id)
    item["note"] += f"|unchecked_bulk≈{unchecked}"

    if not apply:
        item["status"] = "dry_run_ready"
        return

    clicked = False
    for label in ("確認ページへ進む", "確認ページへ", "確認へ進む"):
        btn = page.get_by_role("button", name=re.compile(label))
        if btn.count() == 0:
            btn = page.locator(
                f'button:has-text("{label}"), input[type="submit"][value*="{label}"]'
            )
        if btn.count():
            btn.first.scroll_into_view_if_needed()
            btn.first.click()
            page.wait_for_timeout(settings.confirm_wait_ms)
            clicked = True
            item["note"] += f"|click:{label}"
            break
    if not clicked:
        item["status"] = "confirm_button_missing"
        return

    sent = False
    for label in ("送信する", "この内容で送信", "送信"):
        btn = page.get_by_role("button", name=re.compile(label))
        if btn.count() == 0:
            btn = page.locator(
                f'button:has-text("{label}"), input[type="submit"][value*="{label}"]'
            )
        if btn.count():
            # 押した瞬間に例外が出ても届いている可能性があるので、押す前に印を付ける
            progress["submit_clicked"] = True
            btn.first.click()
            page.wait_for_timeout(settings.submit_wait_ms)
            sent = True
            item["note"] += f"|final:{label}"
            break

    item["complete_url"] = page.url
    m = re.search(r"ask_ids=([^&]+)", page.url)
    if m:
        item["ask_ids"] = m.group(1)
    text = page.inner_text("body")[:2000]
    if "inquire/complete" in page.url or any(
        x in text for x in ("ありがとう", "承りました", "受付完了", "送信完了")
    ):
        item["status"] = "portal_sent"
    elif sent:
        item["status"] = "submitted_unconfirmed"
    else:
        item["status"] = "failed"


def login(page, email: str, password: str, settings: Settings) -> bool:
    page.goto(settings.login_url, wait_until="domcontentloaded", timeout=settings.login_timeout_ms)
    page.fill('input[name="login_email"]', email)
    page.fill('input[name="password"]', password)
    page.click(".prg-login")
    page.wait_for_timeout(settings.login_wait_ms)
    return "mypage" in page.url or "ログアウト" in page.content()


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="HOME'S投資 資料請求（Mac）")
    ap.add_argument("--ids", default="", help="カンマ区切り homes property_id（--check-config 以外では必須）")
    ap.add_argument("--apply", action="store_true", help="確認→送信まで実行")
    ap.add_argument("--dry-run", action="store_true", help="フォーム到達まで（送信しない）")
    ap.add_argument("--check-config", action="store_true", help="設定だけ見る（ネット・ログインなし）")
    view = ap.add_mutually_exclusive_group()
    view.add_argument("--headed", dest="headless", action="store_false", default=None, help="ブラウザ表示（既定 headless）")
    view.add_argument("--headless", dest="headless", action="store_true", help="画面なし（設定より優先）")
    ap.add_argument("--json-out", default="", help="結果 JSON パス")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if not args.ids and not args.check_config:
        ap.error("the following arguments are required: --ids")
    try:
        settings = load_settings(args.headless)
        if args.check_config:
            print(json.dumps(config_report(settings), ensure_ascii=False, indent=2))
            return 0
        apply = bool(args.apply) and not args.dry_run
        ids = parse_ids(args.ids)
        if not ids:
            raise SystemExit("no ids")
        email, password = creds()
    except ConfigError as e:
        raise SystemExit(str(e)) from None
    # 送信した後に「書けない」とならないよう、置き場は先に用意する
    json_out = Path(args.json_out).expanduser() if args.json_out else None
    if json_out:
        json_out.parent.mkdir(parents=True, exist_ok=True)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit("playwright not installed") from None

    results: list[dict] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=settings.headless, slow_mo=0 if settings.headless else 50)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        try:
            logged_in, why = login(page, email, password, settings), ""
        except Exception as e:
            # 例外の文には入力した値が入ることがあるので、種類だけ出す
            logged_in, why = False, f" {type(e).__name__}"
        if not logged_in:
            print(f"LOGIN_FAILED {page.url.split('?')[0]}{why}", file=sys.stderr)
            browser.close()
            return 2
        print(f"login_ok apply={apply}")
        for hid in ids:
            r = process_one(page, hid, apply=apply, settings=settings)
            results.append(r)
            print(
                f"RESULT id={r['id']} status={r['status']} ask_ids={r.get('ask_ids')} note={r.get('note','')[:120]}"
            )
            if r.get("stopped"):
                break
        browser.close()

    stopped = any(r.get("stopped") for r in results)
    out = {
        "ok": not stopped
        and all(r["status"] in ("portal_sent", "dry_run_ready", "listing_ended") for r in results),
        "apply": apply,
        "results": results,
        "not_run": ids[len(results):],
        "ts": datetime.now(JST).isoformat(),
    }
    text = json.dumps(out, ensure_ascii=False, indent=2)
    print(text)
    if json_out:
        json_out.write_text(text, encoding="utf-8")
    return 0 if out["ok"] or not (apply or stopped) else 1


if __name__ == "__main__":
    raise SystemExit(main())
