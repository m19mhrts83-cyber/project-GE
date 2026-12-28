#!/usr/bin/env python3
"""既にある NotebookLM のノートに、ファイルを1つソースとして足す。

何をする物か
------------
--notebook-url のノートを Google Chrome で開き、「ソースを追加」→「ファイルをアップロード」で --file を入れ、
ファイル名が画面に出るまで待つ（最大約60秒）。同じファイル名が既に画面にあれば、何もせずに 0 で終わる。
ノートごと新しく作る時は jarvis_notebooklm_create_and_upload.py（実行のたびにノートが増える）を使う。

前提:
- Google Chrome と、playwright・pyyaml の入った Python
- Studio 用の専用プロファイルが NotebookLM にログイン済み
  （初回・期限切れ時は人が jarvis_notebooklm_mcp_login.py --profile studio --headed）
- 同じプロファイルを使う Chrome（ログイン用・Studio 用のスクリプトなど）が動いていない

使い方
------
  PY=~/selenium_env/venv/bin/python
  $PY scripts/jarvis_notebooklm_add_source.py \
    --notebook-url 'https://notebooklm.google.com/notebook/<id>' --file '/path/to/07_例.md'
  … --dry-run   # 「ソースを追加」を開いた所で止める（アップロードしない。ブラウザとログインは要る）

引数:
- --notebook-url（必須）  足す先のノート
- --file（必須）          足すファイル（.md 等）
- --dry-run               アップロードの手前で止め、画面の控えを残す
- --profile-dir           専用プロファイルをこの回だけ変える
- --debug-dir             画面の控えの置き場をこの回だけ変える
- --display / --headless / --offscreen / --headed   ブラウザの出し方（既定 headless。前面に出すのは人が見る時だけ）

終了コード:
- 0  足せた・既にあった・--dry-run で「ソースを追加」まで開けた
- 1  ログイン切れ、ボタンやファイル欄が無い、時間内にファイル名が出ない、ブラウザの例外
- 2  --file か専用プロファイルが無い（ブラウザは開かない）、引数の誤り

設定（すべて任意。引数 → 環境変数 → .env.jarvis_private → 既定の順。見本は config/jarvis_notebooklm_add_source.example.env）
-----------------------------------------------------------------------------------------------------------------------
- NOTEBOOKLM_STUDIO_PROFILE        専用プロファイルの置き場。無ければ config/notebooklm_studio.yaml の profile_dir、
                                   それも無ければ ~/Library/Application Support/notebooklm-studio/chrome_profile
- NOTEBOOKLM_ADD_SOURCE_DEBUG_DIR  失敗時・--dry-run の画像と HTML とボタン一覧の置き場（既定 /tmp/notebooklm_add_source）。
                                   アカウントのメールやノートの中身が写るので、公開の場所へ貼らない
- NOTEBOOKLM_BROWSER_DISPLAY       ブラウザの出し方の既定（環境変数だけ）

秘密は読まない（メールもパスワードも使わず、プロファイルのログインだけに頼る）。.env.jarvis_private の source も要らない。

画面・ロック解除: Playwright で Chrome を画面なしに動かす。ログインが切れている時は自動で入らず、1 で止まる。
2026-12-28 に、手元に作った偽のページと空のプロファイルで、画面なしでファイルを渡し終える所まで確認。
ログイン済みプロファイルでの本物のノートへの追加と、画面ロック中の動きは、この時は試していない。

テスト: python -m unittest scripts/tests/test_jarvis_notebooklm_add_source.py（ネット・画面・ログインなし）
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_notebooklm_studio_lib import (  # noqa: E402
    PROFILE_STUDIO,
    add_display_args,
    display_launch_kwargs,
    load_cfg,
    resolve_display,
)
from jarvis_personal_config import personal_value  # noqa: E402

DEFAULT_DEBUG_DIR = "/tmp/notebooklm_add_source"

ADD_SRC_SELECTORS = (
    "button:has-text('ソースを追加')",
    "button:has-text('Add source')",
    "[aria-label*='ソースを追加']",
    "[aria-label*='Add source']",
)
UPLOAD_SELECTORS = (
    "button:has-text('ファイルをアップロード')",
    "[aria-label*='ファイルをアップロード']",
    "button:has-text('Upload files')",
    "[aria-label*='Upload files']",
)


def setting(key: str) -> str:
    """環境変数 → .env.jarvis_private。空白だけの値は未設定とみなす。"""
    return personal_value(key).strip()


def _yaml_profile() -> str:
    try:
        return str(load_cfg().get("profile_dir") or "").strip()
    except FileNotFoundError:
        return ""


def profile_dir(override: str | None = None) -> Path:
    raw = (override or "").strip() or setting("NOTEBOOKLM_STUDIO_PROFILE") or _yaml_profile()
    return Path(raw).expanduser() if raw else PROFILE_STUDIO


def debug_dir(override: str | None = None) -> Path:
    raw = (override or "").strip() or setting("NOTEBOOKLM_ADD_SOURCE_DEBUG_DIR") or DEFAULT_DEBUG_DIR
    return Path(raw).expanduser()


def needs_login(url: str) -> bool:
    """Google のログイン画面か。ログイン画面の URL も continue= にノートの URL を含むので、ホスト名だけで見る。"""
    return urlsplit(url).hostname == "accounts.google.com"


def dump_debug(page, tag: str, debug: Path) -> None:
    debug.mkdir(parents=True, exist_ok=True)
    try:
        (debug / f"{tag}.png").write_bytes(page.screenshot(full_page=True))
    except Exception:
        pass
    try:
        (debug / f"{tag}.html").write_text(page.content(), encoding="utf-8")
    except Exception:
        pass
    # クリックできそうな要素の一覧（テキスト / aria-label）
    try:
        items = page.eval_on_selector_all(
            "button,[role=button],a",
            "els => els.map(e => (e.innerText||'').trim().slice(0,40) + ' :: ' + (e.getAttribute('aria-label')||''))",
        )
        (debug / f"{tag}.buttons.txt").write_text("\n".join(items), encoding="utf-8")
        print(f"# 候補ボタン: {debug / (tag + '.buttons.txt')}", file=sys.stderr)
    except Exception:
        pass
    print(f"# debug: {debug}/{tag}.png / .html", file=sys.stderr)


def click_first(page, selectors) -> bool:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=5000)
                return True
        except Exception:
            continue
    return False


def add_source(page, notebook_url: str, src: Path, *, dry_run: bool, debug: Path) -> int:
    """開いたブラウザのページでソースを足し、終了コードを返す。"""
    page.goto(notebook_url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(5000)

    if needs_login(page.url):
        print(
            "# FAIL NotebookLM のログインが切れています。人が "
            "jarvis_notebooklm_mcp_login.py --profile studio --headed でログインし直してください",
            file=sys.stderr,
        )
        return 1

    if src.name in page.inner_text("body"):
        print(f"# すでに登録済み: {src.name}")
        return 0

    if not click_first(page, ADD_SRC_SELECTORS):
        dump_debug(page, "no_add_source_button", debug)
        return 1
    page.wait_for_timeout(2000)

    if dry_run:
        print("# dry-run: 「ソースを追加」を開いたところで停止")
        dump_debug(page, "dry_run_modal", debug)
        return 0

    # クリックで file chooser が開く
    try:
        with page.expect_file_chooser(timeout=10000) as fc:
            if not click_first(page, UPLOAD_SELECTORS):
                raise RuntimeError("upload button not found")
        fc.value.set_files(str(src))
    except Exception as e:  # noqa: BLE001
        print(f"# file chooser 失敗 ({type(e).__name__}) → input[type=file] を試行", file=sys.stderr)
        try:
            page.set_input_files("input[type=file]", str(src), timeout=8000)
        except Exception:
            dump_debug(page, "no_file_input", debug)
            return 1

    print(f"# アップロード開始: {src.name}")
    for _ in range(30):
        page.wait_for_timeout(2000)
        if src.name in page.inner_text("body"):
            print(f"# 登録確認OK: {src.name}")
            page.wait_for_timeout(3000)
            return 0
    dump_debug(page, "ingest_timeout", debug)
    return 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="既存 NotebookLM ノートへソース追加")
    ap.add_argument("--notebook-url", required=True)
    ap.add_argument("--file", required=True, help="追加するファイル（.md 等）")
    ap.add_argument("--dry-run", action="store_true", help="「ソースを追加」を開いた所で止める（アップロードしない）")
    ap.add_argument("--profile-dir", help="専用プロファイル（既定: NOTEBOOKLM_STUDIO_PROFILE → config/notebooklm_studio.yaml）")
    ap.add_argument("--debug-dir", help=f"画面の控えの置き場（既定: NOTEBOOKLM_ADD_SOURCE_DEBUG_DIR → {DEFAULT_DEBUG_DIR}）")
    add_display_args(ap)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    display = resolve_display(args)
    print(f"# browser display: {display}", file=sys.stderr)

    src = Path(args.file).expanduser()
    if not src.is_file():
        print(f"# FAIL file not found: {src}", file=sys.stderr)
        return 2
    profile = profile_dir(args.profile_dir)
    if not profile.is_dir():
        print(f"# FAIL studio profile なし: {profile}", file=sys.stderr)
        return 2

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile),
            # ログイン(jarvis_notebooklm_mcp_login)・Studio ランナーと同じ Chrome 本体で開く。
            # 付属 Chromium だと Chrome で保存したログイン情報を読めずログアウト扱いになる。
            channel="chrome",
            **display_launch_kwargs(display, ["--disable-blink-features=AutomationControlled"]),
            viewport={"width": 1400, "height": 950},
            locale="ja-JP",
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            return add_source(
                page, args.notebook_url, src, dry_run=args.dry_run, debug=debug_dir(args.debug_dir)
            )
        finally:
            ctx.close()


if __name__ == "__main__":
    raise SystemExit(main())
