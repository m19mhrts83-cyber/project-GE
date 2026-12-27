#!/usr/bin/env python3
"""マネーフォワード ME の口座画面から、ブルーモ証券の評価額（資産総額）を1件読む。

何をする物か
------------
保存済みのログイン（専用ブラウザプロファイル）で口座画面を開き、「資産総額」の円を読む。
マネーフォワードの記録・口座は書き換えない。読むだけ。

使い方
------
  cd <リポ> && set -a && source .env.jarvis_private && set +a
  PY=~/selenium_env/venv/bin/python   # playwright の入った Python
  $PY scripts/jarvis_mf_bloomo_balance.py --save-session   # 初回・期限切れ時。開いた画面で人がログインする
  $PY scripts/jarvis_mf_bloomo_balance.py --json           # 評価額を JSON 1行で
  $PY scripts/jarvis_mf_bloomo_balance.py --json --save-debug  # 読めた画面の画像と HTML も残す
  $PY scripts/jarvis_mf_bloomo_balance.py --json --dry-run # ブラウザを開かず、出力の形だけ見る（金額は 0 固定）

呼び出し元: scripts/jarvis_portfolio_weekly.py・jarvis_zaim_bloomo_weekly.py（--headless --json）、
jarvis_purchase_asset_evidence.py（--save-debug --json）。

出力:
- 標準出力の最後の行に {"status": "ok", "value_jpy": …, "note": "url=…", "parser_mode": …, "source": "moneyforward"}。
  失敗は {"status": "error", "reason": …}、ログインの用意が無い時は {"status": "skipped", "reason": …}。
- 終了コード: 0=読めた・skipped・--dry-run／1=ログインや画面の読取に失敗
- 失敗した時と --save-debug の時は、画面の画像と HTML を MONEYFORWARD_DEBUG_DIR に残す。
- 残高と口座の URL が入るので、出力も画像も公開の場所へ貼らない。

設定（環境変数。無ければ .env.jarvis_private から同じ名前を読む。見本は config/jarvis_mf_bloomo_balance.example.env）
--------------------------------------------------------------------------------------------------------------
すべて任意。
- MONEYFORWARD_EMAIL             ログインするアカウントのメール（アカウント選択の画面で押す相手）。
                                 MONEYFORWARD_USERNAME でも可
- MONEYFORWARD_PASSWORD          ID＋パスワード方式の時だけ（秘密。画面にもログにも出さない）
- MONEYFORWARD_BLOOMO_SHOW_URL   口座の詳細画面の URL。無ければ口座一覧から名前で開く
- MONEYFORWARD_BLOOMO_LINK_TEXT  口座一覧で押すリンクの文字（既定 ブルーモ証券）
- MONEYFORWARD_BROWSER_PROFILE   専用プロファイルの置き場（既定 リポ直下 .jarvis_state/mf_me_browser_profile）
- MONEYFORWARD_STORAGE_STATE     ログイン状態の JSON（既定 リポ直下 .jarvis_state/mf_me_storage_state.json）
- MONEYFORWARD_DEBUG_DIR         画像と HTML の置き場（既定 リポ直下 .jarvis_state/mf_bloomo_debug）。
                                 618 の証拠スクショは既定の場所を読むので、618 を使う Mac では変えない
- MONEYFORWARD_BROWSER_CHANNEL   使うブラウザ（既定 chrome。chromium で Playwright 付属の物）
- MONEYFORWARD_HEADLESS          1 で画面なし（既定は画面あり）
プロファイルとログイン状態は鍵と同じ扱い。リポにも共有フォルダにも置かない。

画面（headless）:
- 取得は既定で画面あり。以前、画面なしがマネーフォワードに拒否（403）されたため。
  --headless は呼び出し元との互換で受け取るだけで、画面なしにはしない。
- 画面なしを試す時は MONEYFORWARD_HEADLESS=1。2026-12-28 に、未ログインのログイン画面までは
  画面なしで開けると確認した。ログイン後の残高画面はまだ確かめていない。
- --save-session は人がログインするので、いつも画面あり。
- パスワード再入力・パスキー・2段階認証が出たら自動では進まない。

テスト: python -m unittest scripts/tests/test_jarvis_mf_bloomo_balance.py（ネット・画面・ログインなし）
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_personal_config import personal_value  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
STATE_ROOT = REPO / ".jarvis_state"
DEFAULT_DEBUG = STATE_ROOT / "mf_bloomo_debug"
DEFAULT_STATE = STATE_ROOT / "mf_me_storage_state.json"
DEFAULT_PROFILE = STATE_ROOT / "mf_me_browser_profile"
DEFAULT_LINK_TEXT = "ブルーモ証券"
ACCOUNTS_URL = "https://moneyforward.com/accounts"
SIGN_IN = "https://id.moneyforward.com/sign_in"


def setting(key: str, default: str = "") -> str:
    """環境変数 → .env.jarvis_private → 既定。空白だけの値は未設定とみなす。"""
    return personal_value(key).strip() or default


def _path_setting(key: str, default: Path) -> Path:
    raw = setting(key)
    return Path(raw).expanduser() if raw else default


def state_path() -> Path:
    return _path_setting("MONEYFORWARD_STORAGE_STATE", DEFAULT_STATE)


def profile_path() -> Path:
    return _path_setting("MONEYFORWARD_BROWSER_PROFILE", DEFAULT_PROFILE)


def debug_dir() -> Path:
    return _path_setting("MONEYFORWARD_DEBUG_DIR", DEFAULT_DEBUG)


def show_url() -> str:
    return setting("MONEYFORWARD_BLOOMO_SHOW_URL")


def link_text() -> str:
    return setting("MONEYFORWARD_BLOOMO_LINK_TEXT", DEFAULT_LINK_TEXT)


def headless_opt_in() -> bool:
    return setting("MONEYFORWARD_HEADLESS").lower() in ("1", "true", "yes", "on")


def creds() -> tuple[str, str]:
    email = setting("MONEYFORWARD_EMAIL") or setting("MONEYFORWARD_USERNAME")
    return email, setting("MONEYFORWARD_PASSWORD")


def parse_yen(text: str) -> int | None:
    t = text.replace(",", "").replace("，", "")
    m = re.search(r"資産総額[：:]\s*([0-9]+)\s*円", t)
    if m:
        return int(m.group(1))
    m = re.search(r"([0-9]{4,})\s*円", t)
    if m:
        return int(m.group(1))
    return None


def save_debug(page, tag: str) -> None:
    out = debug_dir()
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{tag}.html").write_text(page.content(), encoding="utf-8")
    page.screenshot(path=str(out / f"{tag}.png"), full_page=True)


def login_with_password(page, email: str, password: str) -> None:
    page.goto(SIGN_IN, wait_until="domcontentloaded", timeout=60000)
    page.locator('input[type="email"], input[name="email"], input[autocomplete="username"]').first.fill(
        email, timeout=10000
    )
    try:
        page.get_by_role("button", name=re.compile("ログイン")).first.click(timeout=5000)
    except Exception:
        pass
    page.wait_for_timeout(800)
    page.locator('input[type="password"]').first.fill(password, timeout=15000)
    page.get_by_role("button", name=re.compile("ログイン")).first.click(timeout=10000)
    page.wait_for_timeout(3000)


def _needs_login(url: str) -> bool:
    return "sign_in" in (url or "") or "id.moneyforward" in (url or "") or (
        "accounts.google.com" in (url or "")
    )


def is_maintenance_page(title: str, body: str) -> bool:
    """マネーフォワード側のメンテナンス画面（早朝に出る）。失敗ではなく時間外扱いにする。"""
    text = f"{title or ''}\n{body or ''}"
    return "メンテナンス中" in text or "under maintenance" in text.lower()


def auto_relogin(page, email: str, *, wait_sec: int = 45) -> bool:
    """セッション切れを、ワンクリック画面（MF のアカウント選択→Google のアカウント選択）だけで戻す。

    パスワード・パスキー・2段階認証は _advance_login が触らない（人の操作に任せる）。
    プロファイルに Google のログインが残っていれば、人手なしで口座一覧まで戻る。
    """
    advanced_for: set[str] = set()
    for _ in range(max(1, wait_sec // 3)):
        url = page.url or ""
        if _logged_in_url(url):
            return True
        if url not in advanced_for and _advance_login(page, email):
            advanced_for.add(url)
            print(f"# login: advanced at {url[:80]}", file=sys.stderr, flush=True)
        page.wait_for_timeout(3000)
    return _logged_in_url(page.url or "")


def ensure_logged_in(page) -> None:
    page.goto(ACCOUNTS_URL, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1500)
    if _needs_login(page.url):
        email, password = creds()
        if email and password:
            login_with_password(page, email, password)
            page.goto(ACCOUNTS_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(1500)
        # 2026-11-10: セッション切れが5週間「未ログイン」のまま残った。--save-session と同じ
        # ワンクリック前進を通常取得でも試す（本人確認が出たら止まる）。
        if _needs_login(page.url) and not auto_relogin(page, email):
            raise RuntimeError(
                "MF 未ログイン。--save-session でブラウザプロファイルにログインするか、"
                "MONEYFORWARD_EMAIL/PASSWORD を .env.jarvis_private に設定してください"
            )


def fetch_bloomo_value(page) -> tuple[int, str]:
    target = show_url()
    if target:
        page.goto(target, wait_until="domcontentloaded", timeout=60000)
    else:
        ensure_logged_in(page)
        link = page.locator("a").filter(has_text=link_text()).first
        link.click(timeout=15000)
        page.wait_for_timeout(1500)
    page.wait_for_timeout(1000)
    body = page.inner_text("body")
    value = parse_yen(body)
    note = f"url={page.url}"
    if value is None:
        save_debug(page, "bloomo_fail")
        try:
            title = page.title()
        except Exception:
            title = ""
        if is_maintenance_page(title, body):
            raise RuntimeError("マネーフォワードがメンテナンス中（時間をおいて再実行）")
        raise RuntimeError("ブルーモ資産総額が見つかりません（MONEYFORWARD_DEBUG_DIR の bloomo_fail を確認）")
    if "/accounts/show/" in page.url:
        print(f"# MONEYFORWARD_BLOOMO_SHOW_URL={page.url}", file=sys.stderr)
    return value, note


def _logged_in_url(url: str) -> bool:
    return (
        "moneyforward.com/accounts" in (url or "")
        and "sign_in" not in (url or "")
        and "id.moneyforward" not in (url or "")
    )


def _advance_login(page, email: str) -> bool:
    """中間画面（MF ID のアカウント選択 / Google のアカウント選択）を一度だけ前進させる。

    --save-session を無人で通すため、対象メールのアカウントや「Googleでログイン」を押す。
    戻り値: 何かクリックしたら True。
    """
    url = page.url or ""
    # 本人確認（パスワード / パスキー / 2段階認証）は自動化しない。人操作に任せる。
    # （自動クリックすると試行回数の上限を消耗するため）
    if "signin/challenge" in url or "/challenge/" in url:
        return False
    is_mf_select = "account_selector" in url or "id.moneyforward.com" in url
    is_google_chooser = "accounts.google.com" in url and "accountchooser" in url
    if not is_mf_select and not is_google_chooser:
        return False
    sels = []
    if email:
        sels += [
            f'button:has-text("{email}")',
            f'a:has-text("{email}")',
            f'[role="button"]:has-text("{email}")',
        ]
    sels += [
        'a:has-text("Googleでログイン")',
        'button:has-text("Googleでログイン")',
    ]
    for sel in sels:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=5000)
                return True
        except Exception:
            continue
    if email:
        try:
            loc = page.get_by_text(email).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=5000)
                return True
        except Exception:
            pass
    for label in ("Googleでログイン", "ログイン", "続行", "Continue"):
        try:
            loc = page.get_by_role("button", name=re.compile(label)).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=5000)
                return True
        except Exception:
            continue
    return False


def browser_channel() -> str | None:
    """Google OAuth 用。既定は実 Chrome（Playwright Chromium は Google に拒否されやすい）。"""
    raw = setting("MONEYFORWARD_BROWSER_CHANNEL", "chrome").lower()
    if raw in ("chromium", "none", "0"):
        return None
    return raw  # chrome / chrome-beta / msedge 等


def cmd_save_session(*, headless: bool, wait_sec: int = 300) -> int:
    """永続プロファイルに Google ログインを保存（あかつき storage_state と同系統）。"""
    from playwright.sync_api import sync_playwright

    profile = profile_path()
    profile.mkdir(parents=True, exist_ok=True)
    st = state_path()
    st.parent.mkdir(parents=True, exist_ok=True)
    ch = browser_channel()
    print(
        f"{'Google Chrome' if ch == 'chrome' else 'ブラウザ'} が開きます。"
        " 表示ウィンドウで Google（MONEYFORWARD_EMAIL のアカウント）→ マネーフォワード にログインし、"
        f"口座一覧が出るまで待ってください（最大 {wait_sec} 秒）。",
        flush=True,
    )
    launch_kwargs: dict = {
        "user_data_dir": str(profile),
        "headless": headless,
        "viewport": {"width": 1280, "height": 900},
        "locale": "ja-JP",
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    if ch:
        launch_kwargs["channel"] = ch
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(**launch_kwargs)
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(ACCOUNTS_URL, wait_until="domcontentloaded", timeout=60000)
        email, _pw = creds()
        ok = False
        advanced_for: set[str] = set()
        for i in range(max(1, wait_sec // 3)):
            page.wait_for_timeout(3000)
            if _logged_in_url(page.url or ""):
                ok = True
                break
            url = page.url or ""
            # アカウント選択などのワンクリック画面は自動で前進（同一 URL につき1回）
            if url not in advanced_for and _advance_login(page, email):
                advanced_for.add(url)
                print(f"# login: advanced at {url[:80]}", flush=True)
            if i % 10 == 0:
                print(f"# waiting login... url={url[:100]}", flush=True)
        if not ok:
            save_debug(page, "save_session_timeout")
            context.close()
            print(json.dumps({"status": "error", "reason": "login timeout"}, ensure_ascii=False))
            return 1
        try:
            val, _ = fetch_bloomo_value(page)
            print(f"# bloomo check ok: {val:,}", flush=True)
        except Exception as exc:
            print(f"# bloomo check warn: {exc}", flush=True)
        context.storage_state(path=str(st))
        context.close()
    print(
        json.dumps(
            {
                "status": "ok",
                "storage_state": str(st),
                "browser_profile": str(profile),
                "channel": ch or "chromium",
            },
            ensure_ascii=False,
        )
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="マネーフォワード ME からブルーモ証券の評価額を1件読む（読むだけ）",
        epilog="設定は config/jarvis_mf_bloomo_balance.example.env とファイル先頭の説明を参照",
    )
    ap.add_argument("--json", action="store_true", help="結果を JSON 1行で出す")
    ap.add_argument(
        "--headless",
        action="store_true",
        help="互換用。画面なしにはしない（画面なしは MONEYFORWARD_HEADLESS=1）",
    )
    ap.add_argument("--dry-run", action="store_true", help="ブラウザを開かず出力の形だけ見る")
    ap.add_argument("--save-debug", action="store_true", help="読めた画面の画像と HTML も残す")
    ap.add_argument(
        "--save-session",
        action="store_true",
        help="ブラウザでログインし profile + storage_state を保存（初回・期限切れ時）",
    )
    ap.add_argument("--wait-sec", type=int, default=300, help="--save-session の待機秒")
    args = ap.parse_args()

    if args.save_session:
        return cmd_save_session(headless=False, wait_sec=args.wait_sec)

    if args.dry_run:
        out = {
            "status": "ok",
            "value_jpy": 0,
            "note": "dry-run",
            "parser_mode": "dry_run",
            "source": "moneyforward",
        }
        print(json.dumps(out, ensure_ascii=False) if args.json else out["note"])
        return 0

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        out = {"status": "error", "reason": "playwright 未インストール"}
        print(json.dumps(out, ensure_ascii=False) if args.json else out["reason"])
        return 1

    st = state_path()
    profile = profile_path()
    email, password = creds()
    use_profile = profile.is_dir() and any(profile.iterdir())
    if not st.is_file() and not use_profile and not (email and password):
        out = {
            "status": "skipped",
            "reason": "MONEYFORWARD セッション未設定（--save-session を実行）",
        }
        print(json.dumps(out, ensure_ascii=False) if args.json else out["reason"])
        return 0

    value: int | None = None
    note = ""
    ch = browser_channel()
    # MF が headless を Forbidden にしたことがあるため、既定は headed。画面なしは設定で明示した時だけ。
    effective_headless = headless_opt_in()
    if args.headless and not effective_headless:
        print(
            "# note: MoneyForward 取得は headed 強制（--headless は無視・403回避。"
            "画面なしを試すなら MONEYFORWARD_HEADLESS=1）",
            file=sys.stderr,
        )
    # 永続プロファイルが正（storage_state だけでは Google セッションが足りないことが多い）
    with sync_playwright() as p:
        if use_profile:
            launch_kwargs: dict = {
                "user_data_dir": str(profile),
                "headless": effective_headless,
                "viewport": {"width": 1280, "height": 900},
                "locale": "ja-JP",
                "args": ["--disable-blink-features=AutomationControlled"],
            }
            if ch:
                launch_kwargs["channel"] = ch
            context = p.chromium.launch_persistent_context(**launch_kwargs)
            page = context.pages[0] if context.pages else context.new_page()
            browser = None
        else:
            launch_b: dict = {"headless": effective_headless}
            if ch:
                launch_b["channel"] = ch
            browser = p.chromium.launch(**launch_b)
            context = browser.new_context(
                storage_state=str(st) if st.is_file() else None,
                locale="ja-JP",
                viewport={"width": 1280, "height": 900},
            )
            page = context.new_page()
        try:
            ensure_logged_in(page)
            value, note = fetch_bloomo_value(page)
            if args.save_debug:
                save_debug(page, "bloomo_ok")
            try:
                context.storage_state(path=str(st))
            except Exception:
                pass
        except Exception as exc:
            save_debug(page, "error")
            out = {"status": "error", "reason": str(exc)[:400], "source": "moneyforward"}
            print(json.dumps(out, ensure_ascii=False) if args.json else out["reason"])
            context.close()
            if browser:
                browser.close()
            return 1
        context.close()
        if browser:
            browser.close()

    out = {
        "status": "ok",
        "value_jpy": int(value),
        "note": note,
        "parser_mode": "mf_accounts_show",
        "source": "moneyforward",
    }
    print(json.dumps(out, ensure_ascii=False) if args.json else f"{value:,}円")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
