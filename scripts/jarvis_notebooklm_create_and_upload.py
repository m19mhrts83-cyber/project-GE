#!/usr/bin/env python3
"""NotebookLM に新しいノートブックを作り、Drive の1フォルダにあるファイルをソースとしてまとめて入れる。

何をする物か
------------
Drive の根（既定は config/notebooklm_studio.yaml の drive_root）の下の --folder を開き、直下の *.md
（または --files で挙げた物）を、新しいノートブックへアップロードする。--title があれば名前も付ける。
実行するたびにノートが1冊増える。既にあるノートへ足す時は jarvis_notebooklm_add_source.py を使う。

前提:
- Google Chrome と、playwright・pyyaml の入った Python（--dry-run だけなら playwright は不要）
- Studio 用の専用プロファイルが NotebookLM にログイン済み
  （初回・期限切れ時は人が jarvis_notebooklm_mcp_login.py --profile studio --headed）
- Drive のフォルダが Mac に同期されている

使い方
------
  cd <リポ> && set -a && source .env.jarvis_private && set +a
  PY=~/selenium_env/venv/bin/python
  $PY scripts/jarvis_notebooklm_create_and_upload.py --folder "01_例のフォルダ" --dry-run   # 入れるファイルの確認だけ
  $PY scripts/jarvis_notebooklm_create_and_upload.py --folder "01_例のフォルダ" --title "例のノート"
  $PY scripts/jarvis_notebooklm_create_and_upload.py --folder "01_例のフォルダ" --files a.md b.pdf

引数:
- --folder（必須）  Drive の根の下のフォルダ名
- --title           ノートの名前（無ければ NotebookLM が付けた名前のまま）
- --files           入れるファイル名（無ければ直下の *.md 全部・名前順）
- --drive-root      Drive の根をこの回だけ変える
- --dry-run         ブラウザを開かず、設定とファイルの確認だけ
- --display / --headless / --offscreen / --headed   ブラウザの出し方（既定 headless）

出力: 標準出力に JSON（ok・folder・title・files・notebook_url・notebook_id）。途中経過は標準エラー。
終了コード: 0=できた・--dry-run で問題なし／1=設定・ファイルの不足や画面操作の失敗／2=引数の誤り

設定（すべて任意。環境変数、無ければ .env.jarvis_private。見本は config/jarvis_notebooklm_create_and_upload.example.env）
--------------------------------------------------------------------------------------------------------------
- NOTEBOOKLM_DRIVE_ROOT        Drive の根（無ければ yaml の drive_root）
- NOTEBOOKLM_STUDIO_PROFILE    専用プロファイルの置き場（無ければ yaml の profile_dir）。
                               このスクリプトだけが読む。ログイン用・Studio 用のスクリプトは yaml か既定の場所を使う
- NOTEBOOKLM_CREATE_DEBUG_DIR  失敗時の画像と HTML の置き場（既定 /tmp/notebooklm_create_fail）。
                               アカウントのメールやノート名が写るので、公開の場所へ貼らない
- NOTEBOOKLM_EMAIL / NOTEBOOKLM_PASSWORD  ログイン欄へ入れる値（秘密。画面にもログにも出さない）。
                               メールは無ければ COMPANY_EMAIL
- NOTEBOOKLM_BROWSER_DISPLAY   ブラウザの出し方の既定（環境変数だけ）

画面・ロック解除: ログイン済みなら画面なしで動く作り（2026-12-28 に、画面なしでホームと作成ボタンが出る所まで確認。
ノートの作成とアップロードは、この時は試していない）。ログインが切れている時は自動で進まず、エラーで止まる。

テスト: python -m unittest scripts/tests/test_jarvis_notebooklm_create_and_upload.py（ネット・画面・ログインなし）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from jarvis_notebooklm_studio_lib import (  # noqa: E402
    PROFILE_STUDIO,
    add_display_args,
    default_display,
    display_launch_kwargs,
    load_cfg,
    resolve_display,
)
from jarvis_personal_config import personal_value  # noqa: E402

DEFAULT_DEBUG_DIR = "/tmp/notebooklm_create_fail"


class SettingsError(ValueError):
    """設定が足りない（値は文に入れない）。"""


def setting(key: str, default: str = "") -> str:
    """環境変数 → .env.jarvis_private → 既定。空白だけの値は未設定とみなす。"""
    return personal_value(key).strip() or default


def _yaml_value(key: str) -> str:
    try:
        return str(load_cfg().get(key) or "").strip()
    except FileNotFoundError:
        return ""


def drive_root(override: str | None = None) -> Path:
    raw = (override or "").strip() or setting("NOTEBOOKLM_DRIVE_ROOT") or _yaml_value("drive_root")
    if not raw:
        raise SettingsError(
            "Drive の根が未設定です。--drive-root か NOTEBOOKLM_DRIVE_ROOT、"
            "または config/notebooklm_studio.yaml の drive_root で指定してください"
        )
    return Path(raw).expanduser()


def profile_dir() -> Path:
    raw = setting("NOTEBOOKLM_STUDIO_PROFILE") or _yaml_value("profile_dir")
    return Path(raw).expanduser() if raw else PROFILE_STUDIO


def debug_dir() -> Path:
    return Path(setting("NOTEBOOKLM_CREATE_DEBUG_DIR", DEFAULT_DEBUG_DIR)).expanduser()


def creds() -> tuple[str, str]:
    return setting("NOTEBOOKLM_EMAIL") or setting("COMPANY_EMAIL"), personal_value("NOTEBOOKLM_PASSWORD")


def safe_url(url: str) -> str:
    """ログ用。ログイン画面の URL はクエリにメールなどが入るので落とす。"""
    return url.split("?")[0].split("#")[0]


def collect_files(folder_name: str, files: list[str] | None = None, root: str | None = None) -> list[str]:
    """アップロードするファイルのパス。ノートを作る前に、無い物をここで見つける。"""
    target_dir = drive_root(root) / folder_name
    if not target_dir.is_dir():
        # Drive の根はアカウントのメールを含むことがあるので、フォルダ名だけ出す
        raise FileNotFoundError(f"Drive の根の下にフォルダがありません: {folder_name}")
    if files:
        missing = [f for f in files if not (target_dir / f).is_file()]
        if missing:
            raise FileNotFoundError(f"{folder_name} にファイルがありません: {', '.join(missing)}")
        return [str(target_dir / f) for f in files]
    # 既定ではフォルダ内のすべての .md ファイル
    found = sorted((str(p) for p in target_dir.glob("*.md")), key=lambda p: Path(p).name)
    if not found:
        raise FileNotFoundError(f"{folder_name} に入れるファイル（*.md）がありません")
    return found


def fill_secret(locator, value: str, label: str) -> None:
    """Playwright の例外文には入力した値が載ることがあるので、出さずに言い換える。"""
    failed = False
    try:
        locator.fill(value)
    except Exception:
        failed = True
    if failed:
        raise RuntimeError(f"ログイン画面の{label}欄に入力できませんでした")


def save_debug(page, tag: str) -> Path:
    dbg = debug_dir()
    dbg.mkdir(parents=True, exist_ok=True)
    try:
        (dbg / f"{tag}.png").write_bytes(page.screenshot(full_page=True))
        (dbg / f"{tag}.html").write_text(page.content(), encoding="utf-8")
    except Exception:
        pass
    return dbg


def login_if_needed(page, email: str, password: str) -> None:
    """必要に応じて Google アカウントにログインする。"""
    page.goto(
        "https://accounts.google.com/ServiceLogin?continue=https%3A%2F%2Fnotebooklm.google.com%2F",
        wait_until="domcontentloaded",
        timeout=30000,
    )
    page.wait_for_timeout(2000)

    # 既にログイン済みの場合はスキップ。
    # ログイン画面の URL も continue= に notebooklm.google.com を含むため、切れている時もここで戻り、
    # 下の自動入力には進まず、呼び出し側のホーム確認で止まる（2026-12-28 に確認。今の動きのまま残す）
    if "notebooklm.google.com" in page.url or "notebook.google.com" in page.url:
        print(f"# login step skipped: {safe_url(page.url)}", file=sys.stderr)
        return

    # confirmidentifier または email input
    next_btn = page.locator("button:has-text('次へ')")
    if next_btn.count():
        try:
            next_btn.first.click(timeout=3000)
            page.wait_for_timeout(2000)
        except Exception:
            pass

    email_input = page.locator("input[type='email'], input[name='identifier'], #identifierId")
    if email_input.count() and email_input.first.is_visible():
        fill_secret(email_input.first, email, "メール")
        if next_btn.count():
            next_btn.first.click(timeout=3000)
            page.wait_for_timeout(2000)

    # password input
    pw_input = page.locator("input[name='Passwd'], input[type='password']")
    if pw_input.count() and pw_input.first.is_visible():
        fill_secret(pw_input.first, password, "パスワード")
        if next_btn.count():
            next_btn.first.click(timeout=3000)
            page.wait_for_timeout(5000)

    print(f"# Logged in! Current URL: {safe_url(page.url)}", file=sys.stderr)


def create_and_upload(
    folder_name: str,
    title: str | None = None,
    files: list[str] | None = None,
    headed: bool = False,
    display: str | None = None,
    drive_root_override: str | None = None,
    dry_run: bool = False,
) -> dict:
    upload_files = collect_files(folder_name, files, drive_root_override)

    print(f"# Found {len(upload_files)} files to upload:", file=sys.stderr)
    for f in upload_files:
        print(f"  - {Path(f).name}", file=sys.stderr)

    # 既定は画面に出さない。headed=True（旧引数）か display="headed" の時だけ前面に出す
    display = display or ("headed" if headed else default_display())
    print(f"# browser display: {display}", file=sys.stderr)

    result = {
        "ok": False,
        "folder": folder_name,
        "title": title,
        "files": [Path(f).name for f in upload_files],
        "notebook_url": None,
        "notebook_id": None,
    }
    if dry_run:
        print("# dry-run: ブラウザは開いていません", file=sys.stderr)
        return {**result, "ok": True, "dry_run": True}

    from playwright.sync_api import sync_playwright

    email, password = creds()
    profile = profile_dir()
    profile.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile),
            channel="chrome",
            **display_launch_kwargs(display, ["--disable-blink-features=AutomationControlled"]),
            ignore_default_args=["--enable-automation"],
        )
        page = context.pages[0] if context.pages else context.new_page()

        try:
            # 1. ログイン確認
            login_if_needed(page, email, password)

            # 2. トップページへ移動（UI改称後は notebook.google.com にリダイレクトされうる）
            page.goto("https://notebooklm.google.com/", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(4000)
            if "trynow" in page.url or "accounts.google" in page.url:
                raise RuntimeError(
                    f"Not logged into NotebookLM home (url={safe_url(page.url)}). "
                    "Run: jarvis_notebooklm_mcp_login.py --profile studio --headed"
                )

            # 3. 「新しいノートブック」をクリック（2026-10 UI: aria-label / add_2 付き）
            create_selectors = (
                "button[aria-label='新しいノートブック']",
                "button[aria-label*='新しいノートブック']",
                "button:has-text('新しいノートブック')",
                "button:has-text('新規作成')",
                "button:has-text('New notebook')",
                "[aria-label*='New notebook']",
                "button:has-text('ノートブックを新規作成')",
            )
            create_btn = None
            for sel in create_selectors:
                loc = page.locator(sel)
                try:
                    if loc.count() and loc.first.is_visible():
                        create_btn = loc.first
                        print(f"# create button via: {sel}", file=sys.stderr)
                        break
                except Exception:
                    continue
            if create_btn is None:
                dbg = save_debug(page, "home")
                raise RuntimeError(
                    f"Could not find '新しいノートブック' on home (url={safe_url(page.url)}). "
                    f"See {dbg}"
                )

            create_btn.click()
            page.wait_for_timeout(5000)

            # notebook.google.com / notebooklm.google.com 両対応
            notebook_url = page.url.split("?")[0]
            if "notebook.google.com" in notebook_url:
                notebook_url = notebook_url.replace(
                    "https://notebook.google.com/",
                    "https://notebooklm.google.com/",
                    1,
                )
            print(f"# Created new notebook: {notebook_url}", file=sys.stderr)
            result["notebook_url"] = notebook_url
            if "/notebook/" in notebook_url:
                result["notebook_id"] = notebook_url.split("/notebook/")[1].split("/")[0]

            # 4. ファイルアップロード
            # 白紙の新規ノートでは、モーダル「ソースを追加」が自動で開いていることがある
            def _first_visible(selectors: tuple[str, ...]):
                for sel in selectors:
                    loc = page.locator(sel)
                    try:
                        if loc.count() and loc.first.is_visible():
                            return loc.first
                    except Exception:
                        continue
                return None

            upload_sels = (
                "button:has-text('ファイルをアップロード')",
                "[aria-label*='ファイルをアップロード']",
                "button:has-text('Upload files')",
                "[aria-label*='Upload files']",
                "button:has-text('パソコンからアップロード')",
            )
            upload_btn = _first_visible(upload_sels)
            if upload_btn is None:
                add_src = _first_visible(
                    (
                        "button:has-text('ソースを追加')",
                        "button:has-text('Add source')",
                        "[aria-label*='ソースを追加']",
                        "[aria-label*='Add source']",
                    )
                )
                if add_src is not None:
                    add_src.click()
                    page.wait_for_timeout(2500)
                upload_btn = _first_visible(upload_sels)

            if upload_btn is None:
                dbg = save_debug(page, "after_create")
                raise RuntimeError(f"Could not find upload button (url={safe_url(page.url)}). See {dbg}")

            with page.expect_file_chooser(timeout=15000) as fc_info:
                upload_btn.click()
            file_chooser = fc_info.value
            file_chooser.set_files(upload_files)
            print(f"# Set {len(upload_files)} files. Waiting for ingestion...", file=sys.stderr)

            # ソースチップが生成されるのを待機（最大60秒）
            for _ in range(30):
                page.wait_for_timeout(2000)
                # ソース一覧パネル内のソース行を確認
                body_text = page.inner_text("body")
                if any(Path(f).name in body_text for f in upload_files):
                    print("# Source files appeared on page!", file=sys.stderr)
                    break

            page.wait_for_timeout(3000)

            # 5. タイトルの変更（指定がある場合）
            if title:
                title_input = page.locator("input.title-input, [aria-label*='タイトル'], [aria-label*='title' i]").first
                if title_input.count():
                    try:
                        title_input.click()
                        page.keyboard.press("Meta+A")
                        page.keyboard.press("Backspace")
                        title_input.fill(title)
                        page.keyboard.press("Enter")
                        page.wait_for_timeout(1500)
                        print(f"# Renamed notebook title to: {title}", file=sys.stderr)
                    except Exception as e:
                        print(f"# Warning: Failed to rename title: {e}", file=sys.stderr)

            result["ok"] = True
            return result

        finally:
            context.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="NotebookLM にノートを作り、Drive のフォルダのファイルを入れる")
    parser.add_argument("--folder", required=True, help="Drive の根の下のフォルダ名")
    parser.add_argument("--title", help="ノートの名前")
    parser.add_argument("--files", nargs="*", help="入れるファイル名（既定: 直下の *.md 全部）")
    parser.add_argument("--drive-root", help="Drive の根（既定: NOTEBOOKLM_DRIVE_ROOT → config/notebooklm_studio.yaml）")
    parser.add_argument("--dry-run", action="store_true", help="ブラウザを開かず、設定とファイルの確認だけ")
    add_display_args(parser)

    args = parser.parse_args()
    try:
        res = create_and_upload(
            folder_name=args.folder,
            title=args.title,
            files=args.files,
            display=resolve_display(args),
            drive_root_override=args.drive_root,
            dry_run=args.dry_run,
        )
    except (SettingsError, FileNotFoundError) as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
