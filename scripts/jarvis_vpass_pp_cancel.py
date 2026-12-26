#!/usr/bin/env python3
"""Vpass（三井住友カード会員サイト）で、指定した1枚のカードの退会手続きを進める。

何をする物か:
  専用の Chrome で Vpass の退会入口を開き、ログイン → 対象カードの選択 → 次へ、と進む。
  既定の対象は単体のプラチナプリファード。残すカード（既定は Olive／Infinite 系）は選ばない。
  退会は取り消せない。既定では最終確認の手前で止まり、確定ボタンは押さない。
  AI は呼ばない。定時では動かさず、本人が了承した時だけ手で動かす。

入力（引数）:
  --dry-run            設定の読み取り結果だけを出して終わる（Chrome もサイトも開かない）
  --headless           画面なしで動かす。確認画面までの下見用。--i-confirm-cancel とは一緒に使えない
  --i-confirm-cancel   最終確認で退会を確定する（取り消せない）
  --port N             専用 Chrome の CDP ポート（既定 9231）
  --wait-sec N         人の操作を待つ秒数（既定 300。画面なしの時は待たない）

出力:
  stdout に進み具合と画面の文の一部、<置き場>/vpass_pp_cancel/ に各画面の画像（全画面）。
  どちらにもカードや会員の情報が写りうる。人に渡さず、公開リポにも入れない（置き場は .gitignore 済み）。
  終了コード: 0 受付完了、または最終確認の手前で停止（--dry-run も 0）／1 設定なし・時間切れなど／
    2 残すカードの画面だったので中止（引数の誤りも 2）／3 確定ボタンを押せず／4 次へ進めず／
    5 最後まで届かず／6 画面なしの時に追加認証が出た

設定（環境変数 → .env.jarvis_private の順。見本は config/personal.example.env）:
  VPASS_ID・VPASS_PASSWORD   ログイン（必須。リポ直下の .env.jarvis_private から読む。値は出さない）
  VPASS_CANCEL_TARGET_HINTS  退会するカードの名前に含まれる語（カンマ区切り。既定は下の DEFAULT_TARGET_HINTS）
  VPASS_CANCEL_KEEP_HINTS    残すカードの名前に含まれる語（カンマ区切り。既定は下の DEFAULT_KEEP_HINTS）。
                             両方に当たる名前は「残す」とみなす
  VPASS_CHROME_PROFILE_DIR   専用 Chrome のプロファイル（既定 ~/.jarvis_state/chrome_vpass_audit）
  VPASS_CANCEL_HEADLESS      1/true/yes で --headless と同じ
  JARVIS_STATE_DIR           画像の置き場の親（環境変数だけ。既定はリポ直下の .jarvis_state）

画面（ブラウザ）:
  Selenium ではなく Playwright。既定は画面あり。人の操作が要るので、次は画面ありのまま残している。
  - ワンタイムパスワード・認証コードの入力: 専用 Chrome の画面で入れる（最大3分待つ）
  - 退会の確定: 取り消せないので、画面を見ながら行う
  すでに専用 Chrome が開いている時は、--headless でもその Chrome（画面あり）を使う。

起動例:
  cd ~/git-repos
  ~/selenium_env/venv/bin/python scripts/jarvis_vpass_pp_cancel.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_vpass_pp_cancel.py              # 最終確認の手前まで
  ~/selenium_env/venv/bin/python scripts/jarvis_vpass_pp_cancel.py --i-confirm-cancel  # 確定まで

テスト: scripts/tests/test_jarvis_vpass_pp_cancel.py（実サイトへつながない。画面は偽物）
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

SCRIPT_DIR = Path(__file__).resolve().parent
REPO = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

from car_loan.chrome_cdp import start_cdp_chrome  # noqa: E402
from car_loan.env_state import ENV_FILE, load_env  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

if TYPE_CHECKING:  # playwright は実行時だけ要る（--dry-run・テストは無しで動く）
    from playwright.sync_api import Page

CDP_PORT = 9231
CANCEL_ENTRY = "https://www.smbc-card.com/memx/card_cancel/index.html"
MYPAGE = "https://www.smbc-card.com/memx/mypage/index.html"
DEFAULT_TARGET_HINTS = ("プリファード", "PREFERRED")
DEFAULT_KEEP_HINTS = ("ＩＮＦ", "INF", "INFINITE", "インフィニット", "フレキシブル")
# 押すと退会が確定しうるボタンの文字。--i-confirm-cancel が無い時は押さない
FINAL_LABEL = re.compile(r"退会する|解約する|申し?込む|手続きを完了|完了する|確定")
_TRUE = ("1", "true", "yes")


def _squash(text: str) -> str:
    return re.sub(r"\s", "", text)


def _hints(key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    words = tuple(w for w in (_squash(x) for x in personal_value(key).split(",")) if w)
    return words or default


def _target_hints() -> tuple[str, ...]:
    return _hints("VPASS_CANCEL_TARGET_HINTS", DEFAULT_TARGET_HINTS)


def _keep_hints() -> tuple[str, ...]:
    return _hints("VPASS_CANCEL_KEEP_HINTS", DEFAULT_KEEP_HINTS)


def _profile_dir() -> Path:
    v = personal_value("VPASS_CHROME_PROFILE_DIR").strip()
    return Path(v).expanduser() if v else Path.home() / ".jarvis_state" / "chrome_vpass_audit"


def _shot_dir() -> Path:
    v = (os.environ.get("JARVIS_STATE_DIR") or "").strip()
    return (Path(v).expanduser() if v else REPO / ".jarvis_state") / "vpass_pp_cancel"


def _shot(page: Page, name: str) -> Path:
    shot_dir = _shot_dir()
    shot_dir.mkdir(parents=True, exist_ok=True)
    path = shot_dir / f"{datetime.now():%Y%m%d_%H%M%S}_{name}.png"
    page.screenshot(path=str(path), full_page=True)
    print(f"📎 screenshot: {path}")
    return path


def _body(page: Page, n: int = 2500) -> str:
    try:
        return page.inner_text("body")[:n]
    except Exception:
        return ""


def _login(page: Page, vpass_id: str, vpass_pw: str) -> None:
    page.goto(CANCEL_ENTRY, wait_until="domcontentloaded", timeout=90000)
    time.sleep(1.5)
    body0 = _body(page, 800)
    has_login_fields = page.locator("input[name='userid']").count() > 0
    if (not has_login_fields) and ("ログアウト" in body0):
        print(f"📎 既にログイン済み: {page.url}")
        return
    if not has_login_fields:
        print(f"📎 ログイン欄なし: {page.url}")
        return
    print("📎 ログインフォーム入力…")
    page.locator("input[name='userid']").first.fill(vpass_id)
    page.locator("input[name='password']").first.fill(vpass_pw)
    # 可視・有効なログインボタンのみ（非表示の確認する等を踏まない）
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
        page.locator("input[name='password']").first.press("Enter")
    page.wait_for_load_state("domcontentloaded", timeout=90000)
    time.sleep(2)


def _label(el) -> str:
    """ボタンの文字（input は value）。空白は除く。"""
    return _squash(el.evaluate("e => e.tagName === 'INPUT' ? e.value : e.innerText") or "")


def _click_visible(page: Page, patterns: list[str], allow_final: bool = False) -> bool:
    for pat in patterns:
        loc = page.locator("a,button,input[type='submit']").filter(has_text=re.compile(pat))
        n = loc.count()
        for i in range(n):
            el = loc.nth(i)
            try:
                if not el.is_visible() or not el.is_enabled():
                    continue
                if not allow_final and FINAL_LABEL.search(_label(el)):
                    continue
                el.click(timeout=5000)
                page.wait_for_load_state("domcontentloaded", timeout=60000)
                time.sleep(1.2)
                print(f"📎 clicked visible ~/{pat}/")
                return True
            except Exception:
                continue
    return False


def _looks_like_target(text: str) -> bool:
    t = _squash(text)
    return any(h in t for h in _target_hints())


def _looks_like_keep(text: str) -> bool:
    t = _squash(text)
    return any(h in t for h in _keep_hints())


def _is_target_card(label: str) -> bool:
    """退会してよいカード名か。残す側の語に当たれば対象にしない。"""
    return _looks_like_target(label) and not _looks_like_keep(label)


def _select_target_option(page: Page) -> str | None:
    """プルダウンに対象カードがあれば選び、その名前を返す。"""
    sels = page.locator("select")
    for i in range(sels.count()):
        sel = sels.nth(i)
        label = next((o for o in sel.locator("option").all_inner_texts() if _is_target_card(o)), None)
        if label:
            sel.select_option(label=label)
            return label
    return None


def _switch_to_target_via_mypage(page: Page) -> bool:
    """操作中カードを対象カードへ（select）。"""
    print("📎 マイページ経由で操作中カード切替を試行…")
    page.goto(MYPAGE, wait_until="domcontentloaded", timeout=60000)
    time.sleep(2)
    if "ログアウト" not in _body(page, 400):
        print("⚠️ マイページ未ログイン")
        return False
    try:
        page.get_by_text("操作中のカードを変更する", exact=False).first.click(timeout=5000)
        time.sleep(1)
    except Exception:
        pass
    label = _select_target_option(page)
    if not label:
        print("⚠️ 対象カードの select が見つかりません")
        return False
    page.wait_for_load_state("domcontentloaded", timeout=60000)
    time.sleep(2)
    print(f"📎 操作中カード → {label}")
    return True


def _select_target_card(page: Page) -> str | None:
    """カード選択 UI があれば対象カードを選ぶ。選んだラベルを返す。確定ボタンは押さない。"""
    # select
    label = _select_target_option(page)
    if label:
        print(f"📎 select: {label[:80]}")
        return label
    # radio / label
    labels = page.locator("label, li, tr, .card, .Card")
    for i in range(min(labels.count(), 40)):
        t = labels.nth(i).inner_text()
        if _is_target_card(t) and not FINAL_LABEL.search(_squash(t)):
            try:
                labels.nth(i).click(timeout=2000)
                print(f"📎 click label: {t[:80].replace(chr(10), ' ')}")
                return t[:120]
            except Exception:
                continue
    # 対象カード名を含むリンク・ボタン
    names = re.compile("|".join(re.escape(h) for h in _target_hints()))
    for role in ("link", "button"):
        loc = page.get_by_role(role, name=names)
        if loc.count():
            txt = loc.first.inner_text()
            if not _looks_like_keep(txt) and not FINAL_LABEL.search(_squash(txt)):
                loc.first.click()
                print(f"📎 click {role}: {txt[:80]}")
                return txt[:120]
    return None


def _click_next(page: Page, allow_final: bool = False) -> bool:
    patterns = [
        r"次へ",
        r"進む",
        r"お手続きへ",
        r"退会手続きへ",
        r"解約手続きへ",
        r"内容を確認",
        r"^確認する$",
        r"同意して",
        r"申し込む",
        r"申込む",
        r"退会する",
        r"解約する",
        r"手続きを完了",
        r"完了する",
    ]
    return _click_visible(page, patterns, allow_final)


def _check_agreements(page: Page) -> None:
    boxes = page.locator("input[type='checkbox']")
    for i in range(boxes.count()):
        box = boxes.nth(i)
        try:
            if not box.is_checked():
                box.check(force=True)
        except Exception:
            pass


def _is_done(text: str) -> bool:
    return any(
        k in text
        for k in (
            "受付完了",
            "お手続きが完了",
            "退会手続きを受け付け",
            "解約手続きを受け付け",
            "受付番号",
            "ありがとうございました",
        )
    )


def _is_confirm_screen(text: str) -> bool:
    return any(k in text for k in ("内容のご確認", "以下の内容で", "最終確認", "よろしいですか"))


def _dry_run(port: int, headless: bool) -> int:
    """設定の読み取り結果だけを出す。Chrome もサイトも開かない。"""
    env = load_env(ENV_FILE)
    print("📎 dry-run（Chrome もサイトも開きません）")
    for key in ("VPASS_ID", "VPASS_PASSWORD"):
        print(f"  {key}: {'設定あり' if env.get(key) else '未設定'}")
    print(f"  退会する側の語: {'・'.join(_target_hints())}")
    print(f"  残す側の語: {'・'.join(_keep_hints())}")
    print(f"  プロファイル: {_profile_dir()}")
    print(f"  画像の置き場: {_shot_dir()}")
    print(f"  ポート: {port}／画面: {'なし' if headless else 'あり'}")
    return 0


def _needs_otp(body: str) -> bool:
    return "ワンタイム" in body or "認証コード" in body


def run(confirm: bool, wait_sec: int, port: int, headless: bool = False) -> int:
    env = load_env(ENV_FILE)
    vpass_id = env.get("VPASS_ID", "")
    vpass_pw = env.get("VPASS_PASSWORD", "")
    if not vpass_id or not vpass_pw:
        print("未設定: VPASS_ID / VPASS_PASSWORD", file=sys.stderr)
        return 1

    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    if headless:
        wait_sec = 0  # 画面が無いと人は操作できない
    start_cdp_chrome(port, _profile_dir(), CANCEL_ENTRY, headless=headless)

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        ctx = browser.contexts[0] if browser.contexts else browser.new_context(locale="ja-JP")
        page = ctx.new_page()

        print("📎 Vpass ログイン（退会入口）…")
        _login(page, vpass_id, vpass_pw)
        print(f"📎 URL: {page.url}")
        _shot(page, "after_login")

        body = _body(page)
        if headless and _needs_otp(body):
            print("⚠️ 追加認証が必要です。--headless を外し、画面のある状態でやり直してください。", file=sys.stderr)
            return 6
        if _needs_otp(body) or "SMS" in body:
            print("⚠️ OTP / SMS 認証が必要です。Chrome で入力してください（最大3分待機）…")
            deadline = time.time() + 180
            while time.time() < deadline:
                body = _body(page)
                if not _needs_otp(body):
                    break
                time.sleep(2)
            _shot(page, "after_otp")

        body = _body(page)
        if "表示されない" in body or ("退会" in body and "ラジオ" not in body and "select" not in page.content().lower()):
            # カード一覧が空 → 操作中カード切替
            if not _looks_like_target(body):
                _switch_to_target_via_mypage(page)
                page.goto(CANCEL_ENTRY, wait_until="domcontentloaded", timeout=90000)
                time.sleep(2)
                _shot(page, "after_card_switch")

        # カード選択
        chosen = _select_target_card(page)
        if chosen and _looks_like_keep(chosen):
            print("❌ 残すカードが選ばれました。中止します。", file=sys.stderr)
            return 2

        # 数ステップ進む（最大 8）
        for step in range(8):
            body = _body(page, 4000)
            print(f"---- step {step} url={page.url}")
            print(body[:500].replace("\n", " | "))
            _shot(page, f"step{step}")

            if _is_done(body):
                print("✅ 退会受付完了と判定")
                print(body[:800])
                return 0

            if _looks_like_keep(body) and not _looks_like_target(body):
                print("❌ 画面が残すカードのみ。中止。", file=sys.stderr)
                return 2

            if _is_confirm_screen(body) or ("退会" in body and "確認" in body):
                if not confirm:
                    print("⏸ 最終確認画面です。--i-confirm-cancel で確定できます。")
                    if wait_sec:
                        print("   Chrome を開いたまま待機します。")
                        time.sleep(wait_sec)
                    return 0
                _check_agreements(page)
                # 確定ボタンは、対象カードの名前が画面に出ている時だけ押す
                if not _click_next(page, allow_final=_looks_like_target(body)):
                    print("⚠️ 確定ボタンが無いか、対象カードの名前が画面にありません。手動で確認してください。")
                    time.sleep(wait_sec)
                    return 3
                continue

            _check_agreements(page)
            # 毎回 対象カードの再選択を試みる（多段セレクト）
            _select_target_card(page)
            if not _click_next(page, allow_final=confirm and _looks_like_target(body)):
                print("⚠️ 次へボタン無し。手動操作待ち…")
                time.sleep(min(wait_sec, 120))
                body2 = _body(page, 4000)
                if _is_done(body2):
                    print("✅ 手動完了を検知")
                    _shot(page, "done_manual")
                    return 0
                print(f"📎 待機後 URL: {page.url}")
                _shot(page, "stuck")
                return 4

        body = _body(page, 4000)
        _shot(page, "final")
        if _is_done(body):
            print("✅ 完了")
            print(body[:800])
            return 0
        print("⚠️ 自動完了まで到達せず。Chrome を確認してください。")
        print(body[:800])
        time.sleep(wait_sec)
        return 5


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--dry-run", action="store_true", help="設定の読み取り結果だけを出す（Chrome を開かない）")
    p.add_argument("--headless", action="store_true", help="画面なしで確認画面まで（VPASS_CANCEL_HEADLESS=1 でも同じ）")
    p.add_argument("--i-confirm-cancel", action="store_true", help="最終確認で退会を確定する（取り消せない）")
    p.add_argument("--port", type=int, default=CDP_PORT)
    p.add_argument("--wait-sec", type=int, default=300)
    args = p.parse_args(argv)
    headless = args.headless or personal_value("VPASS_CANCEL_HEADLESS").strip().lower() in _TRUE
    if args.dry_run:
        return _dry_run(args.port, headless)
    if headless and args.i_confirm_cancel:
        p.error("退会の確定は画面を見て行います。--headless（VPASS_CANCEL_HEADLESS）を外してください")
    try:
        return run(args.i_confirm_cancel, args.wait_sec, args.port, headless)
    except Exception as e:
        # playwright は実行時に読むので、その時間切れは名前で見分ける
        if isinstance(e, (TimeoutError, RuntimeError)) or type(e).__name__ == "TimeoutError":
            print(f"❌ {e}", file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":
    raise SystemExit(main())
